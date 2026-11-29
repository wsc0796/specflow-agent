"""Offline authorization revision, immutable history link and cumulative admission contracts."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from test_live_guard import reserve, settle

from specflow.contract_review.common import canonical
from specflow.contract_review.provider import ProviderFailure
from specflow.planning import live_guard as guard
from specflow.planning.live_revision import (
    CARRIED_UNKNOWN,
    RESUME_AUTHORIZATION,
    append_revision,
    remaining_requests,
)
from specflow.planning.scoring import PlanningScoreError, validate_execution_binding


@pytest.fixture
def resumed(tmp_path, monkeypatch):
    main, linked = tmp_path / "main/batch-budget.sqlite", tmp_path / "linked/batch-budget.sqlite"
    monkeypatch.setattr(guard, "AUTHORIZED_LEDGER_PATH", main)
    monkeypatch.setattr(guard, "RECOVERY_LEDGER_PATH", linked)
    now = datetime.now(UTC)
    common = {
        "not_before": (now - timedelta(minutes=1)).isoformat(),
        "expires": (now + timedelta(hours=1)).isoformat(),
    }
    old = guard.LivePlanningPolicy(
        batch_id=guard.AUTHORIZED_BATCH_ID, ledger_path=str(main), trial_id="old-1", **common
    )
    other = guard.LivePlanningPolicy(
        batch_id=guard.RECOVERY_BATCH_ID,
        ledger_path=str(linked),
        trial_id=guard.RECOVERY_TRIAL_ID,
        authorization=guard.RECOVERY_AUTHORIZATION,
        max_trials=1,
        max_requests=12,
        **common,
    )
    guard.LivePlanningLedger.initialize_batch(old, {"assigned_p3_dispatch_not_started": True})
    guard.LivePlanningLedger.initialize_batch(
        other,
        {
            "new_authorization_dispatch_not_started": True,
            "authorization": guard.RECOVERY_AUTHORIZATION,
            "prior_batch": {
                "id": guard.AUTHORIZED_BATCH_ID,
                "trials": 2,
                "provider_requests": 8,
                "computed_cost_micro_cny": 163937,
                "unknown_calls": 0,
            },
        },
    )
    for policy, count, total in ((old, 8, 163937), (other, 10, 110727)):
        with sqlite3.connect(policy.ledger_path) as conn:
            trials = ["old-1", "old-2"] if count == 8 else [guard.RECOVERY_TRIAL_ID]
            for trial in trials:
                conn.execute(
                    "INSERT INTO trials VALUES (?,?,?,?)",
                    (
                        trial,
                        canonical(policy.record()),
                        "unused.sqlite",
                        "closed" if count == 8 else "UNKNOWN",
                    ),
                )
            known_count = count if count == 8 else count - 1
            for index in range(count):
                unknown = index >= known_count
                charge = total - (known_count - 1) * 10000 if index == known_count - 1 else 10000
                call_id = CARRIED_UNKNOWN if unknown else f"{count}-old-{index}"
                conn.execute(
                    "INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        call_id,
                        call_id + "-instance",
                        "{}",
                        '{"max_tokens":8000}',
                        2161152,
                        None if unknown else charge,
                        None if unknown else "deepseek-flash",
                        "UNKNOWN" if unknown else "settled",
                        "{}",
                        None,
                    ),
                )
            if count == 10:
                conn.execute("UPDATE batch SET halt='PLANNING_PROVIDER_UNKNOWN'")
    run = linked.parent / "runs/PLX-CONFIG-01-minimal-01"
    run.mkdir(parents=True)
    (run / "run-receipt.json").write_text(
        json.dumps({"process_exited": True, "runtime_identity_verified": True}), encoding="utf-8"
    )
    (run / "child-lifecycle.json").write_text(
        json.dumps(
            {"adapter": {"phase": "closed", "active_calls": 0}, "worker_thread_alive": False}
        ),
        encoding="utf-8",
    )
    effective = {**old.batch_record(), "authorization": RESUME_AUTHORIZATION, "max_trials": 5}
    revision = append_revision(main, effective)
    policy = guard.LivePlanningPolicy(
        **effective, trial_id="PLX-CONFIG-01-attempt-03", authorization_revision=revision
    )
    ledger = guard.LivePlanningLedger(main, policy, tmp_path / "worker.sqlite")
    monkeypatch.setattr(ledger, "verify_worker", lambda *_: None)
    return ledger, effective, linked


def test_revision_carries_exact_history_once_and_preserves_old_unknown(resumed):
    ledger, effective, linked = resumed
    assert remaining_requests(ledger.policy) == 6
    assert append_revision(ledger.path, effective) == ledger.policy.authorization_revision
    snapshot = ledger.export()
    assert snapshot["summary"]["calls"] == 18
    assert snapshot["summary"]["trials"] == 4  # three historic plus this registered trial.
    assert snapshot["summary"]["settled_micro_cny"] == 274664
    assert snapshot["summary"]["reserved_micro_cny"] == 2161152
    assert len(snapshot["authorization_revisions"]) == 1
    with sqlite3.connect(linked) as conn:
        assert conn.execute("SELECT halt FROM batch").fetchone()[0] == "PLANNING_PROVIDER_UNKNOWN"
        assert (
            conn.execute("SELECT state FROM calls WHERE id=?", (CARRIED_UNKNOWN,)).fetchone()[0]
            == "UNKNOWN"
        )
    with pytest.raises(ValueError, match="CONFLICT"):
        append_revision(ledger.path, {**effective, "expires": "2099-01-01T00:00:00Z"})


def test_six_remaining_slots_include_all_calls_then_stop(resumed):
    ledger, _, _ = resumed
    for i in range(6):
        identity, wire, _ = reserve(ledger, i)
        settle(ledger, identity, wire)
    assert ledger.export()["summary"]["real_remote_requests"] == 24
    with pytest.raises(ProviderFailure) as error:
        reserve(ledger, 7)
    assert error.value.code == "PLANNING_BATCH_REQUEST_LIMIT"


def test_concurrent_reservations_cannot_spend_the_same_carried_money(resumed):
    ledger, _, _ = resumed

    def attempt(i):
        try:
            reserve(ledger, i)
            return "reserved"
        except ProviderFailure as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, [1, 2]))
    assert sorted(outcomes) == ["PLANNING_BATCH_MONEY_LIMIT", "reserved"]
    assert ledger.export()["summary"]["reserved_micro_cny"] == 4322304


def test_any_new_unknown_halts_without_expanding_carried_allowance(resumed):
    ledger, _, _ = resumed
    identity, wire, _ = reserve(ledger, 1)
    ledger.transport_started(identity, wire)
    ledger.failed(identity["call_id"], ProviderFailure("PROVIDER_TIMEOUT"))
    with pytest.raises(ProviderFailure):
        reserve(ledger, 2)
    ledger.finish(physically_drained=True)
    with pytest.raises(ValueError, match="UNRESOLVED_OR_ACTIVE"):
        guard.LivePlanningLedger(
            ledger.path,
            replace(ledger.policy, trial_id="PLX-CONFIG-01-attempt-04"),
            ledger.worker_database,
        )


@pytest.mark.parametrize("history", ["linked", "primary"])
def test_link_change_or_primary_history_decrease_rejects_before_new_http(resumed, history):
    ledger, _, linked = resumed
    with sqlite3.connect(linked if history == "linked" else ledger.path) as conn:
        conn.execute(
            "UPDATE calls SET settled=settled-1 WHERE id=?",
            ("10-old-0" if history == "linked" else "8-old-0",),
        )
    with pytest.raises(ProviderFailure) as error:
        reserve(ledger, 1)
    assert error.value.code == "PLANNING_AUTHORIZATION_REVISION_MISMATCH"


def test_prepared_trial_cannot_register_after_only_one_request_remains(resumed):
    ledger, _, _ = resumed
    prepared_policy = replace(ledger.policy, trial_id="PLX-CONFIG-01-attempt-04")
    assert remaining_requests(prepared_policy) == 6
    for i in range(5):
        identity, wire, _ = reserve(ledger, i)
        settle(ledger, identity, wire)
    ledger.finish(physically_drained=True)
    with sqlite3.connect(ledger.path) as conn:
        before = conn.execute("SELECT count(*) FROM trials").fetchone()[0]
    with pytest.raises(ValueError, match="TASK_AND_REVIEW_SLOTS_REQUIRED"):
        guard.LivePlanningLedger(ledger.path, prepared_policy, ledger.worker_database)
    with sqlite3.connect(ledger.path) as conn:
        assert conn.execute("SELECT count(*) FROM trials").fetchone()[0] == before


def test_concurrent_idempotent_revision_does_not_duplicate_link(resumed):
    ledger, effective, _ = resumed
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(lambda _: append_revision(ledger.path, effective), range(2)))
    assert values == [ledger.policy.authorization_revision] * 2
    with sqlite3.connect(ledger.path) as conn:
        assert conn.execute("SELECT count(*) FROM authorization_revisions").fetchone()[0] == 1


def test_resume_scoring_binding_accepts_only_fixed_authorization_and_revision(resumed):
    ledger, _, _ = resumed
    budget = {"policy": ledger.policy.record(), "policy_binding": ledger.policy.binding}
    config = {
        "profile": {
            "execution_mode": "live",
            "policy_binding": ledger.policy.binding,
            "provider_binding": {},
        },
        "provider_binding": {},
        "dispatch_authorization": RESUME_AUTHORIZATION,
    }
    validate_execution_binding(config, budget)
    with pytest.raises(PlanningScoreError, match="EXECUTION_BINDING_MISMATCH"):
        validate_execution_binding({**config, "dispatch_authorization": "foreign-grant"}, budget)
    changed = {**budget, "policy": {**budget["policy"], "authorization_revision": "0" * 64}}
    with pytest.raises(PlanningScoreError, match="EXECUTION_BINDING_MISMATCH"):
        validate_execution_binding(config, changed)
