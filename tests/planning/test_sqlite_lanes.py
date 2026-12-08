"""Two real planning jobs, real worker-dispatched retrieval and independently held model I/O."""

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter
from test_s2 import app_client as app_client
from test_s3_faults import ContractEncoder

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical, digest
from specflow.contract_review.planning_lanes import SQLitePlanningLanes, eligible
from specflow.contract_review.shared_ledger import SharedLedger
from specflow.contract_review.store import MIGRATIONS
from specflow.planning.protocol import registered_profile
from specflow.planning.runner import PlanningRunner


@pytest.fixture
def multi_app(tmp_path):
    @contextmanager
    def start(adapter, *, configured=True):
        old = {
            "profile_id": "old",
            "engine_version": "planning-engine.s3",
            "protocol_version": "planning.s2.v1",
        }
        profiles = {"old": old}
        if configured:
            profiles.update(
                {
                    "lanes": {
                        **old,
                        "profile_id": "lanes",
                        "sqlite_io_lanes": True,
                        "tool_timeout_seconds": 10,
                        "model_timeout_seconds": 10,
                    },
                    "short": {
                        **old,
                        "profile_id": "short",
                        "sqlite_io_lanes": True,
                        "tool_timeout_seconds": 3,
                        "model_timeout_seconds": 10,
                    },
                    "governed": {
                        **old,
                        "profile_id": "governed",
                        "sqlite_io_lanes": True,
                        "governance_version": "planning-governance.v1",
                        "governance": {
                            "semantic_compression": False,
                            "automatic_experience": False,
                        },
                    },
                }
            )
        app = create_app(
            f"sqlite:///{(tmp_path / 'lanes.sqlite').as_posix()}",
            tmp_path / "artifacts",
            ApiSecurity(api_key="lane-key", allowed_repository_roots=(str(tmp_path),)),
            include_run_api=False,
            planning_profiles=profiles,
            contract_review_adapter=adapter,
        )
        with TestClient(app) as client:
            client.headers["X-API-Key"] = "lane-key"
            app.state.contract_reviews.planning.retrieval._encoder = ContractEncoder()
            yield client, app

    return start


class LaneAdapter(Adapter):
    def __init__(self):
        super().__init__()
        self.model_entered = threading.Event()
        self.model_release = threading.Event()
        self.hold_model = False
        self.model_completed = []

    def action(self, data):
        marker = data["request"]
        if marker.startswith("model-b"):
            self.model_entered.set()
            if self.hold_model:
                assert self.model_release.wait(12), "test did not release model B"
            self.model_completed.append(data["input_id"])
        tools = {item["result"].get("tool") for item in data["observations"]}
        if marker.startswith("retrieve"):
            if "build_index" not in tools:
                return self.wrap("read_tool", arguments={"tool": "build_index"})
            if "retrieve" not in tools:
                return self.wrap(
                    "read_tool",
                    arguments={
                        "tool": "retrieve",
                        "query": "permission",
                        "mode": "keyword",
                        "limit": 5,
                    },
                )
        if "read_file" not in tools:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


