"""Exercise actual planning cancellation and upstream loss on a bound HTTP/1.1 fixture."""

import ctypes
import json
import os
import threading
import time
from pathlib import Path

import pytest
from test_provider_connection_reuse import tcp_server as tcp_server
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, command, get, wait
from test_s2 import app_client as app_client

from specflow.contract_review.provider import OpenAIReviewAdapter
from specflow.llm.providers.config import OpenAICompatibleConfig


class ScriptedReply(Adapter):
    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


class OnlyThisServer:
    """Worker's test adapter sends via the real synchronous adapter to the fixture socket."""

    execution_mode = "test"

    def __init__(self, server, *, reuse):
        self.config = OpenAICompatibleConfig(
            server.base_url, "fixture-only", "controlled-planning", 12
        )
        self.shared = OpenAIReviewAdapter(self.config) if reuse else None
        self.active = 0
        self.peak = 0
        self.entered_total = 0
        self.lock = threading.Lock()

    def complete(self, payload):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.entered_total += 1
        adapter = self.shared or OpenAIReviewAdapter(self.config)
        try:
            return adapter.complete(
                payload,
                profile={
                    "provider_binding": adapter.binding,
                    "model": self.config.model,
                    "execution_mode": adapter.execution_mode,
                    "max_output_tokens": payload["max_tokens"],
                },
            )
        finally:
            if self.shared is None:
                assert adapter.close()
            with self.lock:
                self.active -= 1

    def close(self):
        if self.shared is not None:
            assert self.shared.close()


def eventually(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "fixture resources did not reach the expected state"
        time.sleep(0.015)


def project_request(client, fixed_git):
    root, sha = fixed_git
    project = client.post(
        "/api/v1/projects", json={"name": "transport", "repository_path": str(root)}
    )
    assert project.status_code == 201, project.text
    return {
        "project_id": project.json()["id"],
        "execution_profile_id": "s2-test",
        "source": {"kind": "git_commit", "commit_sha": sha},
    }


def submit(client, base, key):
    response = client.post(
        "/api/v1/planning-requests",
        json={**base, "request": "核对设置入口并给出实施计划。" + key},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    return response.json()


def control(client, key, action, nonce):
    state = get(client, key)
    return command(
        client,
        key,
        action,
        {
            "expected_input_id": state["input_id"],
            "expected_control_version": state["control_version"],
            "reason": "固定离线资源验收。",
        },
        nonce,
    )


def observed_call(domain, job):
    with domain.store.read() as conn:
        rows = (
            conn.exec_driver_sql(
                "SELECT id,status,body FROM contract_review_calls WHERE job_id=? ORDER BY rowid",
                (job,),
            )
            .mappings()
            .all()
        )
        return [(row["id"], row["status"], json.loads(row["body"])) for row in rows]


def process_resources():
    if os.name == "nt":
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t)
                for name in (
                    "peak_working",
                    "working",
                    "peak_paged",
                    "paged",
                    "peak_nonpaged",
                    "nonpaged",
                    "pagefile",
                    "peak_pagefile",
                )
            ]

        handle = wintypes.HANDLE(-1)
        handles = wintypes.DWORD()
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        assert ctypes.windll.kernel32.GetProcessHandleCount(handle, ctypes.byref(handles))
        assert ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        return {"rss_bytes": counters.working, "process_handles": handles.value}
    if Path("/proc/self/statm").exists():
        resident = int(Path("/proc/self/statm").read_text().split()[1])
        return {
            "rss_bytes": resident * os.sysconf("SC_PAGE_SIZE"),
            "process_fds": len(list(Path("/proc/self/fd").iterdir())),
        }
    return {"process_metrics": "unavailable"}


