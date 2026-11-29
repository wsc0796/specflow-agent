"""Resumed W review: actual Git/HTTP/files and injected transaction failures."""

import copy
import io
import json
import subprocess
import sys
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_execution import enqueue
from test_proposals import approved, proposal_request

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.changes import execution, validation
from specflow.changes import service as service_module
from specflow.changes.protocol import ApprovalRequest, ExecutionRequest, ReconcileRequest
from specflow.contract_review.common import ReviewError, canonical, digest


def client_for(changes, tmp_path):
    service, _ = changes
    return TestClient(
        create_app(
            str(service.store.database.engine.url),
            tmp_path / "artifacts",
            ApiSecurity(api_key="local-write-test", allowed_repository_roots=(str(tmp_path),)),
            contract_review_profiles={},
            change_configuration=service.configuration,
        ),
        headers={"X-API-Key": "local-write-test"},
    )


def test_real_uncached_git_processes_fence_each_dispatch_and_bound_wait(changes, monkeypatch):
    service, repository = changes
    subprocess.run(["git", "init", "-q", str(repository)], check=True, capture_output=True)
    raw = b"actual uncached object"
    oid = (
        subprocess.run(
            ["git", "-C", str(repository), "hash-object", "-w", "--stdin"],
            input=raw,
            check=True,
            capture_output=True,
        )
        .stdout.decode()
        .strip()
    )
    with service.store.transaction() as conn:
        manifest = json.loads(
            service.store.row(
                conn, "SELECT manifest FROM contract_review_snapshots WHERE id='snapshot'"
            )["manifest"]
        )
        manifest["files"].extend(
            {
                "source_id": f"uncached-{index}",
                "path": f"assets/{index}.txt",
                "oid": oid,
                "bytes": len(raw),
                "mode": "100644",
            }
            for index in range(2)
        )
        service.store.execute(
            conn,
            "UPDATE contract_review_snapshots SET manifest=:body WHERE id='snapshot'",
            body=canonical(manifest),
        )
    context, _, _, _, _ = enqueue(changes)
    with service.store.transaction() as conn:
        body = json.loads(
            service.store.row(
                conn, "SELECT body FROM change_executions WHERE id=:id", id=context["execution_id"]
            )["body"]
        )
        body.update(execution_seconds_reserved=2, started_at=datetime.now(UTC).isoformat())
        service._save_execution(conn, context["execution_id"], body)
    real_popen = subprocess.Popen
    dispatched, waits = [], []

    def observed_popen(argv, **kwargs):
        process = real_popen(argv, **kwargs)
        if argv[0] != "git":
            return process
        dispatched.append(argv)
        real_wait = process.wait
        expired = False

        def wait(timeout=None):
            nonlocal expired
            if timeout is not None:
                waits.append(timeout)
            result = real_wait(timeout=timeout)
            if "cat-file" in argv and not expired:
                expired = True
                with service.store.transaction() as conn:
                    value = json.loads(
                        service.store.row(
                            conn,
                            "SELECT body FROM change_executions WHERE id=:id",
                            id=context["execution_id"],
                        )["body"]
                    )
                    value["started_at"] = "2000-01-01T00:00:00Z"
                    service._save_execution(conn, context["execution_id"], value)
            return result

        process.wait = wait
        return process

    monkeypatch.setattr(subprocess, "Popen", observed_popen)
    service.process(context)
    assert len(dispatched) == 3  # two metadata processes, exactly one uncached blob
    assert sum("cat-file" in argv for argv in dispatched) == 1
    assert len(waits) == 3 and all(0 < timeout <= 2 for timeout in waits)
    assert not Path(service.configuration.execution_root).exists()
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown" and view["error_code"] == "CHANGE_BUDGET_EXHAUSTED"