def eventually(predicate, *, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    pytest.fail("condition did not become true within the bound")


def create_job(client, fixed_git, marker, *, profile="s2-test"):
    root, sha = fixed_git
    project_id = getattr(client, "_lane_project_id", None)
    if project_id is None:
        project = client.post(
            "/api/v1/projects", json={"name": marker, "repository_path": str(root)}
        )
        assert project.status_code == 201, project.text
        project_id = project.json()["id"]
        client._lane_project_id = project_id
    response = client.post(
        "/api/v1/planning-requests",
        json={
            "project_id": project_id,
            "request": marker,
            "execution_profile_id": profile,
            "source": {"kind": "git_commit", "commit_sha": sha},
        },
        headers={"Idempotency-Key": marker},
    )
    assert response.status_code == 202, response.text
    return response.json()["planning_id"]


def call_states(app):
    store = app.state.contract_reviews.store
    with store.read() as conn:
        return [
            {**row, "body": json.loads(row["body"])}
            for row in store.rows(conn, "SELECT * FROM contract_review_calls ORDER BY rowid")
        ]


def state(client, key):
    return client.get(f"/api/v1/planning-requests/{key}").json()


def delivered(client, key):
    value = state(client, key)
    if value["phase"] in {"failed", "blocked_runtime"}:
        pytest.fail(canonical(value))
    return value["phase"] == "delivered"


def save_trace(tmp_path, app, client, keys):
    store = app.state.contract_reviews.store
    with store.read() as conn:
        trace = {
            "states": {key: state(client, key) for key in keys},
            "runtime": dict(store.row(conn, "SELECT * FROM contract_review_runtime WHERE id=1")),
            "retrieval_slot": dict(
                store.row(conn, "SELECT * FROM planning_retrieval_slot_v1 WHERE id=1")
            ),
            "calls": call_states(app),
            "events": [
                dict(row)
                for row in store.rows(conn, "SELECT * FROM contract_review_events ORDER BY rowid")
            ],
        }
    (tmp_path / "worker-trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
    )


@pytest.mark.parametrize("blocked", ["retrieval", "model"])
def test_real_worker_two_jobs_progress_in_both_directions_and_keep_same_class_queued(
    app_client, fixed_git, monkeypatch, tmp_path, blocked
):
    adapter = LaneAdapter()
    adapter.hold_model = blocked == "model"
    retrieve_entered, retrieve_release = threading.Event(), threading.Event()
    ready, allow_retrieve = threading.Event(), threading.Event()
    reverse = blocked == "model"
    original_tool = PlanningRunner.tool

    def checkpoint_gate(runner, pending, sequence):
        if pending["arguments"]["tool"] == "retrieve" and reverse:
            # The real analysis action has already committed its tool intent.
            # Gate only before reservation to establish independently-ready inputs.
            ready.set()
            assert allow_retrieve.wait(12)
        return original_tool(runner, pending, sequence)

    monkeypatch.setattr(PlanningRunner, "tool", checkpoint_gate)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        sqlite_io_lanes=True,
        tool_timeout_seconds=10,
        model_timeout_seconds=10,
    ) as (client, app):
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        search = domain.retrieval.search

        def held_search(review_id, arguments):
            retrieve_entered.set()
            if not reverse:
                assert retrieve_release.wait(12), "test did not release retrieval A"
            return search(review_id, arguments)

        monkeypatch.setattr(domain.retrieval, "search", held_search)
        keys = []
        try:
            a = create_job(client, fixed_git, "retrieve-a")
            keys.append(a)
            assert (ready if reverse else retrieve_entered).wait(8)
            if reverse:
                with domain.store.read() as conn:
                    _, checkpoint = domain.checkpoint(conn, a)
                    assert checkpoint["pending_tool"]["arguments"]["tool"] == "retrieve"
            b = create_job(client, fixed_git, "model-b")
            keys.append(b)
            assert adapter.model_entered.wait(5), "different lane did not dispatch"
            if reverse:
                # Same-class third task stays queued, without reserving a model call.
                c = create_job(client, fixed_git, "model-c")
                keys.append(c)
                with domain.store.read() as conn:
                    job = domain.store.row(
                        conn,
                        "SELECT status FROM contract_review_jobs WHERE review_id=:id",
                        id=c,
                    )
                    assert job["status"] == "queued"
                allow_retrieve.set()
                assert retrieve_entered.wait(3), "held model blocked independent retrieval"
                eventually(
                    lambda: any(
                        row["body"]["review_id"] == a
                        and row["body"].get("io_lane") == "retrieval"
                        and row["status"] == "accepted"
                        for row in call_states(app)
                    )
                )
                assert not adapter.model_release.is_set()
                assert not any(row["body"]["review_id"] == c for row in call_states(app))
            else:
                eventually(lambda: delivered(client, b))
                assert not retrieve_release.is_set()
                with domain.store.read() as conn:
                    slot = domain.store.row(
                        conn, "SELECT * FROM planning_retrieval_slot_v1 WHERE id=1"
                    )
                    assert slot["call_id"] is not None
            retrieve_release.set()
            adapter.model_release.set()
            allow_retrieve.set()
            for key in keys:
                eventually(lambda key=key: delivered(client, key))
                plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
                assert plan["status"] == "complete" and plan["payload"]["work_items"]
            rows = call_states(app)
            assert any(
                row["body"].get("io_lane") == "retrieval" and row["body"]["review_id"] == a
                for row in rows
            )
            assert any(
                row["body"].get("io_lane") == "model" and row["body"]["review_id"] == b
                for row in rows
            )
            assert all(row["body"]["local_io_state"] == "quiesced" for row in rows)
            save_trace(tmp_path, app, client, keys)
        finally:
            retrieve_release.set()
            adapter.model_release.set()
            allow_retrieve.set()


