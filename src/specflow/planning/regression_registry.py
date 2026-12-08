"""Host-only execution/collector registration and run-bound product receipts.

The host registers Python executors/collectors. HTTP/model dictionaries and
scoring output files cannot register a runner or submit an execution receipt.
This module owns no Worker, queue, model dispatch, or business write path.
"""

import json
import sqlite3
import uuid
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from specflow.contract_review.common import canonical, digest


@dataclass(frozen=True)
class RunContext:
    run_id: str
    reset_identity: str
    case_id: str
    arm: str
    dataset_fingerprint: str
    asset_fingerprint: str
    source_version: str
    workspace: Path
    asset_json: str

    @property
    def asset(self):
        return json.loads(self.asset_json)

    @property
    def binding(self):
        return {
            key: getattr(self, key)
            for key in (
                "run_id",
                "reset_identity",
                "case_id",
                "arm",
                "dataset_fingerprint",
                "asset_fingerprint",
                "source_version",
            )
        }


@dataclass(frozen=True)
class ProductRunEvidence:
    database: Path
    review_ids: tuple[str, ...]
    transport: Path
    observations: dict


@dataclass(frozen=True)
class ExecutionReceipt:
    registry_id: str
    run_id: str
    binding_json: str
    raw_fingerprints_json: str
    collector_version: str
    executor_version: str
    observation_fingerprint: str
    proof_json: str = ""

    def metadata(self):
        return {
            "schema_version": "host-product-execution-receipt.v1",
            "registry_id": self.registry_id,
            "run_id": self.run_id,
            "binding": json.loads(self.binding_json),
            "raw_fingerprints": json.loads(self.raw_fingerprints_json),
            "collector_version": self.collector_version,
            "executor_version": self.executor_version,
            "observation_fingerprint": self.observation_fingerprint,
            "execution_proof": json.loads(self.proof_json) if self.proof_json else None,
        }


@dataclass(frozen=True)
class _Registration:
    executor: object
    collector: object
    source_version: str
    executor_version: str
    collector_version: str


def _check(identifier, value, reason):
    return {
        "id": identifier,
        "status": "not_run" if value is None else "pass" if value else "fail",
        "reason": reason,
        "evidence_refs": [],
    }


