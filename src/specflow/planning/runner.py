"""Bounded S1 investigation, persisted intent/result acceptance, review and publish."""

import json
import time

from specflow.business_sql import sql_for
from specflow.contract_review.common import ReviewError, canonical
from specflow.contract_review.provider import ProviderFailure
from specflow.contract_review.sources import strict_json
from specflow.planning.acceptance import ValidatedDelta, accept_result_in_tx
from specflow.planning.cli_delivery import (
    prepare_context_cli_delivery,
)
from specflow.planning.plans import publish_plan_in_tx
from specflow.planning.protocol import ACTION, ReviewResult


class PlanningRunner:
    def __init__(self, worker, context):
        self.worker = worker
        self.context = {**context, "project_id": context["runtime"].project_id}
        self.ledger = worker.ledger
        self.service = worker.service.planning
        self.store = self.service.store

    def accept(self, call_id, result, kind, value, sequence):
        context = self.context
        if kind == "action" and value.get("action") == "propose_plan":
            context = self._checked_cli_context(call_id, value, sequence)
        with self.store.transaction() as conn:
            receipt = accept_result_in_tx(
                conn,
                self.service,
                self.ledger,
                context,
                {"call_id": call_id, "result": result},
                sequence,
                ValidatedDelta(kind, canonical(value)),
            )
        if self.context["frozen"]["execution_profile"]["engine_version"] == "planning-engine.s3":
            if self.context["frozen"]["execution_profile"].get("governance_version"):
                # Governed materialization is a durable idle consumer; business
                # acceptance never waits for it or impersonates its recovery.
                self.worker.wake_event.set()
            else:
                self.service.knowledge.process(self.context["review_id"])
        return receipt

    def _checked_cli_context(self, call_id, action, sequence):
        from specflow.evaluation.plan_execution.delivery import has_cli_claims

        context = self.context
        if not has_cli_claims(action["plan"]):
            return context
        from specflow.planning.workflow import grounded_candidate

        sql = (
            "SELECT c.body FROM contract_review_calls c JOIN contract_review_jobs j "
            "ON j.id=c.job_id WHERE c.id=:call AND j.review_id=:review AND j.input_id=:input"
        )
        keys = {"call": call_id, "review": context["review_id"], "input": context["input_id"]}
        accepted = "SELECT call_id FROM planning_acceptances WHERE call_id=:call"
        with self.store.read() as conn:
            if self.store.row(conn, accepted, call=call_id):
                # accept_result_in_tx verifies duplicate content, including after an input revision.
                return context
            row = self.store.row(conn, sql, **keys)
            cp, state = self.service.checkpoint(conn, context["review_id"])
            if cp["input_id"] != context["input_id"] or cp["sequence"] != sequence:
                raise ReviewError("CHECKPOINT_CONFLICT", "CLI验收的输入或检查点已改变。")
            plan, _ = grounded_candidate(
                conn, self.service, context, state, action["plan"], action["delivery"]
            )
        if row is None:
            raise ReviewError("STALE_EXECUTION", "CLI验收无法关联当前输入的原调用。")
        if not has_cli_claims(plan):
            return context
        saved = json.loads(row["body"]).get("cli_delivery_receipt")
        if saved is None:
            # Trusted source reads and the fixture subprocess run outside a write transaction.
            prepared = prepare_context_cli_delivery(self.service, context, plan, sequence)
            with self.store.transaction() as conn:
                if self.store.row(conn, accepted, call=call_id):
                    return context
                self.ledger.fence(conn, context)
                cp, _ = self.service.checkpoint(conn, context["review_id"])
                if cp["input_id"] != context["input_id"] or cp["sequence"] != sequence:
                    raise ReviewError("CHECKPOINT_CONFLICT", "CLI验收期间输入或检查点已改变。")
                current = self.store.row(conn, sql, **keys)
                if current is None:
                    raise ReviewError("STALE_EXECUTION", "CLI验收的原调用已失效。")
                body = json.loads(current["body"])
                saved = body.get("cli_delivery_receipt")
                if saved is None:
                    # Keep failed observations too. A recovered acceptance reads the same receipt.
                    saved = prepared
                    body["cli_delivery_receipt"] = saved
                    self.store.reserve_records(
                        conn, len(canonical(saved).encode()), context["job_id"]
                    )
                    self.store.execute(
                        conn,
                        "UPDATE contract_review_calls SET body=:body,version=version+1 "
                        "WHERE id=:call",
                        body=canonical(body),
                        call=call_id,
                    )
        return {**context, "cli_delivery_receipt": saved}

    def capture(self, call_id, result):
        # Raw responses and cost settlement are independent from business acceptance.
        # A failed checkpoint commit can adopt this exact persisted response on resume.
        with self.store.transaction() as conn:
            self.ledger.fence(conn, self.context)
            row = self.store.row(
                conn,
                (
                    "SELECT `id`,`job_id`,`step_id`,"
                    "`physical_retry_no`,`status`,`body`,`version` "
                    "FROM contract_review_calls WHERE id=:id AND "
                    "job_id=:job"
                ),
                id=call_id,
                job=self.context["job_id"],
            )
            body = json.loads(row["body"])
            if body["local_io_state"] != "quiesced" or body["acceptance"] is not None:
                raise ReviewError("CALL_RESULT_UNKNOWN", "不能持久化未收尾调用结果。")
            body["result"] = result
            self.store.reserve_records(
                conn, len(canonical(result).encode()), self.context["job_id"]
            )
            self.store.execute(
                conn,
                (
                    "UPDATE contract_review_calls SET "
                    "status='response_recorded',body=:body,"
                    "version=version+1 WHERE id=:id"
                ),
                id=call_id,
                body=canonical(body),
            )

    def recover_model_response(self, sequence):
        with self.store.read() as conn:
            unknown = self.store.row(
                conn,
                sql_for(
                    conn,
                    (
                        "SELECT c.id FROM contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id WHERE "
                        "j.review_id=:review AND j.input_id=:input AND "
                        "c.status='UNKNOWN' AND json_extract(c.body,"
                        "'$.kind')='model' LIMIT 1"
                    ),
                    (
                        "SELECT c.id FROM contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id WHERE "
                        "j.review_id=:review AND j.input_id=:input AND "
                        "c.status='UNKNOWN' AND CASE WHEN "
                        "JSON_TYPE(JSON_EXTRACT(c.body,'$.kind'))=BINARY "
                        "'STRING' THEN JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                        "'$.kind')) END COLLATE utf8mb4_0900_bin='model' "
                        "LIMIT 1"
                    ),
                ),
                review=self.context["review_id"],
                input=self.context["input_id"],
            )
            if unknown:
                raise ReviewError(
                    "CALL_RESULT_UNKNOWN", "原模型调用仍为 UNKNOWN，不能以新调用替代。"
                )
            prior = self.store.row(
                conn,
                sql_for(
                    conn,
                    (
                        "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                        "c.`physical_retry_no`,c.`status`,c.`body`,"
                        "c.`version`,s.role FROM contract_review_calls c "
                        "JOIN contract_review_jobs j ON j.id=c.job_id "
                        "JOIN contract_review_steps s ON s.id=c.step_id "
                        "WHERE j.review_id=:review AND j.input_id=:input "
                        "AND c.status='response_recorded' AND "
                        "json_extract(c.body,'$.kind')='model' ORDER BY "
                        "j.attempt_no,s.step_seq LIMIT 1"
                    ),
                    (
                        "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                        "c.`physical_retry_no`,c.`status`,c.`body`,"
                        "c.`version`,s.role FROM contract_review_calls c "
                        "JOIN contract_review_jobs j ON j.id=c.job_id "
                        "JOIN contract_review_steps s ON s.id=c.step_id "
                        "WHERE j.review_id=:review AND j.input_id=:input "
                        "AND c.status='response_recorded' AND CASE WHEN "
                        "JSON_TYPE(JSON_EXTRACT(c.body,'$.kind'))=BINARY "
                        "'STRING' THEN JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                        "'$.kind')) END COLLATE utf8mb4_0900_bin='model' "
                        "ORDER BY j.attempt_no,s.step_seq LIMIT 1"
                    ),
                ),
                review=self.context["review_id"],
                input=self.context["input_id"],
            )
        if prior is None:
            return False
        body = json.loads(prior["body"])
        projected = json.loads(body["projection"]["payload"]["messages"][1]["content"])
        if projected["checkpoint_sequence"] != sequence:
            raise ReviewError("CHECKPOINT_CONFLICT", "旧响应的检查点依据已变化。")
        kind = "review" if prior["role"] == "review" else "action"
        raw = strict_json(body["result"]["content"])
        value = (
            ReviewResult.model_validate(raw).model_dump()
            if kind == "review"
            else ACTION.validate_python(raw).model_dump()
        )
        self.accept(prior["id"], body["result"], kind, value, sequence)
        return True

    def tool(self, pending, sequence):
        context = self.context
        with self.store.read() as conn:
            # A durable intent does not mean a tool completed. Never redispatch an existing
            # UNKNOWN physical call, even when a later process proves its local wrapper exited.
            prior = self.store.row(
                conn,
                sql_for(
                    conn,
                    (
                        "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                        "c.`physical_retry_no`,c.`status`,c.`body`,"
                        "c.`version` FROM contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id WHERE "
                        "j.review_id=:review AND json_extract(c.body,"
                        "'$.projection.payload.intent_call_id')=:intent "
                        "LIMIT 1"
                    ),
                    (
                        "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                        "c.`physical_retry_no`,c.`status`,c.`body`,"
                        "c.`version` FROM contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id WHERE "
                        "j.review_id=:review AND CASE WHEN "
                        "JSON_TYPE(JSON_EXTRACT(c.body,"
                        "'$.projection.payload.intent_call_id'))=BINARY "
                        "'STRING' THEN JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                        "'$.projection.payload.intent_call_id')) END "
                        "COLLATE utf8mb4_0900_bin=:intent LIMIT 1"
                    ),
                ),
                review=context["review_id"],
                intent=pending["intent_call_id"],
            )
            snapshot = self.store.row(
                conn,
                "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                id=context["runtime"].source_bundle_ref,
            )
            catalog = json.loads(snapshot["manifest"])
        if prior:
            body = json.loads(prior["body"])
            if prior["status"] == "response_recorded" and body["result"] is not None:
                self.accept(prior["id"], body["result"], "tool", body["result"], sequence)
                return
            if prior["status"] == "failed":
                raise ReviewError(
                    body.get("failure", {}).get("code", "TOOL_FAILED"),
                    "原资料调用明确失败；S1 不自动重派该意图。",
                )
            raise ReviewError("CALL_RESULT_UNKNOWN", "原资料调用未形成已知结果，保留原身份核实。")
        call_id, instance_id = self.ledger.reserve_call(
            context, "planning_tool", pending, [], kind="tool"
        )
        try:
            result = self.worker.perform_io(
                context,
                call_id,
                instance_id,
                lambda: self.service.execute_tool(context, catalog, pending["arguments"]),
                context["frozen"]["execution_profile"]["tool_timeout_seconds"],
                kind="tool",
            )
        except ProviderFailure as error:
            self.ledger.record_failure(context, call_id, error)
            raise ReviewError(error.code, "资料工具明确失败。") from error
        self.capture(call_id, result)
        self.accept(call_id, result, "tool", result, sequence)

    def run(self):
        context = self.context
        context["started_monotonic"] = time.monotonic()
        try:
            while True:
                if self.worker.stop_event.is_set():
                    raise ReviewError("INTERRUPTED", "宿主关闭，保留同输入检查点。")
                with self.store.read() as conn:
                    self.ledger.fence(conn, context)
                    cp, state = self.service.checkpoint(conn, context["review_id"])
                    candidate = (
                        self.store.row(
                            conn,
                            "SELECT * FROM planning_candidates WHERE id=:id",
                            id=state["candidate_id"],
                        )
                        if state["candidate_id"]
                        else None
                    )
                    review = (
                        self.store.row(
                            conn,
                            "SELECT * FROM planning_reviews WHERE id=:id",
                            id=state["review_id"],
                        )
                        if state["review_id"]
                        else None
                    )
                sequence = cp["sequence"]
                if self.recover_model_response(sequence):
                    continue
                if state["pending_tool"]:
                    self.tool(state["pending_tool"], sequence)
                    continue
                if review:
                    verdict = json.loads(review["body"])
                    if verdict["outcome"] == "accept":
                        with self.store.transaction() as conn:
                            publish_plan_in_tx(
                                conn,
                                self.service,
                                self.ledger,
                                context,
                                "publish:" + candidate["id"],
                                candidate["id"],
                                review["id"],
                                sequence,
                                time.monotonic() - context["started_monotonic"],
                            )
                        return
                    if verdict["outcome"] == "reject" or state["revisions"] >= 1:
                        raise ReviewError("PLAN_REVIEW_FAILED", "复核拒绝或一次修订后仍未通过。")
                data = {
                    "input_id": context["input_id"],
                    "request": context["frozen"]["request"],
                    "rules_version": context["runtime"].rules_version,
                    "checkpoint_sequence": sequence,
                    "observations": state["observations"],
                    "tool_contract": {
                        "list_tree": "cursor,limit",
                        "search": "query,path_contains,cursor,limit",
                        "read_file": "path,start_line,end_line",
                    },
                    "source": {
                        "commit_sha": context["frozen"]["commit_sha"],
                        "entry": "list_tree",
                        "catalog_complete": True,
                    },
                }
                role, kind = "analysis", "action"
                if candidate:
                    data.update(
                        candidate_id=candidate["id"],
                        candidate_hash=candidate["content_hash"],
                        candidate_plan=json.loads(candidate["body"]),
                        basis_sequence=candidate["basis_sequence"],
                    )
                    if review:
                        data["revision_feedback"] = json.loads(review["body"])["issues"]
                    else:
                        role, kind = "review", "review"
                call_id, result = self.worker.model_call(context, role, data, [])
                self.capture(call_id, result)
                try:
                    raw = strict_json(result["content"])
                    value = (
                        ReviewResult.model_validate(raw).model_dump()
                        if kind == "review"
                        else ACTION.validate_python(raw).model_dump()
                    )
                    self.accept(call_id, result, kind, value, sequence)
                except (ValueError, ReviewError) as error:
                    code = error.code if isinstance(error, ReviewError) else "ACTION_SCHEMA_INVALID"
                    if code in {
                        "DATABASE_BUSY",
                        "DEPENDENCY_UNAVAILABLE",
                        "STORAGE_CAPACITY_EXCEEDED",
                        "EVIDENCE_PERSISTENCE_FAILED",
                        "CHECKPOINT_CONFLICT",
                        "STALE_EXECUTION",
                    }:
                        raise
                    self.ledger.record_result(context, call_id, result, accepted=False, reason=code)
                    raise ReviewError(code, "候选动作或复核未通过结构、范围及绑定校验。") from error
        except ReviewError as error:
            self.ledger.fail(context, error.code, time.monotonic() - context["started_monotonic"])
