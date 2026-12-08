"""One worker owner and queue, with explicit business-ledger routing."""

import json

from specflow.business_sql import sql_for
from specflow.contract_review.common import ReviewError
from specflow.contract_review.dynamic_ledger import DynamicLedger
from specflow.contract_review.impact_ledger import ImpactLedger


class SharedLedger(DynamicLedger):
    def fence(self, conn, context):
        row = super().fence(conn, context)
        if "rules_basis" in context.get("frozen", {}):
            self.service.planning.rules.fence(conn, context["review_id"], context["frozen"])
        return row

    def __init__(self, service):
        super().__init__(service)
        self.impact = ImpactLedger(self)

    def start(self):
        super().start()
        self.impact.start()
        changes = getattr(self.service, "changes", None)
        if changes is not None:
            with self.store.transaction() as conn:
                self.owner(conn)
                changes.recover_in_tx(conn, self.boot_id)
        with self.store.transaction() as conn:
            self.owner(conn)
            if self.store.row(
                conn,
                sql_for(
                    conn,
                    (
                        "SELECT name FROM sqlite_master WHERE "
                        "type='table' AND "
                        "name='planning_governance_records'"
                    ),
                    (
                        "SELECT TABLE_NAME AS name FROM "
                        "information_schema.TABLES WHERE "
                        "TABLE_SCHEMA=DATABASE() AND "
                        "TABLE_NAME='planning_governance_records'"
                    ),
                ),
            ):
                self.service.planning.summaries.recover_in_tx(conn, self)
                self.service.planning.experiences.recover_in_tx(conn, self)

    def claim(self):
        selected = {}
        try:
            return self._claim_selected(selected)
        except ReviewError as error:
            if (
                error.code
                not in (
                    "PLANNING_CONTEXT_INVALID",
                    "CHECKPOINT_REFERENCE_MISSING",
                    "BASIS_OUTDATED",
                )
                or selected.get("kind") != "review"
            ):
                raise
            # The original claim transaction has fully rolled back. Identify the
            # still-queued offending job without keeping its lease/time reservation.
            with self.store.transaction() as conn:
                self.owner(conn)
                failed_job = self.store.row(
                    conn,
                    sql_for(
                        conn,
                        (
                            "SELECT `id`,`review_id`,`input_id`,`attempt_no`,"
                            "`status`,`owner_boot_id`,`attempt_token`,"
                            "`started_at`,`deadline`,`finished_at`,`body`,"
                            "`error_code`,`created_at`,`record_bytes` FROM "
                            "contract_review_jobs WHERE status='queued' AND "
                            "id=:id AND json_extract(body,"
                            "'$.work_kind')='planning'"
                        ),
                        (
                            "SELECT `id`,`review_id`,`input_id`,`attempt_no`,"
                            "`status`,`owner_boot_id`,`attempt_token`,"
                            "`started_at`,`deadline`,`finished_at`,`body`,"
                            "`error_code`,`created_at`,`record_bytes` FROM "
                            "contract_review_jobs WHERE status='queued' AND "
                            "id=:id AND CASE WHEN "
                            "JSON_TYPE(JSON_EXTRACT(body,"
                            "'$.work_kind'))=BINARY 'STRING' THEN "
                            "JSON_UNQUOTE(JSON_EXTRACT(body,'$.work_kind')) "
                            "END COLLATE utf8mb4_0900_bin='planning'"
                        ),
                    ),
                    id=selected["id"],
                )
                if failed_job:
                    self._fail(conn, failed_job, error.code)
            return None

    def _claim_selected(self, selected):
        with self.store.transaction() as conn:
            from specflow.contract_review.planning_lanes import retrieval_busy

            if retrieval_busy(self.store, conn):
                return None
            changes = getattr(self.service, "changes", None)
            if changes is not None:
                runtime = self.owner(conn)
                if (
                    runtime["slot_call_id"] is not None
                    or runtime.get("slot_discovery_call_id") is not None
                    or runtime["slot_execution_instance_id"] is not None
                ):
                    return None
            if any(
                profile["protocol_version"] == "planning.s2.v1"
                for profile in self.service.planning.profiles.values()
            ):
                self.service.planning.inputs.promote_in_tx(conn)
                self.service.planning.experiences.promote_in_tx(conn)
            change_queue = (
                " UNION ALL SELECT 'change' AS kind,created_at,id FROM change_executions "
                "WHERE status='queued'"
                if changes is not None and changes.configuration.enabled
                else ""
            )
            row = self.store.row(
                conn,
                sql_for(
                    conn,
                    (
                        "SELECT kind,id FROM (SELECT 'review' AS kind,"
                        "created_at,id FROM contract_review_jobs WHERE "
                        "status='queued' AND (:planning_enabled OR "
                        "COALESCE(json_extract(body,'$.work_kind'),"
                        "'review')!='planning') UNION ALL SELECT "
                        "'impact' AS kind,created_at,id FROM "
                        "contract_impact_discoveries WHERE "
                        "status='queued'"
                    ),
                    (
                        "SELECT kind,id FROM (SELECT 'review' AS kind,"
                        "created_at,id FROM contract_review_jobs WHERE "
                        "status='queued' AND (:planning_enabled OR "
                        "COALESCE(CASE WHEN JSON_TYPE(JSON_EXTRACT(body,"
                        "'$.work_kind'))=BINARY 'STRING' THEN "
                        "JSON_UNQUOTE(JSON_EXTRACT(body,'$.work_kind')) "
                        "END COLLATE utf8mb4_0900_bin,"
                        "'review')!='planning') UNION ALL SELECT "
                        "'impact' AS kind,created_at,id FROM "
                        "contract_impact_discoveries WHERE "
                        "status='queued'"
                    ),
                )
                + change_queue
                + ") AS shared_queue ORDER BY created_at,id LIMIT 1",
                planning_enabled=not self.service.planning.read_only,
            )
            if row is None:
                return None
            selected.update(row)
            if row["kind"] == "change":
                return changes.claim_in_tx(conn, self.boot_id, row["id"])
            return (
                self.impact.claim(_conn=conn)
                if row["kind"] == "impact"
                else super().claim(_conn=conn, _job_id=row["id"])
            )

    def claim_parallel_planning(self):
        """SQLite opt-in queue only; saturated next-lane jobs remain durable queued.

        A model-first queued job cannot consume the last execution context while
        the model lane is busy and starve a checkpoint-ready retrieval job.
        An older global job is a drain barrier: later opt-in work cannot keep
        refilling the pool indefinitely ahead of legacy, impact or change work.
        """
        lanes = getattr(self.store, "planning_lanes", None)
        if lanes is None or self.service.planning.read_only:
            return None
        with self.store.transaction() as conn:
            runtime = self.owner(conn)
            if not lanes.compatible_global(conn, runtime):
                return None
            changes = getattr(self.service, "changes", None)
            change_queue = (
                " UNION ALL SELECT created_at,id FROM change_executions WHERE status='queued'"
                if changes is not None and changes.configuration.enabled
                else ""
            )
            barrier = self.store.row(
                conn,
                "SELECT created_at,id FROM (SELECT created_at,id FROM contract_impact_discoveries "
                "WHERE status='queued'" + change_queue + ") ORDER BY created_at,id LIMIT 1",
            )
            rows = self.store.rows(
                conn,
                "SELECT j.id,j.created_at,j.body AS job_body,i.body AS frozen,c.body AS checkpoint "
                "FROM contract_review_jobs j "
                "JOIN contract_review_inputs i ON i.id=j.input_id "
                "LEFT JOIN planning_requests p ON p.review_id=j.review_id "
                "LEFT JOIN planning_checkpoints c ON c.id=p.current_checkpoint_id "
                "WHERE j.status='queued' ORDER BY j.created_at,j.id",
            )
            for row in rows:
                if barrier is not None and (barrier["created_at"], barrier["id"]) <= (
                    row["created_at"],
                    row["id"],
                ):
                    return None
                frozen = json.loads(row["frozen"])
                if not lanes.enabled({"frozen": frozen}) or json.loads(row["job_body"]).get(
                    "purpose"
                ):
                    return None
                if row["checkpoint"] is None:
                    return None
                state = json.loads(row["checkpoint"])
                pending = state.get("pending_tool") or {}
                lane = (
                    "retrieval"
                    if pending.get("arguments", {}).get("tool") == "retrieve"
                    else "model"
                )
                if lanes.available(conn, runtime, lane):
                    return super().claim(_conn=conn, _job_id=row["id"], _parallel=True)
        return None

    def reserve_call(self, context, *args, **kwargs):
        if context.get("work_kind") == "impact":
            return self.impact.reserve_call(context, *args, **kwargs)
        return super().reserve_call(context, *args, **kwargs)

    def dispatch_started(self, context, call_id):
        if context.get("work_kind") == "impact":
            return self.impact.dispatch_started(context, call_id)
        return super().dispatch_started(context, call_id)

    def settle_call(self, call_id, *args, **kwargs):
        if call_id.startswith("icall_"):
            return self.impact.settle_call(call_id, *args, **kwargs)
        return super().settle_call(call_id, *args, **kwargs)

    def abort_unstarted(self, call_id, instance_id):
        if call_id.startswith("icall_"):
            return self.impact.abort_unstarted(call_id, instance_id)
        return super().abort_unstarted(call_id, instance_id)

    def record_result(self, context, *args, **kwargs):
        if context.get("work_kind") == "impact":
            return self.impact.record_result(context, *args, **kwargs)
        return super().record_result(context, *args, **kwargs)

    def record_failure(self, context, *args, **kwargs):
        if context.get("work_kind") == "impact":
            return self.impact.record_failure(context, *args, **kwargs)
        if context.get("frozen", {}).get("protocol_version") == "planning.s2.v1":
            return self.service.planning.inputs.record_failure(self, context, *args, **kwargs)
        return super().record_failure(context, *args, **kwargs)

    def fail(self, context, code, elapsed=None):
        if context.get("work_kind") == "impact":
            return self.impact.fail(context, code, elapsed)
        if context.get("frozen", {}).get("protocol_version") == "planning.s2.v1":
            return self.service.planning.inputs.fail_original(self, context, code, elapsed)
        return super().fail(context, code, elapsed)
