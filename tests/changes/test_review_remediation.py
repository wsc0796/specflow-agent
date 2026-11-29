"""Independent counterexamples for the seven W phase-review findings."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_execution import enqueue
from test_proposals import approved, proposal_request

from specflow.changes import execution
from specflow.changes.protocol import (
    ApprovalRequest,
    ExecutionRequest,
    ReconcileRequest,
    ReportProposalRequest,
)
from specflow.contract_review.common import ReviewError, canonical


def test_canonical_edit_op_and_legacy_alias_normalize_and_empty_is_rejected():
    canonical_body = proposal_request().model_dump()
    edit = canonical_body["candidate"]["edits"][0]
    edit["op"] = edit.pop("action", edit.get("op"))
    parsed = ReportProposalRequest.model_validate(canonical_body)
    assert parsed.model_dump() == proposal_request().model_dump()
    with pytest.raises(ValidationError):
        ReportProposalRequest.model_validate(
            {
                **canonical_body,
                "candidate": {
                    **canonical_body["candidate"],
                    "edits": [{**edit, "action": "replace"}],
                },
            }
        )
    for operation in ("replace", "create"):
        empty = {"op": operation, "new_text": ""}
        empty.update(
            {"source_id": "source-doc"}
            if operation == "replace"
            else {"path": "docs/new.md", "role": "documentation"}
        )
        with pytest.raises(ValidationError):
            ReportProposalRequest.model_validate(
                {**canonical_body, "candidate": {**canonical_body["candidate"], "edits": [empty]}}
            )


def test_absolute_approval_expiry_and_replay_survive_expiration(changes, monkeypatch):
    service, _ = changes
    _, proposal = service.propose("review", "contract_report", proposal_request(), "propose")
    expiry = datetime.now(UTC) + timedelta(hours=1)
    body = ApprovalRequest(
        expected_version=2,
        operation="approve",
        proposal_hash=proposal["proposal_hash"],
        reason="Exact expiry",
        actor_label="reviewer",
        execute_validation=True,
        expires_at=expiry.isoformat().replace("+00:00", "Z"),
    )
    first = service.approve("review", "contract_report", proposal["proposal_id"], body, "approve")
    assert first[1]["expires_at"] == body.expires_at
    with service.store.transaction() as conn:
        raw = json.loads(
            service.store.row(
                conn, "SELECT body FROM change_approvals WHERE id=:id", id=first[1]["approval_id"]
            )["body"]
        )
        raw["expires_at"] = "2000-01-01T00:00:00Z"
        service.store.execute(
            conn,
            "UPDATE change_approvals SET body=:body WHERE id=:id",
            body=canonical(raw),
            id=first[1]["approval_id"],
        )
    assert (
        service.approve("review", "contract_report", proposal["proposal_id"], body, "approve")
        == first
    )
    with pytest.raises(ReviewError) as caught:
        service.execute(
            "review",
            "contract_report",
            ExecutionRequest(
                expected_version=3,
                proposal_id=proposal["proposal_id"],
                approval_id=first[1]["approval_id"],
            ),
            "execute",
        )
    assert caught.value.code == "CHANGE_APPROVAL_EXPIRED"


@pytest.mark.parametrize(
    "extra",
    [
        {"execute_validation": False},
        {"execute_validation": True},
        {"valid_for_seconds": 10},
        {"expires_at": "2026-11-12T10:00:00Z"},
    ],
)
def test_revoke_has_no_validation_or_expiry_fields(extra):
    with pytest.raises(ValidationError):
        ApprovalRequest(
            expected_version=1,
            operation="revoke",
            proposal_hash="a" * 64,
            reason="Revoke",
            actor_label="reviewer",
            **extra,
        )


def test_final_integrity_failure_is_fail_even_when_command_exit_zero(changes, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    run = execution.run_validation

    def mutate_after_command(delivery, *args, **kwargs):
        result = run(delivery, *args, **kwargs)
        assert result["result"] == "PASS"
        (delivery / "unapproved.md").write_text("foreign", encoding="utf-8")
        return result

    monkeypatch.setattr(execution, "run_validation", mutate_after_command)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["validation"]["result"] == "PASS"  # historical command evidence stays honest
    assert view["validation_result"] == "FAIL"
    assert view["artifact_id"] is None


def make_unknown(service, context):
    with service.store.transaction() as conn:
        row, body, _ = service.fence_in_tx(conn, context)
        body.update(db_owner_terminated=True, status="unknown")
        service._save_execution(conn, row["id"], body)


def test_reconcile_scan_does_not_hold_writer_lock_and_rechecks_cas(changes, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    make_unknown(service, context)
    entered, release, written = threading.Event(), threading.Event(), threading.Event()

    def scan(*args):
        entered.set()
        assert release.wait(3)
        return {"result": "unknown", "reason": "controlled scan"}

    monkeypatch.setattr(execution, "inspect_delivery", scan)

    def writer():
        with service.store.transaction() as conn:
            service.store.execute(
                conn, "UPDATE contract_reviews SET version=version+1 WHERE id='review'"
            )
        written.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        reconciled = pool.submit(
            service.reconcile,
            "review",
            "contract_report",
            context["execution_id"],
            ReconcileRequest(expected_version=4, reason="Inspect"),
            "reconcile",
        )
        assert entered.wait(2)
        writing = pool.submit(writer)
        wrote_during_scan = written.wait(1)
        release.set()
        writing.result(timeout=3)
        assert wrote_during_scan, "full file scan held BEGIN IMMEDIATE and blocked another write"
        with pytest.raises(ReviewError) as caught:
            reconciled.result(timeout=3)
        assert caught.value.code == "INPUT_VERSION_CONFLICT"


def test_tiny_cumulative_storage_budget_rejects_before_any_directory(changes):
    service, _ = changes
    proposal, approval = approved(changes)
    # model_copy permits this pre-implementation counterexample without pretending
    # the configuration field already exists in the old schema.
    service.configuration = service.configuration.model_copy(update={"storage_capacity_bytes": 1})
    try:
        service.execute(
            "review",
            "contract_report",
            ExecutionRequest(
                expected_version=3,
                proposal_id=proposal["proposal_id"],
                approval_id=approval["approval_id"],
            ),
            "execute",
        )
    except ReviewError as error:
        assert error.code == "CHANGE_STORAGE_CAPACITY_EXCEEDED"
    else:
        pytest.fail(
            "execution was accepted without reserving bounded cumulative copy/output capacity"
        )
    assert not Path(service.configuration.execution_root).exists()


def test_operation_and_recovery_events_are_atomic_identified_and_deduplicated(changes):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    operation, _ = service.authorize(context, "prepare")
    service.finish_operation(context, operation, {"prepared": True})
    with service.store.transaction() as conn:
        service.store.execute(
            conn, "UPDATE contract_review_runtime SET owner_boot_id='new' WHERE id=1"
        )
        service.recover_in_tx(conn, "new")
        service.recover_in_tx(conn, "new")
    with service.store.read() as conn:
        events = (
            service.store.execute(
                conn,
                "SELECT event_type,payload,job_id FROM contract_review_events ORDER BY event_seq",
            )
            .mappings()
            .all()
        )
    relevant = [
        item
        for item in events
        if item["event_type"]
        in ("change_operation_authorized", "change_operation_completed", "change_execution_unknown")
    ]
    assert [item["event_type"] for item in relevant] == [
        "change_operation_authorized",
        "change_operation_completed",
        "change_execution_unknown",
    ]
    assert all(item["job_id"] is None for item in relevant)
    assert all(
        json.loads(item["payload"])["execution_id"] == context["execution_id"] for item in relevant
    )
    assert [json.loads(item["payload"])["operation_id"] for item in relevant[:2]] == [
        operation,
        operation,
    ]


def test_uncached_prepare_deadline_stops_second_git_dispatch(changes, monkeypatch):
    service, _ = changes
    raw = b"uncached frozen bytes"
    oid = __import__("hashlib").sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    with service.store.transaction() as conn:
        manifest = json.loads(
            service.store.row(
                conn, "SELECT manifest FROM contract_review_snapshots WHERE id='snapshot'"
            )["manifest"]
        )
        for index in range(2):
            manifest["files"].append(
                {
                    "source_id": f"uncached-{index}",
                    "path": f"assets/{index}.txt",
                    "oid": oid,
                    "bytes": len(raw),
                    "mode": "100644",
                }
            )
        service.store.execute(
            conn,
            "UPDATE contract_review_snapshots SET manifest=:body WHERE id='snapshot'",
            body=canonical(manifest),
        )
    context, _, _, _, _ = enqueue(changes)
    dispatched = []

    class ControlledObjects:
        def __init__(self, *args, **kwargs):
            self.before_dispatch = kwargs.get("before_dispatch")

        def git(self, arguments, cap, **kwargs):
            if self.before_dispatch:
                self.before_dispatch()
            dispatched.append(arguments)
            if len(dispatched) == 1:
                with service.store.transaction() as conn:
                    body = json.loads(
                        service.store.row(
                            conn,
                            "SELECT body FROM change_executions WHERE id=:id",
                            id=context["execution_id"],
                        )["body"]
                    )
                    body["started_at"] = "2000-01-01T00:00:00Z"
                    service.store.execute(
                        conn,
                        "UPDATE change_executions SET body=:body WHERE id=:id",
                        id=context["execution_id"],
                        body=canonical(body),
                    )
            return raw

    monkeypatch.setattr("specflow.planning.sources.GitObjects", ControlledObjects)
    service.process(context)
    assert len(dispatched) == 1, "second uncached Git command dispatched after the write deadline"
