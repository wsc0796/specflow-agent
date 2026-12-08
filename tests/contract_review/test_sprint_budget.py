"""Offline checks for the persistent cross-trial budget."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Barrier

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "contract_review"


@pytest.fixture
def budget(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import sprint_budget

    return sprint_budget


def test_reservation_is_durable_and_settlement_is_idempotent(budget, tmp_path):
    path = tmp_path / "sprint.sqlite"
    ledger = budget.SprintBudget.initialize(path, opening_cny=Decimal("17"))
    assert ledger.reserve("trial-1", Decimal("2")) is True
    reopened = budget.SprintBudget(path)
    assert reopened.occupied() == Decimal("19")
    assert reopened.reserve("trial-1", Decimal("2")) is False
    with pytest.raises(budget.TrialStopped, match="SPRINT_TRIAL_CONFLICT"):
        reopened.reserve("trial-1", Decimal("1"))
    with pytest.raises(budget.TrialStopped, match="SPRINT_BUDGET_EXHAUSTED"):
        reopened.reserve("trial-2", Decimal("2"))
    assert reopened.settle("trial-1", Decimal("0.125001")) is True
    assert ledger.settle("trial-1", Decimal("0.125001")) is False
    with pytest.raises(budget.TrialStopped, match="SPRINT_SETTLEMENT_CONFLICT"):
        ledger.settle("trial-1", Decimal("0"))
    assert ledger.reserve("trial-1", Decimal("2")) is False
    assert ledger.reserve("trial-2", Decimal("2")) is True
    assert reopened.occupied() == Decimal("19.125001")


def test_only_one_concurrent_trial_can_reserve_the_last_two_yuan(budget, tmp_path):
    path = tmp_path / "sprint.sqlite"
    budget.SprintBudget.initialize(path, opening_cny=Decimal("18"))
    barrier = Barrier(2)

    def reserve(trial_id):
        ledger = budget.SprintBudget(path)
        barrier.wait(timeout=5)
        try:
            return ledger.reserve(trial_id, Decimal("2"))
        except budget.TrialStopped as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(reserve, ("trial-a", "trial-b")))
    assert results.count(True) == 1
    assert results.count("SPRINT_BUDGET_EXHAUSTED") == 1
    assert budget.SprintBudget(path).occupied() == Decimal("20")


@pytest.mark.parametrize("present", [False, True])
def test_missing_and_corrupt_ledgers_fail_closed(budget, tmp_path, present):
    path = tmp_path / "sprint.sqlite"
    if present:
        path.write_bytes(b"broken SQLite")
    with pytest.raises(budget.TrialStopped, match="SPRINT_LEDGER_UNAVAILABLE"):
        budget.SprintBudget(path).reserve("trial-1", Decimal("2"))
    assert path.exists() == present
    if present:
        assert path.read_bytes() == b"broken SQLite"


def test_unproven_or_excessive_settlement_cannot_release_reservation(budget, tmp_path):
    path = tmp_path / "sprint.sqlite"
    ledger = budget.SprintBudget.initialize(path, opening_cny=Decimal("0"))
    assert ledger.reserve("trial-1", Decimal("2"))
    for fee in (Decimal("NaN"), Decimal("-1"), Decimal("2.000001"), Decimal("0.0000001")):
        with pytest.raises(budget.TrialStopped):
            ledger.settle("trial-1", fee)
    with pytest.raises(budget.TrialStopped, match="SPRINT_TRIAL_NOT_RESERVED"):
        ledger.settle("trial-2", Decimal("0"))
    with pytest.raises(budget.TrialStopped, match="SPRINT_LEDGER_EXISTS"):
        budget.SprintBudget.initialize(path, opening_cny=Decimal("0"))
    assert ledger.occupied() == Decimal("2")
