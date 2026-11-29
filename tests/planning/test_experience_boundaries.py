"""Negative boundaries for automatic experience on the real shared worker and ledger."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_automatic_experience import ExperienceAdapter, await_entries, human_approve
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait
from test_s3 import s3_create

from specflow.contract_review.common import canonical
from specflow.planning.governance_protocol import GOVERNANCE_VERSION

GOV = {"engine_version": "planning-engine.s3", "governance_version": GOVERNANCE_VERSION}


def extraction_state(client, key, statuses):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        result = client.get(f"/api/v1/planning-requests/{key}/memory-extractions")
        assert result.status_code == 200, result.text
        rows = result.json()["items"]
        if rows and rows[0]["status"] in statuses:
            return rows[0]
        time.sleep(0.02)
    raise AssertionError(canonical(rows))


class ForbiddenExtraction(ExperienceAdapter):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") != "extraction":
            return super().complete(payload)
        if self.mode == "action":
            return {
                "content": canonical(
                    {
                        "schema_version": "planning.s2.v1",
                        "action": "read_tool",
                        "arguments": {"tool": "read_file", "path": "settings.ts"},
                    }
                ),
                "usage": {"input_tokens": 2, "output_tokens": 3},
            }
        value = super().complete(payload)
        body = json.loads(value["content"])
        body["memory_proposals"][0]["origin_refs"] = [
            {"kind": "plan_review", "receipt_id": "foreign-plan"}
        ]
        return {**value, "content": canonical(body)}


@pytest.mark.parametrize(
    "mode,code",
    [("action", "EXTRACTION_SCHEMA_INVALID"), ("origin", "KNOWLEDGE_PROVENANCE_INVALID")],
)
def test_extraction_cannot_dispatch_actions_or_forge_origins_and_keeps_published_plan(
    app_client, fixed_git, mode, code
):
    with app_client(ForbiddenExtraction(mode), **GOV) as (client, app):
        accepted, body = s3_create(client, fixed_git)
        first = wait(client, accepted["planning_id"], ("delivered",))
        extraction = extraction_state(client, accepted["planning_id"], ("failed",))
        assert extraction["blocked_reason"] == code
        final = get(client, accepted["planning_id"])
        assert (
            final["phase"] == "delivered" and final["current_plan_id"] == first["current_plan_id"]
        )
        assert final["budget"]["tool_actions"] == 1
        assert client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"] == []
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT status FROM contract_review_calls WHERE id=?", (extraction["call_id"],)
                ).scalar_one()
                == "rejected"
            )


class SlowExtraction(ExperienceAdapter):
    def __init__(self):
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") == "extraction":
            self.entered.set()
            assert self.release.wait(8)
        return super().complete(payload)


def test_unknown_extraction_preserves_plan_and_resumes_exact_late_response_once(
    app_client, fixed_git, monkeypatch
):
    from specflow.contract_review.worker import ReviewWorker

    original_io = ReviewWorker.perform_io
    target_waits = []

    def extraction_wait(worker, context, call_id, instance_id, operation, timeout, **kwargs):
        with worker.service.store.read() as conn:
            role = worker.service.store.row(
                conn,
                "SELECT s.role FROM contract_review_calls c JOIN contract_review_steps s "
                "ON s.id=c.step_id WHERE c.id=:call",
                call=call_id,
            )["role"]
        if role == "extraction":
            timeout = min(timeout, 0.2)
            target_waits.append(timeout)
        return original_io(worker, context, call_id, instance_id, operation, timeout, **kwargs)

    monkeypatch.setattr(ReviewWorker, "perform_io", extraction_wait)
    adapter = SlowExtraction()
    # Normal preparation calls use the shared fixture's normal wait. Only the
    # deliberately blocked extraction retains the original physical 0.2s wait.
    with app_client(adapter, **GOV) as (client, app):
        try:
            accepted, body = s3_create(client, fixed_git)
            assert adapter.entered.wait(5)
            extraction = extraction_state(client, accepted["planning_id"], ("waiting_result",))
            assert target_waits == [0.2]
            assert extraction["call_remote_outcome"] == "unknown"
            task = get(client, accepted["planning_id"])
            plan_id = task["current_plan_id"]
            assert task["phase"] == "delivered" and plan_id
            command = {
                "expected_input_id": task["input_id"],
                "expected_control_version": task["control_version"],
                "reason": "仅接受已收尾原提炼。",
            }
            premature = client.post(
                f"/api/v1/planning-requests/{accepted['planning_id']}/resume",
                json=command,
                headers={"Idempotency-Key": "still-unknown"},
            )
            assert (
                premature.status_code == 409
                and premature.json()["error"]["code"] == "CALL_RESULT_UNKNOWN"
            )
            adapter.release.set()
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                view = client.get(
                    f"/api/v1/planning-requests/{accepted['planning_id']}/memory-extractions/{extraction['extraction_id']}"
                ).json()
                if view["call_status"] == "response_recorded":
                    break
                time.sleep(0.02)
            resumed = client.post(
                f"/api/v1/planning-requests/{accepted['planning_id']}/resume",
                json=command,
                headers={"Idempotency-Key": "accept-late-extraction"},
            )
            assert resumed.status_code == 202, resumed.text
            assert (
                await_entries(client, body["project_id"], 1)[0]["review_status"] == "pending_review"
            )
            final = get(client, accepted["planning_id"])
            assert final["current_plan_id"] == plan_id and final["phase"] == "delivered"
            with app.state.contract_reviews.store.read() as conn:
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM contract_review_steps WHERE role='extraction'"
                    ).scalar_one()
                    == 1
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_acceptances WHERE call_id=?",
                        (extraction["call_id"],),
                    ).scalar_one()
                    == 1
                )
        finally:
            adapter.release.set()


def test_concurrent_same_correction_key_has_one_receipt_intent_and_successor(app_client, fixed_git):
    with app_client(ExperienceAdapter(), **GOV) as (client, app):
        accepted, body = s3_create(client, fixed_git)
        wait(client, accepted["planning_id"], ("delivered",))
        old = await_entries(client, body["project_id"], 1)[0]
        assert (
            human_approve(client, body["project_id"], old, "approve-before-correction").status_code
            == 201
        )
        task = get(client, accepted["planning_id"])
        command = {
            "expected_revision": old["revision"],
            "candidate_hash": old["candidate_hash"],
            "context_input_id": task["input_id"],
            "control_version": task["control_version"],
            "correction_text": "保留约束后再按来源核查。",
            "source_receipts": task["source_receipts"],
        }
        route = f"/api/v1/projects/{body['project_id']}/knowledge/{old['id']}/revisions"

        def submit():
            return client.post(
                route, json=command, headers={"Idempotency-Key": "same-correction-command"}
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = [
                future.result() for future in [executor.submit(submit), executor.submit(submit)]
            ]
        assert [response.status_code for response in responses] == [202, 202]
        assert responses[0].json() == responses[1].json()
        assert len(await_entries(client, body["project_id"], 2)) == 2
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM planning_governance_records "
                    "WHERE kind='knowledge_revision'"
                ).scalar_one()
                == 1
            )


class ExhaustBeforeExtraction(ExperienceAdapter):
    def __init__(self):
        super().__init__()
        self.main_calls = 0

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") != "extraction":
            self.main_calls += 1
        return super().complete(payload)

    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        if self.main_calls < 35:
            return self.wrap(
                "record_progress",
                conclusions=[
                    {
                        "id": f"bounded-{self.main_calls}",
                        "statement": "受控调查步骤，仍未实施。",
                        "evidence_refs": self.refs(data),
                    }
                ],
            )
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


def test_extraction_after_real_36_calls_is_blocked_without_37th_dispatch_or_new_grant(
    app_client, fixed_git
):
    adapter = ExhaustBeforeExtraction()
    with app_client(adapter, **{**GOV, "governance": {"semantic_compression": False}}) as (
        client,
        app,
    ):
        accepted, _ = s3_create(client, fixed_git)
        key = accepted["planning_id"]
        for attempt in range(3):
            task = wait(client, key, ("blocked_runtime", "delivered"))
            if task["phase"] == "delivered":
                break
            assert attempt < 2 and task["error_code"] == "BUDGET_EXHAUSTED"
            response = client.post(
                f"/api/v1/planning-requests/{key}/resume",
                json={
                    "expected_input_id": task["input_id"],
                    "expected_control_version": task["control_version"],
                    "reason": "显式同输入继续，累计预算保持。",
                },
                headers={"Idempotency-Key": f"bounded-resume-{attempt}"},
            )
            assert response.status_code == 202, response.text
        assert task["phase"] == "delivered"
        extraction = extraction_state(client, key, ("blocked",))
        assert extraction["blocked_reason"] == "REVIEW_BUDGET_EXHAUSTED" and not extraction.get(
            "call_id"
        )
        assert adapter.main_calls == 36
        final = get(client, key)
        assert final["budget"]["model_calls"] == final["budget"]["grant"]["model_calls"] == 36
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_steps WHERE role='extraction'"
                ).scalar_one()
                == 0
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_budget_accounts"
                ).scalar_one()
                == 1
            )
