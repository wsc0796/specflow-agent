"""Requirement revisions bind Q16 actions and Reviewer receipts to their own input."""

import json
import os
import threading
from pathlib import Path

from test_applicability_gate import activities, approve_guard, create_reuse
from test_experience_source_control import (
    PROFILE,
    REQUEST,
    REQUIRED_STEPS,
    UNSUPPORTED_STEP,
    SourceControlAdapter,
    records,
)
from test_governance_runtime import seed
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import command, get, wait

V1 = REQUEST + " 本期不要" + UNSUPPORTED_STEP
V2 = REQUEST + " 本期明确要求：" + UNSUPPORTED_STEP + "该动作仅依据本期需求，不采用旧经验。"
V3 = REQUEST + " 撤回上一版按钮改名授权；本期不要" + UNSUPPORTED_STEP


class RequirementRevisionAdapter(SourceControlAdapter):
    def action(self, data):
        pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
        if pending:
            return self.wrap(
                "record_progress",
                dispositions=[
                    {
                        "item_id": item["item_id"],
                        "outcome": "cancelled"
                        if item["kind"] == "work_item"
                        and item["source_id"] == "display-copy"
                        and data["request"] != V2
                        else "kept",
                        "reason": "按当前input显式需求复核；撤回改名不取消两项权限工作。",
                    }
                    for item in pending
                ],
            )
        value = super().action(data)
        for use in value.get("memory_uses", []):
            use.update(outcome="rejected", reason="旧经验不采用；有效动作仅由当前input需求决定。")
        return value


def export(tmp_path, name, value):
    root = Path(os.environ.get("SPECFLOW_R8_HISTORY_EVIDENCE", tmp_path))
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=sorted), encoding="utf-8"
    )


def revise(client, key, request, name):
    current = get(client, key)
    response = command(
        client,
        key,
        "revisions",
        {
            "expected_input_id": current["input_id"],
            "expected_control_version": current["control_version"],
            "request": request,
            "reason": "R8同任务当前需求版本调整",
        },
        name,
    )
    assert response.status_code == 202, response.text
    return response.json()


def formal(client, key, expected_input):
    state = wait(client, key, ("delivered", "blocked_runtime", "failed"))
    assert state["phase"] == "delivered", state
    response = client.get(f"/api/v1/planning-requests/{key}/plan")
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["planning_id"] == key and plan["input_id"] == expected_input
    assert plan["status"] == "complete" and plan["payload"]["work_items"]
    assert set(REQUIRED_STEPS) <= set(plan["payload"]["steps"])
    markdown = client.get(f"/api/v1/planning-requests/{key}/plan?format=markdown")
    assert markdown.status_code == 200
    return plan, markdown.text


def test_same_q16_task_revises_authorization_and_preserves_each_formal_history(
    app_client, fixed_git, tmp_path
):
    adapter = RequirementRevisionAdapter()
    with app_client(adapter, **PROFILE) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        body["request"] = V1
        created = create_reuse(client, body, activities("investigate"), "r8-history-v1")
        key = created["planning_id"]
        plans, markdowns = [], []
        try:
            first, markdown = formal(client, key, created["input_id"])
            plans.append(first)
            markdowns.append(markdown)
            assert UNSUPPORTED_STEP not in first["payload"]["steps"]
            second_input = revise(client, key, V2, "r8-history-v2")
            second, markdown = formal(client, key, second_input["input_id"])
            plans.append(second)
            markdowns.append(markdown)
            assert UNSUPPORTED_STEP in second["payload"]["steps"]
            third_input = revise(client, key, V3, "r8-history-v3")
            third, markdown = formal(client, key, third_input["input_id"])
            plans.append(third)
            markdowns.append(markdown)
            assert UNSUPPORTED_STEP not in third["payload"]["steps"]
            assert len({plan["input_id"] for plan in plans}) == 3
            assert len({plan["review_receipt_id"] for plan in plans}) == 3
            history = client.get(f"/api/v1/planning-requests/{key}/plans").json()["items"]
            assert [item["applicability"] for item in history] == [
                "historical",
                "historical",
                "current",
            ]
            for plan in plans:
                old = client.get(f"/api/v1/planning-requests/{key}/plans/{plan['plan_id']}")
                assert old.status_code == 200 and old.json() == plan
            domain = app.state.contract_reviews.planning
            with domain.store.read() as conn:
                receipts = [
                    dict(row)
                    for row in conn.exec_driver_sql(
                        "SELECT r.id,c.input_id,r.candidate_id,r.body FROM planning_reviews r "
                        "JOIN planning_candidates c ON c.id=r.candidate_id WHERE c.review_id=?",
                        (key,),
                    ).mappings()
                ]
            by_id = {receipt["id"]: receipt for receipt in receipts}
            assert all(
                json.loads(receipt["body"])["input_id"] == receipt["input_id"]
                for receipt in receipts
            )
            assert all(
                by_id[plan["review_receipt_id"]]["input_id"] == plan["input_id"] for plan in plans
            )
            assert by_id[first["review_receipt_id"]]["input_id"] != third["input_id"]
            events = records(domain, key)
            assert not [event for event in events["events"] if event["event_type"] == "adopted"]
        finally:
            export(
                tmp_path,
                "requirement-history.json",
                {
                    "created": created,
                    "requests": [V1, V2, V3],
                    "plans": plans,
                    "markdowns": markdowns,
                    "drafts": adapter.drafts,
                    "records": records(app.state.contract_reviews.planning, key),
                },
            )


