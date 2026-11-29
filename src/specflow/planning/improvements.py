"""Application assets and source-bound RSI; dispatch remains owned by the host.

The injected runner is a host registration, never an HTTP/model supplied result.
This domain owns no queue, provider, tool permission, or global configuration.
"""

import difflib
import json
import re
from copy import deepcopy
from pathlib import Path

from sqlalchemy import text

from specflow.business_sql import ensure_row, insert_full_value, sql_for
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now

ASSET_FIELDS = {"asset_id", "kind", "version_id", "text", "config", "content_hash"}
CONFIG_FIELDS = {"language", "tone", "format", "focus", "style", "rules"}


def asset_value(value):
    """Accept only inert application content; runtime powers are not asset fields."""
    if (
        not isinstance(value, dict)
        or set(value) != ASSET_FIELDS
        or value["kind"] not in ("prompt", "skill", "strategy")
        or not all(
            isinstance(value[key], str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value[key])
            for key in ("asset_id", "version_id")
        )
        or not isinstance(value["text"], str)
        or not 1 <= len(value["text"]) <= 32000
        or not isinstance(value["config"], dict)
        or not set(value["config"]) <= CONFIG_FIELDS
        or any(not isinstance(item, (str, list)) for item in value["config"].values())
        or value["content_hash"] != digest({key: value[key] for key in ("text", "config")})
    ):
        raise ReviewError("IMPROVEMENT_ASSET_INVALID", "仅允许登记应用内受限资产内容。", 422)
    if any(
        isinstance(item, list) and any(not isinstance(part, str) for part in item)
        for item in value["config"].values()
    ):
        raise ReviewError("IMPROVEMENT_ASSET_INVALID", "资产配置不能包含执行权限。", 422)
    return deepcopy(value)


def command_value(command):
    return command.model_dump() if hasattr(command, "model_dump") else deepcopy(command)


