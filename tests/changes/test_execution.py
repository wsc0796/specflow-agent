"""Real files/child processes, interrupted actions and immutable delivery evidence."""

import io
import json
import zipfile
from pathlib import Path

import pytest
from test_proposals import approved, proposal_request

from specflow.changes import execution
from specflow.changes.protocol import (
    ApprovalRequest,
    ExecutionRequest,
    ReconcileRequest,
    ValidationProfile,
)
from specflow.contract_review.common import ReviewError


def enqueue(changes, *, edits=None):
    service, _ = changes
    if edits is None:
        proposal, approval = approved(changes)
    else:
        _, proposal = service.propose(
            "review", "contract_report", proposal_request(edits=edits), "proposal"
        )
        _, approval = service.approve(
            "review",
            "contract_report",
            proposal["proposal_id"],
            ApprovalRequest(
                expected_version=proposal["version"],
                proposal_hash=proposal["proposal_hash"],
                decision="approve",
                execute_validation=True,
                actor_label="fixture",
                reason="Exact changes",
            ),
            "approval",
        )
    request = ExecutionRequest(
        expected_version=approval["version"],
        proposal_id=proposal["proposal_id"],
        approval_id=approval["approval_id"],
    )
    receipt = service.execute("review", "contract_report", request, "execute")
    with service.store.transaction() as conn:
        context = service.claim_in_tx(conn, "boot")
    assert context["execution_id"] == receipt[1]["execution_id"]
    return context, proposal, approval, request, receipt


def test_real_child_validation_and_sealed_complete_copy_leave_original_unchanged(changes):
    service, repository = changes
    context, _, _, _, _ = enqueue(
        changes,
        edits=[
            {"action": "replace", "source_id": "source-doc", "new_text": "# Approved after\n"},
            {
                "action": "create",
                "path": "examples/public.json",
                "role": "example",
                "new_text": '{"value": 1}\n',
            },
        ],
    )
    original = {
        path.relative_to(repository).as_posix(): path.read_bytes()
        for path in repository.rglob("*")
        if path.is_file()
    }
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "completed", view
    assert view["validation_result"] == "PASS", view
    assert view["validation"]["process_started"] and view["validation"]["process_id"] > 0
    assert view["validation"]["os_sandbox"] is False
    assert view["process_tree_quiesced"] and view["artifact_id"]
    assert len(view["files"]) == 2
    data, artifact = service.artifact(view["artifact_id"])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read("delivery/docs/guide.md") == b"# Approved after\n"
        assert archive.read("delivery/examples/public.json") == b'{"value": 1}\n'
        assert archive.read("delivery/src/app.py") == original["src/app.py"]
        assert (
            json.loads(archive.read("SPECFlow-RECEIPT.json"))["manifest_hash"]
            == artifact["manifest_hash"]
        )
    assert {
        path.relative_to(repository).as_posix(): path.read_bytes()
        for path in repository.rglob("*")
        if path.is_file()
    } == original
    with service.store.read() as conn:
        runtime = service.store.row(conn, "SELECT * FROM contract_review_runtime WHERE id=1")
        assert runtime["slot_execution_instance_id"] is None


def test_same_key_replays_one_execution_different_key_does_not_repeat(changes):
    service, _ = changes
    context, proposal, approval, request, receipt = enqueue(changes)
    assert service.execute("review", "contract_report", request, "execute") == receipt
    request.expected_version = 4
    with pytest.raises(ReviewError) as caught:
        service.execute("review", "contract_report", request, "another-key")
    assert caught.value.code == "CHANGE_ALREADY_EXECUTED"
    with service.store.read() as conn:
        assert service.store.row(conn, "SELECT count(*) AS n FROM change_executions")["n"] == 1
        assert service.store.row(conn, "SELECT count(*) AS n FROM change_operations")["n"] == 0
    service.process(context)


def test_revoke_between_actions_prevents_second_file(changes, monkeypatch):
    service, _ = changes
    context, proposal, _, _, _ = enqueue(
        changes,
        edits=[
            {"action": "replace", "source_id": "source-doc", "new_text": "# First\n"},
            {"action": "replace", "source_id": "source-doc2", "new_text": "# Second\n"},
        ],
    )
    finish = service.finish_operation
    revoked = False

    def finish_and_revoke(ctx, operation_id, result):
        nonlocal revoked
        finish(ctx, operation_id, result)
        if result.get("status") == "applied" and not revoked:
            revoked = True
            service.approve(
                "review",
                "contract_report",
                proposal["proposal_id"],
                ApprovalRequest(
                    expected_version=4,
                    proposal_hash=proposal["proposal_hash"],
                    decision="revoke",
                    actor_label="fixture",
                    reason="Stop after first linearized action",
                ),
                "revoke",
            )

    monkeypatch.setattr(service, "finish_operation", finish_and_revoke)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "failed" and view["error_code"] == "CHANGE_APPROVAL_REVOKED"
    delivery = Path(service.configuration.execution_root) / context["execution_id"] / "delivery"
    assert (delivery / "docs/guide.md").read_bytes() == b"# First\n"
    assert (delivery / "docs/other.md").read_bytes() == b"# Untouched\n"
    assert view["validation_result"] == "NOT_RUN" and not view["artifact_id"]


