"""Original summary response recovery on actual worker timeouts and late cleanup."""

import json
import threading
import time

from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait
from test_s3 import s3_create
from test_semantic_summary import SummaryAdapter

from specflow.contract_review.common import canonical
from specflow.planning.governance_protocol import GOVERNANCE_VERSION


class SlowSummary(SummaryAdapter):
    def __init__(self):
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()
        self.summary_dispatches = 0

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") == "summary":
            self.summary_dispatches += 1
            self.entered.set()
            assert self.release.wait(8)
        return super().complete(payload)


PROFILE = {
    "engine_version": "planning-engine.s3",
    "governance_version": GOVERNANCE_VERSION,
    "governance": {"summary_trigger_fraction": 0.1},
    "model_timeout_seconds": 0.12,
}


def wait_original_recorded(domain, review_id):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        with domain.store.read() as conn:
            row = domain.store.row(
                conn,
                "SELECT c.id,c.status,c.body,c.step_id FROM contract_review_calls c "
                "JOIN contract_review_steps s ON s.id=c.step_id "
                "JOIN contract_review_jobs j ON j.id=c.job_id "
                "WHERE j.review_id=:review AND s.role='summary'",
                review=review_id,
            )
        if row and row["status"] == "response_recorded":
            return dict(row)
        time.sleep(0.02)
    raise AssertionError("Original summary did not reach response_recorded")


def test_timeout_then_late_original_summary_resumes_once_without_redispatch(app_client, fixed_git):
    adapter = SlowSummary()
    with app_client(adapter, **PROFILE) as (client, app):
        try:
            accepted, _ = s3_create(client, fixed_git)
            key = accepted["planning_id"]
            assert adapter.entered.wait(5)
            blocked = wait(client, key, ("blocked_runtime",))
            assert blocked["error_code"] == "CALL_RESULT_UNKNOWN"
            adapter.release.set()
            original = wait_original_recorded(app.state.contract_reviews.planning, key)
            current = get(client, key)
            resumed = client.post(
                f"/api/v1/planning-requests/{key}/resume",
                json={
                    "expected_input_id": current["input_id"],
                    "expected_control_version": current["control_version"],
                    "reason": "仅接受已收尾原摘要响应。",
                },
                headers={"Idempotency-Key": "resume-summary"},
            )
            assert resumed.status_code == 202, resumed.text
            final = wait(client, key, ("waiting_user", "blocked_runtime", "failed"))
            assert final["phase"] == "waiting_user", canonical(final)
            assert final["input_id"] == accepted["input_id"]
            summary = client.get(f"/api/v1/planning-requests/{key}/summaries").json()["items"][0]
            assert summary["status"] == "completed" and summary["call_id"] == original["id"]
            assert adapter.summary_dispatches == 1
        finally:
            adapter.release.set()


def test_waiting_summary_readmodel_has_authoritative_call_step_and_remote_unknown(
    app_client, fixed_git, monkeypatch
):
    from specflow.contract_review.worker import ReviewWorker

    original_io = ReviewWorker.perform_io
    target_waits = []

    def summary_wait(worker, context, call_id, instance_id, operation, timeout, **kwargs):
        with worker.service.store.read() as conn:
            role = worker.service.store.row(
                conn,
                "SELECT s.role FROM contract_review_calls c JOIN contract_review_steps s "
                "ON s.id=c.step_id WHERE c.id=:call",
                call=call_id,
            )["role"]
        if role == "summary":
            timeout = min(timeout, 0.12)
            target_waits.append(timeout)
        return original_io(worker, context, call_id, instance_id, operation, timeout, **kwargs)

    monkeypatch.setattr(ReviewWorker, "perform_io", summary_wait)
    adapter = SlowSummary()
    normal_profile = {
        key: value for key, value in PROFILE.items() if key != "model_timeout_seconds"
    }
    with app_client(adapter, **normal_profile) as (client, app):
        try:
            accepted, _ = s3_create(client, fixed_git)
            key = accepted["planning_id"]
            assert adapter.entered.wait(5)
            wait(client, key, ("blocked_runtime",))
            assert target_waits == [0.12]
            summary = client.get(f"/api/v1/planning-requests/{key}/summaries").json()["items"][0]
            background = client.get(f"/api/v1/planning-requests/{key}/background-jobs").json()[
                "items"
            ]
            assert summary.get("call_id") and summary.get("step_id"), summary
            assert summary["status"] == "waiting_result"
            assert summary["call_remote_outcome"] == "unknown"
            assert summary["local_io_state"] == "unconfirmed"
            step = next(item for item in background if item["purpose"] == "summary")
            assert step["call_id"] == summary["call_id"] and step["step_id"] == summary["step_id"]
            assert step["call_remote_outcome"] == "unknown"
        finally:
            adapter.release.set()


def test_late_summary_after_new_input_is_only_history(app_client, fixed_git):
    adapter = SlowSummary()
    with app_client(adapter, **PROFILE) as (client, app):
        try:
            accepted, _ = s3_create(client, fixed_git)
            key = accepted["planning_id"]
            assert adapter.entered.wait(5)
            current = wait(client, key, ("blocked_runtime",))
            changed = client.post(
                f"/api/v1/planning-requests/{key}/revisions",
                json={
                    "expected_input_id": current["input_id"],
                    "expected_control_version": current["control_version"],
                    "request": "新的调查要求，政策仍待确认。",
                    "reason": "显式改需求。",
                },
                headers={"Idempotency-Key": "new-input"},
            )
            assert changed.status_code == 202, changed.text
            adapter.release.set()
            final = wait(client, key, ("waiting_user",))
            assert final["input_id"] == changed.json()["input_id"] != accepted["input_id"]
            items = client.get(f"/api/v1/planning-requests/{key}/summaries").json()["items"]
            old = next(item for item in items if item["origin_input"] == accepted["input_id"])
            assert old["applicability"] == "stale" and old["status"] != "completed"
            with app.state.contract_reviews.store.read() as conn:
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_acceptances WHERE call_id=?",
                        (old["call_id"],),
                    ).scalar_one()
                    == 0
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT status FROM contract_review_calls WHERE id=?", (old["call_id"],)
                    ).scalar_one()
                    == "response_recorded"
                )
        finally:
            adapter.release.set()


def test_rejected_summary_content_is_not_recovered_or_blindly_redispatched(app_client, fixed_git):
    adapter = SummaryAdapter(invalid_coverage=True)
    with app_client(adapter, **PROFILE) as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        key = accepted["planning_id"]
        current = wait(client, key, ("blocked_runtime",))
        assert current["error_code"] == "SUMMARY_COVERAGE_INVALID"
        resumed = client.post(
            f"/api/v1/planning-requests/{key}/resume",
            json={
                "expected_input_id": current["input_id"],
                "expected_control_version": current["control_version"],
                "reason": "核对被拒摘要状态。",
            },
            headers={"Idempotency-Key": "reject-no-redispatch"},
        )
        assert resumed.status_code == 202, resumed.text
        final = wait(client, key, ("blocked_runtime",))
        assert final["error_code"] == "SUMMARY_INVALID"
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_steps WHERE role='summary'"
                ).scalar_one()
                == 1
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT c.status FROM contract_review_calls c "
                    "JOIN contract_review_steps s ON s.id=c.step_id WHERE s.role='summary'"
                ).scalar_one()
                == "rejected"
            )
