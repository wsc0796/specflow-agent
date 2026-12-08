"""A rolled-back summary acceptance keeps its captured response for explicit resume."""

import json
import sqlite3

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait
from test_s3 import s3_create
from test_semantic_summary import SummaryAdapter
from test_summary_recovery import PROFILE

from specflow.contract_review.common import canonical


@pytest.mark.parametrize(
    "database_message,expected_code",
    [
        ("database is locked", "DATABASE_BUSY"),
        ("disk I/O error", "DEPENDENCY_UNAVAILABLE"),
    ],
)
def test_summary_accept_commit_fault_preserves_original_response_and_resumes_once(
    app_client, fixed_git, database_message, expected_code
):
    adapter = SummaryAdapter()
    with app_client(adapter, **{**PROFILE, "model_timeout_seconds": 5.0}) as (client, app):
        domain = app.state.contract_reviews.planning
        triggered = []

        def fail_exact_summary_accept_commit(conn):
            if triggered:
                return
            # Real writes have occurred in the real acceptance transaction;
            # raising at SQLAlchemy's COMMIT boundary exercises ReviewStore's
            # OperationalError translation and rollback, not a fake accept.
            row = conn.exec_driver_sql(
                "SELECT g.id,c.id AS call_id FROM planning_governance_records g "
                "JOIN contract_review_calls c ON c.id=json_extract(g.body,'$.call_id') "
                "WHERE g.kind='summary' AND g.status='completed' AND c.status='accepted'"
            ).first()
            if row:
                triggered.append({"summary_id": row[0], "call_id": row[1]})
                raise OperationalError("COMMIT", {}, sqlite3.OperationalError(database_message))

        event.listen(domain.store.database.engine, "commit", fail_exact_summary_accept_commit)
        try:
            accepted, _ = s3_create(client, fixed_git)
            key = accepted["planning_id"]
            blocked = wait(client, key, ("blocked_runtime",))
            assert blocked["error_code"] == expected_code, canonical(blocked)
            assert len(triggered) == 1
            with domain.store.read() as conn:
                original = domain.store.row(
                    conn,
                    "SELECT status,body FROM contract_review_calls WHERE id=:id",
                    id=triggered[0]["call_id"],
                )
                assert original["status"] == "response_recorded"
                assert json.loads(original["body"])["acceptance"] is None
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_acceptances WHERE call_id=?",
                        (triggered[0]["call_id"],),
                    ).scalar_one()
                    == 0
                )
            current = get(client, key)
            resumed = client.post(
                f"/api/v1/planning-requests/{key}/resume",
                json={
                    "expected_input_id": current["input_id"],
                    "expected_control_version": current["control_version"],
                    "reason": "只接受已capture的原摘要，提交故障已解除。",
                },
                headers={"Idempotency-Key": "resume-captured-summary"},
            )
            assert resumed.status_code == 202, resumed.text
            final = wait(client, key, ("waiting_user", "blocked_runtime"))
            assert final["phase"] == "waiting_user", canonical(final)
            assert final["input_id"] == accepted["input_id"]
            summary = client.get(
                f"/api/v1/planning-requests/{key}/summaries/{triggered[0]['summary_id']}"
            ).json()
            assert (
                summary["status"] == "completed" and summary["call_id"] == triggered[0]["call_id"]
            )
            with domain.store.read() as conn:
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM contract_review_steps WHERE role='summary'"
                    ).scalar_one()
                    == 1
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_acceptances WHERE call_id=?",
                        (summary["call_id"],),
                    ).scalar_one()
                    == 1
                )
        finally:
            event.remove(domain.store.database.engine, "commit", fail_exact_summary_accept_commit)
