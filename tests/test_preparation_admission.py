"""Actual authenticated API/SQLite with Event-controlled slow Git preparation."""

import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import ReviewError
from specflow.preparation import PreparationGate, PreparationLimits


@pytest.fixture
def intake_client(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "settings.ts").write_text("export const configurable = true;\n", encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
    )

    def git(*arguments):
        return (
            subprocess.run(
                ["git", "-C", str(root), "-c", "commit.gpgsign=false", *arguments],
                env=env,
                capture_output=True,
                timeout=10,
                check=True,
            )
            .stdout.decode()
            .strip()
        )

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "Read-only intake fixture")
    app = create_app(
        f"sqlite:///{(tmp_path / 'app.sqlite').as_posix()}",
        tmp_path / "artifacts",
        ApiSecurity(api_key="intake-test-key", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={
            "p": {
                "profile_id": "p",
                "engine_version": "planning-engine.s2",
                "protocol_version": "planning.s2.v1",
            }
        },
    )
    with TestClient(app) as client:
        client.headers["X-API-Key"] = "intake-test-key"
        project = client.post(
            "/api/v1/projects", json={"name": "intake", "repository_path": str(root)}
        )
        assert project.status_code == 201
        body = {
            "project_id": project.json()["id"],
            "request": "给出普通需求计划。",
            "execution_profile_id": "p",
            "source": {"kind": "git_commit", "commit_sha": git("rev-parse", "HEAD")},
        }
        yield client, app, body


@pytest.mark.parametrize("light", ["get", "control"])
def test_light_api_finishes_before_held_preparation_releases(intake_client, monkeypatch, light):
    import anyio

    client, app, body = intake_client
    seeded = client.post(
        "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "seed"}
    ).json()
    entered, release, lock = threading.Event(), threading.Event(), threading.Lock()
    count = 0
    original = app.state.contract_reviews.planning.sources.prepare

    def held(*arguments):
        nonlocal count
        with lock:
            count += 1
            if count == 2:
                entered.set()
        assert release.wait(6)
        return original(*arguments)

    async def resize(value=None):
        limiter = anyio.to_thread.current_default_thread_limiter()
        previous = limiter.total_tokens
        if value is not None:
            limiter.total_tokens = value
        return previous

    old = client.portal.call(resize, 2)
    monkeypatch.setattr(app.state.contract_reviews.planning.sources, "prepare", held)
    finished = threading.Event()

    def light_request():
        try:
            if light == "get":
                return client.get(f"/api/v1/planning-requests/{seeded['planning_id']}")
            return client.post(
                f"/api/v1/planning-requests/{seeded['planning_id']}/pause",
                json={
                    "expected_input_id": seeded["input_id"],
                    "expected_control_version": 1,
                    "reason": "受压期间暂停。",
                },
                headers={"Idempotency-Key": "pause"},
            )
        finally:
            finished.set()

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [
            pool.submit(
                client.post,
                "/api/v1/planning-requests",
                json=body,
                headers={"Idempotency-Key": "slow-" + str(index)},
            )
            for index in range(2)
        ]
        try:
            assert entered.wait(3)
            future = pool.submit(light_request)
            assert finished.wait(1), "Light API is queued behind held preparation work"
            assert future.result().status_code in (200, 202)
        finally:
            release.set()
            for future in futures:
                assert future.result(timeout=5).status_code == 202
            client.portal.call(resize, old)


async def observed(predicate):
    import anyio

    with anyio.fail_after(3):
        while not predicate():
            await anyio.sleep(0)


def test_bounded_waiting_timeout_and_exception_recovery():
    import anyio

    async def scenario():
        gate = PreparationGate(PreparationLimits(1, 1, 0.1, 0.1))
        entered, release, never = threading.Event(), threading.Event(), threading.Event()
        queued_done = anyio.Event()
        errors = []

        def held():
            entered.set()
            assert release.wait(4)

        async def queued():
            try:
                await gate.run(never.set)
            except ReviewError as error:
                errors.append(error.code)
            finally:
                queued_done.set()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(gate.run, held)
            await observed(entered.is_set)
            tasks.start_soon(queued)
            await observed(lambda: gate.waiting == 1)
            with pytest.raises(ReviewError) as rejected:
                await gate.run(never.set)
            assert rejected.value.code == "PREPARATION_BUSY"
            await queued_done.wait()
            assert errors == ["PREPARATION_QUEUE_TIMEOUT"] and not never.is_set()
            assert gate.snapshot()["physical_active"] == 1
            release.set()

        def broken():
            raise ValueError("controlled operation failure")

        with pytest.raises(ValueError):
            await gate.run(broken)
        assert await gate.run(lambda: 42) == 42
        assert await gate.close() and gate.snapshot()["physical_active"] == 0

    anyio.run(scenario)


@pytest.mark.parametrize("cancel_running", [False, True])
def test_waiting_and_running_cancel_do_not_release_physical_work_early(cancel_running):
    import anyio

    async def scenario():
        gate = PreparationGate(PreparationLimits(1, 1, 2, 0.01))
        entered, release, queued_called = threading.Event(), threading.Event(), threading.Event()
        scopes = {}
        done = anyio.Event()

        def held():
            entered.set()
            assert release.wait(4)

        async def cancellable(operation):
            with anyio.CancelScope() as scope:
                scopes["cancel"] = scope
                try:
                    await gate.run(operation)
                finally:
                    done.set()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(cancellable if cancel_running else gate.run, held)
            await observed(entered.is_set)
            if not cancel_running:
                tasks.start_soon(cancellable, queued_called.set)
                await observed(lambda: gate.waiting == 1)
            scopes["cancel"].cancel()
            if not cancel_running:
                await done.wait()
                assert not queued_called.is_set() and gate.waiting == 0
            else:
                assert not done.is_set()
            assert gate.snapshot()["physical_active"] == 1
            assert not await gate.close()
            assert gate.phase == "draining" and not gate.quiescent.is_set()
            with pytest.raises(ReviewError) as stopped:
                await gate.run(queued_called.set)
            assert stopped.value.code == "PREPARATION_CLOSED"
            release.set()
        assert gate.snapshot()["physical_active"] == 0 and gate.running == 0
        assert await gate.close()

    anyio.run(scenario)


def test_committed_idempotency_and_conflict_bypass_saturated_gate(intake_client, monkeypatch):
    client, app, body = intake_client
    seeded = client.post(
        "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "committed"}
    )
    assert seeded.status_code == 202
    entered, release, lock = threading.Event(), threading.Event(), threading.Lock()
    count = 0
    original = app.state.contract_reviews.planning.sources.prepare

    def held(*args):
        nonlocal count
        with lock:
            count += 1
            if count == 2:
                entered.set()
        assert release.wait(6)
        return original(*args)

    monkeypatch.setattr(app.state.contract_reviews.planning.sources, "prepare", held)
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(
                client.post,
                "/api/v1/planning-requests",
                json=body,
                headers={"Idempotency-Key": "held-" + str(index)},
            )
            for index in range(6)
        ]
        try:
            assert entered.wait(3)
            client.portal.call(observed, lambda: app.state.preparations.waiting == 4)
            repeated = client.post(
                "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "committed"}
            )
            assert repeated.status_code == 202 and repeated.json() == seeded.json()
            conflict = client.post(
                "/api/v1/planning-requests",
                json={**body, "request": "different"},
                headers={"Idempotency-Key": "committed"},
            )
            assert (
                conflict.status_code == 409
                and conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
            )
            busy = client.post(
                "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "too-many"}
            )
            assert busy.status_code == 429 and busy.json()["error"]["code"] == "PREPARATION_BUSY"
            assert count == 2
        finally:
            release.set()
            responses = [future.result(timeout=5) for future in futures]
            assert sum(response.status_code == 202 for response in responses) >= 2
            for response in responses:
                assert response.status_code == 202 or (
                    response.status_code == 503
                    and response.json()["error"]["code"] == "PREPARATION_QUEUE_TIMEOUT"
                )


