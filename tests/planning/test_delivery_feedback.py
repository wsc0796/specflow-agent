"""Real delivery rejections remain bounded and inform an explicit continuation."""

import json

import pytest
from test_s2 import Adapter, command, create, get, wait
from test_s2 import app_client as app_client
from test_s2 import fixed_git as fixed_git


class DeliveryAdapter(Adapter):
    def __init__(self, *, schema_first=False):
        super().__init__()
        self.schema_first = schema_first
        self.continue_delivery = False

    def action(self, data):
        if not data["observations"]:
            return super().action(data)
        if not data["todos"]:
            return self.wrap("record_progress", todos=[self.todo("verify_source")])
        if self.continue_delivery and data["ready_todo_ids"]:
            return self.wrap(
                "record_progress",
                todos=[{**item, "status": "done"} for item in data["todos"]],
                conclusions=[
                    {
                        "id": "checked",
                        "statement": "已核对固定源码。",
                        "evidence_refs": self.refs(data),
                    }
                ],
            )
        result = self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))
        if self.schema_first and data["protocol_feedback"] is None:
            result["type"] = "json_object"
        return result


def blocked_request(client, fixed_git, adapter):
    accepted, _ = create(client, fixed_git)
    state = wait(client, accepted["planning_id"], ("blocked_runtime",))
    assert state["reason"] == "PLAN_NOT_READY"
    assert state["current_plan_id"] is None
    assert state["ready_todo_ids"] == ["verify_source"]
    return accepted["planning_id"], state


def test_schema_then_readiness_rejection_stops_and_explicit_resume_informs_first_wire(
    app_client, fixed_git
):
    adapter = DeliveryAdapter(schema_first=True)
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        identifier, before = blocked_request(client, fixed_git, adapter)
        # read, progress, malformed plan, structurally corrected but still unready plan.
        assert len(adapter.requests) == 4
        assert adapter.requests[-1]["protocol_feedback"] == "ACTION_SCHEMA_INVALID"
        assert adapter.requests[-1]["schema_feedback"]["issues"] == [
            {"loc": ["propose_plan", "type"], "type": "extra_forbidden"}
        ]
        adapter.continue_delivery = True
        adapter.schema_first = False
        resumed = command(
            client,
            identifier,
            "resume",
            {
                "expected_input_id": before["input_id"],
                "expected_control_version": before["control_version"],
                "reason": "在原检查点完成有证据的调查后再交方案复核。",
            },
            "explicit-delivery-resume",
        )
        assert resumed.status_code == 202, resumed.text
        after = wait(client, identifier, ("delivered",))
        first = adapter.requests[4]
        assert first["input_id"] == before["input_id"] == after["input_id"]
        assert first["checkpoint_sequence"] == before["checkpoint_sequence"]
        assert first["protocol_feedback"]["code"] == "PLAN_NOT_READY"
        assert first["protocol_feedback"]["pending_todo_ids"] == ["verify_source"]
        assert first["protocol_feedback"]["source_call_id"]
        assert adapter.requests[5]["protocol_feedback"] is None
        assert adapter.requests[6]["protocol_feedback"] is None
        assert len(adapter.requests) == 7  # progress, candidate, one mandatory Reviewer.
        plan = client.get(f"/api/v1/planning-requests/{identifier}/plan").json()
        assert plan["status"] == "complete" and plan["job_finished"]
        with app.state.contract_reviews.store.read() as conn:
            reviews = list(conn.exec_driver_sql("SELECT body FROM planning_reviews"))
            assert len(reviews) == 1
            assert json.loads(reviews[0][0])["outcome"] == "accept"


def test_readiness_feedback_identifies_pending_work_in_the_existing_single_correction(
    app_client, fixed_git
):
    class CorrectOnFeedback(DeliveryAdapter):
        def action(self, data):
            if isinstance(data.get("protocol_feedback"), dict):
                self.continue_delivery = True
            return super().action(data)

    adapter = CorrectOnFeedback()
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, fixed_git)
        state = wait(client, accepted["planning_id"], ("delivered",))
        assert state["current_plan_id"]
        assert adapter.requests[3]["protocol_feedback"]["pending_todo_ids"] == ["verify_source"]
        assert adapter.requests[4]["protocol_feedback"] is None
        assert len(adapter.requests) == 6


