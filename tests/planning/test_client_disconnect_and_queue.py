"""A submitted planning job belongs to its input; client loss and explicit cancel differ."""

import http.client
import json
import socket
import threading
import time
from contextlib import contextmanager

import uvicorn
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, command, get, wait
from test_s2 import app_client as app_client
from test_s3 import s3_create


class HoldFirstCall(Adapter):
    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def complete(self, payload):
        if not self.entered.is_set():
            self.entered.set()
            assert self.release.wait(15), "the test did not release the physical call"
        return super().complete(payload)

    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


@contextmanager
def frontend_listener(app):
    # TestClient already owns the application lifespan and its real background Worker.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, lifespan="off", ws="none", log_config=None, access_log=False)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 6
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.01)
            yield listener.getsockname()
        finally:
            server.should_exit = True
            thread.join(timeout=6)
            assert not thread.is_alive()


def test_frontend_disconnect_after_202_keeps_job_and_result(app_client, fixed_git, record_property):
    held = HoldFirstCall()
    with app_client(held, model_timeout_seconds=20) as (observer, app):
        root, sha = fixed_git
        project = observer.post(
            "/api/v1/projects", json={"name": "front", "repository_path": str(root)}
        )
        assert project.status_code == 201
        body = {
            "project_id": project.json()["id"],
            "request": "保留管理员要求并给出带来源的计划。",
            "source": {"kind": "git_commit", "commit_sha": sha},
            "execution_profile_id": "s2-test",
        }
        with frontend_listener(app) as (host, port):
            conn = http.client.HTTPConnection(host, port, timeout=8)
            try:
                conn.request(
                    "POST",
                    "/api/v1/planning-requests",
                    json.dumps(body).encode(),
                    {
                        "Content-Type": "application/json",
                        "X-API-Key": "s2-key",
                        "Idempotency-Key": "front",
                    },
                )
                response = conn.getresponse()
                accepted = json.loads(response.read())
                assert response.status == 202, accepted
                assert held.entered.wait(8)
                conn.close()  # the submitting browser disappears before the model returns
                key = accepted["planning_id"]
                during = get(observer, key)
                assert (
                    during["current_plan_id"] is None and during["input_id"] == accepted["input_id"]
                )
            finally:
                conn.close()
                held.release.set()
        done = wait(observer, key, ("delivered",))
        plan = observer.get(f"/api/v1/planning-requests/{key}/plan").json()
        assert plan["status"] == "complete" and plan["input_id"] == accepted["input_id"]
        assert done["current_plan_id"] == plan["plan_id"] and plan["payload"]["work_items"]
        assert any(e["path"] == "settings.ts" for e in plan["evidence"])
        record_property("client_disconnected_before_release", True)
        record_property("read_back_phase", done["phase"])


def test_explicit_cancel_of_queued_job_never_dispatches(app_client, fixed_git, record_property):
    held = HoldFirstCall()
    with app_client(held, model_timeout_seconds=20) as (client, app):
        first, task = s3_create(client, fixed_git, key="holds-worker")
        domain = app.state.contract_reviews.planning

        def submit(request, key):
            response = client.post(
                "/api/v1/planning-requests",
                json={**task, "request": request},
                headers={"Idempotency-Key": key},
            )
            assert response.status_code == 202, response.text
            return response.json()

        try:
            assert held.entered.wait(8)
            queued = submit("排队后取消这一项调查。", "cancel-before-dispatch")
            key = queued["planning_id"]
            with domain.store.read() as conn:
                state = conn.exec_driver_sql(
                    "SELECT status FROM contract_review_jobs WHERE id=?", (queued["job_id"],)
                ).scalar_one()
                assert state == "queued"
            before = get(client, key)
            cancelled = command(
                client,
                key,
                "cancel",
                {
                    "expected_input_id": before["input_id"],
                    "expected_control_version": before["control_version"],
                    "reason": "排队期间明确取消。",
                },
                "cancel-queued",
            )
            assert cancelled.status_code == 202, cancelled.text
        finally:
            held.release.set()
        wait(client, first["planning_id"], ("delivered",))
        sentinel = submit("取消后继续处理的独立调查。", "after-cancel")
        wait(client, sentinel["planning_id"], ("delivered",))
        after = get(client, key)
        assert after["phase"] == "cancelled" and after["current_plan_id"] is None
        with domain.store.read() as conn:
            calls = conn.exec_driver_sql(
                "SELECT count(*) FROM contract_review_calls WHERE job_id=?", (queued["job_id"],)
            ).scalar_one()
        assert calls == 0
        record_property("cancelled_queued_job_calls", calls)