def test_physical_upstream_disconnect_after_timeout_is_not_retried(
    app_client, fixed_git, tcp_server, record_property
):
    entered, release = threading.Event(), threading.Event()
    reply = ScriptedReply()

    def drop_then_recover(payload):
        if not entered.is_set():
            entered.set()
            assert release.wait(10)
            return "disconnect", ""
        return "valid", reply.complete(payload)["content"]

    tcp_server.model_callback = drop_then_recover
    adapter = OnlyThisServer(tcp_server, reuse=True)
    try:
        with app_client(adapter, model_timeout_seconds=0.8) as (client, app):
            domain = app.state.contract_reviews.planning
            base = project_request(client, fixed_git)
            failed = submit(client, base, "upstream-first")
            key, job = failed["planning_id"], failed["job_id"]
            try:
                assert entered.wait(8)
                blocked = wait(client, key, ("blocked_runtime",))
                assert blocked["error_code"] == "CALL_RESULT_UNKNOWN"
                refused = control(client, key, "resume", "same-input-unknown")
                assert (
                    refused.status_code == 409
                    and refused.json()["error"]["code"] == "CALL_RESULT_UNKNOWN"
                )
                original = observed_call(domain, job)
                assert len(original) == 1 and adapter.active == 1
            finally:
                release.set()

            def physically_settled():
                rows = observed_call(domain, job)
                return len(rows) == 1 and rows[0][2]["local_io_state"] == "quiesced"

            eventually(physically_settled)
            rows = observed_call(domain, job)
            assert rows[0][0] == original[0][0] and rows[0][2]["remote_outcome"] == "unknown"
            assert adapter.active == 0 and len(tcp_server.requests) == 1
            assert get(client, key)["current_plan_id"] is None
            next_job = submit(client, base, "explicit-new-task")
            wait(client, next_job["planning_id"], ("delivered",))
            assert len(observed_call(domain, job)) == 1
            record_property("old_call_id", rows[0][0])
            record_property("old_physical_calls", 1)
            record_property("old_remote_outcome", rows[0][2]["remote_outcome"])
            record_property("new_task_connections", tcp_server.accepts)
    finally:
        release.set()
        adapter.close()
    eventually(lambda: tcp_server.active_connections == 0)


@pytest.mark.parametrize("reuse", [False, True], ids=["fresh", "pooled"])
def test_same_cancellation_burst_respects_physical_ownership(
    app_client, fixed_git, tcp_server, reuse, record_property
):
    adapter = OnlyThisServer(tcp_server, reuse=reuse)
    replies = ScriptedReply()
    next_gate = []

    def scripted(payload):
        if next_gate:
            entered, release = next_gate.pop()
            entered.set()
            assert release.wait(12)
        return "valid", replies.complete(payload)["content"]

    tcp_server.model_callback = scripted
    observations = []

    def sample(stage):
        observations.append(
            {
                "stage": stage,
                "network_requests": len(tcp_server.requests),
                "tcp_accepts": tcp_server.accepts,
                "connections": tcp_server.active_connections,
                "physical_active": adapter.active,
                **process_resources(),
            }
        )

    sample("start")
    try:
        with app_client(adapter, model_timeout_seconds=15) as (client, app):
            domain = app.state.contract_reviews.planning
            base = project_request(client, fixed_git)
            for i in range(4):
                entered, release = threading.Event(), threading.Event()
                next_gate.append((entered, release))
                running = submit(client, base, f"wave-{i}-running")
                try:
                    assert entered.wait(8)
                    queued = [submit(client, base, f"wave-{i}-queued-{n}") for n in range(2)]
                    survivor = submit(client, base, f"wave-{i}-survives")
                    for item in (running, *queued):
                        response = control(
                            client, item["planning_id"], "cancel", "cancel-" + item["planning_id"]
                        )
                        assert response.status_code == 202, response.text
                    assert adapter.active == 1
                    sample(f"wave-{i}-cancelled-physical-held")
                finally:
                    release.set()
                done = wait(client, survivor["planning_id"], ("delivered",))
                final = client.get(
                    f"/api/v1/planning-requests/{survivor['planning_id']}/plan"
                ).json()
                assert (
                    final["plan_id"] == done["current_plan_id"] and final["payload"]["work_items"]
                )
                assert any(ref["path"] == "settings.ts" for ref in final["evidence"])
                assert all(
                    get(client, item["planning_id"])["current_plan_id"] is None
                    for item in (running, *queued)
                )
                assert len(observed_call(domain, running["job_id"])) == 1
                assert all(not observed_call(domain, item["job_id"]) for item in queued)
                eventually(
                    lambda: adapter.active == 0 and tcp_server.active_connections <= int(reuse)
                )
                sample(f"wave-{i}-settled")
    finally:
        if next_gate:
            next_gate[-1][1].set()
        adapter.close()
    eventually(lambda: tcp_server.active_connections == 0)
    sample("after-close")
    assert adapter.active == 0 and adapter.peak == 1
    expected_requests = 4 * (
        1 + 3
    )  # one physically cancelled call, plus investigate/propose/review
    assert len(tcp_server.requests) == adapter.entered_total == expected_requests
    assert tcp_server.accepts == (1 if reuse else expected_requests)
    record_property("jobs", 16)
    record_property("cancelled", 12)
    record_property("complete", 4)
    record_property("observations", json.dumps(observations))