def test_profiles_are_explicit_legacy_hash_and_mysql_storage_unchanged():
    base = {"profile_id": "old", "engine_version": "planning-engine.s3"}
    old = registered_profile(base)
    assert "sqlite_io_lanes" not in old
    assert registered_profile({**base, "sqlite_io_lanes": True}) == {
        **old,
        "sqlite_io_lanes": True,
    }
    assert digest(old) == digest(registered_profile(deepcopy(base)))
    assert len(MIGRATIONS) == 12
    with pytest.raises(ValueError):
        registered_profile({"profile_id": "old", "sqlite_io_lanes": True})
    for value in (False, 1, "true"):
        with pytest.raises(ValueError):
            registered_profile({**base, "sqlite_io_lanes": value})

    class MySQLStore:
        database = type("DB", (), {"is_mysql": True})()

        def transaction(self):
            pytest.fail("must not create or migrate a MySQL table")

    assert SQLitePlanningLanes.configure(MySQLStore(), enable=True) is None


def test_older_legacy_job_drains_pool_before_later_opt_in_is_admitted(
    multi_app, fixed_git, monkeypatch, tmp_path
):
    adapter = LaneAdapter()
    entered, release = threading.Event(), threading.Event()
    swept = threading.Event()
    watched = {}
    original_claim = SharedLedger.claim_parallel_planning

    def observe_real_claim(ledger):
        claimed = original_claim(ledger)
        if claimed is None and watched.get("old") and watched.get("new"):
            with ledger.store.read() as conn:
                rows = ledger.store.rows(
                    conn,
                    "SELECT status FROM contract_review_jobs WHERE review_id IN (:old,:new)",
                    old=watched["old"],
                    new=watched["new"],
                )
            if len(rows) == 2 and all(row["status"] == "queued" for row in rows):
                swept.set()
        return claimed

    monkeypatch.setattr(SharedLedger, "claim_parallel_planning", observe_real_claim)
    with multi_app(adapter) as (client, app):
        domain = app.state.contract_reviews.planning
        original = domain.retrieval.search

        def held(*args):
            entered.set()
            assert release.wait(12)
            return original(*args)

        monkeypatch.setattr(domain.retrieval, "search", held)
        try:
            a = create_job(client, fixed_git, "retrieve-a", profile="lanes")
            assert entered.wait(8)
            old = create_job(client, fixed_git, "model-b-old", profile="old")
            c = create_job(client, fixed_git, "model-c", profile="lanes")
            watched.update(old=old, new=c)
            assert swept.wait(5), "real scheduler did not preserve the older global job barrier"
            assert not adapter.model_entered.is_set()
            with domain.store.read() as conn:
                assert (
                    domain.store.row(
                        conn,
                        "SELECT status FROM contract_review_jobs WHERE review_id=:id",
                        id=old,
                    )["status"]
                    == "queued"
                )
                ledger = app.state.contract_reviews.worker.ledger
                lanes = domain.store.planning_lanes
                slot = lanes.row(conn)
                assert lanes.occupied(conn)
                assert slot["call_id"] and slot["execution_instance_id"]
                assert slot["owner_boot_id"] == ledger.boot_id
                held_call = domain.store.row(
                    conn, "SELECT body FROM contract_review_calls WHERE id=:id", id=slot["call_id"]
                )
                physical = json.loads(held_call["body"])
                assert physical["review_id"] == a
                assert physical["owner_boot_id"] == slot["owner_boot_id"]
                assert physical["execution_instance_id"] == slot["execution_instance_id"]
                assert physical["io_lane"] == "retrieval"
                assert physical["local_io_state"] == "running"
                assert not domain.knowledge.require_idle_owner(conn, ledger)
                local_tasks = getattr(domain, "local_tasks", None)
                if local_tasks is not None:
                    assert not local_tasks._idle(conn, ledger)
            assert not any(row["body"]["review_id"] == old for row in call_states(app))
            assert not any(row["body"]["review_id"] == c for row in call_states(app))
            release.set()
            eventually(lambda: delivered(client, a))
            eventually(lambda: delivered(client, old))
            eventually(lambda: delivered(client, c))
            with domain.store.read() as conn:
                assert not lanes.occupied(conn)
                finished_call = domain.store.row(
                    conn, "SELECT body FROM contract_review_calls WHERE id=:id", id=slot["call_id"]
                )
                assert json.loads(finished_call["body"])["local_io_state"] == "quiesced"
            dispatched_requests = [data.get("request") for data in adapter.requests]
            assert dispatched_requests.index("model-b-old") < dispatched_requests.index("model-c")
            save_trace(tmp_path, app, client, [a, old, c])
        finally:
            release.set()