class Improvements:
    def __init__(self, planning_service, *, regression_runner=None, case_manifest=None):
        self.service, self.base, self.store = (
            planning_service,
            planning_service.base,
            planning_service.store,
        )
        self.regression_runner = regression_runner
        self.case_manifest = deepcopy(case_manifest)
        self.dataset_fingerprint = digest(self.case_manifest)

    def insert(self, conn, project_id, kind, status, body, *, context=None, key=None):
        identifier = identity(kind)
        self.store.reserve_records(conn, len(canonical(body).encode()))
        insert_full_value(
            conn,
            "planning_governance_records",
            {
                "id": identifier,
                "project_id": project_id,
                "review_id": (context or {}).get("review_id"),
                "input_id": (context or {}).get("input_id"),
                "kind": kind,
                "status": status,
                "revision": 1,
                "identity_key": key or identifier,
                "body": canonical(body),
                "created_at": now(),
            },
            execute=self.store.execute,
        )
        return identifier

    def record(self, conn, project_id, identifier, kind):
        self.base.decisions.require_project(conn, project_id)
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE id=:id AND "
                "project_id=:project AND kind=:kind"
            ),
            id=identifier,
            project=project_id,
            kind=kind,
        )
        if row is None:
            raise ReviewError("RESOURCE_NOT_FOUND", "改进记录不属于本项目。", 404)
        return row, json.loads(row["body"])

    def asset(self, conn, project_id, asset_id, version_id):
        row = self.store.row(
            conn,
            (
                "SELECT body FROM planning_governance_records "
                "WHERE project_id=:project AND "
                "kind='improvement_asset' AND identity_key=:key"
            ),
            project=project_id,
            key="asset:" + digest([project_id, asset_id, version_id]),
        )
        if row is None:
            raise ReviewError("IMPROVEMENT_ASSET_NOT_REGISTERED", "资产版本未登记。", 422)
        return asset_value(json.loads(row["body"])["asset"])

    def policy(self, conn, project_id, asset_id):
        row = self.store.row(
            conn,
            (
                "SELECT * FROM project_governance_policies WHERE "
                "project_id=:project AND asset_id=:asset"
            ),
            project=project_id,
            asset=asset_id,
        )
        if row is None:
            raise ReviewError("IMPROVEMENT_ASSET_NOT_REGISTERED", "应用资产未登记。", 422)
        return dict(row)

    def register_asset_in_tx(self, conn, project_id, asset):
        """Host startup only. Re-registering cannot overwrite a version or active pointer."""
        self.base.decisions.require_project(conn, project_id)
        asset = asset_value(asset)
        key = "asset:" + digest([project_id, asset["asset_id"], asset["version_id"]])
        prior = self.store.row(
            conn, ("SELECT body FROM planning_governance_records WHERE identity_key=:key"), key=key
        )
        if prior:
            if json.loads(prior["body"])["asset"] != asset:
                raise ReviewError("IMPROVEMENT_ASSET_CONFLICT", "已登记版本不可覆盖。")
            return asset
        self.insert(conn, project_id, "improvement_asset", "registered", {"asset": asset}, key=key)
        ensure_row(
            conn,
            "project_governance_policies",
            {
                "project_id": project_id,
                "asset_id": asset["asset_id"],
                "active_version_id": asset["version_id"],
                "version": 1,
            },
            {"project_id": project_id, "asset_id": asset["asset_id"]},
        )
        return asset

    def freeze_active_in_tx(self, conn, project_id):
        return [
            self.asset(conn, project_id, row["asset_id"], row["active_version_id"])
            for row in conn.execute(
                text(
                    "SELECT * FROM project_governance_policies WHERE "
                    "project_id=:p0 ORDER BY asset_id"
                ),
                {"p0": project_id},
            ).mappings()
        ]

    def feedback(self, context, refs):
        available = context.get("allowed_feedback", {})
        if not refs or len(refs) != len(set(refs)):
            raise ReviewError("IMPROVEMENT_SOURCE_INVALID", "必须选择唯一的已接受反馈来源。", 422)
        selected = {}
        for ref in refs:
            source = available.get(ref)
            if (
                not isinstance(source, dict)
                or source.get("kind") not in ("investigation", "plan_review", "user_correction")
                or not source.get("receipt_id")
                or "payload" not in source
                or source.get("fingerprint") != digest(source["payload"])
            ):
                raise ReviewError("IMPROVEMENT_SOURCE_INVALID", "反馈不属于当前已接受来源。", 422)
            selected[ref] = deepcopy(source)
        return selected

    def prepare_generation_in_tx(self, conn, context, command):
        command = command_value(command)
        policy = self.policy(conn, context["project_id"], command["asset_id"])
        if policy["active_version_id"] != command["expected_asset_version"]:
            raise ReviewError("IMPROVEMENT_VERSION_CONFLICT", "生成依据的资产已变化。")
        asset = self.asset(
            conn, context["project_id"], command["asset_id"], command["expected_asset_version"]
        )
        if command["kind"] != asset["kind"]:
            raise ReviewError("IMPROVEMENT_ASSET_INVALID", "资产类型不匹配。", 422)
        feedback = self.feedback(context, command["allowed_feedback_refs"])
        model_data = {
            "asset": asset,
            "objective": command["objective"],
            "allowed_feedback_refs": list(feedback),
            "feedback": feedback,
        }
        binding = {
            "project_id": context["project_id"],
            "review_id": context["review_id"],
            "input_id": context["input_id"],
            "control_version": context["control_version"],
            "profile_hash": context["frozen"]["profile_hash"],
            "asset_fingerprint": digest(asset),
            "policy_version": policy["version"],
            "feedback_fingerprint": digest(feedback),
            "model_data_fingerprint": digest(model_data),
        }
        return {"asset": asset, "model_data": model_data, "binding": binding}

    def accept_generation_in_tx(self, conn, context, intent, call_id, result):
        body = json.loads(intent["body"]) if isinstance(intent["body"], str) else intent["body"]
        prepared = body.get("prepared", body)
        asset, binding = asset_value(prepared["asset"]), prepared["binding"]
        if intent["status"] not in ("pending", "queued", "running", "waiting_result"):
            raise ReviewError("IMPROVEMENT_GENERATION_INVALID", "生成意图不处于合法接受状态。")
        if any(
            intent.get(key) != context[key] or binding.get(key) != context[key]
            for key in ("project_id", "review_id", "input_id")
        ):
            raise ReviewError("IMPROVEMENT_GENERATION_INVALID", "生成意图归属不匹配。")
        model_data = prepared["model_data"]
        current = self.prepare_generation_in_tx(
            conn,
            context,
            {
                "asset_id": asset["asset_id"],
                "kind": asset["kind"],
                "expected_asset_version": asset["version_id"],
                "allowed_feedback_refs": model_data["allowed_feedback_refs"],
                "objective": model_data["objective"],
            },
        )
        if current != prepared:
            raise ReviewError("IMPROVEMENT_GENERATION_INVALID", "资产、来源或生成策略绑定已变化。")
        result = command_value(result)
        refs = result.get("feedback_refs", [])
        if (
            not refs
            or len(refs) != len(set(refs))
            or not set(refs) <= set(model_data["allowed_feedback_refs"])
            or set(result) != {"new_text", "rationale", "feedback_refs"}
        ):
            raise ReviewError(
                "IMPROVEMENT_SOURCE_INVALID", "提议引用了未允许的反馈或资产字段。", 422
            )
        candidate = {**asset, "version_id": identity("assetv"), "text": result["new_text"]}
        candidate["content_hash"] = digest({key: candidate[key] for key in ("text", "config")})
        candidate = asset_value(candidate)
        if candidate["content_hash"] == asset["content_hash"]:
            raise ReviewError("IMPROVEMENT_NO_CHANGE", "提议未改变登记资产。", 422)
        prior = self.store.row(
            conn,
            ("SELECT id FROM planning_governance_records WHERE identity_key=:key"),
            key="improvement-generation:" + intent["id"],
        )
        if prior:
            raise ReviewError("IMPROVEMENT_GENERATION_INVALID", "生成结果已被接受。")
        proposal = {
            "asset_id": asset["asset_id"],
            "kind": asset["kind"],
            "baseline_asset": asset,
            "proposal_asset": candidate,
            "generation_id": intent["id"],
            "call_id": call_id,
            "binding": binding,
            "feedback_refs": refs,
            "sources": {ref: model_data["feedback"][ref] for ref in refs},
            "rationale": result["rationale"],
            "diff": "".join(
                difflib.unified_diff(
                    asset["text"].splitlines(keepends=True),
                    candidate["text"].splitlines(keepends=True),
                    fromfile=asset["version_id"],
                    tofile=candidate["version_id"],
                )
            ),
        }
        proposal["proposal_hash"] = digest(proposal)
        identifier = self.insert(
            conn,
            context["project_id"],
            "improvement_proposal",
            "proposed",
            proposal,
            context=context,
            key="improvement-generation:" + intent["id"],
        )
        # Persist the candidate version without moving the active pointer.
        self.register_asset_in_tx(conn, context["project_id"], candidate)
        return {"proposal_ids": [identifier]}

    def proposal(self, conn, project_id, proposal_id):
        row, body = self.record(conn, project_id, proposal_id, "improvement_proposal")
        unsigned = {key: value for key, value in body.items() if key != "proposal_hash"}
        if body.get("proposal_hash") != digest(unsigned):
            raise ReviewError("IMPROVEMENT_BINDING_INVALID", "提议内容完整性错误。")
        for key in ("baseline_asset", "proposal_asset"):
            asset = body[key]
            if self.asset(conn, project_id, asset["asset_id"], asset["version_id"]) != asset:
                raise ReviewError("IMPROVEMENT_BINDING_INVALID", "提议资产版本不一致。")
        return row, body

    def latest(self, conn, project_id, proposal_id, kind, target_version_id=None):
        return self.store.row(
            conn,
            sql_for(
                conn,
                (
                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                    "`kind`,`status`,`revision`,`identity_key`,"
                    "`body`,`created_at` FROM "
                    "planning_governance_records WHERE "
                    "project_id=:project AND kind=:kind AND "
                    "json_extract(body,'$.proposal_id')=:proposal "
                    "AND (:target IS NULL OR json_extract(body,"
                    "'$.target_version_id')=:target) ORDER BY rowid "
                    "DESC LIMIT 1"
                ),
                (
                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                    "`kind`,`status`,`revision`,`identity_key`,"
                    "`body`,`created_at` FROM "
                    "planning_governance_records WHERE "
                    "project_id=:project AND kind=:kind AND CASE "
                    "WHEN JSON_TYPE(JSON_EXTRACT(body,"
                    "'$.proposal_id'))=BINARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(body,"
                    "'$.proposal_id')) END COLLATE "
                    "utf8mb4_0900_bin=:proposal AND (:target IS NULL "
                    "OR CASE WHEN JSON_TYPE(JSON_EXTRACT(body,"
                    "'$.target_version_id'))=BINARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(body,"
                    "'$.target_version_id')) END COLLATE "
                    "utf8mb4_0900_bin=:target) ORDER BY record_order "
                    "DESC LIMIT 1"
                ),
            ),
            project=project_id,
            proposal=proposal_id,
            kind=kind,
            target=target_version_id,
        )

    def fence(self, conn, project_id, body, command):
        policy = self.policy(conn, project_id, body["asset_id"])
        if (
            command.get("proposal_hash") != body["proposal_hash"]
            or command.get("expected_active_version") != policy["active_version_id"]
            or command.get("expected_policy_version", policy["version"]) != policy["version"]
        ):
            raise ReviewError("IMPROVEMENT_VERSION_CONFLICT", "提议或当前激活版本已变化。")
        return policy

    def request_evaluation(self, project_id, proposal_id, command, key):
        self.service.governance.require_enabled()
        command = command_value(command)
        scope = "improvement-evaluation:" + proposal_id
        hashed, payload = self.base.key_hash(key), digest(command)
        with self.store.transaction() as conn:
            row, proposal = self.proposal(conn, project_id, proposal_id)
            prior = self.base.replay(conn, scope, hashed, payload)
            if prior:
                return prior
            policy = self.fence(conn, project_id, proposal, command)
            active = self.asset(conn, project_id, proposal["asset_id"], policy["active_version_id"])
            target_id = command.get("target_version_id") or proposal["proposal_asset"]["version_id"]
            pair = (proposal["baseline_asset"], proposal["proposal_asset"])
            target = next((item for item in pair if item["version_id"] == target_id), None)
            if (
                target is None
                or active not in pair
                or target["version_id"] == active["version_id"]
                or row["status"] in ("evaluating", "rejected", "superseded")
            ):
                raise ReviewError("IMPROVEMENT_STATE_CONFLICT", "当前状态不能启动该方向回归。")
            body = {
                "proposal_id": proposal_id,
                "proposal_hash": proposal["proposal_hash"],
                "baseline_asset": active,
                "proposal_asset": target,
                "expected_policy_version": policy["version"],
                "dataset_fingerprint": self.dataset_fingerprint,
                "job_id": None,
                "result": None,
            }
            evaluation_id = self.insert(
                conn, project_id, "improvement_evaluation", "pending", body, context=row
            )
            self.set_status(conn, proposal_id, "evaluating")
            return self.base.remember(
                conn,
                scope,
                hashed,
                payload,
                202,
                {"evaluation_id": evaluation_id, "status": "pending"},
            )

    def bind_evaluation_in_tx(self, conn, evaluation_id, job_id):
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE id=:id AND "
                "kind='improvement_evaluation'"
            ),
            id=evaluation_id,
        )
        job = self.store.row(
            conn,
            (
                "SELECT `id`,`review_id`,`input_id`,`attempt_no`,"
                "`status`,`owner_boot_id`,`attempt_token`,"
                "`started_at`,`deadline`,`finished_at`,`body`,"
                "`error_code`,`created_at`,`record_bytes` FROM "
                "contract_review_jobs WHERE id=:id"
            ),
            id=job_id,
        )
        if row is None or job is None:
            raise ReviewError("RESOURCE_NOT_FOUND", "评测或原共享执行不存在。", 404)
        body = json.loads(row["body"])
        if (
            row["status"] != "pending"
            or body["job_id"] not in (None, job_id)
            or row["review_id"] != job["review_id"]
            or row["input_id"] != job["input_id"]
            or json.loads(job["body"]).get("intent_id") != evaluation_id
        ):
            raise ReviewError("IMPROVEMENT_BINDING_INVALID", "评测不能绑定其他执行身份。")
        body["job_id"] = job_id
        self.store.execute(
            conn,
            "UPDATE planning_governance_records SET body=:body WHERE id=:id",
            id=evaluation_id,
            body=canonical(body),
        )

    def on_evaluation_failure_in_tx(self, conn, evaluation_id, *, job_id, local_quiesced, reason):
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE id=:id AND "
                "kind='improvement_evaluation'"
            ),
            id=evaluation_id,
        )
        if row is None:
            raise ReviewError("RESOURCE_NOT_FOUND", "评测请求不存在。", 404)
        body = json.loads(row["body"])
        if not job_id or body.get("job_id") != job_id:
            raise ReviewError("IMPROVEMENT_BINDING_INVALID", "中断身份未绑定此评测。")
        if row["status"] not in ("running", "waiting_result"):
            return
        body["blocked_reason"] = reason
        if local_quiesced:
            body.update(verdict="INCONCLUSIVE", qualification_problems=[reason])
            body["evaluation_receipt_hash"] = digest(body)
        self.store.reserve_records(conn, len(canonical(body).encode()))
        self.store.execute(
            conn,
            (
                "UPDATE planning_governance_records SET "
                "status=:status,body=:body,revision=revision+1 "
                "WHERE id=:id"
            ),
            id=evaluation_id,
            body=canonical(body),
            status="interrupted" if local_quiesced else "waiting_result",
        )
        self.set_status(
            conn, body["proposal_id"], "regression_failed" if local_quiesced else "evaluating"
        )

    def recover_evaluations_in_tx(self, conn, *, interrupted_job_ids):
        recovered = []
        for job_id in interrupted_job_ids:
            job = self.store.row(
                conn,
                ("SELECT id FROM contract_review_jobs WHERE id=:id AND status='interrupted'"),
                id=job_id,
            )
            if job is None:
                continue
            rows = (
                conn.execute(
                    text(
                        sql_for(
                            conn,
                            (
                                "SELECT id FROM planning_governance_records "
                                "WHERE kind='improvement_evaluation' AND status "
                                "IN ('running','waiting_result') AND "
                                "json_extract(body,'$.job_id')=:p0"
                            ),
                            (
                                "SELECT id FROM planning_governance_records "
                                "WHERE kind='improvement_evaluation' AND status "
                                "IN ('running','waiting_result') AND CASE WHEN "
                                "JSON_TYPE(JSON_EXTRACT(body,'$.job_id'))=BINARY "
                                "'STRING' THEN JSON_UNQUOTE(JSON_EXTRACT(body,"
                                "'$.job_id')) END COLLATE utf8mb4_0900_bin=:p0"
                            ),
                        )
                    ),
                    {"p0": job_id},
                )
                .mappings()
                .all()
            )
            for row in rows:
                self.on_evaluation_failure_in_tx(
                    conn,
                    row["id"],
                    job_id=job_id,
                    local_quiesced=True,
                    reason="host_confirmed_local_interruption",
                )
                recovered.append(row["id"])
        return recovered

    def set_status(self, conn, identifier, status):
        self.store.execute(
            conn,
            (
                "UPDATE planning_governance_records SET "
                "status=:status,revision=revision+1 WHERE id=:id"
            ),
            id=identifier,
            status=status,
        )

    def result_problems(self, result, body, *, verify_raw=True, evaluation_id=None):
        """Recheck durable run evidence on use; a copied PASS string is insufficient."""
        problems = []
        manifest = self.case_manifest or {}
        fingerprints = result.get("fingerprints", {})
        root = Path(__file__).resolve().parents[3]
        grader_sources = {
            "harness": root / "scripts/planning/evaluate_memory_episodes.py",
            "memory_verifier": root / "src/specflow/planning/memory_verifier.py",
            "regression_registry": root / "src/specflow/planning/regression_registry.py",
        }
        try:
            current_grader = digest(
                {key: digest(path.read_bytes()) for key, path in grader_sources.items()}
            )
            contract_bytes = (
                root / "benchmarks/planning/governance_episodes/host_contract.v2.json"
            ).read_bytes()
            current_contract = digest(contract_bytes)
            contract = json.loads(contract_bytes)
            contract_current = contract["manifest_fingerprint"] == self.dataset_fingerprint and all(
                Path(path).is_file() and digest(Path(path).read_bytes()) == fingerprint
                for path, fingerprint in contract["source_versions"].items()
            )
        except (OSError, ValueError, KeyError):
            current_grader = current_contract = None
            contract_current = False
        if (
            result.get("schema_version") != "governance-regression.v2"
            or result.get("grader_version") != "governance-episodes-grader.v2"
            or result.get("verdict") != "PASS"
            or result.get("product_regression_eligible") is not True
            or result.get("framework_ready") is not True
            or result.get("execution_kind") != "host_registered_product"
            or result.get("evaluator_scope") != "full_specflow_governance"
            or not manifest.get("cases")
            or body["dataset_fingerprint"] != self.dataset_fingerprint
            or fingerprints.get("dataset") != self.dataset_fingerprint
            or fingerprints.get("baseline") != digest(body["baseline_asset"])
            or fingerprints.get("proposal") != digest(body["proposal_asset"])
            or fingerprints.get("grader") != current_grader
            or fingerprints.get("host_contract") != current_contract
            or current_grader is None
            or current_contract is None
            or not contract_current
            or not result.get("checks")
            or any(item.get("status") != "pass" for item in result.get("checks", []))
        ):
            problems.append("independent_regression_not_qualified")
        rows = result.get("results", [])
        expected = {
            (case["id"], arm)
            for case in manifest.get("cases", [])
            for arm in ("baseline", "proposal")
        }
        if (
            len(rows) != len(expected)
            or {(item.get("case_id"), item.get("asset")) for item in rows} != expected
        ):
            problems.append("case_arm_scope_incomplete")
        resets, runs, raw, registries = set(), set(), {}, set()
        for row in rows:
            receipt = row.get("execution_receipt", {})
            binding = receipt.get("binding", {})
            case = next(
                (item for item in manifest.get("cases", []) if item["id"] == row.get("case_id")), {}
            )
            check_ids = {
                item.get("id") for item in row.get("checks", []) if item.get("status") != "not_run"
            }
            required = {item["id"] for item in case.get("checks", [])}
            if (
                not required <= check_ids
                or not row.get("checks")
                or row.get("verdict") in ("INCONCLUSIVE", "INFRA_ERROR")
                or row.get("asset") == "proposal"
                and row.get("verdict") != "PASS"
                or not receipt.get("registry_id")
                or receipt.get("schema_version") != "host-product-execution-receipt.v1"
                or not receipt.get("executor_version")
                or not receipt.get("collector_version")
                or not receipt.get("observation_fingerprint")
                or binding.get("case_id") != row.get("case_id")
                or binding.get("arm") != row.get("asset")
                or binding.get("dataset_fingerprint") != self.dataset_fingerprint
                or binding.get("asset_fingerprint") != fingerprints.get(row.get("asset"))
                or not binding.get("source_version")
                or not binding.get("reset_identity")
                or binding.get("reset_identity") in resets
                or not receipt.get("run_id")
                or binding.get("run_id") != receipt.get("run_id")
                or receipt.get("run_id") in runs
                or not receipt.get("raw_fingerprints")
            ):
                problems.append("case_arm_receipt_invalid")
            resets.add(binding.get("reset_identity"))
            runs.add(receipt.get("run_id"))
            registries.add(receipt.get("registry_id"))
            if set(raw) & set(receipt.get("raw_fingerprints", {})):
                problems.append("case_arm_raw_evidence_reused")
            raw.update(receipt.get("raw_fingerprints", {}))
        if len(registries) != 1:
            problems.append("case_arm_registry_mismatch")
        verifier = getattr(self.regression_runner, "verify_result", None)
        try:
            attested = (
                callable(verifier)
                and verifier(deepcopy(result), evaluation_id=evaluation_id) is True
            )
        except Exception:
            attested = False
        if not attested:
            problems.append("host_receipt_attestation_unavailable")
        if not raw or not set(raw) <= set(result.get("evidence_refs", [])):
            problems.append("original_raw_evidence_missing")
        if verify_raw:
            try:
                if any(
                    not Path(path).is_file() or digest(Path(path).read_bytes()) != fingerprint
                    for path, fingerprint in raw.items()
                ):
                    problems.append("original_raw_evidence_changed")
            except OSError:
                problems.append("original_raw_evidence_unreadable")
        return sorted(set(problems))

    def execute_evaluation(self, evaluation_id, *, output):
        """One host invocation; heavy regression is deliberately outside write transactions."""
        with self.store.transaction() as conn:
            row = self.store.row(
                conn,
                (
                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                    "`kind`,`status`,`revision`,`identity_key`,"
                    "`body`,`created_at` FROM "
                    "planning_governance_records WHERE id=:id AND "
                    "kind='improvement_evaluation'"
                ),
                id=evaluation_id,
            )
            if row is None:
                raise ReviewError("RESOURCE_NOT_FOUND", "回归请求不存在。", 404)
            if row["status"] != "pending":
                raise ReviewError("IMPROVEMENT_STATE_CONFLICT", "回归请求已执行或正在执行。")
            body, project_id = json.loads(row["body"]), row["project_id"]
            self.proposal(conn, project_id, body["proposal_id"])
            self.set_status(conn, evaluation_id, "running")
        try:
            result = (
                self.regression_runner(
                    deepcopy(body["proposal_asset"]),
                    deepcopy(body["baseline_asset"]),
                    deepcopy(self.case_manifest),
                    output=output,
                )
                if callable(self.regression_runner)
                else {"verdict": "INCONCLUSIVE", "reason": "host_runner_not_registered"}
            )
            if not isinstance(result, dict):
                raise ValueError("INVALID_HOST_REGRESSION_RESULT")
            problems = self.result_problems(result, body, evaluation_id=evaluation_id)
            verdict = result.get("verdict", "INCONCLUSIVE")
            if any(item.get("status") == "fail" for item in result.get("checks", [])):
                verdict = "FAIL"
            elif problems and verdict == "PASS":
                verdict = "INCONCLUSIVE"
        except Exception as error:
            result = {
                "verdict": "INFRA_ERROR",
                "product_regression_eligible": False,
                "error_type": type(error).__name__,
            }
            verdict, problems = "INFRA_ERROR", ["host_runner_failed"]
        with self.store.transaction() as conn:
            current, saved = self.record(conn, project_id, evaluation_id, "improvement_evaluation")
            if current["status"] != "running" or saved != body:
                raise ReviewError("IMPROVEMENT_BINDING_INVALID", "回归请求在运行中变化。")
            # Preserve the evaluator's sealed result byte-for-byte in canonical JSON.
            receipt = {
                **body,
                "result": result,
                "verdict": verdict,
                "qualification_problems": problems,
            }
            receipt["evaluation_receipt_hash"] = digest(receipt)
            self.store.reserve_records(conn, len(canonical(receipt).encode()))
            self.store.execute(
                conn,
                (
                    "UPDATE planning_governance_records SET "
                    "status='completed',body=:body,"
                    "revision=revision+1 WHERE id=:id"
                ),
                id=evaluation_id,
                body=canonical(receipt),
            )
            self.set_status(
                conn,
                body["proposal_id"],
                "awaiting_approval" if verdict == "PASS" else "regression_failed",
            )
            return {"evaluation_id": evaluation_id, **receipt}

    def evaluation_binding_in_tx(
        self, conn, project_id, proposal_id, proposal, command, *, historical=False
    ):
        """Only DB bindings; full file/host qualification belongs outside transactions."""
        row, body = self.record(
            conn, project_id, command["evaluation_id"], "improvement_evaluation"
        )
        latest = self.latest(conn, project_id, proposal_id, "improvement_evaluation")
        unsigned = {key: value for key, value in body.items() if key != "evaluation_receipt_hash"}
        policy = self.policy(conn, project_id, proposal["asset_id"])
        if (
            row["status"] != "completed"
            or not historical
            and (latest is None or latest["id"] != row["id"])
            or body["proposal_id"] != proposal_id
            or body["proposal_hash"] != proposal["proposal_hash"]
            or body.get("evaluation_receipt_hash") != digest(unsigned)
            or command.get("evaluation_receipt_hash") != body.get("evaluation_receipt_hash")
            or not historical
            and body["baseline_asset"]["version_id"] != policy["active_version_id"]
            or not historical
            and body["expected_policy_version"] != policy["version"]
        ):
            raise ReviewError(
                "IMPROVEMENT_REGRESSION_REQUIRED", "需要当前精确版本的有效独立回归。", 422
            )
        return body

    def authorization_snapshot(self, conn, project_id, proposal_id, command, *, historical):
        """Capture exact DB observations, never file or host I/O."""
        row, proposal = self.proposal(conn, project_id, proposal_id)
        policy = self.fence(conn, project_id, proposal, command)
        self.evaluation_binding_in_tx(
            conn, project_id, proposal_id, proposal, command, historical=historical
        )
        evaluation, _ = self.record(
            conn, project_id, command["evaluation_id"], "improvement_evaluation"
        )
        approval = None
        if command.get("approval_id"):
            approval, _ = self.record(
                conn, project_id, command["approval_id"], "improvement_approval"
            )
        return {
            "proposal": dict(row),
            "policy": policy,
            "evaluation": dict(evaluation),
            "approval": dict(approval) if approval is not None else None,
        }

    def preverify_authorization(
        self, project_id, proposal_id, command, scope, key_hash, payload_hash, *, historical=False
    ):
        with self.store.read() as conn:
            self.base.decisions.require_project(conn, project_id)
            prior = self.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior, None
            snapshot = self.authorization_snapshot(
                conn, project_id, proposal_id, command, historical=historical
            )
        # Close even the read transaction before potentially slow filesystem/book recovery.
        body = json.loads(snapshot["evaluation"]["body"])
        if self.result_problems(
            body.get("result") or {}, body, evaluation_id=command["evaluation_id"]
        ):
            raise ReviewError(
                "IMPROVEMENT_REGRESSION_REQUIRED", "需要当前精确版本的有效独立回归。", 422
            )
        return None, snapshot

    def recheck_authorization_in_tx(
        self, conn, project_id, proposal_id, command, snapshot, *, historical=False
    ):
        if (
            self.authorization_snapshot(
                conn, project_id, proposal_id, command, historical=historical
            )
            != snapshot
        ):
            raise ReviewError("IMPROVEMENT_BINDING_INVALID", "核证期间领域快照已变化。")

    @staticmethod
    def target_qualified(evaluation, target):
        """A baseline arm is reusable only if that exact arm independently passed."""
        arm = next(
            (name for name in ("baseline", "proposal") if evaluation[name + "_asset"] == target),
            None,
        )
        rows = [
            item for item in evaluation["result"].get("results", []) if item.get("asset") == arm
        ]
        if (
            arm is None
            or not rows
            or any(
                item.get("verdict") != "PASS"
                or not item.get("checks")
                or any(check.get("status") != "pass" for check in item["checks"])
                for item in rows
            )
        ):
            raise ReviewError(
                "IMPROVEMENT_REGRESSION_REQUIRED", "回归未证明该精确目标版本通过。", 422
            )

    def approve(self, project_id, proposal_id, command, key):
        self.service.governance.require_enabled()
        command = command_value(command)
        scope = "improvement-approval:" + proposal_id
        hashed, payload = self.base.key_hash(key), digest(command)
        snapshot = None
        if command["decision"] == "approve":
            prior, snapshot = self.preverify_authorization(
                project_id, proposal_id, command, scope, hashed, payload
            )
            if prior:
                return prior
        with self.store.transaction() as conn:
            self.base.decisions.require_project(conn, project_id)
            prior = self.base.replay(conn, scope, hashed, payload)
            if prior:
                return prior
            if snapshot is not None:
                self.recheck_authorization_in_tx(conn, project_id, proposal_id, command, snapshot)
            row, proposal = self.proposal(conn, project_id, proposal_id)
            policy = self.fence(conn, project_id, proposal, command)
            if command["decision"] not in ("approve", "reject"):
                raise ReviewError("IMPROVEMENT_COMMAND_INVALID", "人工决定无效。", 422)
            evaluation = (
                self.evaluation_binding_in_tx(conn, project_id, proposal_id, proposal, command)
                if command["decision"] == "approve"
                else None
            )
            if row["status"] in ("evaluating", "superseded", "rejected"):
                raise ReviewError("IMPROVEMENT_STATE_CONFLICT", "当前提议不能人工审批。")
            target_id = command.get("target_version_id") or (
                evaluation["proposal_asset"]["version_id"] if evaluation else None
            )
            if evaluation:
                target = self.asset(conn, project_id, proposal["asset_id"], target_id)
                self.target_qualified(evaluation, target)
            receipt = {
                "proposal_id": proposal_id,
                "proposal_hash": proposal["proposal_hash"],
                "evaluation_id": command.get("evaluation_id"),
                "evaluation_receipt_hash": command.get("evaluation_receipt_hash"),
                "expected_active_version": policy["active_version_id"],
                "expected_policy_version": policy["version"],
                "target_version_id": target_id,
                "decision": command["decision"],
                "reason": command["reason"],
                "actor_label": command.get("actor_label"),
                "actor_verified": False,
                "created_at": now(),
            }
            approval_id = self.insert(
                conn, project_id, "improvement_approval", command["decision"], receipt
            )
            self.set_status(conn, proposal_id, "approved" if evaluation else "rejected")
            return self.base.remember(
                conn, scope, hashed, payload, 201, {"approval_id": approval_id, **receipt}
            )

    def activate(self, project_id, proposal_id, command, key):
        return self.move(project_id, proposal_id, command, key, rollback=False)

    def rollback(self, project_id, proposal_id, command, key):
        return self.move(project_id, proposal_id, command, key, rollback=True)

    def move(self, project_id, proposal_id, command, key, *, rollback):
        self.service.governance.require_enabled()
        command = command_value(command)
        operation = "rollback" if rollback else "activate"
        scope = "improvement-" + operation + ":" + proposal_id
        hashed, payload = self.base.key_hash(key), digest(command)
        prior, snapshot = self.preverify_authorization(
            project_id, proposal_id, command, scope, hashed, payload, historical=rollback
        )
        if prior:
            return prior
        with self.store.transaction() as conn:
            self.base.decisions.require_project(conn, project_id)
            prior = self.base.replay(conn, scope, hashed, payload)
            if prior:
                return prior
            self.recheck_authorization_in_tx(
                conn, project_id, proposal_id, command, snapshot, historical=rollback
            )
            row, proposal = self.proposal(conn, project_id, proposal_id)
            policy = self.fence(conn, project_id, proposal, command)
            if command.get("expected_policy_version") != policy["version"]:
                raise ReviewError("IMPROVEMENT_VERSION_CONFLICT", "激活CAS序号不匹配。")
            evaluation = self.evaluation_binding_in_tx(
                conn, project_id, proposal_id, proposal, command, historical=rollback
            )
            approval_row, approval = self.record(
                conn, project_id, command["approval_id"], "improvement_approval"
            )
            target = proposal["baseline_asset"] if rollback else proposal["proposal_asset"]
            latest = self.latest(
                conn, project_id, proposal_id, "improvement_approval", target["version_id"]
            )
            self.target_qualified(evaluation, target)
            if (
                not rollback
                and row["status"] != "approved"
                or approval_row["status"] != "approve"
                or latest is None
                or latest["id"] != approval_row["id"]
                or any(
                    approval.get(field) != command.get(field)
                    for field in ("proposal_hash", "evaluation_id", "evaluation_receipt_hash")
                )
                or not rollback
                and any(
                    approval.get(field) != command.get(field)
                    for field in ("expected_active_version", "expected_policy_version")
                )
                or approval.get("proposal_id") != proposal_id
                or approval.get("target_version_id") != target["version_id"]
                or rollback
                and command.get("previous_version_id") != target["version_id"]
                or target["version_id"] == policy["active_version_id"]
            ):
                raise ReviewError(
                    "IMPROVEMENT_APPROVAL_REQUIRED", "需要当前目标、回归与CAS的有效人工批准。", 422
                )
            updated = self.store.execute(
                conn,
                (
                    "UPDATE project_governance_policies SET "
                    "active_version_id=:target,version=version+1 "
                    "WHERE project_id=:project AND asset_id=:asset "
                    "AND active_version_id=:previous AND "
                    "version=:version"
                ),
                target=target["version_id"],
                project=project_id,
                asset=target["asset_id"],
                previous=policy["active_version_id"],
                version=policy["version"],
            )
            if updated.rowcount != 1:
                raise ReviewError("IMPROVEMENT_VERSION_CONFLICT", "激活指针已变化。")
            receipt = {
                "proposal_id": proposal_id,
                "operation": operation,
                "asset_id": target["asset_id"],
                "previous_version_id": policy["active_version_id"],
                "active_version_id": target["version_id"],
                "policy_version": policy["version"] + 1,
                "proposal_hash": proposal["proposal_hash"],
                "evaluation_id": command["evaluation_id"],
                "evaluation_receipt_hash": command["evaluation_receipt_hash"],
                "approval_id": command["approval_id"],
                "affects": "new_inputs_only",
                "created_at": now(),
            }
            receipt_id = self.insert(
                conn, project_id, "improvement_activation", "completed", receipt
            )
            return self.base.remember(
                conn, scope, hashed, payload, 201, {"activation_id": receipt_id, **receipt}
            )

    def detail(self, project_id, proposal_id):
        with self.store.read() as conn:
            row, proposal = self.proposal(conn, project_id, proposal_id)
            policy = self.policy(conn, project_id, proposal["asset_id"])
            records = {}
            for kind in (
                "improvement_evaluation",
                "improvement_approval",
                "improvement_activation",
            ):
                records[kind.removeprefix("improvement_") + "s"] = [
                    {"id": item["id"], "status": item["status"], **json.loads(item["body"])}
                    for item in conn.execute(
                        text(
                            sql_for(
                                conn,
                                (
                                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                                    "`kind`,`status`,`revision`,`identity_key`,"
                                    "`body`,`created_at` FROM "
                                    "planning_governance_records WHERE "
                                    "project_id=:p0 AND kind=:p1 AND "
                                    "json_extract(body,'$.proposal_id')=:p2 ORDER BY "
                                    "rowid"
                                ),
                                (
                                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                                    "`kind`,`status`,`revision`,`identity_key`,"
                                    "`body`,`created_at` FROM "
                                    "planning_governance_records WHERE "
                                    "project_id=:p0 AND kind=:p1 AND CASE WHEN "
                                    "JSON_TYPE(JSON_EXTRACT(body,"
                                    "'$.proposal_id'))=BINARY 'STRING' THEN "
                                    "JSON_UNQUOTE(JSON_EXTRACT(body,"
                                    "'$.proposal_id')) END COLLATE "
                                    "utf8mb4_0900_bin=:p2 ORDER BY record_order"
                                ),
                            )
                        ),
                        {"p0": project_id, "p1": kind, "p2": proposal_id},
                    ).mappings()
                ]
            return {
                "proposal_id": proposal_id,
                "project_id": project_id,
                "status": row["status"],
                **proposal,
                "active_version_id": policy["active_version_id"],
                "policy_version": policy["version"],
                **records,
            }

    def list(self, project_id):
        with self.store.read() as conn:
            self.base.decisions.require_project(conn, project_id)
            identifiers = [
                row["id"]
                for row in conn.execute(
                    text(
                        sql_for(
                            conn,
                            (
                                "SELECT id FROM planning_governance_records "
                                "WHERE project_id=:p0 AND "
                                "kind='improvement_proposal' ORDER BY rowid DESC"
                            ),
                            (
                                "SELECT id FROM planning_governance_records "
                                "WHERE project_id=:p0 AND "
                                "kind='improvement_proposal' ORDER BY "
                                "record_order DESC"
                            ),
                        )
                    ),
                    {"p0": project_id},
                ).mappings()
            ]
        return {"items": [self.detail(project_id, identifier) for identifier in identifiers]}

    def evaluation_view(self, project_id, proposal_id, evaluation_id):
        with self.store.read() as conn:
            self.proposal(conn, project_id, proposal_id)
            row, body = self.record(conn, project_id, evaluation_id, "improvement_evaluation")
            if body["proposal_id"] != proposal_id:
                raise ReviewError("RESOURCE_NOT_FOUND", "回归不属于本提议。", 404)
            return {"evaluation_id": evaluation_id, "status": row["status"], **body}

    def command_defaults(self, project_id, proposal_id):
        value = self.detail(project_id, proposal_id)
        evaluation = next(iter(reversed(value["evaluations"])), {})
        approval = next(iter(reversed(value["approvals"])), {})
        defaults = {
            "proposal_hash": value["proposal_hash"],
            "expected_active_version": value["active_version_id"],
            "expected_policy_version": value["policy_version"],
            "target_version_id": evaluation.get("proposal_asset", value["proposal_asset"])[
                "version_id"
            ],
            "evaluation_id": evaluation.get("id"),
            "evaluation_receipt_hash": evaluation.get("evaluation_receipt_hash"),
            "approval_id": approval.get("id"),
            "previous_version_id": value["baseline_asset"]["version_id"],
        }
        previous_approvals = [
            item
            for item in value["approvals"]
            if item.get("target_version_id") == defaults["previous_version_id"]
        ]
        previous = next(iter(reversed(previous_approvals)), {})
        defaults["rollback_defaults"] = {
            **{
                key: defaults[key]
                for key in (
                    "proposal_hash",
                    "expected_active_version",
                    "expected_policy_version",
                    "previous_version_id",
                )
            },
            "target_version_id": defaults["previous_version_id"],
            "evaluation_id": previous.get("evaluation_id"),
            "evaluation_receipt_hash": previous.get("evaluation_receipt_hash"),
            "approval_id": previous.get("id"),
        }
        return defaults
