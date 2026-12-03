"""Original cumulative account, full baseline integrity and real validation failure."""

import json
from pathlib import Path

import pytest
from test_execution import enqueue
from test_proposals import approved

from specflow.changes import execution
from specflow.changes.protocol import ChangeConfiguration, ExecutionRequest, ReconcileRequest
from specflow.contract_review.common import ReviewError, canonical


def test_shared_account_reserves_once_charges_actions_and_settles_actual_elapsed(changes):
    service, _ = changes
    context, _, _, request, receipt = enqueue(changes)
    with service.store.read() as conn:
        before = service.account_in_tx(conn, "review")
    assert before["execution_seconds_reserved"] == 60
    assert before["execution_seconds_charged"] == 0 and before["tool_actions"] == 0
    assert service.execute("review", "contract_report", request, "execute") == receipt
    with service.store.read() as conn:
        assert service.account_in_tx(conn, "review") == before
    service.process(context)
    with service.store.read() as conn:
        after = service.account_in_tx(conn, "review")
    assert after["execution_seconds_reserved"] == 0
    assert after["execution_seconds_charged"] > 0
    assert after["tool_actions"] == 4  # prepare, one apply, validation, sealing


def test_unknown_keeps_original_account_reservation(changes, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    finish = service.finish_operation

    def interrupted(ctx, operation_id, result):
        if result.get("status") == "applied":
            raise ReviewError("EVIDENCE_PERSISTENCE_FAILED", "Controlled fault")
        return finish(ctx, operation_id, result)

    monkeypatch.setattr(service, "finish_operation", interrupted)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown" and view["time_settled"] is False
    with service.store.read() as conn:
        before = service.account_in_tx(conn, "review")
    assert before["execution_seconds_reserved"] == 60 and before["tool_actions"] == 2
    service.configuration.enabled = False  # historical read-only reconciliation stays available
    service.reconcile(
        "review",
        "contract_report",
        context["execution_id"],
        ReconcileRequest(
            expected_version=view["version"],
            reason="Read existing bytes only",
        ),
        "inspect",
    )
    with service.store.read() as conn:
        assert service.account_in_tx(conn, "review") == before


def test_exhausted_original_account_refuses_new_execution_without_replacement_account(changes):
    service, _ = changes
    proposal, approval = approved(changes)
    with service.store.transaction() as conn:
        account = service.account_in_tx(conn, "review")
        account["execution_seconds_reserved"] = 900
        service.save_account_in_tx(conn, "review", account)
    with pytest.raises(ReviewError) as caught:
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
    assert caught.value.code == "CHANGE_BUDGET_EXHAUSTED"
    with service.store.read() as conn:
        assert service.account_in_tx(conn, "review")["execution_seconds_reserved"] == 900
        assert service.store.row(conn, "SELECT count(*) AS n FROM change_executions")["n"] == 0


def test_tampered_local_baseline_cannot_hide_foreign_delivery_change(changes, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    run = execution.run_validation

    def mutate_both_baseline_and_delivery(delivery, *args, **kwargs):
        result = run(delivery, *args, **kwargs)
        (delivery / "foreign.md").write_text("unapproved", encoding="utf-8")
        baseline_path = delivery.parent / "baseline.json"
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        baseline["foreign.md"] = execution.digest(b"unapproved")
        baseline_path.write_text(canonical(baseline), encoding="utf-8")
        return result

    monkeypatch.setattr(execution, "run_validation", mutate_both_baseline_and_delivery)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown" and view["artifact_id"] is None
    assert view["error_code"] == "CHANGE_UNEXPECTED_CONTENT"


def test_real_json_syntax_validation_failure_finishes_without_seal(changes):
    service, _ = changes
    context, _, _, _, _ = enqueue(
        changes,
        edits=[
            {
                "action": "create",
                "path": "examples/invalid.json",
                "role": "example",
                "new_text": "{bad json",
            }
        ],
    )
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "completed" and view["validation_result"] == "FAIL"
    assert view["validation"]["process_started"] and view["validation"]["exit_code"] == 1
    assert view["process_tree_quiesced"] and view["artifact_id"] is None


def test_host_json_registration_accepts_arrays_without_relaxing_http_requests(tmp_path):
    config = ChangeConfiguration.model_validate(
        {
            "enabled": True,
            "execution_root": str(tmp_path),
            "allowed_profile_ids": ["write"],
            "validation_profiles": {
                "documents": {
                    "profile_id": "documents",
                    "argv": [],
                    "environment_allowlist": ["SystemRoot"],
                }
            },
        }
    )
    assert config.allowed_profile_ids == ("write",)
    assert config.validation_profiles["documents"].argv == ()


def test_changed_sealed_file_refuses_download(changes):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    delivery = Path(service.configuration.execution_root) / context["execution_id"] / "delivery"
    (delivery / "docs/guide.md").write_text("changed after sealing", encoding="utf-8")
    with pytest.raises(ReviewError) as caught:
        service.artifact(view["artifact_id"])
    assert caught.value.code == "CHANGE_ARTIFACT_CHANGED"


def test_actual_validation_child_owner_loss_keeps_unknown_and_rejects_late_result(
    changes, monkeypatch
):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    run = execution.run_validation
    observed = {}

    def lose_owner_with_live_child(
        delivery, output, profile, expected, changed, before_start, **kwargs
    ):
        def handover(pid):
            # Popen has started the real reader; it waits for the stdin manifest
            # until this callback returns. No second child is dispatched.
            before_start(pid)
            observed["pid"] = pid
            with service.store.transaction() as conn:
                service.store.execute(
                    conn, "UPDATE contract_review_runtime SET owner_boot_id='next-boot' WHERE id=1"
                )
                service.recover_in_tx(conn, "next-boot")

        result = run(delivery, output, profile, expected, changed, handover, **kwargs)
        observed["physical_result"] = result
        return result

    monkeypatch.setattr(execution, "run_validation", lose_owner_with_live_child)
    with pytest.raises(ReviewError) as caught:
        service.process(context)
    assert caught.value.code == "STALE_EXECUTION"
    assert observed["physical_result"]["process_id"] == observed["pid"] > 0
    assert observed["physical_result"]["process_tree_quiesced"]
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown" and view["db_owner_terminated"]
    assert not view["process_tree_quiesced"] and view["validation"] is None
    assert view["process_id"] == observed["pid"] and view["artifact_id"] is None
    with service.store.transaction() as conn:
        assert service.claim_in_tx(conn, "next-boot") is None
        assert service.account_in_tx(conn, "review")["execution_seconds_reserved"] == 60


def test_corrupted_unchanged_cached_blob_cannot_become_new_baseline(changes):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    raw = b"foreign cached source"
    with service.store.transaction() as conn:
        service.store.execute(
            conn,
            "UPDATE contract_review_source_blobs SET raw_bytes=:raw,body_hash=:hash "
            "WHERE id='source-code'",
            raw=raw,
            hash=execution.digest(raw),
        )
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown" and view["error_code"] == "CHANGE_BASELINE_CHANGED"
    assert not view["files"] and not view["artifact_id"]