@pytest.mark.parametrize("explicit_resume", [False, True])
def test_partial_feedback_preserves_remaining_scope_and_blocking_question_gaps(
    app_client, fixed_git, explicit_resume
):
    class Partial(Adapter):
        fixed = False

        def action(self, data):
            if not data["observations"]:
                return super().action(data)
            if not data["questions"]:
                return self.wrap(
                    "ask_questions",
                    questions=[
                        {
                            "id": "policy",
                            "prompt": "是否补齐已有用户？",
                            "consequences": "决定尚未授权的范围。",
                            "reason": "保留用户取舍。",
                            "options": ["补齐", "不补齐"],
                        }
                    ],
                    todos=[self.todo("independent")],
                )
            if data["published_plan_id"]:
                return self.wrap(
                    "record_progress",
                    todos=[{**item, "status": "done"} for item in data["todos"]],
                    conclusions=[
                        {
                            "id": "checked",
                            "statement": "独立源码已核对。",
                            "evidence_refs": self.refs(data),
                        }
                    ],
                )
            if isinstance(data["protocol_feedback"], dict):
                self.fixed = True
            plan = self.plan(data, {"policy"})
            if not self.fixed:
                plan.update(blockers=[], remaining_scope=[])
            result = self.wrap("propose_plan", delivery="partial", plan=plan)
            if explicit_resume and not self.fixed and data["protocol_feedback"] is None:
                result["type"] = "json_object"
            return result

    adapter = Partial()
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, fixed_git)
        identifier = accepted["planning_id"]
        if explicit_resume:
            before = wait(client, identifier, ("blocked_runtime",))
            assert len(adapter.requests) == 4 and before["reason"] == "PLAN_NOT_READY"
            adapter.fixed = True
            response = command(
                client,
                identifier,
                "resume",
                {
                    "expected_input_id": before["input_id"],
                    "expected_control_version": before["control_version"],
                    "reason": "仅补齐部分方案的剩余范围与关键问题。",
                },
                "partial-explicit-resume",
            )
            assert response.status_code == 202, response.text
        final = wait(client, identifier, ("waiting_user",))
        feedback = adapter.requests[4 if explicit_resume else 3]["protocol_feedback"]
        assert feedback["code"] == "PLAN_NOT_READY" and feedback["delivery"] == "partial"
        assert feedback["missing_remaining_scope"] is True
        assert feedback["uncovered_blocking_question_ids"] == ["policy"]
        assert "remaining_scope" in feedback["guidance"]
        plan = client.get(f"/api/v1/planning-requests/{identifier}/plan").json()
        # Publication preceded the last independent progress update; its envelope stays immutable.
        assert plan["status"] == "partial" and not plan["job_finished"]
        assert plan["payload"]["blockers"] == ["policy"]
        assert plan["payload"]["remaining_scope"]
        assert final["unresolved_question_ids"] == ["policy"]
        assert plan["review_receipt_id"] is None
        assert len(adapter.requests) == (6 if explicit_resume else 5)


@pytest.mark.parametrize(
    "boundary", ["task", "input", "checkpoint", "reviewer", "unknown", "infrastructure"]
)
def test_resume_feedback_excludes_unrelated_or_unsettled_failures(app_client, fixed_git, boundary):
    from specflow.planning.workflow import resumed_delivery_feedback

    adapter = DeliveryAdapter(schema_first=True)
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        identifier, state = blocked_request(client, fixed_git, adapter)
        domain = app.state.contract_reviews.planning
        context = {"review_id": identifier, "input_id": state["input_id"], "job_id": "next-job"}
        with domain.store.transaction() as conn:
            cp, checkpoint = domain.checkpoint(conn, identifier)
            assert resumed_delivery_feedback(domain, conn, context, cp["sequence"], checkpoint)
            if boundary in ("task", "input"):
                context["review_id" if boundary == "task" else "input_id"] = "unrelated"
            elif boundary == "checkpoint":
                cp = {**dict(cp), "sequence": cp["sequence"] + 1}
            else:
                call = domain.store.row(
                    conn,
                    "SELECT c.* FROM contract_review_calls c JOIN contract_review_steps s "
                    "ON s.id=c.step_id WHERE c.job_id=:job ORDER BY s.step_seq DESC LIMIT 1",
                    job=state["job_id"],
                )
                body = json.loads(call["body"])
                if boundary == "reviewer":
                    body["projection"]["role"] = "review"
                elif boundary == "unknown":
                    body["remote_outcome"] = "unknown"
                else:
                    domain.store.execute(
                        conn,
                        "UPDATE contract_review_jobs SET error_code='DATABASE_BUSY' WHERE id=:id",
                        id=state["job_id"],
                    )
                domain.store.execute(
                    conn,
                    "UPDATE contract_review_calls SET body=:body WHERE id=:id",
                    id=call["id"],
                    body=json.dumps(body),
                )
            assert (
                resumed_delivery_feedback(domain, conn, context, cp["sequence"], checkpoint) is None
            )
        assert get(client, identifier)["phase"] == "blocked_runtime"
