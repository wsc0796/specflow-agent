"""Independent review counterexamples for host cancellation and shutdown receipts."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import anyio
import pytest
from fastapi.testclient import TestClient
from test_preparation_admission import intake_client as intake_client

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import ReviewError
from specflow.preparation import PreparationGate, PreparationLimits


async def until(predicate):
    with anyio.fail_after(2):
        while not predicate():
            await anyio.sleep(0)


def test_native_task_cancel_retains_running_physical_ticket_until_actual_end():
    async def scenario():
        gate = PreparationGate(PreparationLimits(1, 0, 1, 0.01))
        entered, release, ended = threading.Event(), threading.Event(), threading.Event()

        def held():
            entered.set()
            try:
                assert release.wait(4)
            finally:
                ended.set()

        task = asyncio.create_task(gate.run(held))
        try:
            await until(entered.is_set)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert gate.snapshot()["running"] == gate.snapshot()["physical_active"] == 1
            with pytest.raises(ReviewError) as busy:
                await gate.run(lambda: None)
            assert busy.value.code == "PREPARATION_BUSY"
            assert not await gate.close() and gate.phase == "draining"
            assert not gate.quiescent.is_set()
        finally:
            release.set()
            await until(ended.is_set)
        await until(lambda: gate.snapshot()["physical_active"] == 0)
        assert gate.running == 0 and await gate.close()

    anyio.run(scenario)


def test_physical_completion_does_not_wait_for_busy_event_loop(monkeypatch):
    entered, release, wrapper_exited = threading.Event(), threading.Event(), threading.Event()
    original = anyio.to_thread.run_sync

    async def observed_run_sync(function, *args, **kwargs):
        def observed_wrapper():
            try:
                return function(*args)
            finally:
                wrapper_exited.set()

        return await original(observed_wrapper, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", observed_run_sync)

    async def scenario():
        gate = PreparationGate(PreparationLimits(1, 0, 1, 0.01))

        def held():
            entered.set()
            assert release.wait(3)

        task = asyncio.create_task(gate.run(held))
        try:
            await until(entered.is_set)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            release.set()
            # Deliberately occupy the loop during synchronous host cleanup.
            # Physical completion must not require a callback on this loop.
            assert wrapper_exited.wait(0.5)
        finally:
            release.set()
            await until(wrapper_exited.is_set)
        assert gate.quiescent.is_set() and gate.running == 0

    anyio.run(scenario)


def test_expired_queued_work_is_not_started_when_completion_is_observed_late():
    async def scenario():
        gate = PreparationGate(PreparationLimits(1, 1, 0.02, 1))
        entered, release, queued_called = threading.Event(), threading.Event(), threading.Event()

        def held():
            entered.set()
            assert release.wait(3)

        held_task = asyncio.create_task(gate.run(held))
        try:
            await until(entered.is_set)
            queued = asyncio.create_task(gate.run(queued_called.set))
            await until(lambda: gate.waiting == 1)
            release.set()
            await held_task
            with pytest.raises(ReviewError) as expired:
                await queued
            assert expired.value.code == "PREPARATION_QUEUE_TIMEOUT"
            assert not queued_called.is_set()
        finally:
            release.set()
            await held_task
        assert await gate.close()

    anyio.run(scenario)


def test_false_adapter_drain_receipt_does_not_release_resources(tmp_path, monkeypatch):
    waited, physical_end, disposed = threading.Event(), threading.Event(), threading.Event()

    class Owned:
        execution_mode = "test"

        def complete(self, _):
            raise AssertionError("No model work expected")

        def close(self):
            return False

        def wait_closed(self):
            waited.set()
            return physical_end.is_set()

    app = create_app(
        f"sqlite:///{(tmp_path / 'false-close.sqlite').as_posix()}",
        tmp_path / "artifacts",
        ApiSecurity(api_key="receipt-test", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={"p": {"profile_id": "p"}},
        contract_review_adapter=Owned(),
        contract_review_adapter_owned=True,
    )
    count = []
    try:
        with TestClient(app):
            original = app.state.database.engine.dispose

            def dispose():
                count.append("dispose")
                original()
                disposed.set()

            monkeypatch.setattr(app.state.database.engine, "dispose", dispose)
        assert waited.wait(1)
        assert not disposed.wait(0.2) and app.state.shutdown_phase != "closed"
    finally:
        physical_end.set()
    assert disposed.wait(2) and count == ["dispose"]
    assert app.state.shutdown_phase == "closed"


def test_shutdown_stops_worker_dispatch_before_held_preparation_drains(
    tmp_path, monkeypatch, intake_client
):
    _, source_app, body = intake_client
    called, entered, release, allow_claim = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )

    class Controlled:
        execution_mode = "test"

        def complete(self, _):
            called.set()
            return {"content": "{}", "usage": {}}

    app = create_app(
        f"sqlite:///{(tmp_path / 'stop.sqlite').as_posix()}",
        tmp_path / "artifacts-stop",
        ApiSecurity(api_key="stop-test", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={"p": {"profile_id": "p"}},
        contract_review_adapter=Controlled(),
        preparation_limits=PreparationLimits(1, 1, 1, 0.01),
    )
    client = TestClient(app)
    client.__enter__()
    worker = app.state.contract_reviews.worker
    claim = worker.ledger.claim
    monkeypatch.setattr(worker.ledger, "claim", lambda: claim() if allow_claim.is_set() else None)
    with source_app.state.contract_reviews.store.read() as conn:
        repository = conn.exec_driver_sql("SELECT repository_path FROM projects").scalar()
    client.headers["X-API-Key"] = "stop-test"
    project = client.post("/api/v1/projects", json={"name": "stop", "repository_path": repository})
    body = {**body, "project_id": project.json()["id"]}
    accepted = client.post(
        "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "queued"}
    )
    assert accepted.status_code == 202

    def held():
        entered.set()
        assert release.wait(5)

    future = client.portal.start_task_soon(app.state.preparations.run, held)
    assert entered.wait(2)
    with ThreadPoolExecutor(max_workers=1) as pool:
        close = pool.submit(client.__exit__, None, None, None)
        try:
            deadline = time.monotonic() + 2
            while app.state.shutdown_phase != "draining" and time.monotonic() < deadline:
                called.wait(0.005)
            assert app.state.shutdown_phase == "draining"
            allow_claim.set()
            assert not called.wait(0.3)
            assert worker.stop_event.is_set()
        finally:
            release.set()
            future.result(timeout=3)
            close.result(timeout=3)