def test_saturated_retrieval_wait_is_bounded_and_does_not_starve_model(
    multi_app, fixed_git, monkeypatch, tmp_path
):
    adapter = LaneAdapter()
    entered, release = threading.Event(), threading.Event()
    first = []
    with multi_app(adapter) as (client, app):
        domain = app.state.contract_reviews.planning
        original = domain.retrieval.search

        def held(review_id, arguments):
            if not first:
                first.append(review_id)
                entered.set()
                assert release.wait(12)
            return original(review_id, arguments)

        monkeypatch.setattr(domain.retrieval, "search", held)
        try:
            a = create_job(client, fixed_git, "retrieve-a", profile="lanes")
            assert entered.wait(8)
            c = create_job(client, fixed_git, "retrieve-c", profile="short")
            b = create_job(client, fixed_git, "model-b", profile="lanes")
            assert adapter.model_entered.wait(8), "same-class wait starved model job"
            eventually(lambda: state(client, c)["phase"] == "blocked_runtime")
            assert len(first) == 1 and not release.is_set()
            calls = [row for row in call_states(app) if row["body"]["review_id"] == c]
            assert not any(row["body"].get("io_lane") == "retrieval" for row in calls)
            with domain.store.read() as conn:
                job = domain.store.row(
                    conn, "SELECT * FROM contract_review_jobs WHERE review_id=:id", id=c
                )
                assert job["error_code"] == "PLANNING_IO_LANE_WAIT_EXCEEDED"
                assert json.loads(job["body"])["time_settled"] is True
                _, checkpoint = domain.checkpoint(conn, c)
                assert checkpoint["pending_tool"]["arguments"]["tool"] == "retrieve"
            eventually(lambda: delivered(client, b))
            release.set()
            eventually(lambda: delivered(client, a))
            save_trace(tmp_path, app, client, [a, b, c])
        finally:
            release.set()


def test_cancel_keeps_physical_retrieval_lease_until_real_exit_and_reopens(
    multi_app, fixed_git, monkeypatch, tmp_path
):
    entered, release = threading.Event(), threading.Event()
    adapter = LaneAdapter()
    with multi_app(adapter) as (client, app):
        domain = app.state.contract_reviews.planning
        original = domain.retrieval.search

        def held(*args):
            entered.set()
            assert release.wait(12)
            return original(*args)

        monkeypatch.setattr(domain.retrieval, "search", held)
        try:
            a = create_job(client, fixed_git, "retrieve-a", profile="lanes")
            assert entered.wait(8)
            worker = app.state.contract_reviews.worker
            with domain.store.read() as conn:
                slot = dict(
                    domain.store.row(conn, "SELECT * FROM planning_retrieval_slot_v1 WHERE id=1")
                )
            assert (
                worker.ledger.settle_call(
                    slot["call_id"],
                    "wrong-instance",
                    quiesced=True,
                    evidence="wrapper_thread_exited",
                )
                is False
            )
            before = state(client, a)
            cancelled = client.post(
                f"/api/v1/planning-requests/{a}/cancel",
                json={
                    "expected_input_id": before["input_id"],
                    "expected_control_version": before["control_version"],
                    "reason": "explicit test cancel",
                },
                headers={"Idempotency-Key": "cancel-a"},
            )
            assert cancelled.status_code == 202, cancelled.text
            with domain.store.read() as conn:
                assert (
                    domain.store.row(
                        conn,
                        "SELECT call_id FROM planning_retrieval_slot_v1 WHERE id=1",
                    )["call_id"]
                    == slot["call_id"]
                )
            b = create_job(client, fixed_git, "model-b", profile="lanes")
            eventually(lambda: delivered(client, b))
            assert not release.is_set()
            release.set()
            eventually(
                lambda: (
                    next(row for row in call_states(app) if row["id"] == slot["call_id"])["body"][
                        "local_io_state"
                    ]
                    == "quiesced"
                )
            )
            assert client.get(f"/api/v1/planning-requests/{a}/plan").status_code == 404
            prior_boot = worker.ledger.boot_id
            save_trace(tmp_path, app, client, [a, b])
        finally:
            release.set()
    with multi_app(LaneAdapter(), configured=False) as (client, app):
        assert state(client, a)["phase"] == "cancelled"
        assert delivered(client, b)
        worker = app.state.contract_reviews.worker
        assert worker.ledger.boot_id != prior_boot
        with app.state.contract_reviews.store.read() as conn:
            assert not app.state.contract_reviews.store.planning_lanes.occupied(conn)
        assert client.get(f"/api/v1/planning-requests/{a}/plan").status_code == 404


