"""Persistent intake/query service; no provider side effects in HTTP requests."""

from __future__ import annotations

import json
import re
from copy import deepcopy

from specflow.business_sql import find_full_value, insert_full_value, sql_for
from specflow.contract_review.checkpoints import CheckpointService
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.contract_review.decisions import DecisionService
from specflow.contract_review.inputs import freeze_input
from specflow.contract_review.queries import ReviewQueries
from specflow.contract_review.replay import ReplayRecords
from specflow.contract_review.retries import RetryService
from specflow.contract_review.schemas import ExecutionProfile
from specflow.contract_review.store import ReviewStore
from specflow.contract_review.verification import VerificationService


class ReviewService:
    def __init__(
        self,
        store: ReviewStore,
        snapshot_reader,
        profiles: dict | None = None,
        *,
        impact_profiles: dict | None = None,
        runtime_assets=None,
    ):
        self.store = store
        self.snapshot_reader = snapshot_reader
        self.profiles = {}
        self.worker = None
        self.business_read_only = False
        from specflow.planning.runtime_assets import RuntimeAssets

        self.runtime_assets = runtime_assets or RuntimeAssets()
        self.verifications = VerificationService(self)
        self.checkpoints = CheckpointService(self)
        self.decisions = DecisionService(self)
        self.queries = ReviewQueries(self)
        self.retries = RetryService(self)
        self.replay_records = ReplayRecords(self.store)
        for name, value in (profiles or {}).items():
            try:
                profile = ExecutionProfile.model_validate(value)
                if name != profile.profile_id:
                    raise ValueError("Profile registration identity mismatch")
            except ValueError:
                raise RuntimeError("Invalid non-secret contract-review profile") from None
            registered = profile.frozen()
            if self.runtime_assets.assets:
                registered = ExecutionProfile.model_validate(
                    self.runtime_assets.profile(registered)
                ).frozen()
            self.profiles[name] = registered
        from specflow.contract_review.impact_service import ImpactService

        self.impacts = ImpactService(self, impact_profiles)
        from specflow.planning.service import PlanningService

        self.planning = PlanningService(self)

    @staticmethod
    def key_hash(key: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
            raise ReviewError("INVALID_IDEMPOTENCY_KEY", "幂等键格式无效。", 422)
        return digest(key.encode("ascii"))

    def replay(self, conn, scope, key_hash, payload_hash):
        value = find_full_value(conn, "contract_review_idempotency", scope, key_digest=key_hash)
        if value is None:
            return None
        if value["payload_hash"] != payload_hash:
            raise ReviewError("IDEMPOTENCY_KEY_REUSED", "同一幂等键已用于不同请求。")
        return value["status_code"], json.loads(value["response"])

    def remember(self, conn, scope, key_hash, payload_hash, status_code, response):
        body = canonical(response)
        self.store.reserve_records(conn, len(body.encode("utf-8")))
        insert_full_value(
            conn,
            "contract_review_idempotency",
            {
                "scope": scope,
                "key_digest": key_hash,
                "payload_hash": payload_hash,
                "status_code": status_code,
                "response": body,
                "created_at": now(),
            },
            execute=self.store.execute,
        )
        return status_code, response

    def capacity(self, conn, snapshot_size=0):
        queued = self.store.row(
            conn, ("SELECT count(*) AS count FROM contract_review_jobs WHERE status='queued'")
        )["count"]
        # Historical migration fixtures can still exercise their original intake.
        if self.store.row(
            conn,
            sql_for(
                conn,
                (
                    "SELECT name FROM sqlite_master WHERE "
                    "type='table' AND "
                    "name='contract_impact_discoveries'"
                ),
                (
                    "SELECT TABLE_NAME AS name FROM "
                    "information_schema.TABLES WHERE "
                    "TABLE_SCHEMA=DATABASE() AND "
                    "TABLE_NAME='contract_impact_discoveries'"
                ),
            ),
        ):
            queued += self.store.row(
                conn,
                ("SELECT count(*) AS count FROM contract_impact_discoveries WHERE status='queued'"),
            )["count"]
        if self.store.row(
            conn,
            sql_for(
                conn,
                ("SELECT name FROM sqlite_master WHERE type='table' AND name='change_executions'"),
                (
                    "SELECT TABLE_NAME AS name FROM "
                    "information_schema.TABLES WHERE "
                    "TABLE_SCHEMA=DATABASE() AND "
                    "TABLE_NAME='change_executions'"
                ),
            ),
        ):
            queued += self.store.row(
                conn, ("SELECT count(*) AS count FROM change_executions WHERE status='queued'")
            )["count"]
        if queued >= 20:
            raise ReviewError("QUEUE_FULL", "审查队列已满。", 429)
        usage = self.store.row(conn, "SELECT * FROM contract_review_capacity WHERE id=1")
        if usage["snapshot_bytes"] + snapshot_size > self.store.snapshot_capacity:
            raise ReviewError("STORAGE_CAPACITY_EXCEEDED", "快照保存容量不足。", 503)
        if usage["record_bytes"] >= self.store.record_capacity:
            raise ReviewError("STORAGE_CAPACITY_EXCEEDED", "必要记录容量不足。", 503)

    def require_no_change_execution(self, conn, review_id):
        # Migration fixtures before W keep their historical schema/behavior.
        if self.store.row(
            conn,
            sql_for(
                conn,
                ("SELECT name FROM sqlite_master WHERE type='table' AND name='change_executions'"),
                (
                    "SELECT TABLE_NAME AS name FROM "
                    "information_schema.TABLES WHERE "
                    "TABLE_SCHEMA=DATABASE() AND "
                    "TABLE_NAME='change_executions'"
                ),
            ),
        ):
            active = self.store.row(
                conn,
                (
                    "SELECT id FROM change_executions WHERE "
                    "review_id=:id AND status IN ('queued','running',"
                    "'unknown') LIMIT 1"
                ),
                id=review_id,
            )
            if active:
                raise ReviewError("REVIEW_BUSY", "写执行尚未收尾，当前输入不能修订或重试。")

    def preflight_create(self, request, key):
        with self.store.read() as conn:
            self.decisions.require_project(conn, request.project_id)
            return self.replay(
                conn,
                "service:contract-review:create:" + request.project_id,
                self.key_hash(key),
                digest(request.model_dump(exclude_none=True)),
            )

    def create(self, request, key, original_request=None, *, impact_adoption=None):
        payload = request.model_dump(exclude_none=True)
        payload_hash, key_hash = digest(payload), self.key_hash(key)
        scope = "service:contract-review:create:" + request.project_id
        with self.store.read() as conn:
            prior = self.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            project = self.store.row(
                conn,
                "SELECT repository_path FROM projects WHERE id=:id",
                id=request.project_id,
            )
            if project is None:
                raise ReviewError("PROJECT_NOT_FOUND", "项目不存在。", 404)
            self.capacity(conn)
            repository = project["repository_path"]
        profile_id = request.execution_profile_id
        if profile_id is None and len(self.profiles) == 1:
            profile_id = next(iter(self.profiles))
        profile = self.profiles.get(profile_id)
        if profile is None:
            raise ReviewError("RETRY_PROFILE_UNAVAILABLE", "尚未配置可执行的审查 profile。")
        with self.store.read() as conn:
            self.decisions.check_usage(conn, request.project_id, payload["ruleset_usage"], profile)
        snapshot = self.snapshot_reader.prepare(repository, request.source)
        review_id, input_id, job_id = identity("cr"), identity("ir"), identity("job")
        frozen = freeze_input(
            request,
            snapshot,
            profile,
            input_id,
            original_request,
            runtime_assets=self.runtime_assets,
        )
        created = now()
        grant = {"model_calls": 36, "tool_actions": 60, "execution_seconds": 900}
        response = {
            "review_id": review_id,
            "input_revision_id": input_id,
            "job_id": job_id,
            "attempt_no": 1,
            "status": "queued",
            "version": 1,
            "accepted": True,
            "budget_grant": grant,
            "links": {
                "status": f"/api/v1/contract-reviews/{review_id}",
                "report": f"/api/v1/contract-reviews/{review_id}/report",
                "events": f"/api/v1/contract-reviews/{review_id}/events?job_id={job_id}",
            },
        }
        with self.store.transaction() as conn:
            prior = self.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            self.capacity(conn, snapshot["byte_count"])
            current_project = self.store.row(
                conn,
                "SELECT repository_path FROM projects WHERE id=:id",
                id=request.project_id,
            )
            if current_project is None or current_project["repository_path"] != repository:
                raise ReviewError("PROJECT_NOT_FOUND", "项目来源已变化。", 404)
            self.snapshot_reader.validate_path(repository)
            self.decisions.adopt(conn, request.project_id, frozen, payload["ruleset_usage"])
            if impact_adoption is not None:
                self.impacts.prepare_adoption(conn, impact_adoption, frozen, snapshot)
            frozen.pop("input_hash", None)
            frozen["input_hash"] = digest(frozen)
            self.store.execute(
                conn,
                (
                    "INSERT INTO contract_reviews (id,project_id,"
                    "status,version,current_input_id,active_job_id,"
                    "created_at,updated_at) VALUES (:id,:project,"
                    "'queued',1,:input,:job,:created,:created)"
                ),
                id=review_id,
                project=request.project_id,
                input=input_id,
                job=job_id,
                created=created,
            )
            self.save_snapshot(conn, request.project_id, snapshot)
            self.save_input(conn, review_id, frozen, 1)
            self.store.execute(
                conn,
                (
                    "INSERT INTO contract_review_jobs (id,review_id,"
                    "input_id,attempt_no,status,body,created_at) "
                    "VALUES (:id,:review,:input,1,'queued',:body,"
                    ":created)"
                ),
                id=job_id,
                review=review_id,
                input=input_id,
                created=created,
                body=canonical(
                    {
                        "requested_mode": "fresh",
                        "effective_mode": "fresh",
                        "retry_of_job_id": None,
                        "execution_mode": profile["execution_mode"],
                    }
                ),
            )
            self.store.execute(
                conn,
                (
                    "INSERT INTO contract_review_budget_accounts "
                    "(review_id,body,version) VALUES (:id,:body,1)"
                ),
                id=review_id,
                body=canonical(
                    {
                        "grant": grant,
                        "model_calls": 0,
                        "tool_actions": 0,
                        "execution_seconds_charged": 0,
                        "execution_seconds_reserved": 0,
                        "input_tokens": None,
                        "output_tokens": None,
                        "usage_status": "unknown",
                    }
                ),
            )
            self.store.event(conn, review_id, input_id, job_id, "review_created", response)
            if impact_adoption is not None:
                self.impacts.commit_adoption(conn, impact_adoption, frozen, response)
            return self.remember(conn, scope, key_hash, payload_hash, 202, response)

    def save_snapshot(self, conn, project_id, snapshot):
        manifest = {key: value for key, value in snapshot.items() if key != "files"}
        manifest["project_id"] = project_id
        manifest["files"] = [
            {key: value for key, value in item.items() if key != "body"}
            for item in snapshot["files"]
        ]
        self.store.reserve_records(conn, len(canonical(manifest).encode("utf-8")))
        self.store.execute(
            conn,
            ("UPDATE contract_review_capacity SET snapshot_bytes=snapshot_bytes+:size WHERE id=1"),
            size=snapshot["byte_count"],
        )
        self.store.execute(
            conn,
            (
                "INSERT INTO contract_review_snapshots (id,"
                "project_id,commit_sha,manifest,byte_count) "
                "VALUES (:id,:project,:commit,:manifest,:size)"
            ),
            id=snapshot["snapshot_id"],
            project=project_id,
            commit=snapshot["commit_sha"],
            manifest=canonical(manifest),
            size=snapshot["byte_count"],
        )
        for item in snapshot["files"]:
            insert_full_value(
                conn,
                "contract_review_source_blobs",
                {
                    "id": item["source_id"],
                    "snapshot_id": snapshot["snapshot_id"],
                    "path": item["path"],
                    "roles": canonical(item["roles"]),
                    "raw_bytes": item["body"].encode("utf-8"),
                    "body_hash": item["body_hash"],
                },
                execute=self.store.execute,
            )

    def save_input(self, conn, review_id, frozen, revision_no):
        body = canonical(frozen)
        self.store.reserve_records(conn, len(body.encode("utf-8")))
        self.store.execute(
            conn,
            (
                "INSERT INTO contract_review_inputs (id,"
                "review_id,revision_no,snapshot_id,body,"
                "input_hash,created_at) VALUES (:id,:review,:no,"
                ":snapshot,:body,:hash,:created)"
            ),
            id=frozen["input_revision_id"],
            review=review_id,
            no=revision_no,
            snapshot=frozen["snapshot_id"],
            body=body,
            hash=frozen["input_hash"],
            created=now(),
        )

    def require_review(self, conn, review_id):
        row = self.store.row(conn, "SELECT * FROM contract_reviews WHERE id=:id", id=review_id)
        if row is None:
            raise ReviewError("REVIEW_NOT_FOUND", "审查不存在。", 404)
        return row

    def enqueue_revision(
        self, conn, review_id, expected_version, frozen, verification_evidence_ids=None
    ):
        """Atomic host operation used by later revision/resolution endpoints."""
        review = self.require_review(conn, review_id)
        self.require_no_change_execution(conn, review_id)
        if type(expected_version) is not int or review["version"] != expected_version:
            raise ReviewError("VERSION_CONFLICT", "审查版本已变化。")
        if review["status"] in ("queued", "running"):
            raise ReviewError("REVIEW_BUSY", "当前审查仍在执行。")
        self.capacity(conn)
        account = json.loads(
            self.store.row(
                conn,
                ("SELECT body FROM contract_review_budget_accounts WHERE review_id=:id"),
                id=review_id,
            )["body"]
        )
        if (
            account["model_calls"] >= account["grant"]["model_calls"]
            or account["tool_actions"] >= account["grant"]["tool_actions"]
            or account["execution_seconds_charged"] + account["execution_seconds_reserved"]
            >= account["grant"]["execution_seconds"]
        ):
            raise ReviewError("REVIEW_BUDGET_EXHAUSTED", "累计审查预算不足。")
        profile = frozen["execution_profile"]
        if self.profiles.get(profile["profile_id"]) != profile:
            raise ReviewError("RETRY_PROFILE_UNAVAILABLE", "冻结 profile 已不可用。")
        revision_no = (
            self.store.row(
                conn,
                ("SELECT count(*) AS n FROM contract_review_inputs WHERE review_id=:id"),
                id=review_id,
            )["n"]
            + 1
        )
        attempt_no = (
            self.store.row(
                conn,
                ("SELECT count(*) AS n FROM contract_review_jobs WHERE review_id=:id"),
                id=review_id,
            )["n"]
            + 1
        )
        previous = self.verifications.input(conn, review_id, review["current_input_id"])
        evidence_ids = (
            verification_evidence_ids
            if verification_evidence_ids is not None
            else [item["evidence_id"] for item in previous["verification_evidence_adoptions"]]
        )
        frozen = deepcopy(frozen)
        frozen["verification_evidence_adoptions"] = self.verifications.adopt(
            conn, review_id, frozen, evidence_ids
        )
        frozen.pop("input_hash", None)
        frozen["input_hash"] = digest(frozen)
        self.save_input(conn, review_id, frozen, revision_no)
        job_id = identity("job")
        updated = self.store.execute(
            conn,
            (
                "UPDATE contract_reviews SET "
                "current_input_id=:input,current_report_id=NULL,"
                "active_job_id=:job,status='queued',"
                "version=version+1,updated_at=:at WHERE id=:id "
                "AND version=:expected"
            ),
            id=review_id,
            input=frozen["input_revision_id"],
            job=job_id,
            at=now(),
            expected=expected_version,
        )
        if updated.rowcount != 1:
            raise ReviewError("VERSION_CONFLICT", "审查版本已变化。")
        self.store.execute(
            conn,
            (
                "INSERT INTO contract_review_jobs (id,review_id,"
                "input_id,attempt_no,status,body,created_at) "
                "VALUES (:id,:review,:input,:attempt,'queued',"
                ":body,:at)"
            ),
            id=job_id,
            review=review_id,
            input=frozen["input_revision_id"],
            attempt=attempt_no,
            body=canonical(
                {
                    "requested_mode": "fresh",
                    "effective_mode": "fresh",
                    "retry_of_job_id": None,
                    "execution_mode": profile["execution_mode"],
                }
            ),
            at=now(),
        )
        response = {
            "review_id": review_id,
            "input_revision_id": frozen["input_revision_id"],
            "job_id": job_id,
            "attempt_no": attempt_no,
            "status": "queued",
            "version": expected_version + 1,
            "accepted": True,
        }
        self.store.event(
            conn, review_id, frozen["input_revision_id"], job_id, "input_revised", response
        )
        return response

    def get(self, review_id):
        with self.store.read() as conn:
            row = self.require_review(conn, review_id)
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=row["current_input_id"],
                )["body"]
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
                id=row["active_job_id"],
            )
            account = self.store.row(
                conn,
                ("SELECT body FROM contract_review_budget_accounts WHERE review_id=:id"),
                id=review_id,
            )
            quality = None
            report_body = None
            if row["current_report_id"]:
                report = self.store.row(
                    conn,
                    (
                        "SELECT body,input_id FROM "
                        "contract_review_reports WHERE id=:id AND "
                        "review_id=:review"
                    ),
                    id=row["current_report_id"],
                    review=review_id,
                )
                if report is None or report["input_id"] != row["current_input_id"]:
                    raise ReviewError("INTERNAL_ERROR", "当前报告归属不完整。", 500)
                quality = json.loads(report["body"])["quality"]
                report_body = json.loads(report["body"])
            active_write = (
                self.store.row(
                    conn,
                    (
                        "SELECT id FROM change_executions WHERE "
                        "review_id=:id AND status IN ('queued','running',"
                        "'unknown') LIMIT 1"
                    ),
                    id=review_id,
                )
                if self.store.row(
                    conn,
                    sql_for(
                        conn,
                        (
                            "SELECT name FROM sqlite_master WHERE "
                            "type='table' AND name='change_executions'"
                        ),
                        (
                            "SELECT TABLE_NAME AS name FROM "
                            "information_schema.TABLES WHERE "
                            "TABLE_SCHEMA=DATABASE() AND "
                            "TABLE_NAME='change_executions'"
                        ),
                    ),
                )
                else None
            )
            mutable = (
                not self.business_read_only
                and row["status"] not in ("queued", "running")
                and active_write is None
            )
            answered = (
                {
                    item["question_id"]
                    for item in self.checkpoints.resolutions(
                        conn, review_id, row["current_report_id"]
                    )
                }
                if report_body
                else set()
            )
            questions = (
                [item for item in report_body["payload"]["questions"] if item["id"] not in answered]
                if report_body
                else []
            )
            unknown = self.store.row(
                conn,
                (
                    "SELECT c.id FROM contract_review_calls c JOIN "
                    "contract_review_jobs j ON j.id=c.job_id WHERE "
                    "j.review_id=:id AND c.status='UNKNOWN' LIMIT 1"
                ),
                id=review_id,
            )
            return {
                "review_id": review_id,
                "project_id": row["project_id"],
                "status": row["status"],
                "version": row["version"],
                "current_input_revision_id": row["current_input_id"],
                "current_report_revision_id": row["current_report_id"],
                "input_revision_id": row["current_input_id"],
                "report_revision_id": row["current_report_id"],
                "readmodel_version": "review-ui.v1",
                "allowed_actions": {
                    "review.resolutions": {
                        "enabled": bool(mutable and questions),
                        "reason": None
                        if mutable and questions
                        else "REVIEW_BUSY"
                        if not mutable
                        else "NO_OPEN_QUESTIONS",
                    },
                    "review.revisions": {
                        "enabled": bool(mutable),
                        "reason": None if mutable else "REVIEW_BUSY",
                    },
                    "review.retry": {
                        "enabled": bool(
                            mutable
                            and row["status"] == "failed"
                            and job["status"] in ("failed", "interrupted")
                            and not unknown
                        ),
                        "reason": None
                        if mutable and row["status"] == "failed" and not unknown
                        else "CALL_RESULT_UNKNOWN"
                        if unknown
                        else "RETRY_NOT_ALLOWED",
                    },
                },
                "job_id": job["id"],
                "job_status": job["status"],
                "error_code": job["error_code"],
                "recovery": self.replay_records.summary(conn, job["id"]),
                **self.queries.diagnostics(conn, job),
                "check_manifest": frozen["check_manifest"],
                "quality": quality,
                "report_available": row["current_report_id"] is not None,
                "remaining_blocking_question_ids": self.checkpoints.remaining(
                    conn, review_id, report_body
                )
                if report_body
                else [],
                "resolutions": frozen["resolutions"]
                + self.checkpoints.resolutions(conn, review_id, row["current_report_id"])
                if report_body
                else frozen["resolutions"],
                "execution_profile": frozen["execution_profile"],
                "input_hash": frozen["input_hash"],
                "budget": json.loads(account["body"]),
                "adopted_ruleset_version": frozen["adopted_ruleset_version"],
                "current_ruleset_version": self.decisions.current_version(conn, row["project_id"])
                if self.decisions.enabled
                else None,
                "evidence_integrity": "incomplete"
                if self.worker and self.worker.faulted
                else "complete",
                "dispatch_gate": self.worker.dispatch_gate(conn)
                if self.worker
                else {
                    "can_claim": False,
                    "reason_codes": ["runtime_not_ready"],
                    "blocked_by": [],
                    "observed_at": now(),
                },
            }

    def report(self, review_id, report_id=None):
        with self.store.read() as conn:
            return self.queries.report_record(conn, review_id, report_id)[2]

    def markdown(self, review_id, report_id=None):
        from specflow.contract_review.reporting import render_report

        with self.store.read() as conn:
            _, row, report = self.queries.report_record(conn, review_id, report_id)
            frozen = self.verifications.input(conn, review_id, row["input_id"])
            try:
                return render_report(report, frozen)
            except Exception:
                raise ReviewError(
                    "INTERNAL_ERROR", "报告展示生成失败；权威 JSON 仍可查询。", 500
                ) from None