def test_capacity_replay_retained_bytes_and_cumulative_rejection(changes):
    service, _ = changes
    context, _, _, request, receipt = enqueue(changes)
    with service.store.read() as conn:
        initial = service.storage_budget().availability(conn)
    assert initial["reserved_bytes"] > 0
    assert service.execute("review", "contract_report", request, "execute") == receipt
    with service.store.read() as conn:
        assert service.storage_budget().availability(conn) == initial
    service.process(context)
    observed = execution.owned_bytes(service, context["execution_id"])
    with service.store.read() as conn:
        retained = service.storage_budget().availability(conn)
    assert retained["reserved_bytes"] == 0 and retained["used_bytes"] == observed > 0
    assert observed <= initial["reserved_bytes"]
    version = service.get_execution("review", "contract_report", context["execution_id"])["version"]
    _, proposal = service.propose("review", "contract_report", proposal_request(version), "next")
    _, approval = service.approve(
        "review",
        "contract_report",
        proposal["proposal_id"],
        ApprovalRequest(
            expected_version=proposal["version"],
            operation="approve",
            proposal_hash=proposal["proposal_hash"],
            execute_validation=True,
            reason="Next exact",
            actor_label="reviewer",
        ),
        "next-approval",
    )
    with service.store.read() as conn:
        value = service._proposal(conn, "review", "contract_report", proposal["proposal_id"])
        needed = service.storage_upper_in_tx(conn, value)
    service.configuration.storage_capacity_bytes = observed + needed - 1
    with pytest.raises(ReviewError) as caught:
        service.execute(
            "review",
            "contract_report",
            ExecutionRequest(
                expected_version=approval["version"],
                proposal_id=proposal["proposal_id"],
                approval_id=approval["approval_id"],
            ),
            "next-execute",
        )
    assert caught.value.code == "CHANGE_STORAGE_CAPACITY_EXCEEDED"
    with service.store.read() as conn:
        assert service.storage_budget().availability(conn)["used_bytes"] == observed
        assert service.store.row(conn, "SELECT count(*) AS n FROM change_executions")["n"] == 1
    assert len(list(Path(service.configuration.execution_root).iterdir())) == 1