def test_offline_governance_can_opt_in_without_changing_old_profile(multi_app, fixed_git):
    with multi_app(LaneAdapter()) as (client, app):
        key = create_job(client, fixed_git, "model-governed", profile="governed")
        eventually(lambda: delivered(client, key))
        calls = [row for row in call_states(app) if row["body"]["review_id"] == key]
        assert calls and all(
            row["body"].get("io_policy") == "sqlite-planning-lanes.v1" for row in calls
        )
        profiles = app.state.contract_reviews.planning.profiles
        assert "sqlite_io_lanes" not in profiles["old"]
        assert profiles["governed"]["sqlite_io_lanes"] is True


def test_legacy_sqlite_v12_only_adds_sidecar_when_explicitly_enabled(multi_app, fixed_git):
    with multi_app(LaneAdapter(), configured=False) as (client, app):
        key = create_job(client, fixed_git, "model-old", profile="old")
        eventually(lambda: delivered(client, key))
        prior_plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
        store = app.state.contract_reviews.store
        with store.read() as conn:
            assert (
                store.row(
                    conn,
                    "SELECT name FROM sqlite_master WHERE name='planning_retrieval_slot_v1'",
                )
                is None
            )
            assert (
                len(store.rows(conn, "SELECT version FROM contract_review_schema_migrations")) == 12
            )
    with multi_app(LaneAdapter(), configured=True) as (client, app):
        assert client.get(f"/api/v1/planning-requests/{key}/plan").json() == prior_plan
        store = app.state.contract_reviews.store
        with store.read() as conn:
            assert store.planning_lanes is not None and not store.planning_lanes.occupied(conn)
            assert (
                len(store.rows(conn, "SELECT version FROM contract_review_schema_migrations")) == 12
            )


def test_startup_owner_change_alone_cannot_release_unconfirmed_retrieval(
    multi_app, fixed_git, tmp_path
):
    with multi_app(LaneAdapter()) as (client, app):
        key = create_job(client, fixed_git, "retrieve-old-owner", profile="lanes")
        eventually(lambda: delivered(client, key))
        call = next(row for row in call_states(app) if row["body"].get("io_lane") == "retrieval")
        assert call["body"]["local_io_state"] == "quiesced"
        old_boot = app.state.contract_reviews.worker.ledger.boot_id
    # Fault injection removes only the recorded local proof from this otherwise
    # real historical call. Its original host process is verifiably still alive.
    body = deepcopy(call["body"])
    body["local_io_state"] = "unconfirmed"
    body["maintenance_evidence"] = []
    with sqlite3.connect(tmp_path / "lanes.sqlite") as conn:
        conn.execute(
            "UPDATE contract_review_calls SET status='UNKNOWN',body=? WHERE id=?",
            (canonical(body), call["id"]),
        )
        conn.execute(
            "UPDATE planning_retrieval_slot_v1 SET call_id=?,execution_instance_id=?,"
            "owner_boot_id=? WHERE id=1",
            (call["id"], body["execution_instance_id"], old_boot),
        )
    with multi_app(LaneAdapter(), configured=False) as (client, app):
        worker = app.state.contract_reviews.worker
        store = app.state.contract_reviews.store
        assert worker.ledger.boot_id != old_boot
        with store.read() as conn:
            assert store.planning_lanes.row(conn)["call_id"] == call["id"]
            assert (
                store.row(
                    conn,
                    "SELECT status FROM contract_review_calls WHERE id=:id",
                    id=call["id"],
                )["status"]
                == "UNKNOWN"
            )
        # The original app's close above actually joined its physical wrapper;
        # supplying that separate evidence releases capacity, never accepts UNKNOWN.
        assert worker.ledger.settle_call(
            call["id"],
            body["execution_instance_id"],
            quiesced=True,
            evidence="wrapper_thread_exited",
        )
        with store.read() as conn:
            assert not store.planning_lanes.occupied(conn)
            assert (
                store.row(
                    conn,
                    "SELECT status FROM contract_review_calls WHERE id=:id",
                    id=call["id"],
                )["status"]
                == "UNKNOWN"
            )


def test_live_provider_and_purpose_do_not_gain_opt_in_capacity():
    frozen = {
        "work_kind": "planning",
        "execution_profile": {
            "sqlite_io_lanes": True,
            "engine_version": "planning-engine.s3",
            "execution_mode": "test",
        },
    }
    assert eligible(frozen)
    for change in (
        {"execution_mode": "live"},
        {"provider_binding": {}},
        {"sqlite_io_lanes": False},
    ):
        candidate = deepcopy(frozen)
        candidate["execution_profile"].update(change)
        assert not eligible(candidate)
