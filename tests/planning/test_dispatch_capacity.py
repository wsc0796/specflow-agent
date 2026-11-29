"""Direct boundary tests for pre-dispatch deadlines and cumulative retained storage."""

import io
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from specflow.contract_review.common import ReviewError
from specflow.contract_review.store import ReviewStore
from specflow.planning.change_capacity import CHANGE_CAPACITY_DDL, ChangeStorageBudget
from specflow.planning.sources import GitObjects


@pytest.mark.parametrize("remaining", [0, -1, float("nan"), float("inf")])
def test_nonpositive_or_nonfinite_deadline_dispatches_no_git(monkeypatch, tmp_path, remaining):
    calls = []
    monkeypatch.setattr(
        "specflow.planning.sources.subprocess.Popen", lambda *a, **k: calls.append(a)
    )
    objects = GitObjects.__new__(GitObjects)
    objects.root, objects.before_dispatch, objects.timeout_seconds = (
        tmp_path,
        lambda: remaining,
        None,
    )
    with pytest.raises(ReviewError) as caught:
        objects.git(["cat-file", "-t", "sha"], 20)
    assert caught.value.code == "SOURCE_TIMEOUT" and calls == []


def test_every_git_dispatch_checks_hook_and_wait_is_capped(monkeypatch, tmp_path):
    events, waits = [], []

    class Process:
        returncode = 0

        def __init__(self):
            self.stdout = io.BytesIO(b"ok")

        def wait(self, timeout=None):
            waits.append(timeout)
            return 0

    def before():
        events.append("fence")
        return 0.125

    def popen(*args, **kwargs):
        events.append("popen")
        return Process()

    monkeypatch.setattr("specflow.planning.sources.subprocess.Popen", popen)
    objects = GitObjects.__new__(GitObjects)
    objects.root, objects.before_dispatch, objects.timeout_seconds = tmp_path, before, 2
    for _ in range(2):
        assert objects.git(["cat-file", "-t", "sha"], 20, timeout_seconds=0.5) == b"ok"
    assert events == ["fence", "popen", "fence", "popen"]
    assert [value for value in waits if value is not None] == [0.125, 0.125]


def test_retained_copy_capacity_is_cumulative_idempotent_and_unknown_keeps_reservation(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'capacity.sqlite'}")
    store = SimpleNamespace(row=ReviewStore.row, execute=ReviewStore.execute)
    budget = ChangeStorageBudget(store, 100)
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql(
            "CREATE TABLE change_executions (id TEXT PRIMARY KEY,status TEXT,body TEXT)"
        )
        for sql in CHANGE_CAPACITY_DDL:
            conn.exec_driver_sql(sql)
        conn.exec_driver_sql(
            "INSERT INTO change_executions VALUES ('one','unknown','{}'),('two','queued','{}')"
        )
        first = budget.reserve_in_tx(conn, "one", 70)
        assert budget.reserve_in_tx(conn, "one", 70) == first
        assert budget.availability(conn)["reserved_bytes"] == 70
        with pytest.raises(ReviewError) as caught:
            budget.settle_in_tx(conn, "one", 30)
        assert caught.value.code == "CHANGE_CAPACITY_UNCONFIRMED"
        with pytest.raises(ReviewError) as caught:
            budget.reserve_in_tx(conn, "two", 31)
        assert caught.value.code == "CHANGE_STORAGE_CAPACITY_EXCEEDED"
        assert budget.reservation_in_tx(conn, "two") is None
        conn.exec_driver_sql(
            "UPDATE change_executions SET status='completed',"
            "body='{\"process_tree_quiesced\":true}' WHERE id='one'"
        )
        settled = budget.settle_in_tx(conn, "one", 40)
        assert budget.settle_in_tx(conn, "one", 40) == settled
        assert budget.availability(conn) == {
            "capacity_bytes": 100,
            "reserved_bytes": 0,
            "used_bytes": 40,
            "remaining_bytes": 60,
        }
        budget.reserve_in_tx(conn, "two", 60)
        assert budget.availability(conn)["remaining_bytes"] == 0