def _read_product_proof(evidence, context):
    """Read authoritative SQLite and actual transport, not the collector's flags."""
    checks = []
    paths = (Path(evidence.database).resolve(), Path(evidence.transport).resolve())
    isolated = all(path.is_relative_to(context.workspace.resolve()) for path in paths)
    checks.append(
        _check(
            "run_isolation",
            isolated,
            "Raw DB/transport belong to this host-minted reset workspace.",
        )
    )
    if not isolated or not all(path.is_file() for path in paths):
        checks.append(
            _check("original_raw_files", None, "This run's original DB and transport are required.")
        )
        return checks, {}
    wal = Path(str(paths[0]) + "-wal")
    originals = (*paths, wal) if wal.is_file() else paths
    raw_fingerprints = {str(path): digest(path.read_bytes()) for path in originals}
    try:
        transport = json.loads(paths[1].read_text(encoding="utf-8"))
        with closing(sqlite3.connect(f"{paths[0].as_uri()}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            available = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            required = {
                "contract_reviews",
                "contract_review_inputs",
                "contract_review_snapshots",
                "contract_review_jobs",
                "contract_review_calls",
                "contract_review_events",
            }
            if not required <= available or not evidence.review_ids:
                checks.append(
                    _check(
                        "product_records",
                        None,
                        "Actual product input/call/event tables are missing.",
                    )
                )
                return checks, raw_fingerprints
            all_calls, frozen_profiles, frozen_models = [], {}, {}
            for review_id in evidence.review_ids:
                active = conn.execute(
                    "SELECT count(*) FROM contract_review_jobs WHERE review_id=? "
                    "AND status IN ('queued','running')",
                    (review_id,),
                ).fetchone()[0]
                checks.append(
                    _check(
                        "all_jobs_quiesced:" + review_id,
                        None if active else True,
                        "All actual case jobs must leave queued/running before a product receipt.",
                    )
                )
                frozen_rows = list(
                    conn.execute(
                        "SELECT i.*,s.commit_sha FROM contract_review_inputs i "
                        "JOIN contract_review_snapshots s ON s.id=i.snapshot_id "
                        "WHERE i.review_id=?",
                        (review_id,),
                    )
                )
                if not frozen_rows:
                    checks.append(
                        _check(
                            "frozen_input:" + review_id,
                            None,
                            "Execution has no frozen product input.",
                        )
                    )
                for row in frozen_rows:
                    frozen = json.loads(row["body"])
                    profile = frozen.get("execution_profile", {})
                    frozen_profiles[row["id"]] = frozen.get("profile_hash")
                    frozen_models[row["id"]] = profile.get("model")
                    runtime_profile = {
                        "input_id": row["id"],
                        "profile_id": profile.get("profile_id"),
                        "profile_hash": frozen.get("profile_hash"),
                        "execution_mode": profile.get("execution_mode"),
                        "model": profile.get("model"),
                        "purpose": "registered_regression_execution",
                    }
                    item = _check(
                        "runtime_profile:" + row["id"],
                        True
                        if all(
                            runtime_profile[key]
                            for key in ("profile_id", "profile_hash", "execution_mode", "model")
                        )
                        else None,
                        "Bind receipt to the actual frozen profile and purpose.",
                    )
                    item["observed"] = runtime_profile
                    checks.append(item)
                    binding = frozen.get("regression_binding")
                    checks.append(
                        _check(
                            "run_binding:" + row["id"],
                            None if binding is None else binding == context.binding,
                            "Freeze this run/case/arm/asset/dataset/reset before dispatch.",
                        )
                    )
                    checks.append(
                        _check(
                            "source_version:" + row["id"],
                            row["commit_sha"] == context.source_version,
                            "Require the registered immutable source version.",
                        )
                    )
                    applied = frozen.get("applied_assets")
                    checks.append(
                        _check(
                            "asset_frozen:" + row["id"],
                            None if applied is None else context.asset in applied,
                            "Apply exact asset text/config/version in the frozen input.",
                        )
                    )
                    prompt = frozen.get("execution_profile", {}).get("analysis_prompt")
                    asset_text = context.asset.get("text")
                    checks.append(
                        _check(
                            "effective_prompt:" + row["id"],
                            None
                            if binding is None or prompt is None
                            else isinstance(asset_text, str)
                            and bool(asset_text)
                            and asset_text in prompt,
                            "Apply the overlay to the effective analysis prompt.",
                        )
                    )
                all_calls.extend(
                    dict(row)
                    for row in conn.execute(
                        "SELECT c.*,j.input_id,j.review_id,j.status AS job_status "
                        "FROM contract_review_calls c "
                        "JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=?",
                        (review_id,),
                    )
                )
            captures = {item.get("identity", {}).get("call_id"): item for item in transport}
            applied_calls = 0
            for row in all_calls:
                body = json.loads(row["body"])
                if body.get("kind") != "model":
                    continue
                capture = captures.get(row["id"])
                if capture is None:
                    checks.append(
                        _check(
                            "actual_transport:" + row["id"],
                            None,
                            "This model call lacks actual transport capture.",
                        )
                    )
                    continue
                payload = body["projection"]["payload"]
                physical = body.get("execution_instance_id")
                checks.append(
                    _check(
                        "physical_instance:" + row["id"],
                        True if isinstance(physical, str) and physical else None,
                        "A model call needs its actual physical execution identity.",
                    )
                )
                checks.append(
                    _check(
                        "actual_profile:" + row["id"],
                        None
                        if not frozen_profiles.get(row["input_id"])
                        else body["projection"].get("profile_hash")
                        == frozen_profiles[row["input_id"]],
                        "Actual call profile must match the frozen effective profile.",
                    )
                )
                checks.append(
                    _check(
                        "actual_model:" + row["id"],
                        None
                        if not frozen_models.get(row["input_id"])
                        else payload.get("model") == frozen_models[row["input_id"]],
                        "Actual model identity must match the frozen profile.",
                    )
                )
                identity = capture["identity"]
                checks.append(
                    _check(
                        "actual_transport:" + row["id"],
                        capture["wire"] == payload
                        and body["projection"]["projection_hash"] == digest(capture["wire"])
                        and identity.get("input_id") == row["input_id"]
                        and identity.get("planning_id") == row["review_id"]
                        and identity.get("instance_id") == body.get("execution_instance_id"),
                        "Actual call/instance/input wire must match the committed projection.",
                    )
                )
                events = list(
                    conn.execute(
                        "SELECT * FROM contract_review_events WHERE review_id=? "
                        "AND event_type='dispatch_started'",
                        (row["review_id"],),
                    )
                )
                dispatch = [
                    event
                    for event in events
                    if json.loads(event["body"]).get("call_id") == row["id"]
                ]
                dispatch_valid = len(dispatch) == 1 and (
                    dispatch[0]["payload_hash"]
                    == digest(json.loads(dispatch[0]["payload"]))
                    == json.loads(dispatch[0]["body"]).get("payload_hash")
                    and json.loads(dispatch[0]["body"]).get("event_id") == dispatch[0]["id"]
                    and dispatch[0]["input_id"] == row["input_id"]
                    and json.loads(dispatch[0]["payload"]).get("execution_instance_id")
                    == body.get("execution_instance_id")
                )
                checks.append(
                    _check(
                        "durable_dispatch:" + row["id"],
                        dispatch_valid,
                        "Actual dispatch must have its intact durable host event.",
                    )
                )
                checks.append(
                    _check(
                        "quiesced:" + row["id"],
                        None
                        if row["status"] not in ("accepted", "response_recorded")
                        else body.get("local_io_state") == "quiesced"
                        and row["job_status"] not in ("queued", "running"),
                        "Unconfirmed executions cannot produce product receipts.",
                    )
                )
                if body["projection"].get("role") in ("analysis", "analyst"):
                    data = json.loads(payload["messages"][1]["content"])
                    wire_binding = data.get("regression_binding")
                    checks.append(
                        _check(
                            "run_on_wire:" + row["id"],
                            None if wire_binding is None else wire_binding == context.binding,
                            "Bind actual analysis wire to this case/arm/reset/dataset.",
                        )
                    )
                    applied = data.get("applied_assets")
                    system = [
                        message["content"]
                        for message in payload["messages"]
                        if message.get("role") in ("system", "developer")
                    ]
                    checks.append(
                        _check(
                            "effective_prompt_on_wire:" + row["id"],
                            None
                            if wire_binding is None
                            else bool(context.asset.get("text"))
                            and any(context.asset["text"] in content for content in system),
                            "Actual trusted instructions must contain the asset text.",
                        )
                    )
                    checks.append(
                        _check(
                            "asset_on_wire:" + row["id"],
                            None if applied is None else context.asset in applied,
                            "Actual analysis request must contain the exact asset.",
                        )
                    )
                    applied_calls += int(applied is not None and context.asset in applied)
            checks.append(
                _check(
                    "actual_asset_execution",
                    True if applied_calls else None,
                    "At least one actual analysis call must execute this registered asset/input.",
                )
            )
    except (OSError, ValueError, KeyError, IndexError, TypeError, sqlite3.Error):
        checks.append(
            _check(
                "readable_product_evidence",
                None,
                "Product raw observations are incomplete or unreadable.",
            )
        )
    return checks, raw_fingerprints


class HostRegressionRegistry:
    """Owned by host startup code; never created from HTTP/model registration JSON."""

    def __init__(
        self,
        workspace,
        *,
        dataset_fingerprint,
        contract_fingerprint,
        authority_loader=None,
        grader_fingerprint=None,
        required_case_ids=None,
    ):
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=False)
        self.dataset_fingerprint = dataset_fingerprint
        self.contract_fingerprint = contract_fingerprint
        self.registry_id = uuid.uuid4().hex
        if authority_loader is not None and not callable(authority_loader):
            raise ValueError("HOST_AUTHORITY_LOADER_MUST_BE_CALLABLE")
        self.authority_loader = authority_loader
        self.grader_fingerprint = grader_fingerprint
        self.required_case_ids = (
            frozenset(required_case_ids) if required_case_ids is not None else None
        )
        if self.required_case_ids == frozenset():
            raise ValueError("EMPTY_HOST_CASE_CONTRACT")
        self._registrations, self._issued, self._used_databases = {}, {}, set()
        self._sealed_results = {}

    def register(
        self, case_id, *, executor, collector, source_version, executor_version, collector_version
    ):
        if case_id in self._registrations or not callable(executor) or not callable(collector):
            raise ValueError("INVALID_HOST_RUNNER_REGISTRATION")
        if not source_version or not executor_version or not collector_version:
            raise ValueError("UNVERSIONED_HOST_RUNNER_REGISTRATION")
        self._registrations[case_id] = _Registration(
            executor, collector, source_version, executor_version, collector_version
        )

    def execute(self, case, arm, asset, *, dataset_fingerprint, contract_fingerprint):
        registration = self._registrations.get(case["id"])
        if (
            registration is None
            or dataset_fingerprint != self.dataset_fingerprint
            or contract_fingerprint != self.contract_fingerprint
        ):
            return (
                {},
                None,
                [
                    _check(
                        "registered_execution",
                        None,
                        "No host executor/collector matches this case and contract.",
                    )
                ],
            )
        run_id, reset = uuid.uuid4().hex, uuid.uuid4().hex
        workspace = self.workspace / run_id
        workspace.mkdir()
        context = RunContext(
            run_id,
            reset,
            case["id"],
            arm,
            dataset_fingerprint,
            digest(asset),
            registration.source_version,
            workspace,
            canonical(asset),
        )
        handle = registration.executor(context, deepcopy(case))
        evidence = registration.collector(handle, context)
        if type(evidence) is not ProductRunEvidence:
            return (
                {},
                None,
                [
                    _check(
                        "independent_collector",
                        None,
                        "Collector did not return typed independent product evidence.",
                    )
                ],
            )
        checks, fingerprints = _read_product_proof(evidence, context)
        database = str(Path(evidence.database).resolve())
        if database in self._used_databases:
            checks.append(
                _check(
                    "independent_reset", False, "A database from another case/asset run was reused."
                )
            )
        self._used_databases.add(database)
        if not checks or any(item["status"] != "pass" for item in checks):
            return deepcopy(evidence.observations), None, checks
        receipt = ExecutionReceipt(
            self.registry_id,
            run_id,
            canonical(context.binding),
            canonical(fingerprints),
            registration.collector_version,
            registration.executor_version,
            digest(evidence.observations),
            canonical(
                {
                    "schema_version": "host-execution-proof.v1",
                    "context": {
                        **context.binding,
                        "workspace": str(context.workspace),
                        "asset": context.asset,
                    },
                    "runtime_profiles": [
                        item["observed"]
                        for item in checks
                        if item["id"].startswith("runtime_profile:")
                    ],
                    "evidence": {
                        "database": str(Path(evidence.database).resolve()),
                        "review_ids": list(evidence.review_ids),
                        "transport": str(Path(evidence.transport).resolve()),
                    },
                }
            ),
        )
        self._issued[run_id] = receipt
        return deepcopy(evidence.observations), receipt, checks

    def verification_status(self, receipt, *, case_id, arm, asset_fingerprint, dataset_fingerprint):
        if type(receipt) is not ExecutionReceipt or self._issued.get(receipt.run_id) is not receipt:
            return False
        binding = json.loads(receipt.binding_json)
        if any(
            binding.get(key) != value
            for key, value in {
                "case_id": case_id,
                "arm": arm,
                "asset_fingerprint": asset_fingerprint,
                "dataset_fingerprint": dataset_fingerprint,
            }.items()
        ):
            return False
        fingerprints = json.loads(receipt.raw_fingerprints_json)
        if not all(Path(path).is_file() for path in fingerprints):
            return None
        try:
            return all(
                digest(Path(path).read_bytes()) == fingerprint
                for path, fingerprint in fingerprints.items()
            )
        except OSError:
            return None

    def verifies(self, receipt, **binding):
        return self.verification_status(receipt, **binding) is True

    def _seal_result(self, result, *, required_case_ids):
        """Called by the evaluator after grading; never a JSON receipt import."""
        if (
            result.get("schema_version") != "governance-regression.v2"
            or result.get("product_regression_eligible") is not True
            or result["fingerprints"]["dataset"] != self.dataset_fingerprint
            or result["fingerprints"]["host_contract"] != self.contract_fingerprint
        ):
            return False
        required_case_ids = frozenset(required_case_ids)
        if not required_case_ids:
            return False
        if self.required_case_ids is None:
            self.required_case_ids = required_case_ids
        if required_case_ids != self.required_case_ids:
            return False
        rows = result["results"]
        subjects = {(row["case_id"], row["asset"]) for row in rows}
        expected = {
            (case_id, arm) for case_id in required_case_ids for arm in ("baseline", "proposal")
        }
        if len(rows) != len(expected) or subjects != expected:
            return False
        bound = []
        for row in rows:
            metadata = row.get("execution_receipt", {})
            receipt = self._issued.get(metadata.get("run_id"))
            if (
                receipt is None
                or metadata != receipt.metadata()
                or self.verification_status(
                    receipt,
                    case_id=row["case_id"],
                    arm=row["asset"],
                    asset_fingerprint=result["fingerprints"][row["asset"]],
                    dataset_fingerprint=self.dataset_fingerprint,
                )
                is not True
            ):
                return False
            bound.append(receipt)
        self._sealed_results[digest(result)] = tuple(bound)
        return True

    def _authority_result(self, evaluation_id, expected_result=None):
        if self.authority_loader is None or not evaluation_id:
            return None, None
        try:
            record = self.authority_loader(evaluation_id)
        except Exception:
            return None, None
        if record is None:
            return None, None
        if (
            not isinstance(record, dict)
            or record.get("evaluation_id") != evaluation_id
            or record.get("kind") != "host_regression_result"
            or record.get("status") != "completed"
            or not record.get("project_id")
            or not isinstance(record.get("result"), dict)
        ):
            return False, None
        trusted = record["result"]
        if not isinstance(trusted.get("fingerprints"), dict):
            return False, None
        if (
            record.get("receipt_hash") != digest(trusted)
            or expected_result is not None
            and digest(expected_result) != digest(trusted)
            or trusted.get("schema_version") != "governance-regression.v2"
            or trusted.get("fingerprints", {}).get("dataset") != self.dataset_fingerprint
            or trusted.get("fingerprints", {}).get("host_contract") != self.contract_fingerprint
        ):
            return False, None
        try:
            current_grader = (
                self.grader_fingerprint()
                if callable(self.grader_fingerprint)
                else self.grader_fingerprint
            )
        except Exception:
            return None, None
        if current_grader is None or self.required_case_ids is None:
            return None, None
        if trusted["fingerprints"].get("grader") != current_grader:
            return False, None
        return True, trusted

    def _restore_receipt(self, metadata, *, case_id, arm, fingerprints):
        if (
            not isinstance(metadata, dict)
            or metadata.get("schema_version") != "host-product-execution-receipt.v1"
        ):
            return None, None
        proof = metadata.get("execution_proof")
        if not isinstance(proof, dict) or proof.get("schema_version") != "host-execution-proof.v1":
            return None, None
        try:
            value = proof["context"]
            context = RunContext(
                value["run_id"],
                value["reset_identity"],
                value["case_id"],
                value["arm"],
                value["dataset_fingerprint"],
                value["asset_fingerprint"],
                value["source_version"],
                Path(value["workspace"]),
                canonical(value["asset"]),
            )
            if (
                context.binding != metadata["binding"]
                or context.run_id != metadata["run_id"]
                or context.case_id != case_id
                or context.arm != arm
                or arm not in ("baseline", "proposal")
                or case_id not in self.required_case_ids
                or context.dataset_fingerprint != self.dataset_fingerprint
                or context.asset_fingerprint != fingerprints[arm]
                or digest(context.asset) != context.asset_fingerprint
                or context.workspace.name != context.run_id
                or context.asset.get("content_hash")
                != digest({"text": context.asset["text"], "config": context.asset["config"]})
            ):
                return None, False
            source = proof["evidence"]
            evidence = ProductRunEvidence(
                Path(source["database"]), tuple(source["review_ids"]), Path(source["transport"]), {}
            )
            checks, actual = _read_product_proof(evidence, context)
            if any(item["status"] == "fail" for item in checks):
                return None, False
            if not checks or any(item["status"] == "not_run" for item in checks):
                return None, None
            if actual != metadata["raw_fingerprints"]:
                return None, False
            if proof.get("runtime_profiles") != [
                item["observed"] for item in checks if item["id"].startswith("runtime_profile:")
            ]:
                return None, False
            existing = self._issued.get(metadata["run_id"])
            if existing is not None and existing.metadata() == metadata:
                return existing, True
            receipt = ExecutionReceipt(
                metadata["registry_id"],
                metadata["run_id"],
                canonical(metadata["binding"]),
                canonical(actual),
                metadata["collector_version"],
                metadata["executor_version"],
                metadata["observation_fingerprint"],
                canonical(proof),
            )
            if receipt.metadata() != metadata:
                return None, False
            self._issued[receipt.run_id] = receipt
            return receipt, True
        except OSError:
            return None, None
        except (KeyError, TypeError, ValueError):
            return None, False

    def restore_execution(self, evaluation_id, run_id):
        """Host-only read recovery for a single recorded execution, not eligibility."""
        status, trusted = self._authority_result(evaluation_id)
        if status is not True:
            return None, status
        rows = [
            row
            for row in trusted.get("results", [])
            if isinstance(row, dict)
            and isinstance(row.get("execution_receipt"), dict)
            and row["execution_receipt"].get("run_id") == run_id
        ]
        if len(rows) != 1:
            return None, False
        row = rows[0]
        return self._restore_receipt(
            row["execution_receipt"],
            case_id=row["case_id"],
            arm=row["asset"],
            fingerprints=trusted["fingerprints"],
        )

    def verify_result(self, result, *, evaluation_id=None):
        """Recheck an originally sealed result; restart/lost authority is unknown."""
        if (
            not isinstance(result, dict)
            or result.get("schema_version") != "governance-regression.v2"
        ):
            return False
        if not isinstance(result.get("results"), list):
            return False
        receipts = self._sealed_results.get(digest(result))
        if receipts is None and evaluation_id is not None:
            status, trusted = self._authority_result(evaluation_id, result)
            if status is not True:
                return status
            rows = trusted.get("results", [])
            expected = {
                (case, arm) for case in self.required_case_ids for arm in ("baseline", "proposal")
            }
            if (
                not isinstance(rows, list)
                or any(not isinstance(row, dict) for row in rows)
                or trusted.get("product_regression_eligible") is not True
                or trusted.get("verdict") != "PASS"
                or trusted.get("framework_ready") is not True
                or len(rows) != len(expected)
                or {(row.get("case_id"), row.get("asset")) for row in rows} != expected
            ):
                return False
            restored, databases, resets = [], set(), set()
            for row in rows:
                metadata = row.get("execution_receipt")
                receipt, status = self._restore_receipt(
                    metadata,
                    case_id=row["case_id"],
                    arm=row["asset"],
                    fingerprints=trusted["fingerprints"],
                )
                if status is not True:
                    return status
                proof = metadata["execution_proof"]
                database, reset = (
                    proof["evidence"]["database"],
                    metadata["binding"]["reset_identity"],
                )
                if database in databases or reset in resets:
                    return False
                databases.add(database)
                resets.add(reset)
                restored.append(receipt)
            self._sealed_results[digest(result)] = tuple(restored)
            receipts = tuple(restored)
        if receipts is None:
            metadata = [
                row.get("execution_receipt")
                for row in result["results"]
                if isinstance(row, dict) and isinstance(row.get("execution_receipt"), dict)
            ]
            known = any(
                item.get("run_id") in self._issued or item.get("registry_id") == self.registry_id
                for item in metadata
            )
            return False if known else None
        values = [
            self.verification_status(
                receipt,
                case_id=json.loads(receipt.binding_json)["case_id"],
                arm=json.loads(receipt.binding_json)["arm"],
                asset_fingerprint=json.loads(receipt.binding_json)["asset_fingerprint"],
                dataset_fingerprint=self.dataset_fingerprint,
            )
            for receipt in receipts
        ]
        return False if False in values else None if None in values else True
