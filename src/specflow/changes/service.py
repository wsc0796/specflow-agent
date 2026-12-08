"""Precise proposals/receipts and short transactions before every file action."""

from __future__ import annotations

import difflib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from specflow.business_sql import find_full_value, sql_for
from specflow.changes.policy import allowed_role, require_target, safe_path
from specflow.changes.protocol import ChangeConfiguration
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now

ACTIVE = ("queued", "running", "unknown")


class ChangeService:
    def __init__(self, base, configuration):
        self.base, self.store = base, base.store
        self.configuration = (
            configuration
            if isinstance(configuration, ChangeConfiguration)
            else ChangeConfiguration.model_validate(configuration)
        )
        from specflow.changes.validation import freeze_profile

        self.configuration = self.configuration.model_copy(deep=True)
        self.configuration.validation_profiles = {
            key: freeze_profile(profile)
            for key, profile in self.configuration.validation_profiles.items()
        }

    @staticmethod
    def receipt_scope(operation, origin_kind, review_id):
        return f"change:{operation}:{origin_kind}:{review_id}"

    def lookup_receipt(self, operation, scope, key):
        origin = {"planning": "planning_plan", "review": "contract_report"}.get(
            scope.get("parent_kind")
        )
        if origin is None:
            raise ReviewError("INVALID_COMMAND_SCOPE", "写命令必须绑定审查或规划父级。", 422)
        review_id = scope["parent_id"]
        with self.store.read() as conn:
            review, _ = self.context(conn, review_id, origin, enabled=False)
            if scope.get("project_id", review["project_id"]) != review["project_id"]:
                raise ReviewError("RESOURCE_NOT_FOUND", "命令不存在。", 404)
            row = find_full_value(
                conn,
                "contract_review_idempotency",
                self.receipt_scope(operation.removeprefix("write."), origin, review_id),
                key_digest=self.base.key_hash(key),
            )
            if row is None:
                return {"status": "not_recorded", "outcome": "unknown"}
            body = json.loads(row["response"])
            refs = {
                key: value
                for key, value in body.items()
                if key
                in (
                    "proposal_id",
                    "approval_id",
                    "execution_id",
                    "version",
                    "status",
                    "origin_kind",
                )
            }
            return {
                "status": "recorded",
                "status_code": row["status_code"],
                "payload_fingerprint": row["payload_hash"],
                "receipt": refs,
            }

    def context(self, conn, review_id, origin_kind, *, enabled=True):
        review = self.store.row(conn, "SELECT * FROM contract_reviews WHERE id=:id", id=review_id)
        if review is None:
            raise ReviewError("RESOURCE_NOT_FOUND", "父级任务不存在。", 404)
        row = self.store.row(
            conn, "SELECT * FROM contract_review_inputs WHERE id=:id", id=review["current_input_id"]
        )
        frozen = json.loads(row["body"])
        is_plan = frozen.get("work_kind") == "planning"
        if is_plan != (origin_kind == "planning_plan"):
            raise ReviewError("RESOURCE_NOT_FOUND", "来源类型不匹配。", 404)
        if enabled and (
            self.base.business_read_only
            or not self.configuration.enabled
            or frozen.get("execution_profile", {}).get("profile_id")
            not in self.configuration.allowed_profile_ids
        ):
            raise ReviewError("WRITE_CAPABILITY_DISABLED", "当前 profile 未登记写入能力。", 403)
        return review, frozen

    def check_version(self, review, version):
        if review["version"] != version:
            raise ReviewError(
                "INPUT_VERSION_CONFLICT", "聚合版本已变化。", version=review["version"]
            )

    def busy_in_tx(self, conn, review_id):
        return self.store.row(
            conn,
            (
                "SELECT id,status FROM change_executions WHERE "
                "review_id=:id AND status IN ('queued','running',"
                "'unknown')"
            ),
            id=review_id,
        )

    def require_idle(self, conn, review_id):
        if self.busy_in_tx(conn, review_id) or self.store.row(
            conn,
            (
                "SELECT id FROM contract_review_jobs WHERE "
                "review_id=:id AND status IN ('queued','running')"
            ),
            id=review_id,
        ):
            raise ReviewError("REVIEW_BUSY", "任务已有活动分析或写执行。")

    def origin(self, conn, review, origin_kind, origin_id):
        if origin_kind == "planning_plan":
            row = self.store.row(conn, "SELECT * FROM planning_plans WHERE id=:id", id=origin_id)
            current = self.store.row(
                conn,
                ("SELECT current_plan_id FROM planning_requests WHERE review_id=:id"),
                id=review["id"],
            )
            current_id = current["current_plan_id"] if current else None
        else:
            row = self.store.row(
                conn, "SELECT * FROM contract_review_reports WHERE id=:id", id=origin_id
            )
            current_id = review["current_report_id"]
        if row is None or row["review_id"] != review["id"]:
            raise ReviewError("RESOURCE_NOT_FOUND", "来源产物不存在。", 404)
        if row["input_id"] != review["current_input_id"] or current_id != row["id"]:
            raise ReviewError("CHANGE_BASELINE_CHANGED", "来源产物不属于当前输入。")
        envelope = json.loads(row["body"])
        return row, envelope

    def source_catalog(self, conn, frozen):
        snapshot_id = frozen.get("snapshot_id")
        if snapshot_id is None:
            snapshot_id = frozen.get("catalog", {}).get("snapshot_id")
        snapshot = self.store.row(
            conn, "SELECT * FROM contract_review_snapshots WHERE id=:id", id=snapshot_id
        )
        if snapshot is None:
            raise ReviewError("CHANGE_BASELINE_UNAVAILABLE", "当前输入缺少固定 Git 快照。")
        manifest = json.loads(snapshot["manifest"])
        blobs = (
            self.store.execute(
                conn,
                (
                    "SELECT `id`,`snapshot_id`,`path`,`roles`,"
                    "`raw_bytes`,`body_hash` FROM "
                    "contract_review_source_blobs WHERE "
                    "snapshot_id=:id"
                ),
                id=snapshot_id,
            )
            .mappings()
            .all()
        )
        by_id = {row["id"]: dict(row) for row in blobs}
        files = deepcopy(manifest["files"])
        for item in files:
            cached = by_id.get(item["source_id"])
            if cached:
                if item.get("body_hash") and item["body_hash"] != cached["body_hash"]:
                    raise ReviewError("CHANGE_BASELINE_CHANGED", "原文缓存与固定快照不一致。")
                item["body_hash"] = cached["body_hash"]
                roles = json.loads(cached["roles"])
                if "planning_git" in roles:
                    role = allowed_role(item["path"], self.configuration.policy)
                    roles = [role] if role else []
                item["roles"] = roles
        return dict(snapshot), manifest, files, by_id

    def list_proposable(self, review_id, origin_kind):
        with self.store.read() as conn:
            review, frozen = self.context(conn, review_id, origin_kind)
            origin_id = review["current_report_id"]
            if origin_kind == "planning_plan":
                planning = self.store.row(
                    conn,
                    ("SELECT current_plan_id FROM planning_requests WHERE review_id=:id"),
                    id=review_id,
                )
                origin_id = planning["current_plan_id"] if planning else None
            if origin_id is None:
                raise ReviewError("CHANGE_ORIGIN_UNAVAILABLE", "尚无可写提议来源。")
            _, envelope = self.origin(conn, review, origin_kind, origin_id)
            _, _, files, blobs = self.source_catalog(conn, frozen)
            ready = [
                item
                for item in envelope.get("payload", {}).get("work_items", [])
                if item.get("readiness") == "ready" and not item.get("blockers")
            ]
            sources = []
            for item in files:
                try:
                    role = require_target(
                        item["path"], item.get("roles", []), self.configuration.policy
                    )
                except ReviewError:
                    continue
                if item["source_id"] in blobs:
                    sources.append(
                        {
                            "source_id": item["source_id"],
                            "path": item["path"],
                            "role": role,
                            "body_hash": item["body_hash"],
                        }
                    )
            proposals = (
                self.store.execute(
                    conn,
                    (
                        "SELECT id FROM change_proposals WHERE "
                        "review_id=:review AND origin_kind=:kind ORDER "
                        "BY created_at,id LIMIT 100"
                    ),
                    review=review_id,
                    kind=origin_kind,
                )
                .mappings()
                .all()
            )
            busy = bool(self.busy_in_tx(conn, review_id)) or bool(
                self.store.row(
                    conn,
                    (
                        "SELECT id FROM contract_review_jobs WHERE "
                        "review_id=:id AND status IN ('queued','running')"
                    ),
                    id=review_id,
                )
            )
            return {
                "review_id": review_id,
                "origin_kind": origin_kind,
                "origin_id": origin_id,
                "input_revision_id": review["current_input_id"],
                "version": review["version"],
                "candidate_ref": envelope.get("candidate_id", origin_id),
                "ready_work_items": [{"id": item["id"], "title": item["title"]} for item in ready],
                "sources": sources,
                "validation_profile_ids": sorted(self.configuration.validation_profiles),
                "proposal_ids": [item["id"] for item in proposals],
                "allowed_actions": {
                    "write.propose": {
                        "enabled": not busy and bool(ready),
                        "reason": "REVIEW_BUSY"
                        if busy
                        else None
                        if ready
                        else "CHANGE_WORK_NOT_READY",
                    }
                },
            }

    def _mutate(self, operation, review_id, origin_kind, request, key, action, *, target_id=None):
        payload = request.model_dump(exclude_none=True)
        legacy_payload = None
        if operation == "propose":
            legacy_payload = deepcopy(payload)
            for edit in legacy_payload["candidate"]["edits"]:
                edit["action"] = edit.pop("op")
        elif operation == "approval" and request.expires_at is None:
            legacy_payload = deepcopy(payload)
            legacy_payload["valid_for_seconds"] = request.valid_for_seconds or 86400
        if target_id is not None:
            payload = {"target_id": target_id, "request": payload}
            if legacy_payload is not None:
                legacy_payload = {"target_id": target_id, "request": legacy_payload}
        scope = self.receipt_scope(operation, origin_kind, review_id)
        key_hash, payload_hash = self.base.key_hash(key), digest(payload)
        with self.store.transaction() as conn:
            review, frozen = self.context(conn, review_id, origin_kind, enabled=False)
            existing = find_full_value(
                conn, "contract_review_idempotency", scope, key_digest=key_hash
            )
            # Only the two exact historical serialization shapes are equivalent.
            # Keep the original fingerprint and receipt; never migrate/re-execute
            # a successful request or accept a different target/content.
            replay_hash = (
                existing["payload_hash"]
                if existing is not None
                and legacy_payload is not None
                and 200 <= existing["status_code"] < 300
                and existing["payload_hash"] == digest(legacy_payload)
                else payload_hash
            )
            prior = self.base.replay(conn, scope, key_hash, replay_hash)
            if prior:
                return prior
            if operation != "reconcile":
                review, frozen = self.context(conn, review_id, origin_kind)
            self.check_version(review, request.expected_version)
            status, result = action(conn, review, frozen)
            self.store.execute(
                conn,
                ("UPDATE contract_reviews SET version=version+1,updated_at=:at WHERE id=:id"),
                id=review_id,
                at=now(),
            )
            result.update(version=review["version"] + 1, origin_kind=origin_kind)
            self.store.event(
                conn, review_id, review["current_input_id"], None, "change_" + operation, result
            )
            return self.base.remember(conn, scope, key_hash, payload_hash, status, result)

    def source(self, review_id, origin_kind, source_id):
        """Bounded authorized original text for the human edit form, not model evidence."""
        with self.store.read() as conn:
            review, frozen = self.context(conn, review_id, origin_kind)
            _, _, files, blobs = self.source_catalog(conn, frozen)
            item = next((item for item in files if item["source_id"] == source_id), None)
            blob = blobs.get(source_id)
            if item is None or blob is None:
                raise ReviewError("RESOURCE_NOT_FOUND", "固定来源不存在或尚未读取。", 404)
            role = require_target(item["path"], item.get("roles", []), self.configuration.policy)
            raw = bytes(blob["raw_bytes"])
            if len(raw) > self.configuration.policy.max_file_bytes:
                raise ReviewError("CHANGE_TOO_LARGE", "原文超过写入单文件上限。", 413)
            if digest(raw) != blob["body_hash"]:
                raise ReviewError("CHANGE_BASELINE_CHANGED", "冻结原文完整性错误。")
            return {
                "source_id": source_id,
                "path": item["path"],
                "role": role,
                "input_revision_id": review["current_input_id"],
                "version": review["version"],
                "body_hash": blob["body_hash"],
                "byte_count": len(raw),
                "current_text": raw.decode("utf-8"),
                "encoding": "utf-8",
            }

    def propose(self, review_id, origin_kind, request, key):
        def action(conn, review, frozen):
            self.require_idle(conn, review_id)
            if request.input_revision_id != review["current_input_id"]:
                raise ReviewError("CHANGE_BASELINE_CHANGED", "输入版本已变化。")
            origin_id = (
                request.plan_id if origin_kind == "planning_plan" else request.report_revision_id
            )
            origin, envelope = self.origin(conn, review, origin_kind, origin_id)
            candidate = request.candidate
            if candidate.candidate_ref != envelope.get("candidate_id", origin_id):
                raise ReviewError("CHANGE_CANDIDATE_MISMATCH", "本地候选引用与来源不一致。")
            items = {item["id"]: item for item in envelope.get("payload", {}).get("work_items", [])}
            if len(set(candidate.work_item_refs)) != len(candidate.work_item_refs) or any(
                ref not in items
                or items[ref].get("readiness") != "ready"
                or items[ref].get("blockers")
                for ref in candidate.work_item_refs
            ):
                raise ReviewError("CHANGE_WORK_NOT_READY", "提议必须绑定当前已就绪任务。")
            profile = self.configuration.validation_profiles.get(candidate.validation_profile_id)
            if profile is None:
                raise ReviewError("VALIDATION_PROFILE_UNAVAILABLE", "验证 profile 尚未登记。", 503)
            snapshot, manifest, files, blobs = self.source_catalog(conn, frozen)
            catalog = {item["source_id"]: item for item in files}
            paths = {item["path"].casefold() for item in files}
            edits, seen, total = [], set(), 0
            policy = self.configuration.policy
            if len(candidate.edits) > policy.max_files:
                raise ReviewError("CHANGE_TOO_LARGE", "修改文件数量超过策略上限。", 413)
            for edit in candidate.edits:
                value = edit.model_dump()
                if edit.action == "replace":
                    item, blob = catalog.get(edit.source_id), blobs.get(edit.source_id)
                    if item is None or blob is None:
                        raise ReviewError(
                            "CHANGE_SOURCE_UNAVAILABLE", "目标原文尚未固定或不属于快照。"
                        )
                    path = item["path"]
                    role = require_target(path, item.get("roles", []), policy)
                    before = bytes(blob["raw_bytes"])
                    if digest(before) != blob["body_hash"]:
                        raise ReviewError("CHANGE_BASELINE_CHANGED", "冻结原文完整性错误。")
                    before_text = before.decode("utf-8")
                    before_hash = digest(before)
                else:
                    path, role = edit.path, require_target(edit.path, [edit.role], policy)
                    if path.casefold() in paths:
                        raise ReviewError("CHANGE_TARGET_EXISTS", "create 目标已存在于固定快照。")
                    before_text, before_hash = "", None
                safe_path(path)
                if path.casefold() in seen:
                    raise ReviewError("CHANGE_DUPLICATE_TARGET", "同一提议不得重复修改目标。", 422)
                seen.add(path.casefold())
                raw = edit.new_text.encode("utf-8")
                total += len(raw)
                if (
                    len(raw) > policy.max_file_bytes
                    or total > policy.max_total_bytes
                    or "\x00" in edit.new_text
                ):
                    raise ReviewError("CHANGE_TOO_LARGE", "修改文本超过字节边界或不是纯文本。", 413)
                if before_hash == digest(raw):
                    raise ReviewError("CHANGE_NO_EFFECT", "replace 内容与固定原文相同。", 422)
                edits.append(
                    {
                        **value,
                        "path": path,
                        "role": role,
                        "before_hash": before_hash,
                        "after_hash": digest(raw),
                        "after_bytes": len(raw),
                        "diff": "".join(
                            difflib.unified_diff(
                                before_text.splitlines(keepends=True),
                                edit.new_text.splitlines(keepends=True),
                                fromfile=path if before_hash else "/dev/null",
                                tofile=path,
                            )
                        ),
                    }
                )
            proposal_id = identity("chp")
            body = {
                "schema_version": "change-proposal.v1",
                "proposal_id": proposal_id,
                "review_id": review_id,
                "input_revision_id": review["current_input_id"],
                "origin_kind": origin_kind,
                "origin_id": origin_id,
                "origin_hash": digest(json.loads(origin["body"])),
                "snapshot_id": snapshot["id"],
                "commit_sha": snapshot["commit_sha"],
                "snapshot_manifest_hash": digest(manifest),
                "candidate_ref": candidate.candidate_ref,
                "work_item_refs": candidate.work_item_refs,
                "rationale": candidate.rationale,
                "edits": edits,
                "write_policy_hash": digest(policy.model_dump()),
                "validation_profile": profile.model_dump(),
                "validation_profile_hash": digest(profile.model_dump()),
                "created_at": now(),
            }
            body["proposal_hash"] = digest(body)
            self._insert(
                conn,
                "change_proposals",
                body,
                id=proposal_id,
                review_id=review_id,
                input_id=review["current_input_id"],
                origin_kind=origin_kind,
                origin_id=origin_id,
                proposal_hash=body["proposal_hash"],
                created_at=body["created_at"],
            )
            return 201, {
                "proposal_id": proposal_id,
                "proposal_hash": body["proposal_hash"],
                "status": "proposed",
            }

        return self._mutate("propose", review_id, origin_kind, request, key, action)

    def _insert(self, conn, table, body, **columns):
        encoded = canonical(body)
        self.store.reserve_records(conn, len(encoded.encode()))
        columns["body"] = encoded
        names = list(columns)
        self.store.execute(
            conn,
            f"INSERT INTO {table} ({','.join(names)}) VALUES "
            f"({','.join(':' + key for key in names)})",
            **columns,
        )

    def _proposal(self, conn, review_id, origin_kind, proposal_id):
        row = self.store.row(conn, "SELECT * FROM change_proposals WHERE id=:id", id=proposal_id)
        if row is None or row["review_id"] != review_id or row["origin_kind"] != origin_kind:
            raise ReviewError("RESOURCE_NOT_FOUND", "提议不存在。", 404)
        return json.loads(row["body"])

    def _current(self, conn, review, proposal):
        if proposal["input_revision_id"] != review["current_input_id"]:
            raise ReviewError("CHANGE_BASELINE_CHANGED", "新输入不继承旧批准。")
        _, envelope = self.origin(conn, review, proposal["origin_kind"], proposal["origin_id"])
        if digest(envelope) != proposal["origin_hash"]:
            raise ReviewError("CHANGE_BASELINE_CHANGED", "来源产物已变化。")
        if digest(self.configuration.policy.model_dump()) != proposal["write_policy_hash"]:
            raise ReviewError("CHANGE_POLICY_CHANGED", "写入策略已变化。")
        profile = self.configuration.validation_profiles.get(
            proposal["validation_profile"]["profile_id"]
        )
        if profile is None or digest(profile.model_dump()) != proposal["validation_profile_hash"]:
            raise ReviewError("VALIDATION_PROFILE_CHANGED", "验证 profile 已变化。")
        snapshot = self.store.row(
            conn,
            "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
            id=proposal["snapshot_id"],
        )
        if (
            snapshot is None
            or digest(json.loads(snapshot["manifest"])) != proposal["snapshot_manifest_hash"]
        ):
            raise ReviewError("CHANGE_BASELINE_CHANGED", "固定快照目录已变化。")
        expected = {key: value for key, value in proposal.items() if key != "proposal_hash"}
        if digest(expected) != proposal["proposal_hash"]:
            raise ReviewError("CHANGE_PROPOSAL_CHANGED", "提议正文完整性错误。")

    def approve(self, review_id, origin_kind, proposal_id, request, key):
        def action(conn, review, frozen):
            proposal = self._proposal(conn, review_id, origin_kind, proposal_id)
            if proposal["proposal_hash"] != request.proposal_hash:
                raise ReviewError("CHANGE_PROPOSAL_CHANGED", "批准对象 hash 不一致。")
            if request.decision == "approve":
                self.require_idle(conn, review_id)
                self._current(conn, review, proposal)
            approval_id = identity("cha")
            expires = None
            if request.decision == "approve":
                timestamp = datetime.now(UTC)
                expiry = (
                    datetime.fromisoformat(request.expires_at.replace("Z", "+00:00"))
                    if request.expires_at is not None
                    else timestamp + timedelta(seconds=request.valid_for_seconds or 86400)
                )
                if expiry <= timestamp or expiry > timestamp + timedelta(days=7):
                    raise ReviewError(
                        "CHANGE_APPROVAL_EXPIRY_INVALID", "批准期限必须在未来且不超过七天。", 422
                    )
                expires = request.expires_at or expiry.isoformat().replace("+00:00", "Z")
            body = {
                "approval_id": approval_id,
                "proposal_id": proposal_id,
                "proposal_hash": proposal["proposal_hash"],
                "decision": request.decision,
                "actor_label": request.actor_label,
                "actor_verified": False,
                "reason": request.reason,
                "execute_validation": request.execute_validation,
                "created_at": now(),
                "write_policy_hash": proposal["write_policy_hash"],
                "validation_profile_hash": proposal["validation_profile_hash"],
                "target_paths": [item["path"] for item in proposal["edits"]],
            }
            if expires is not None:
                body["expires_at"] = expires
            self._insert(
                conn,
                "change_approvals",
                body,
                id=approval_id,
                proposal_id=proposal_id,
                decision=request.decision,
                created_at=body["created_at"],
            )
            result = {
                "approval_id": approval_id,
                "proposal_id": proposal_id,
                "status": "approved" if request.decision == "approve" else "revoked",
            }
            if expires is not None:
                result["expires_at"] = expires
            return 201, result

        return self._mutate(
            "approval", review_id, origin_kind, request, key, action, target_id=proposal_id
        )

    def _approval(self, conn, proposal, approval_id):
        latest = self.store.row(
            conn,
            sql_for(
                conn,
                (
                    "SELECT `id`,`proposal_id`,`decision`,`body`,"
                    "`created_at` FROM change_approvals WHERE "
                    "proposal_id=:id ORDER BY rowid DESC LIMIT 1"
                ),
                (
                    "SELECT `id`,`proposal_id`,`decision`,`body`,"
                    "`created_at` FROM change_approvals WHERE "
                    "proposal_id=:id ORDER BY record_order DESC "
                    "LIMIT 1"
                ),
            ),
            id=proposal["proposal_id"],
        )
        if latest is None or latest["id"] != approval_id or latest["decision"] != "approve":
            raise ReviewError("CHANGE_APPROVAL_REVOKED", "批准已撤销或被替代。")
        body = json.loads(latest["body"])
        if body["proposal_hash"] != proposal["proposal_hash"] or not body["execute_validation"]:
            raise ReviewError("CHANGE_APPROVAL_MISMATCH", "批准未覆盖精确提议及验证。")
        if datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00")) <= datetime.now(UTC):
            raise ReviewError("CHANGE_APPROVAL_EXPIRED", "批准已过期。")
        return body

    def account_in_tx(self, conn, review_id):
        row = self.store.row(
            conn,
            ("SELECT body FROM contract_review_budget_accounts WHERE review_id=:id"),
            id=review_id,
        )
        if row is None:
            raise ReviewError("CHANGE_BUDGET_UNAVAILABLE", "原任务预算账户不可用。", 503)
        return json.loads(row["body"])

    def save_account_in_tx(self, conn, review_id, account):
        self.store.execute(
            conn,
            (
                "UPDATE contract_review_budget_accounts SET "
                "body=:body,version=version+1 WHERE review_id=:id"
            ),
            id=review_id,
            body=canonical(account),
        )

    def storage_budget(self):
        from specflow.planning.change_capacity import ChangeStorageBudget

        return ChangeStorageBudget(self.store, self.configuration.storage_capacity_bytes)

    def storage_upper_in_tx(self, conn, proposal):
        snapshot = self.store.row(
            conn,
            "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
            id=proposal["snapshot_id"],
        )
        manifest = json.loads(snapshot["manifest"])
        if digest(manifest) != proposal["snapshot_manifest_hash"]:
            raise ReviewError("CHANGE_BASELINE_CHANGED", "固定目录已变化。")
        files = manifest["files"]
        total = 0
        baseline = {}
        for item in files:
            size = item.get("byte_count", item.get("bytes"))
            if type(size) is not int or size < 0:
                raise ReviewError("CHANGE_CAPACITY_INVALID", "固定副本缺少可信字节上界。", 422)
            total += size
            baseline[safe_path(item["path"])] = "0" * 64
        if total > 20 * 1024**2:
            raise ReviewError("CHANGE_TOO_LARGE", "执行快照超过 20 MiB。", 413)
        # Keep the complete before-copy plus all replacement/create bytes: this
        # also bounds atomic temporary-file peaks while old files still exist.
        return (
            total
            + sum(len(item["new_text"].encode("utf-8")) for item in proposal["edits"])
            + len(canonical(baseline).encode("utf-8"))
            + proposal["validation_profile"]["output_bytes"]
        )

    def execute(self, review_id, origin_kind, request, key):
        def action(conn, review, frozen):
            proposal = self._proposal(conn, review_id, origin_kind, request.proposal_id)
            self._current(conn, review, proposal)
            self._approval(conn, proposal, request.approval_id)
            previous = self.store.row(
                conn,
                "SELECT id FROM change_executions WHERE proposal_id=:id",
                id=request.proposal_id,
            )
            if previous:
                raise ReviewError(
                    "CHANGE_ALREADY_EXECUTED",
                    "提议已有执行身份，不得换 key 重跑。",
                    execution_id=previous["id"],
                )
            self.require_idle(conn, review_id)
            self.base.capacity(conn)
            account = self.account_in_tx(conn, review_id)
            if (
                account["execution_seconds_charged"] + account["execution_seconds_reserved"]
                >= account["grant"]["execution_seconds"]
                or account["tool_actions"] >= account["grant"]["tool_actions"]
            ):
                raise ReviewError("CHANGE_BUDGET_EXHAUSTED", "原任务累计预算不足。")
            execution_id = identity("che")
            body = {
                "execution_id": execution_id,
                "review_id": review_id,
                "origin_kind": origin_kind,
                "proposal_id": request.proposal_id,
                "approval_id": request.approval_id,
                "input_revision_id": review["current_input_id"],
                "status": "queued",
                "validation_result": "NOT_RUN",
                "validation": None,
                "files": [],
                "active_operation_id": None,
                "process_tree_quiesced": True,
                "db_owner_terminated": False,
                "artifact_id": None,
                "error_code": None,
                "execution_seconds_limit": self.configuration.policy.execution_seconds,
                "execution_seconds_reserved": 0,
                "time_settled": False,
                "created_at": now(),
            }
            self._insert(
                conn,
                "change_executions",
                body,
                id=execution_id,
                review_id=review_id,
                proposal_id=request.proposal_id,
                approval_id=request.approval_id,
                status="queued",
                created_at=body["created_at"],
            )
            self.storage_budget().reserve_in_tx(
                conn, execution_id, self.storage_upper_in_tx(conn, proposal)
            )
            return 202, {
                "execution_id": execution_id,
                "proposal_id": request.proposal_id,
                "status": "queued",
            }

        result = self._mutate("execute", review_id, origin_kind, request, key, action)
        if self.base.worker:
            self.base.worker.wake_event.set()
        return result

    def get_proposal(self, review_id, origin_kind, proposal_id):
        with self.store.read() as conn:
            review, frozen = self.context(conn, review_id, origin_kind, enabled=False)
            proposal = self._proposal(conn, review_id, origin_kind, proposal_id)
            status = "proposed"
            approvals = (
                self.store.execute(
                    conn,
                    sql_for(
                        conn,
                        ("SELECT body FROM change_approvals WHERE proposal_id=:id ORDER BY rowid"),
                        (
                            "SELECT body FROM change_approvals WHERE "
                            "proposal_id=:id ORDER BY record_order"
                        ),
                    ),
                    id=proposal_id,
                )
                .mappings()
                .all()
            )
            if approvals:
                latest = json.loads(approvals[-1]["body"])
                status = "approved" if latest["decision"] == "approve" else "revoked"
                if status == "approved" and latest["expires_at"] <= now():
                    status = "expired"
            try:
                self._current(conn, review, proposal)
            except ReviewError:
                status = "superseded"
            execution = self.store.row(
                conn, "SELECT id FROM change_executions WHERE proposal_id=:id", id=proposal_id
            )
            busy = bool(self.busy_in_tx(conn, review_id)) or bool(
                self.store.row(
                    conn,
                    (
                        "SELECT id FROM contract_review_jobs WHERE "
                        "review_id=:id AND status IN ('queued','running')"
                    ),
                    id=review_id,
                )
            )
            enabled = (
                self.configuration.enabled
                and not self.base.business_read_only
                and frozen.get("execution_profile", {}).get("profile_id")
                in self.configuration.allowed_profile_ids
            )
            return {
                **proposal,
                "status": status,
                "version": review["version"],
                "approvals": [json.loads(item["body"]) for item in approvals],
                "execution_id": execution["id"] if execution else None,
                "allowed_actions": {
                    "write.approval": {
                        "enabled": enabled and status != "superseded",
                        "reason": None
                        if enabled and status != "superseded"
                        else "CHANGE_BASELINE_CHANGED",
                    },
                    "write.execute": {
                        "enabled": enabled and status == "approved" and not busy and not execution,
                        "reason": None
                        if enabled and status == "approved" and not busy and not execution
                        else "CHANGE_NOT_EXECUTABLE",
                    },
                },
            }

    def _execution(self, conn, review_id, origin_kind, execution_id):
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`review_id`,`proposal_id`,"
                "`approval_id`,`status`,`owner_boot_id`,"
                "`attempt_token`,`body`,`created_at` FROM "
                "change_executions WHERE id=:id"
            ),
            id=execution_id,
        )
        if row is None or row["review_id"] != review_id:
            raise ReviewError("RESOURCE_NOT_FOUND", "执行不存在。", 404)
        proposal = self._proposal(conn, review_id, origin_kind, row["proposal_id"])
        return dict(row), json.loads(row["body"]), proposal

    def get_execution(self, review_id, origin_kind, execution_id):
        with self.store.read() as conn:
            review, _ = self.context(conn, review_id, origin_kind, enabled=False)
            row, body, _ = self._execution(conn, review_id, origin_kind, execution_id)
            operations = (
                self.store.execute(
                    conn,
                    ("SELECT body FROM change_operations WHERE execution_id=:id ORDER BY sequence"),
                    id=execution_id,
                )
                .mappings()
                .all()
            )
            return {
                **body,
                "status": row["status"],
                "version": review["version"],
                "operations": [json.loads(item["body"]) for item in operations],
                "allowed_actions": {
                    "write.reconcile": {
                        "enabled": row["status"] in ("failed", "unknown")
                        and body["db_owner_terminated"],
                        "reason": None
                        if row["status"] in ("failed", "unknown") and body["db_owner_terminated"]
                        else "CHANGE_RECONCILE_FORBIDDEN",
                    }
                },
            }

    def _save_execution(self, conn, execution_id, body, *, status=None):
        if status:
            body["status"] = status
        encoded = canonical(body)
        self.store.reserve_records(conn, len(encoded.encode()))
        self.store.execute(
            conn,
            ("UPDATE change_executions SET body=:body,status=:status WHERE id=:id"),
            id=execution_id,
            body=encoded,
            status=body["status"],
        )

    def claim_in_tx(self, conn, owner_boot_id, execution_id=None):
        from specflow.contract_review.planning_lanes import retrieval_busy

        runtime = self.store.row(conn, "SELECT * FROM contract_review_runtime WHERE id=1")
        if runtime["owner_boot_id"] != owner_boot_id:
            raise ReviewError("STALE_EXECUTION", "worker owner 已变化。")
        if (
            runtime["slot_call_id"]
            or runtime.get("slot_discovery_call_id")
            or runtime.get("slot_execution_instance_id")
            or retrieval_busy(self.store, conn)
        ):
            return None
        if self.store.row(
            conn, ("SELECT id FROM change_executions WHERE status IN ('running','unknown')")
        ):
            return None
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`review_id`,`proposal_id`,"
                "`approval_id`,`status`,`owner_boot_id`,"
                "`attempt_token`,`body`,`created_at` FROM "
                "change_executions WHERE status='queued' AND "
                "(:id IS NULL OR id=:id) ORDER BY created_at,id "
                "LIMIT 1"
            ),
            id=execution_id,
        )
        if row is None:
            return None
        proposal = json.loads(
            self.store.row(
                conn, "SELECT body FROM change_proposals WHERE id=:id", id=row["proposal_id"]
            )["body"]
        )
        body = json.loads(row["body"])
        try:
            review, _ = self.context(conn, row["review_id"], proposal["origin_kind"])
            self._current(conn, review, proposal)
            self._approval(conn, proposal, row["approval_id"])
            account = self.account_in_tx(conn, row["review_id"])
            remaining = (
                account["grant"]["execution_seconds"]
                - account["execution_seconds_charged"]
                - account["execution_seconds_reserved"]
            )
            if remaining <= 0 or account["tool_actions"] >= account["grant"]["tool_actions"]:
                raise ReviewError("CHANGE_BUDGET_EXHAUSTED", "原任务累计预算不足。")
        except ReviewError as error:
            body.update(error_code=error.code, finished_at=now(), db_owner_terminated=True)
            self._save_execution(conn, row["id"], body, status="failed")
            self.storage_budget().settle_in_tx(conn, row["id"], 0)
            return None
        token = identity("cht")
        body["execution_seconds_reserved"] = min(body["execution_seconds_limit"], remaining)
        account["execution_seconds_reserved"] += body["execution_seconds_reserved"]
        self.save_account_in_tx(conn, row["review_id"], account)
        body.update(status="running", started_at=now(), db_owner_terminated=False)
        self._save_execution(conn, row["id"], body)
        self.store.execute(
            conn,
            ("UPDATE change_executions SET owner_boot_id=:owner,attempt_token=:token WHERE id=:id"),
            id=row["id"],
            owner=owner_boot_id,
            token=token,
        )
        # A non-call slot marker is never put in the call FK. Core's shared claimer checks both.
        self.store.execute(
            conn,
            ("UPDATE contract_review_runtime SET slot_execution_instance_id=:id WHERE id=1"),
            id=row["id"],
        )
        return {
            "work_kind": "change",
            "execution_id": row["id"],
            "review_id": row["review_id"],
            "origin_kind": proposal["origin_kind"],
            "owner_boot_id": owner_boot_id,
            "attempt_token": token,
        }

    def fence_in_tx(self, conn, context):
        row, body, proposal = self._execution(
            conn, context["review_id"], context["origin_kind"], context["execution_id"]
        )
        runtime = self.store.row(conn, "SELECT * FROM contract_review_runtime WHERE id=1")
        if (
            row["status"] != "running"
            or body.get("db_owner_terminated")
            or (
                row["owner_boot_id"] != context["owner_boot_id"]
                or row["attempt_token"] != context["attempt_token"]
                or runtime["owner_boot_id"] != context["owner_boot_id"]
                or runtime["slot_execution_instance_id"] != context["execution_id"]
            )
        ):
            raise ReviewError("STALE_EXECUTION", "写执行权已失效。")
        return row, body, proposal

    def dispatch_remaining(self, context, kind="prepare"):
        """Recheck the original writer identity immediately before external I/O."""
        with self.store.read() as conn:
            row, body, proposal = self.fence_in_tx(conn, context)
            review, _ = self.context(conn, row["review_id"], proposal["origin_kind"])
            self._current(conn, review, proposal)
            self._approval(conn, proposal, row["approval_id"])
            operation = self.store.row(
                conn,
                "SELECT kind,status FROM change_operations WHERE id=:id",
                id=body["active_operation_id"],
            )
            if (
                operation is None
                or operation["kind"] != kind
                or operation["status"] != "authorized"
            ):
                raise ReviewError("STALE_EXECUTION", "派发没有对应的已提交动作授权。")
            reservation = self.storage_budget().reservation_in_tx(conn, row["id"])
            if reservation is None or reservation["status"] != "reserved":
                raise ReviewError("CHANGE_CAPACITY_MISSING", "执行缺少有效容量预留。")
            elapsed = (
                datetime.now(UTC)
                - datetime.fromisoformat(body["started_at"].replace("Z", "+00:00"))
            ).total_seconds()
            remaining = body["execution_seconds_reserved"] - elapsed
            if remaining <= 0:
                raise ReviewError("CHANGE_BUDGET_EXHAUSTED", "执行时限已耗尽。")
            return remaining

    def authorize(self, context, kind, target=None):
        with self.store.transaction() as conn:
            row, body, proposal = self.fence_in_tx(conn, context)
            review, _ = self.context(conn, row["review_id"], proposal["origin_kind"])
            self._current(conn, review, proposal)
            self._approval(conn, proposal, row["approval_id"])
            if (
                kind not in ("prepare", "apply", "validate", "seal")
                or (kind == "apply" and target not in {item["path"] for item in proposal["edits"]})
                or (kind != "apply" and target is not None)
            ):
                raise ReviewError("CHANGE_SCOPE_FORBIDDEN", "动作不属于精确批准范围。", 403)
            if body["active_operation_id"]:
                raise ReviewError("CHANGE_OPERATION_UNKNOWN", "上一动作尚未可靠收尾。")
            started = datetime.fromisoformat(body["started_at"].replace("Z", "+00:00"))
            if (datetime.now(UTC) - started).total_seconds() >= body["execution_seconds_reserved"]:
                raise ReviewError("CHANGE_BUDGET_EXHAUSTED", "执行时限已耗尽。")
            account = self.account_in_tx(conn, row["review_id"])
            if account["tool_actions"] >= account["grant"]["tool_actions"]:
                raise ReviewError("CHANGE_BUDGET_EXHAUSTED", "原任务动作预算耗尽。")
            account["tool_actions"] += 1
            self.save_account_in_tx(conn, row["review_id"], account)
            seq = self.store.row(
                conn,
                ("SELECT count(*)+1 AS n FROM change_operations WHERE execution_id=:id"),
                id=row["id"],
            )["n"]
            operation_id = identity("chop")
            operation = {
                "operation_id": operation_id,
                "execution_id": row["id"],
                "sequence": seq,
                "kind": kind,
                "target": target,
                "proposal_hash": proposal["proposal_hash"],
                "approval_id": row["approval_id"],
                "status": "authorized",
                "authorized_at": now(),
            }
            self._insert(
                conn,
                "change_operations",
                operation,
                id=operation_id,
                execution_id=row["id"],
                sequence=seq,
                kind=kind,
                status="authorized",
            )
            body["active_operation_id"] = operation_id
            if kind in ("prepare", "validate"):
                # Commit uncertainty before subprocess creation, covering the
                # crash window between spawn and persistence of the PID.
                body["process_tree_quiesced"] = False
            self._save_execution(conn, row["id"], body)
            self.store.event(
                conn,
                row["review_id"],
                proposal["input_revision_id"],
                None,
                "change_operation_authorized",
                operation,
                execution_id=row["id"],
                operation_id=operation_id,
            )
            return operation_id, proposal

    def finish_operation(self, context, operation_id, result):
        with self.store.transaction() as conn:
            row, body, _ = self.fence_in_tx(conn, context)
            if body["active_operation_id"] != operation_id:
                raise ReviewError("STALE_EXECUTION", "动作身份不匹配。")
            op = json.loads(
                self.store.row(
                    conn, "SELECT body FROM change_operations WHERE id=:id", id=operation_id
                )["body"]
            )
            op.update(status="completed", result=result, finished_at=now())
            self.store.reserve_records(conn, len(canonical(op).encode()))
            self.store.execute(
                conn,
                ("UPDATE change_operations SET status='completed',body=:body WHERE id=:id"),
                id=operation_id,
                body=canonical(op),
            )
            body["active_operation_id"] = None
            if op["kind"] == "apply":
                body["files"].append(result)
            elif op["kind"] == "prepare":
                # Git object helpers are synchronous and wait for their process
                # and reader thread before returning the fixed copy.
                body["process_tree_quiesced"] = True
            elif op["kind"] == "validate":
                body.update(
                    validation=result,
                    validation_result=result["result"],
                    process_tree_quiesced=result["process_tree_quiesced"],
                )
            self._save_execution(conn, row["id"], body)
            self.store.event(
                conn,
                row["review_id"],
                body["input_revision_id"],
                None,
                "change_operation_completed",
                op,
                execution_id=row["id"],
                operation_id=operation_id,
            )

    def process(self, context):
        from specflow.changes.execution import process

        return process(self, context)

    def recover_in_tx(self, conn, owner_boot_id):
        """Terminate old DB rights; never infer that an old physical process has stopped."""
        rows = (
            self.store.execute(
                conn,
                (
                    "SELECT `id`,`review_id`,`proposal_id`,"
                    "`approval_id`,`status`,`owner_boot_id`,"
                    "`attempt_token`,`body`,`created_at` FROM "
                    "change_executions WHERE status='running' AND "
                    "owner_boot_id!=:owner"
                ),
                owner=owner_boot_id,
            )
            .mappings()
            .all()
        )
        for row in rows:
            body = json.loads(row["body"])
            body.update(db_owner_terminated=True, error_code="CHANGE_INTERRUPTED", status="unknown")
            self._save_execution(conn, row["id"], body)
            self.store.event(
                conn,
                row["review_id"],
                body["input_revision_id"],
                None,
                "change_execution_unknown",
                {
                    "execution_id": row["id"],
                    "operation_id": body["active_operation_id"],
                    "reason": "CHANGE_INTERRUPTED",
                    "old_owner_boot_id": row["owner_boot_id"],
                    "new_owner_boot_id": owner_boot_id,
                },
                execution_id=row["id"],
                operation_id=body["active_operation_id"],
            )
        # UNKNOWN retains the slot marker, even if the shared owner changed.
        unknown = self.store.row(
            conn,
            ("SELECT id FROM change_executions WHERE status='unknown' ORDER BY created_at LIMIT 1"),
        )
        if unknown:
            self.store.execute(
                conn,
                ("UPDATE contract_review_runtime SET slot_execution_instance_id=:id WHERE id=1"),
                id=unknown["id"],
            )

    def reconcile(self, review_id, origin_kind, execution_id, request, key):
        from specflow.changes.execution import inspect_delivery

        def eligible(conn):
            row, body, proposal = self._execution(conn, review_id, origin_kind, execution_id)
            runtime = self.store.row(
                conn, "SELECT owner_boot_id FROM contract_review_runtime WHERE id=1"
            )
            if row["status"] not in ("failed", "unknown") or (
                not body["db_owner_terminated"] and row["owner_boot_id"] == runtime["owner_boot_id"]
            ):
                raise ReviewError(
                    "CHANGE_RECONCILE_FORBIDDEN", "仅可核对已终结旧 DB 权的失败或未知执行。"
                )
            return row, body, proposal

        scope = self.receipt_scope("reconcile", origin_kind, review_id)
        payload_hash = digest(
            {"target_id": execution_id, "request": request.model_dump(exclude_none=True)}
        )
        key_hash = self.base.key_hash(key)
        # Preflight uses a read transaction only. No filesystem scan holds the
        # SQLite writer reservation. The immutable operation/body identity and
        # aggregate CAS are checked again after the observation is obtained.
        with self.store.read() as conn:
            review, _ = self.context(conn, review_id, origin_kind, enabled=False)
            prior = self.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            self.check_version(review, request.expected_version)
            before_row, before_body, proposal = eligible(conn)
            binding = digest(
                {
                    "row_status": before_row["status"],
                    "owner": before_row["owner_boot_id"],
                    "token": before_row["attempt_token"],
                    "body": before_body,
                    "proposal_hash": proposal["proposal_hash"],
                }
            )
        observed = inspect_delivery(self, execution_id, proposal)
        observed_at = now()
        with self.store.transaction() as conn:
            review, _ = self.context(conn, review_id, origin_kind, enabled=False)
            prior = self.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            self.check_version(review, request.expected_version)
            row, body, current_proposal = eligible(conn)
            current_binding = digest(
                {
                    "row_status": row["status"],
                    "owner": row["owner_boot_id"],
                    "token": row["attempt_token"],
                    "body": body,
                    "proposal_hash": current_proposal["proposal_hash"],
                }
            )
            if current_binding != binding:
                raise ReviewError("CHANGE_RECONCILE_CONFLICT", "核对期间执行状态或归属已变化。")
            body["last_reconciliation"] = {
                "reason": request.reason,
                "observed_at": observed_at,
                **observed,
            }
            self._save_execution(conn, execution_id, body)
            result = {
                "execution_id": execution_id,
                "status": row["status"],
                "reconciliation": body["last_reconciliation"],
                "process_tree_quiesced": body["process_tree_quiesced"],
                "version": review["version"] + 1,
                "origin_kind": origin_kind,
            }
            self.store.execute(
                conn,
                ("UPDATE contract_reviews SET version=version+1,updated_at=:at WHERE id=:id"),
                id=review_id,
                at=now(),
            )
            self.store.event(
                conn,
                review_id,
                review["current_input_id"],
                None,
                "change_reconcile",
                result,
                execution_id=execution_id,
            )
            return self.base.remember(conn, scope, key_hash, payload_hash, 200, result)

    def artifact(self, artifact_id):
        from specflow.changes.execution import artifact_bytes

        return artifact_bytes(self, artifact_id)