def test_old_q16_reviewer_accept_cannot_publish_after_current_authorization_withdrawal(
    app_client, fixed_git, tmp_path
):
    adapter = RequirementRevisionAdapter()
    entered, release = threading.Event(), threading.Event()
    blocked_review = []

    def hold_first_task_review(data):
        if adapter.entry and "candidate_plan" in data and not blocked_review:
            blocked_review.append(data)
            entered.set()
            assert release.wait(10), "revision test did not release old Reviewer"

    adapter.before_response = hold_first_task_review
    with app_client(adapter, **PROFILE) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        body["request"] = V2
        created = create_reuse(client, body, activities("investigate"), "r8-inflight-allowed")
        key = created["planning_id"]
        final = None
        reviews = []
        try:
            assert entered.wait(8), "old authorized candidate never reached Reviewer"
            changed = revise(client, key, V3, "r8-inflight-withdraw")
            assert changed["input_id"] != created["input_id"]
            assert client.get(f"/api/v1/planning-requests/{key}/plan").status_code == 404
            release.set()
            final, _ = formal(client, key, changed["input_id"])
            assert UNSUPPORTED_STEP in blocked_review[0]["candidate_plan"]["steps"]
            assert UNSUPPORTED_STEP not in final["payload"]["steps"]
            with app.state.contract_reviews.planning.store.read() as conn:
                reviews = [
                    dict(row)
                    for row in conn.exec_driver_sql(
                        "SELECT c.id,c.status,c.body,j.input_id FROM contract_review_calls c "
                        "JOIN contract_review_steps s ON s.id=c.step_id "
                        "JOIN contract_review_jobs j ON j.id=c.job_id "
                        "WHERE j.review_id=? AND s.role='review' ORDER BY c.rowid",
                        (key,),
                    ).mappings()
                ]
                accepted = [
                    dict(row)
                    for row in conn.exec_driver_sql(
                        "SELECT r.id,c.input_id,r.candidate_id FROM planning_reviews r "
                        "JOIN planning_candidates c ON c.id=r.candidate_id WHERE c.review_id=?",
                        (key,),
                    ).mappings()
                ]
            old = [row for row in reviews if row["input_id"] == created["input_id"]]
            assert len(old) == 1 and old[0]["status"] == "response_recorded"
            assert json.loads(old[0]["body"])["acceptance"] is None
            assert len(accepted) == 1 and accepted[0]["input_id"] == changed["input_id"]
            assert final["review_receipt_id"] == accepted[0]["id"]
        finally:
            release.set()
            export(
                tmp_path,
                "requirement-late-review.json",
                {
                    "created": created,
                    "blocked_review": blocked_review,
                    "final": final,
                    "review_calls": reviews,
                    "records": records(app.state.contract_reviews.planning, key),
                },
            )