def test_app_shutdown_drains_then_releases_lock_and_engine_exactly_once(tmp_path, monkeypatch):
    from specflow.contract_review.instance_lock import InstanceLock

    app = create_app(
        f"sqlite:///{(tmp_path / 'close.sqlite').as_posix()}",
        tmp_path / "artifacts",
        ApiSecurity(api_key="close-key", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={"p": {"profile_id": "p"}},
        preparation_limits=PreparationLimits(1, 1, 2, 0.01),
    )
    entered, release, closed = threading.Event(), threading.Event(), threading.Event()
    calls = []
    original_release = InstanceLock.release

    def release_lock(self):
        calls.append("lock")
        return original_release(self)

    monkeypatch.setattr(InstanceLock, "release", release_lock)
    client = TestClient(app)
    client.__enter__()
    original_dispose = app.state.database.engine.dispose

    def dispose():
        calls.append("engine")
        original_dispose()
        closed.set()

    monkeypatch.setattr(app.state.database.engine, "dispose", dispose)

    def held():
        entered.set()
        assert release.wait(5)

    async def admitted():
        await app.state.preparations.run(held)

    future = client.portal.start_task_soon(admitted)
    assert entered.wait(2)
    with ThreadPoolExecutor(max_workers=1) as pool:
        exit_future = pool.submit(client.__exit__, None, None, None)
        try:
            # Observe the explicit grace-expiry state while physical work is held.
            deadline = __import__("time").monotonic() + 2
            while (
                app.state.shutdown_phase != "draining" and __import__("time").monotonic() < deadline
            ):
                closed.wait(0.005)
            assert app.state.shutdown_phase == "draining"
            assert app.state.preparations.snapshot()["physical_active"] == 1
            assert not closed.is_set() and calls == []
        finally:
            release.set()
            future.result(timeout=3)
            exit_future.result(timeout=3)
    assert closed.wait(2) and calls == ["lock", "engine"]
    assert app.state.shutdown_phase == "closed"
