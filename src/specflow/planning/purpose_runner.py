"""Bounded non-analysis purposes on the existing planning lease and call ledger."""

import json
import time

from specflow.contract_review.common import ReviewError, canonical, digest, now
from specflow.contract_review.sources import strict_json
from specflow.planning.governance_protocol import ExtractionResult
from specflow.planning.runner import PlanningRunner


class PurposeRunner(PlanningRunner):
    def capture(self, call_id, result):
        from specflow.planning.workflow import S2Runner

        return S2Runner.capture(self, call_id, result)

    def accept(self, call_id, result, value):
        context, store = self.context, self.store
        result_hash = digest(
            {"purpose": context["purpose"], "intent": context["intent_id"], "result": result}
        )
        with store.transaction() as conn:
            prior = store.row(
                conn, "SELECT * FROM planning_acceptances WHERE call_id=:id", id=call_id
            )
            if prior:
                if prior["result_hash"] != result_hash:
                    raise ReviewError("ACCEPTANCE_ID_REUSED", "原提炼调用已用于不同结果。")
                return json.loads(prior["receipt"])
            job = self.ledger.fence(conn, context)
            intent = self.service.experiences.intent(
                conn, context["review_id"], context["intent_id"]
            )
            body = json.loads(intent["body"])
            call = store.row(
                conn,
                (
                    "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                    "c.`physical_retry_no`,c.`status`,c.`body`,"
                    "c.`version`,s.role FROM contract_review_calls c "
                    "JOIN contract_review_steps s ON s.id=c.step_id "
                    "JOIN contract_review_jobs j ON j.id=c.job_id "
                    "WHERE c.id=:id AND j.review_id=:review AND "
                    "j.input_id=:input"
                ),
                id=call_id,
                review=context["review_id"],
                input=context["input_id"],
            )
            if call is None:
                raise ReviewError("EXTRACTION_BINDING_INVALID", "原调用不属于当前输入。", 422)
            raw = json.loads(call["body"])
            projected = json.loads(raw["projection"]["payload"]["messages"][1]["content"])
            supplied = {key: value for key, value in projected.items() if key != "model_protocol"}
            if (
                intent["input_id"] != context["input_id"]
                or body["profile_hash"] != context["frozen"]["profile_hash"]
                or call["role"] != "extraction"
                or call["status"] != "response_recorded"
                or raw["local_io_state"] != "quiesced"
                or raw["acceptance"] is not None
                or raw["result"] != result
                or supplied != body["model_data"]
            ):
                raise ReviewError(
                    "EXTRACTION_BINDING_INVALID",
                    "提炼input/profile/实际wire或原响应未通过绑定。",
                    422,
                )
            self.service.experiences.accept_in_tx(conn, context, intent, value)
            accepted_id = call_id + ":accepted"
            raw["acceptance"] = {
                "accepted": True,
                "acceptance_id": accepted_id,
                "result_hash": digest(result),
            }
            store.reserve_records(conn, len(canonical(raw).encode()), context["job_id"])
            store.execute(
                conn,
                (
                    "UPDATE contract_review_calls SET "
                    "status='accepted',body=:body,version=version+1 "
                    "WHERE id=:id"
                ),
                id=call_id,
                body=canonical(raw),
            )
            store.execute(
                conn,
                "UPDATE contract_review_steps SET body=:body WHERE id=:id",
                id=call["step_id"],
                body=canonical({"accepted": True, "kind": "memory_extraction", "result": result}),
            )
            cp, _ = self.service.checkpoint(conn, context["review_id"])
            event = store.event(
                conn,
                context["review_id"],
                context["input_id"],
                context["job_id"],
                "memory_extraction_accepted",
                {
                    "extraction_id": intent["id"],
                    "call_id": call_id,
                    "postprocessing_ids": json.loads(
                        self.service.experiences.intent(conn, context["review_id"], intent["id"])[
                            "body"
                        ]
                    )["postprocessing_ids"],
                },
                call_id=call_id,
            )
            receipt = {
                "acceptance_id": accepted_id,
                "input_id": context["input_id"],
                "checkpoint_id": cp["id"],
                "checkpoint_sequence": cp["sequence"],
                "extraction_id": intent["id"],
                "event_seq": event["event_seq"],
            }
            store.execute(
                conn,
                (
                    "INSERT INTO planning_acceptances (id,review_id,"
                    "input_id,call_id,result_hash,receipt) VALUES "
                    "(:id,:review,:input,:call,:hash,:receipt)"
                ),
                id=accepted_id,
                review=context["review_id"],
                input=context["input_id"],
                call=call_id,
                hash=result_hash,
                receipt=canonical(receipt),
            )
            store.execute(
                conn,
                ("UPDATE contract_review_jobs SET status='completed',finished_at=:at WHERE id=:id"),
                id=context["job_id"],
                at=now(),
            )
            planning = self.service.require(conn, context["review_id"])
            store.execute(
                conn,
                (
                    "UPDATE contract_reviews SET status=:status,"
                    "version=version+1 WHERE id=:id AND "
                    "active_job_id=:job"
                ),
                id=context["review_id"],
                job=context["job_id"],
                status=planning["phase"],
            )
            self.ledger.settle_time(conn, job, time.monotonic() - context["started_monotonic"])
        self.worker.wake_event.set()
        return receipt

    def run(self):
        context = self.context
        context["started_monotonic"] = time.monotonic()
        try:
            with self.store.transaction() as conn:
                self.ledger.fence(conn, context)
                intent = self.service.experiences.intent(
                    conn, context["review_id"], context["intent_id"]
                )
                body = json.loads(intent["body"])
                self.service.experiences.update(conn, intent["id"], body, "running")
                unknown = self.store.row(
                    conn,
                    (
                        "SELECT c.id FROM contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id WHERE "
                        "j.review_id=:review AND j.input_id=:input AND "
                        "c.status='UNKNOWN' LIMIT 1"
                    ),
                    review=context["review_id"],
                    input=context["input_id"],
                )
                if unknown:
                    raise ReviewError("CALL_RESULT_UNKNOWN", "同输入原调用仍未知，不另派提炼。")
                binding = self.service.experiences.call_binding(conn, intent)
                original = (
                    self.store.row(
                        conn,
                        (
                            "SELECT `id`,`job_id`,`step_id`,"
                            "`physical_retry_no`,`status`,`body`,`version` "
                            "FROM contract_review_calls WHERE id=:id"
                        ),
                        id=binding["call_id"],
                    )
                    if binding
                    else None
                )
            if original:
                if original["status"] != "response_recorded":
                    raise ReviewError(
                        "EXTRACTION_RESULT_UNAVAILABLE", "原提炼已派发，无可接受响应，不盲重派。"
                    )
                call_id, result = original["id"], json.loads(original["body"])["result"]
            else:
                call_id, result = self.worker.model_call(
                    context, "extraction", body["model_data"], []
                )
                self.capture(call_id, result)
            try:
                value = ExtractionResult.model_validate(strict_json(result["content"])).model_dump()
            except ValueError as error:
                raise ReviewError(
                    "EXTRACTION_SCHEMA_INVALID", "提炼响应不符合冻结候选schema。", 422
                ) from error
            self.accept(call_id, result, value)
        except ReviewError as error:
            self.service.inputs.fail_original(
                self.ledger, context, error.code, time.monotonic() - context["started_monotonic"]
            )