def test_unknown_reconcile_keeps_capacity_and_restart_does_not_reserve_again(changes, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    finish = service.finish_operation

    def interrupt(ctx, operation_id, result):
        if result.get("status") == "applied":
            raise OSError("controlled lost result")
        return finish(ctx, operation_id, result)

    monkeypatch.setattr(service, "finish_operation", interrupt)
    with service.store.read() as conn:
        before = service.storage_budget().availability(conn)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["status"] == "unknown"
    service.reconcile(
        "review",
        "contract_report",
        context["execution_id"],
        ReconcileRequest(expected_version=view["version"], reason="Only inspect"),
        "inspect",
    )
    with service.store.transaction() as conn:
        service.store.execute(
            conn, "UPDATE contract_review_runtime SET owner_boot_id='new-boot' WHERE id=1"
        )
        service.recover_in_tx(conn, "new-boot")
        assert service.claim_in_tx(conn, "new-boot") is None
        assert service.storage_budget().availability(conn) == before


@pytest.mark.parametrize("stage", ["authorize", "complete", "recover"])
def test_event_failure_rolls_back_operation_and_recovery_state(changes, monkeypatch, stage):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    operation = None
    if stage != "authorize":
        operation, _ = service.authorize(context, "prepare")
    with service.store.read() as conn:
        before = service.get_execution("review", "contract_report", context["execution_id"])
        account = service.account_in_tx(conn, "review")
        event_count = service.store.row(conn, "SELECT count(*) AS n FROM contract_review_events")[
            "n"
        ]
    actual_event = service.store.event
    event_type = {
        "authorize": "change_operation_authorized",
        "complete": "change_operation_completed",
        "recover": "change_execution_unknown",
    }[stage]

    def fault(conn, review, input_id, job, kind, *args, **kwargs):
        if kind == event_type:
            raise OSError("controlled event persistence failure")
        return actual_event(conn, review, input_id, job, kind, *args, **kwargs)

    monkeypatch.setattr(service.store, "event", fault)

    def action():
        if stage == "authorize":
            service.authorize(context, "prepare")
        elif stage == "complete":
            service.finish_operation(context, operation, {"prepared": True})
        else:
            with service.store.transaction() as conn:
                service.store.execute(
                    conn, "UPDATE contract_review_runtime SET owner_boot_id='new' WHERE id=1"
                )
                service.recover_in_tx(conn, "new")

    with pytest.raises(OSError, match="event persistence"):
        action()
    assert service.get_execution("review", "contract_report", context["execution_id"]) == before
    with service.store.read() as conn:
        assert service.account_in_tx(conn, "review") == account
        assert (
            service.store.row(conn, "SELECT count(*) AS n FROM contract_review_events")["n"]
            == event_count
        )
    monkeypatch.setattr(service.store, "event", actual_event)
    action()
    if stage == "recover":
        with service.store.transaction() as conn:
            service.recover_in_tx(conn, "new")
    with service.store.read() as conn:
        assert (
            service.store.row(
                conn,
                "SELECT count(*) AS n FROM contract_review_events WHERE event_type=:kind",
                kind=event_type,
            )["n"]
            == 1
        )


def test_http_canonical_create_alias_fingerprint_and_expired_success_replay(
    changes, tmp_path, monkeypatch
):
    route = "/api/v1/contract-reviews/review/change-proposals"
    instant = datetime.now(UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant

    monkeypatch.setattr(service_module, "datetime", Clock)
    with client_for(changes, tmp_path) as client:
        request = proposal_request(
            edits=[
                {
                    "op": "create",
                    "path": "examples/new.json",
                    "role": "example",
                    "new_text": '{"ok":true}\n',
                }
            ]
        ).model_dump()
        first = client.post(route, json=request, headers={"Idempotency-Key": "canonical"})
        assert first.status_code == 201, first.text
        legacy = copy.deepcopy(request)
        edit = legacy["candidate"]["edits"][0]
        edit["action"] = edit.pop("op")
        assert (
            client.post(route, json=legacy, headers={"Idempotency-Key": "canonical"}).json()
            == first.json()
        )
        both = copy.deepcopy(request)
        both["candidate"]["edits"][0]["action"] = "create"
        assert client.post(route, json=both, headers={"Idempotency-Key": "bad"}).status_code == 422
        scope = {"parent_kind": "review", "parent_id": "review"}
        lookup = client.app.state.changes.lookup_receipt("write.propose", scope, "canonical")
        assert lookup["payload_fingerprint"] == digest(request)
        approval_route = route + "/" + first.json()["proposal_id"] + "/approvals"
        approval = {
            "expected_version": first.json()["version"],
            "operation": "approve",
            "proposal_hash": first.json()["proposal_hash"],
            "reason": "Exact",
            "actor_label": "local",
            "execute_validation": True,
            "expires_at": (instant + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        }
        accepted = client.post(
            approval_route, json=approval, headers={"Idempotency-Key": "approval"}
        )
        assert accepted.status_code == 201, accepted.text
        instant += timedelta(hours=2)
        client.app.state.changes.configuration.enabled = False
        assert (
            client.post(
                approval_route, json=approval, headers={"Idempotency-Key": "approval"}
            ).json()
            == accepted.json()
        )
        client.app.state.changes.configuration.enabled = True
        refused = client.post(
            "/api/v1/contract-reviews/review/change-executions",
            json={
                "expected_version": accepted.json()["version"],
                "proposal_id": first.json()["proposal_id"],
                "approval_id": accepted.json()["approval_id"],
            },
            headers={"Idempotency-Key": "execute"},
        )
        assert (
            refused.status_code == 409
            and refused.json()["error"]["code"] == "CHANGE_APPROVAL_EXPIRED"
        )


@pytest.mark.parametrize(
    "expiry", ["2026-11-12T10:00:00", "2026-11-12T10:00:00+00:00", "2026-02-30T10:00:00Z"]
)
def test_http_rejects_noncanonical_expiry(changes, tmp_path, expiry):
    proposal, _ = approved(changes)
    with client_for(changes, tmp_path) as client:
        response = client.post(
            "/api/v1/contract-reviews/review/change-proposals/"
            + proposal["proposal_id"]
            + "/approvals",
            json={
                "expected_version": 3,
                "operation": "approve",
                "proposal_hash": proposal["proposal_hash"],
                "execute_validation": True,
                "expires_at": expiry,
                "reason": "Exact",
                "actor_label": "local",
            },
            headers={"Idempotency-Key": "bad-expiry"},
        )
        assert response.status_code == 422


def test_http_final_integrity_failure_preserves_history_without_download(
    changes, tmp_path, monkeypatch
):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    run = execution.run_validation

    def changed(delivery, *args, **kwargs):
        result = run(delivery, *args, **kwargs)
        (delivery / "foreign.md").write_text("outside approval", encoding="utf-8")
        return result

    monkeypatch.setattr(execution, "run_validation", changed)
    service.process(context)
    with client_for(changes, tmp_path) as client:
        response = client.get(
            "/api/v1/contract-reviews/review/change-executions/" + context["execution_id"]
        )
        assert response.status_code == 200
        body = response.json()
        assert body["validation"]["result"] == "PASS" and body["validation"]["exit_code"] == 0
        assert body["validation_result"] == "FAIL" and body["artifact_id"] is None


def test_http_real_seal_download_contains_approved_copy_and_receipt(changes, tmp_path):
    service, repository = changes
    context, _, _, _, _ = enqueue(changes)
    service.process(context)
    with client_for(changes, tmp_path) as client:
        body = client.get(
            "/api/v1/contract-reviews/review/change-executions/" + context["execution_id"]
        ).json()
        result = client.get("/api/v1/change-artifacts/" + body["artifact_id"])
        assert result.status_code == 200 and result.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
            assert archive.read("delivery/docs/guide.md") == b"# After\n"
            assert json.loads(archive.read("SPECFlow-RECEIPT.json"))["validation_result"] == "PASS"
    assert (repository / "docs/guide.md").read_bytes() == b"# Before\n"


def test_validation_output_limit_is_enforced_before_disk_write(changes, tmp_path, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    real = subprocess.Popen

    # This controlled substitution attacks transport only; production continues
    # to allow solely the frozen trusted reader, not arbitrary host argv.
    def noisy(argv, **kwargs):
        return real(
            [
                sys.executable,
                "-I",
                "-S",
                "-c",
                "import sys; sys.stdout.write('x'*200000); sys.stdout.flush()",
            ],
            **kwargs,
        )

    monkeypatch.setattr(validation.subprocess, "Popen", noisy)
    service.process(context)
    view = service.get_execution("review", "contract_report", context["execution_id"])
    assert view["validation_result"] == "FAIL" and not view["validation"]["output_bounded"]
    root = Path(service.configuration.execution_root) / context["execution_id"] / "output"
    assert sum(path.stat().st_size for path in root.iterdir()) <= 16384
    assert view["artifact_id"] is None


def test_first_approval_default_and_seven_day_boundary_use_first_transaction_time(
    changes, monkeypatch
):
    service, _ = changes
    _, proposal = service.propose("review", "contract_report", proposal_request(), "propose")
    instant = datetime.now(UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant

    monkeypatch.setattr(service_module, "datetime", Clock)
    request = ApprovalRequest(
        expected_version=2,
        operation="approve",
        proposal_hash=proposal["proposal_hash"],
        execute_validation=True,
        reason="Exact",
        actor_label="local",
    )
    first = service.approve(
        "review", "contract_report", proposal["proposal_id"], request, "default"
    )
    assert datetime.fromisoformat(
        first[1]["expires_at"].replace("Z", "+00:00")
    ) == instant + timedelta(days=1)
    instant += timedelta(days=2)
    assert (
        service.approve("review", "contract_report", proposal["proposal_id"], request, "default")
        == first
    )
    seven = request.model_copy(
        update={
            "expected_version": 3,
            "expires_at": (instant + timedelta(days=7)).isoformat().replace("+00:00", "Z"),
        }
    )
    accepted = service.approve("review", "contract_report", proposal["proposal_id"], seven, "seven")
    assert accepted[0] == 201
    too_late = seven.model_copy(
        update={
            "expected_version": 4,
            "expires_at": (instant + timedelta(days=7, microseconds=1))
            .isoformat()
            .replace("+00:00", "Z"),
        }
    )
    with pytest.raises(ReviewError) as caught:
        service.approve("review", "contract_report", proposal["proposal_id"], too_late, "too-late")
    assert caught.value.code == "CHANGE_APPROVAL_EXPIRY_INVALID"


def test_reconcile_rechecks_execution_identity_without_aggregate_change(changes, monkeypatch):
    service, _ = changes
    context, _, _, _, _ = enqueue(changes)
    with service.store.transaction() as conn:
        row, body, _ = service.fence_in_tx(conn, context)
        body["db_owner_terminated"] = True
        service._save_execution(conn, row["id"], body, status="unknown")

    def changed_while_observing(*args):
        with service.store.transaction() as conn:
            service.store.execute(
                conn,
                "UPDATE change_executions SET attempt_token='different' WHERE id=:id",
                id=context["execution_id"],
            )
        return {"result": "unknown"}

    monkeypatch.setattr(execution, "inspect_delivery", changed_while_observing)
    with pytest.raises(ReviewError) as caught:
        service.reconcile(
            "review",
            "contract_report",
            context["execution_id"],
            ReconcileRequest(expected_version=4, reason="Only inspect"),
            "inspect",
        )
    assert caught.value.code == "CHANGE_RECONCILE_CONFLICT"


def test_http_revoke_rejects_explicit_capability_and_expiry_fields(changes, tmp_path):
    proposal, _ = approved(changes)
    with client_for(changes, tmp_path) as client:
        route = (
            "/api/v1/contract-reviews/review/change-proposals/"
            + proposal["proposal_id"]
            + "/approvals"
        )
        body = {
            "expected_version": 3,
            "operation": "revoke",
            "proposal_hash": proposal["proposal_hash"],
            "reason": "Stop",
            "actor_label": "local",
        }
        for index, extra in enumerate(
            (
                {"execute_validation": False},
                {"execute_validation": True},
                {"expires_at": "2099-01-01T00:00:00Z"},
                {"valid_for_seconds": 1},
            )
        ):
            assert (
                client.post(
                    route,
                    json={**body, **extra},
                    headers={"Idempotency-Key": f"bad-revoke-{index}"},
                ).status_code
                == 422
            )
        assert (
            client.post(route, json=body, headers={"Idempotency-Key": "revoke"}).status_code == 201
        )


def test_historical_action_and_duration_receipts_replay_without_rewriting(changes):
    service, _ = changes
    request = proposal_request()
    first = service.propose("review", "contract_report", request, "proposal")
    legacy = request.model_dump()
    for edit in legacy["candidate"]["edits"]:
        edit["action"] = edit.pop("op")
    proposal_scope = service.receipt_scope("propose", "contract_report", "review")
    with service.store.transaction() as conn:
        service.store.execute(
            conn,
            "UPDATE contract_review_idempotency SET payload_hash=:hash WHERE scope=:scope",
            hash=digest(legacy),
            scope=proposal_scope,
        )
    assert service.propose("review", "contract_report", request, "proposal") == first
    changed = proposal_request(
        edits=[{"op": "replace", "source_id": "source-doc", "new_text": "different"}]
    )
    with pytest.raises(ReviewError) as caught:
        service.propose("review", "contract_report", changed, "proposal")
    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"
    approval = ApprovalRequest(
        expected_version=2,
        operation="approve",
        proposal_hash=first[1]["proposal_hash"],
        reason="Exact",
        actor_label="local",
        execute_validation=True,
    )
    accepted = service.approve(
        "review", "contract_report", first[1]["proposal_id"], approval, "approval"
    )
    old_body = approval.model_dump(exclude_none=True)
    old_body["valid_for_seconds"] = 86400
    old_hash = digest({"target_id": first[1]["proposal_id"], "request": old_body})
    with service.store.transaction() as conn:
        service.store.execute(
            conn,
            "UPDATE contract_review_idempotency SET payload_hash=:hash WHERE scope=:scope",
            hash=old_hash,
            scope=service.receipt_scope("approval", "contract_report", "review"),
        )
    assert (
        service.approve("review", "contract_report", first[1]["proposal_id"], approval, "approval")
        == accepted
    )
    with pytest.raises(ReviewError) as caught:
        service.approve(
            "review",
            "contract_report",
            first[1]["proposal_id"],
            approval.model_copy(update={"valid_for_seconds": 60}),
            "approval",
        )
    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"
    with service.store.read() as conn:
        assert service.store.row(
            conn,
            "SELECT payload_hash FROM contract_review_idempotency WHERE scope=:scope",
            scope=proposal_scope,
        )["payload_hash"] == digest(legacy)
        assert (
            service.store.row(
                conn,
                "SELECT payload_hash FROM contract_review_idempotency WHERE scope=:scope",
                scope=service.receipt_scope("approval", "contract_report", "review"),
            )["payload_hash"]
            == old_hash
        )
    with service.store.transaction() as conn:
        service.store.execute(
            conn,
            "UPDATE contract_review_idempotency SET status_code=409 WHERE scope=:scope",
            scope=proposal_scope,
        )
    with pytest.raises(ReviewError) as caught:
        service.propose("review", "contract_report", request, "proposal")
    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"