def test_replace_then_persistence_failure_unknown_retains_slot_reconcile_never_reapplies(
    changes, monkeypatch
):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    finish = service.finish_operation

    def fail_after_replace(ctx, operation_id, result):
        if result.get("status") == "applied":
            raise ReviewError("EVIDENCE_PERSISTENCE_FAILED", "Controlled persistence fault")
        return finish(ctx, operation_id, result)

    monkeypatch.setattr(service, "finish_operation", fail_after_replace)
    service.process(context)
    before = service.get_execution("review", "contract_report", context["execution_id"])
    assert before["status"] == "unknown" and before["active_operation_id"]
    assert before["files"] == [] and before["validation_result"] == "NOT_RUN"
    with service.store.transaction() as conn:
        assert service.claim_in_tx(conn, "boot") is None
        assert (
            service.store.row(
                conn,
                "SELECT slot_execution_instance_id AS id FROM contract_review_runtime WHERE id=1",
            )["id"]
            == context["execution_id"]
        )
    monkeypatch.setattr(
        execution, "apply_edit", lambda *args: pytest.fail("reconcile reapplied an edit")
    )
    receipt = service.reconcile(
        "review",
        "contract_report",
        context["execution_id"],
        ReconcileRequest(
            expected_version=before["version"],
            reason="Inspect only existing bytes",
        ),
        "reconcile",
    )
    assert receipt[1]["status"] == "unknown" and receipt[1]["reconciliation"]["result"] == "after"
    after = service.get_execution("review", "contract_report", context["execution_id"])
    assert len(after["operations"]) == len(before["operations"])
    assert not after["artifact_id"]


def test_new_boot_fences_old_writer_without_claiming_process_tree_stopped(changes):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    operation, proposal = service.authorize(context, "prepare")
    delivery = execution.prepare(service, context["execution_id"], proposal)
    service.finish_operation(context, operation, {"prepared": True})
    operation, _ = service.authorize(context, "validate")
    with service.store.transaction() as conn:
        service.store.execute(
            conn, "UPDATE contract_review_runtime SET owner_boot_id='new-boot' WHERE id=1"
        )
        service.recover_in_tx(conn, "new-boot")
    with pytest.raises(ReviewError) as caught:
        service.finish_operation(
            context, operation, {"result": "PASS", "process_tree_quiesced": True}
        )
    assert caught.value.code == "STALE_EXECUTION"
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown" and view["db_owner_terminated"]
    assert not view["process_tree_quiesced"]
    assert delivery.is_dir()
    with service.store.transaction() as conn:
        assert service.claim_in_tx(conn, "new-boot") is None


def test_zero_exit_with_extra_mutation_never_seals(changes, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    run = execution.run_validation

    def validate_then_mutate(delivery, *args, **kwargs):
        result = run(delivery, *args, **kwargs)
        assert result["exit_code"] == 0
        (delivery / "foreign.md").write_text("unapproved", encoding="utf-8")
        return result

    monkeypatch.setattr(execution, "run_validation", validate_then_mutate)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown" and view["error_code"] == "CHANGE_UNEXPECTED_CONTENT"
    assert not view["artifact_id"]


def test_external_argv_without_os_isolation_is_not_run(changes):
    service, repository = changes
    service.configuration.validation_profiles["documents"] = ValidationProfile(
        profile_id="documents",
        kind="external",
        argv=("never-execute-this",),
        network_policy="os_denied",
        filesystem_policy="os_read_only",
        process_policy="os_process_tree",
    )
    context, _, _, _, _ = enqueue(changes)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "completed"
    assert view["validation_result"] == "NOT_RUN" and not view["artifact_id"]
    assert view["validation"]["reason"] == "OS_ISOLATION_UNAVAILABLE"
    assert view["validation"]["process_started"] is False
    assert (repository / "docs/guide.md").read_bytes() == b"# Before\n"
