"""Actual MySQL acceptance/input and capacity/slot ordering; controlled I/O only.

Reuses the fixed Git source from planning/test_s1.py. The acceptance scenarios
exercise the same S2Runner/receipt contracts as the SQLite S1/applicability tests.
No worker loop is started: the test controls the boundary before acceptance.
"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.changes.protocol import (
    ApprovalRequest,
    ChangeConfiguration,
    ExecutionRequest,
    PlanProposalRequest,
    ValidationProfile,
)
from specflow.contract_review.common import ReviewError, canonical
from specflow.contract_review.execution import ExecutionLedger
from specflow.contract_review.worker import ReviewWorker
from specflow.mysql_migrations_v2 import migrate_runtime_schema
from specflow.planning.acceptance import ValidatedDelta, accept_result_in_tx
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.protocol import action_adapter
from specflow.planning.workflow import S2Runner


class ControlledResponse:
    execution_mode = "test"

    def __init__(self):
        self.requests = []

    def complete(self, payload):
        self.requests.append(payload)
        return {
            "content": canonical(
                {
                    "schema_version": "planning.s2.v1",
                    "action": "read_tool",
                    "arguments": {"tool": "read_file", "path": "settings.ts"},
                }
            ),
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }


@pytest.fixture
def fixed_planning_git(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "planning"))
    from test_s1 import fixed_git

    return fixed_git.__wrapped__(tmp_path)


@pytest.fixture
def runtime_app(mysql_case, tmp_path, fixed_planning_git):
    case = mysql_case
    case.migrate()
    registration = migrate_runtime_schema(case.engine, case.registration)["runtime_registration"]
    app = create_app(
        case.engine.url,
        tmp_path / "artifacts",
        ApiSecurity(api_key="race-test-key", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        mysql_test_registration=registration,
        planning_profiles={
            "race-test": {
                "profile_id": "race-test",
                "engine_version": "planning-engine.s2",
                "protocol_version": "planning.s2.v1",
            }
        },
        contract_review_adapter=None,
    )
    with TestClient(app, headers={"X-API-Key": "race-test-key"}) as client:
        base = app.state.contract_reviews
        adapter = ControlledResponse()
        worker = ReviewWorker(base, adapter)
        worker.ledger.start()
        project = client.post(
            "/api/v1/projects",
            json={
                "name": "Race fixture",
                "repository_path": str(fixed_planning_git[0]),
            },
        )
        assert project.status_code == 201, project.text
        request = {
            "project_id": project.json()["id"],
            "request": "调查配置入口，保留人工业务决定。",
            "execution_profile_id": "race-test",
            "source": {"kind": "git_commit", "commit_sha": fixed_planning_git[1]},
        }
        try:
            yield client, app, worker, request
        finally:
            worker.close()


def submit(client, request, key):
    return client.post(
        "/api/v1/planning-requests",
        json=request,
        headers={"Idempotency-Key": key},
    )


def claim(worker, accepted):
    context = ExecutionLedger.claim(worker.ledger, _job_id=accepted["job_id"])
    assert context is not None and context["review_id"] == accepted["planning_id"]
    return context


def wire(context):
    profile = context["frozen"]["execution_profile"]
    return {
        "model": profile["model"],
        "max_tokens": profile["max_output_tokens"],
        "messages": [
            {"role": "system", "content": "Controlled acceptance boundary fixture."},
            {
                "role": "user",
                "content": canonical(
                    {
                        "checkpoint_sequence": context["runtime"].checkpoint_sequence,
                        "input_id": context["input_id"],
                    }
                ),
            },
        ],
    }


def capture_controlled_response(app, worker, context):
    payload = wire(context)
    call_id, instance_id = worker.ledger.reserve_call(context, "analysis", payload, [])
    worker.ledger.dispatch_started(context, call_id)
    kernel = app.state.database.mysql_runtime
    grant = kernel.issue_dispatch_grant(call_id, instance_id)
    results, failures = [], []

    def adapter_io():
        try:
            with kernel.external_io(grant):
                results.append(worker.adapter.complete(payload))
        except BaseException as error:
            failures.append(error)

    thread = threading.Thread(target=adapter_io)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive() and not failures and len(results) == 1
    result = results[0]
    assert worker.ledger.settle_call(
        call_id,
        instance_id,
        usage=result["usage"],
        quiesced=True,
        evidence="wrapper_thread_exited",
        remote_outcome="known",
    )
    runner = S2Runner(worker, context)
    runner.capture(call_id, result)
    delta = action_adapter(context["frozen"]).validate_python(json.loads(result["content"]))
    return runner, call_id, result, delta.model_dump()


def revision(client, accepted):
    route = "/api/v1/planning-requests/" + accepted["planning_id"]
    current = client.get(route).json()
    response = client.post(
        route + "/revisions",
        json={
            "expected_input_id": current["input_id"],
            "expected_control_version": current["control_version"],
            "request": "新的输入范围，以修订后的人工决定为准。",
            "reason": "真实输入版本竞争。",
        },
        headers={"Idempotency-Key": "revise-" + accepted["planning_id"]},
    )
    assert response.status_code == 202, response.text
    assert response.json()["input_id"] != accepted["input_id"]
    return response.json()


def counts(store):
    with store.read() as conn:
        return tuple(
            conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            for table in (
                "planning_acceptances",
                "planning_checkpoints",
                "contract_review_events",
            )
        )


def test_input_revision_wins_before_new_acceptance_but_success_receipt_still_replays(runtime_app):
    client, app, worker, request = runtime_app
    store = worker.service.store
    first = submit(client, request, "success-before-revision")
    assert first.status_code == 202, first.text
    first = first.json()
    context = claim(worker, first)
    runner, call_id, result, delta = capture_controlled_response(app, worker, context)
    original = runner.accept(call_id, result, "action", delta, 0)
    with store.read() as conn:
        persisted_receipt = store.row(
            conn,
            "SELECT receipt FROM planning_acceptances WHERE call_id=:id",
            id=call_id,
        )["receipt"]
    revision(client, first)
    before = counts(store)
    replay = runner.accept(call_id, result, "action", delta, 0)
    assert replay["duplicate"] is True and replay["historical"] is True
    for key, value in original.items():
        if key not in {"duplicate", "historical"}:
            assert replay[key] == value
    assert counts(store) == before
    with store.read() as conn:
        assert (
            store.row(
                conn,
                "SELECT receipt FROM planning_acceptances WHERE call_id=:id",
                id=call_id,
            )["receipt"]
            == persisted_receipt
        )

    second = submit(client, request, "revision-before-new-acceptance")
    assert second.status_code == 202, second.text
    second = second.json()
    context = claim(worker, second)
    runner, call_id, result, delta = capture_controlled_response(app, worker, context)
    ready, release = threading.Event(), threading.Event()

    def delayed_acceptance():
        ready.set()
        assert release.wait(timeout=10)
        return runner.accept(call_id, result, "action", delta, 0)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(delayed_acceptance)
        assert ready.wait(timeout=10)
        try:
            changed = revision(client, second)
            before = counts(store)
        finally:
            release.set()
        with pytest.raises(ReviewError) as failure:
            future.result(timeout=10)
        assert failure.value.code in {
            "STALE_EXECUTION",
            "CHECKPOINT_CONFLICT",
            "INPUT_VERSION_CONFLICT",
        }
    assert counts(store) == before
    with store.read() as conn:
        assert (
            store.row(
                conn, "SELECT 1 AS found FROM planning_acceptances WHERE call_id=:id", id=call_id
            )
            is None
        )
        raw = store.row(
            conn, "SELECT status,body FROM contract_review_calls WHERE id=:id", id=call_id
        )
        assert raw["status"] == "response_recorded"
        assert json.loads(raw["body"])["result"] == result
        assert json.loads(raw["body"])["acceptance"] is None
        current = worker.service.require_review(conn, second["planning_id"])
        assert current["current_input_id"] == changed["input_id"]
    assert len(worker.adapter.requests) == 2


def test_concurrent_http_queue_capacity_records_and_two_task_slot_cannot_oversell(runtime_app):
    client, app, worker, request = runtime_app
    store, ledger = worker.service.store, worker.ledger
    accepted = []
    for index in range(19):
        response = submit(client, request, "queue-" + str(index))
        assert response.status_code == 202, response.text
        accepted.append(response.json())
    gate = threading.Barrier(2)

    def last_queue_place(index):
        gate.wait(timeout=10)
        return submit(client, request, "last-place-" + str(index))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(last_queue_place, index) for index in range(2)]
        responses = [future.result(timeout=20) for future in futures]
    assert sorted(response.status_code for response in responses) == [202, 429]
    rejected = next(response for response in responses if response.status_code == 429)
    assert rejected.json()["error"]["code"] == "QUEUE_FULL"
    with store.read() as conn:
        for table in (
            "contract_reviews",
            "contract_review_inputs",
            "contract_review_jobs",
            "planning_requests",
            "planning_checkpoints",
            "contract_review_idempotency",
        ):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 20
        initial_bytes = store.row(
            conn, "SELECT record_bytes FROM contract_review_capacity WHERE id=1"
        )["record_bytes"]

    original_capacity, store.record_capacity = store.record_capacity, initial_bytes + 150
    gate = threading.Barrier(2)

    def reserve_record_capacity():
        gate.wait(timeout=10)
        try:
            with store.transaction() as conn:
                store.reserve_records(conn, 100)
            return "reserved"
        except ReviewError as error:
            return error.code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(reserve_record_capacity) for _ in range(2)]
            outcomes = [future.result(timeout=20) for future in futures]
        assert sorted(outcomes) == ["STORAGE_CAPACITY_EXCEEDED", "reserved"]
        with store.read() as conn:
            assert (
                store.row(conn, "SELECT record_bytes FROM contract_review_capacity WHERE id=1")[
                    "record_bytes"
                ]
                == initial_bytes + 100
            )
    finally:
        store.record_capacity = original_capacity

    contexts = [claim(worker, task) for task in accepted[:2]]
    gate = threading.Barrier(2)

    def reserve_slot(context):
        gate.wait(timeout=10)
        try:
            return ledger.reserve_call(context, "analysis", wire(context), [])
        except ReviewError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reserve_slot, context) for context in contexts]
        results = [future.result(timeout=20) for future in futures]
    winners = [result for result in results if isinstance(result, tuple)]
    assert len(winners) == 1 and results.count("CALL_RESULT_UNKNOWN") == 1
    call_id, instance_id = winners[0]
    with store.read() as conn:
        runtime = ledger.owner(conn)
        assert runtime["slot_call_id"] == call_id
        assert runtime["slot_execution_instance_id"] == instance_id
        assert runtime["slot_discovery_call_id"] is None
        assert conn.execute(text("SELECT count(*) FROM contract_review_calls")).scalar_one() == 1
        accounts = (
            conn.execute(text("SELECT body FROM contract_review_budget_accounts")).scalars().all()
        )
        assert sum(json.loads(body)["model_calls"] for body in accounts) == 1
    assert ledger.claim() is None
    losing_context = contexts[results.index("CALL_RESULT_UNKNOWN")]
    with pytest.raises(ReviewError) as failure:
        ledger.reserve_call(losing_context, "analysis", wire(losing_context), [])
    assert failure.value.code == "CALL_RESULT_UNKNOWN"
    assert not worker.adapter.requests
    assert ledger.abort_unstarted(call_id, instance_id) is True
    next_call, next_instance = ledger.reserve_call(
        losing_context, "analysis", wire(losing_context), []
    )
    assert next_call != call_id
    assert ledger.abort_unstarted(next_call, next_instance) is True
    with store.read() as conn:
        assert ledger.owner(conn)["slot_call_id"] is None


@pytest.fixture
def governed_app(mysql_case, tmp_path, fixed_planning_git):
    # Reuse the established controlled governance adapter and public seed flow;
    # The unrelated automatic post-delivery extraction is disabled, so stopping
    # the quiescent planning worker cannot manufacture an in-flight model slot.
    # Approval and applicability enforcement remain enabled.
    from test_applicability_gate import GuardAdapter, guard
    from test_s2 import PROFILE

    case = mysql_case
    case.migrate()
    registration = migrate_runtime_schema(case.engine, case.registration)["runtime_registration"]
    adapter = GuardAdapter(guard("investigate", remaining=["当前业务政策有效"]))
    app = create_app(
        case.engine.url,
        tmp_path / "artifacts",
        ApiSecurity(api_key="governed-race-key", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        mysql_test_registration=registration,
        planning_profiles={
            "s2-test": {
                **PROFILE,
                "engine_version": "planning-engine.s3",
                "governance_version": GOVERNANCE_VERSION,
                "governance": {"automatic_experience": False},
            }
        },
        contract_review_adapter=adapter,
        change_configuration=ChangeConfiguration(
            enabled=True,
            execution_root=str(tmp_path / "synthetic-deliveries"),
            allowed_profile_ids=("s2-test",),
            validation_profiles={"documents": ValidationProfile(profile_id="documents")},
        ),
    )
    with TestClient(app, headers={"X-API-Key": "governed-race-key"}) as client:
        yield client, app, adapter, fixed_planning_git


def test_real_mysql_withdrawal_rechecked_before_acceptance_and_success_receipt_replays(
    governed_app,
    monkeypatch,
):
    from test_applicability_gate import (
        activities,
        approve_guard,
        confirmation,
        create_reuse,
        seed,
        wait,
    )

    client, app, adapter, fixed_git = governed_app
    _, request, entry = seed(client, app, fixed_git)
    assert approve_guard(client, request["project_id"], entry).status_code == 201
    adapter.entry = entry["id"]
    confirmations = []
    withdraw = True

    def before_adoption_response(data, action):
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            review_id = domain.store.row(
                conn,
                "SELECT review_id FROM contract_review_inputs WHERE id=:id",
                id=data["input_id"],
            )["review_id"]
        if review_id in confirmations:
            return
        confirmed, _, _ = confirmation(
            client, review_id, entry["id"], "confirm", "confirm-before-result"
        )
        assert confirmed.status_code == 201, confirmed.text
        confirmations.append(review_id)
        if withdraw:
            revoked, _, _ = confirmation(
                client, review_id, entry["id"], "withdraw", "withdraw-before-result"
            )
            assert revoked.status_code == 201, revoked.text

    adapter.on_adoption = before_adoption_response
    rejected = create_reuse(client, request, activities("investigate"), key="withdraw-race")
    final = wait(client, rejected["planning_id"], ("delivered", "failed", "blocked_runtime"))
    assert "KNOWLEDGE_APPLICABILITY_UNKNOWN" in canonical(final)
    domain = app.state.contract_reviews.planning
    with domain.store.read() as conn:
        assert (
            domain.store.row(
                conn,
                (
                    "SELECT count(*) AS n FROM contract_review_events WHERE "
                    "review_id=:id AND event_type='adopted'"
                ),
                id=rejected["planning_id"],
            )["n"]
            == 0
        )
        calls = (
            conn.execute(
                text(
                    "SELECT c.id,c.status,c.body,a.id AS acceptance_id FROM "
                    "contract_review_calls c JOIN contract_review_jobs j ON "
                    "j.id=c.job_id LEFT JOIN planning_acceptances a ON "
                    "a.call_id=c.id WHERE j.review_id=:id"
                ),
                {"id": rejected["planning_id"]},
            )
            .mappings()
            .all()
        )
        adoption_calls = [
            row
            for row in calls
            if json.loads(row["body"]).get("result")
            and json.loads(row["body"])["result"].get("content")
            and json.loads(json.loads(row["body"])["result"]["content"]).get("memory_uses")
        ]
        assert len(adoption_calls) == 1
        assert adoption_calls[0]["acceptance_id"] is None
        assert adoption_calls[0]["status"] == "response_recorded"

    withdraw = False
    committed = threading.Event()
    original_accept = S2Runner.accept

    def stop_after_adoption(runner, call_id, result, kind, value, sequence):
        receipt = original_accept(runner, call_id, result, kind, value, sequence)
        if kind == "action" and value.get("memory_uses"):
            # The exact contract ends at the successful acceptance commit. Stop
            # before another model/review call; do not create unrelated in-flight
            # I/O just to test replay of an already committed receipt.
            runner.worker.stop_event.set()
            committed.set()
        return receipt

    monkeypatch.setattr(S2Runner, "accept", stop_after_adoption)
    successful = create_reuse(
        client, request, activities("investigate"), key="success-before-withdrawal"
    )
    assert committed.wait(timeout=12), "The governed adoption acceptance did not commit"
    app.state.contract_reviews.worker.thread.join(timeout=10)
    assert not app.state.contract_reviews.worker.thread.is_alive()
    with domain.store.read() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT c.id,c.body,a.body AS action,p.receipt FROM "
                    "contract_review_calls c JOIN contract_review_jobs j ON "
                    "j.id=c.job_id JOIN contract_review_actions a ON a.call_id=c.id "
                    "JOIN planning_acceptances p ON p.call_id=c.id WHERE "
                    "j.review_id=:id"
                ),
                {"id": successful["planning_id"]},
            )
            .mappings()
            .all()
        )
        rows = [dict(row) for row in rows if json.loads(row["action"]).get("memory_uses")]
        assert len(rows) == 1
        accepted = rows[0]
    revoked = approve_guard(
        client, request["project_id"], entry, "withdraw-approved-entry", operation="withdraw"
    )
    assert revoked.status_code == 201, revoked.text
    before = counts(domain.store)
    with domain.store.transaction() as conn:
        replay = accept_result_in_tx(
            conn,
            domain,
            None,
            {"review_id": successful["planning_id"]},
            {"call_id": accepted["id"], "result": json.loads(accepted["body"])["result"]},
            0,
            ValidatedDelta("action", accepted["action"]),
        )
        assert replay["duplicate"] is True
        assert (
            domain.store.row(
                conn,
                "SELECT receipt FROM planning_acceptances WHERE call_id=:id",
                id=accepted["id"],
            )["receipt"]
            == accepted["receipt"]
        )
    assert counts(domain.store) == before


def test_real_mysql_approval_revocation_blocks_execution_and_next_file(governed_app, monkeypatch):
    from test_governance_runtime import seed

    from specflow.changes import execution

    client, app, adapter, fixed_git = governed_app
    accepted, _, _ = seed(client, app, fixed_git)
    base = app.state.contract_reviews
    # A delivered, quiescent planning worker is stopped before manually claiming
    # the write execution; no second executor competes for these synthetic files.
    base.worker.close()
    service = app.state.changes
    review_id = accepted["planning_id"]

    def propose(label):
        available = service.list_proposable(review_id, "planning_plan")
        request = PlanProposalRequest(
            expected_version=available["version"],
            input_revision_id=available["input_revision_id"],
            plan_id=available["origin_id"],
            candidate={
                "candidate_ref": available["candidate_ref"],
                "work_item_refs": [available["ready_work_items"][0]["id"]],
                "rationale": "仅合成仓库文档副本。",
                "validation_profile_id": "documents",
                "edits": [
                    {
                        "op": "create",
                        "path": f"docs/{label}-first.md",
                        "role": "documentation",
                        "new_text": "# First\n",
                    },
                    {
                        "op": "create",
                        "path": f"docs/{label}-second.md",
                        "role": "documentation",
                        "new_text": "# Second\n",
                    },
                ],
            },
        )
        return service.propose(review_id, "planning_plan", request, "propose-" + label)[1]

    def approve(proposal, decision, key):
        with service.store.read() as conn:
            version = base.require_review(conn, review_id)["version"]
        values = dict(
            expected_version=version,
            proposal_hash=proposal["proposal_hash"],
            decision=decision,
            reason="精确批准或撤回合成文档操作。",
            actor_label="fixture",
        )
        if decision == "approve":
            values["execute_validation"] = True
        return service.approve(
            review_id, "planning_plan", proposal["proposal_id"], ApprovalRequest(**values), key
        )[1]

    first = propose("before-dispatch")
    approval = approve(first, "approve", "approve-first")
    revoked = approve(first, "revoke", "revoke-first")
    with pytest.raises(ReviewError) as failure:
        service.execute(
            review_id,
            "planning_plan",
            ExecutionRequest(
                expected_version=revoked["version"],
                proposal_id=first["proposal_id"],
                approval_id=approval["approval_id"],
            ),
            "must-not-dispatch",
        )
    assert failure.value.code == "CHANGE_APPROVAL_REVOKED"
    with service.store.read() as conn:
        assert conn.execute(text("SELECT count(*) FROM change_executions")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM change_operations")).scalar_one() == 0

    second = propose("between-actions")
    approval = approve(second, "approve", "approve-second")
    request = ExecutionRequest(
        expected_version=approval["version"],
        proposal_id=second["proposal_id"],
        approval_id=approval["approval_id"],
    )
    receipt = service.execute(review_id, "planning_plan", request, "execute-second")
    with service.store.transaction() as conn:
        context = service.claim_in_tx(conn, app.state.database.mysql_runtime.boot_id)
    assert context is not None and context["execution_id"] == receipt[1]["execution_id"]
    finish = service.finish_operation
    revocations = []

    def finish_and_revoke(ctx, operation_id, result):
        finish(ctx, operation_id, result)
        if result.get("status") == "applied" and not revocations:
            revocations.append(approve(second, "revoke", "revoke-between-files"))

    def forbidden_validation(*args, **kwargs):
        raise AssertionError("Revoked execution must not start a validation command")

    monkeypatch.setattr(service, "finish_operation", finish_and_revoke)
    monkeypatch.setattr(execution, "run_validation", forbidden_validation)
    original_files = {
        p.relative_to(fixed_git[0]).as_posix(): p.read_bytes()
        for p in fixed_git[0].rglob("*")
        if p.is_file()
    }
    service.process(context)
    view = service.get_execution(review_id, "planning_plan", context["execution_id"])
    assert len(revocations) == 1
    assert view["status"] == "failed" and view["error_code"] == "CHANGE_APPROVAL_REVOKED"
    delivery = Path(service.configuration.execution_root) / context["execution_id"] / "delivery"
    assert (delivery / "docs/between-actions-first.md").read_bytes() == b"# First\n"
    assert not (delivery / "docs/between-actions-second.md").exists()
    assert view["validation_result"] == "NOT_RUN" and not view["artifact_id"]
    assert {
        p.relative_to(fixed_git[0]).as_posix(): p.read_bytes()
        for p in fixed_git[0].rglob("*")
        if p.is_file()
    } == original_files
    before = len(view["operations"])
    assert service.execute(review_id, "planning_plan", request, "execute-second") == receipt
    assert (
        len(
            service.get_execution(review_id, "planning_plan", context["execution_id"])["operations"]
        )
        == before
    )
