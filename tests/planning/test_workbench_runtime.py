"""No-network live assembly, persistent money safety and actual shared Worker wiring."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from test_runtime_evaluation import trial_source as trial_source
from test_s1 import fixed_git as fixed_git

from specflow.contract_review.common import canonical, digest
from specflow.contract_review.provider import ProviderFailure
from specflow.planning.controlled_trial import ControlledTrialModel
from specflow.planning.workbench_guard import WorkbenchLedger, WorkbenchPolicy
from specflow.planning.workbench_runtime import PROFILE_ID, preflight, workbench_app

ENV = {
    "SPECFLOW_LLM_BASE_URL": "https://api.deepseek.com",
    "SPECFLOW_LLM_API_KEY": "test-not-a-real-key",
    "SPECFLOW_LLM_MODEL": "deepseek-flash",
}


def policy(**changes):
    now = datetime.now(UTC)
    return WorkbenchPolicy(
        authorization="test-separate-authorization",
        not_before=(now - timedelta(minutes=1)).isoformat(),
        expires=(now + timedelta(hours=1)).isoformat(),
        max_cost_micro_usd=500000,
        call_limit=24,
        dispatch_enabled=True,
        **changes,
    )


def unit_ledger(tmp_path, monkeypatch, auth=None):
    result = WorkbenchLedger(
        tmp_path / "budget.sqlite", auth or policy(), tmp_path / "worker.sqlite"
    )
    monkeypatch.setattr(result, "verify_worker", lambda *_: None)
    return result


def reserve(ledger, number):
    wire, profile = {"max_tokens": 8000}, {"model": "unit"}
    identity = {
        "trial_id": ledger.policy.trial_id,
        "profile_hash": digest(profile),
        "call_id": f"call-{number}",
        "instance_id": f"instance-{number}",
    }
    ledger.reserve(identity, wire, profile)
    return identity, wire


def settle(ledger, identity, wire):
    ledger.transport_started(identity, wire)
    usage = {
        "prompt_tokens": 100,
        "completion_tokens": 10,
        "total_tokens": 110,
        "prompt_cache_hit_tokens": 20,
        "prompt_cache_miss_tokens": 80,
    }
    ledger.response_identity(
        identity["call_id"], canonical({"model": "deepseek-flash", "usage": usage}).encode(), True
    )
    ledger.received(identity["call_id"], {"usage": {"input_tokens": 100, "output_tokens": 10}})


def test_disabled_startup_get_and_create_never_touch_transport(tmp_path, fixed_git):
    root, sha = fixed_git
    calls = []
    app = workbench_app(
        tmp_path / "runtime",
        repository_roots=[root],
        environment=ENV,
        api_key="local-test",
        transport=httpx.MockTransport(lambda req: calls.append(req)),
    )
    result = preflight(tmp_path / "runtime", [root], tmp_path / "absent.json", environment=ENV)
    assert (
        result["network_requests"] == 0
        and result["blocked_reason"] == "WORKBENCH_AUTHORIZATION_REQUIRED"
    )
    with TestClient(app, headers={"X-API-Key": "local-test"}) as client:
        assert client.get("/api/v1/ui/bootstrap", headers={"X-API-Key": "wrong"}).status_code == 401
        assert (
            client.post(
                "/api/v1/planning-requests", json={}, headers={"X-API-Key": "wrong"}
            ).status_code
            == 401
        )
        bootstrap = client.get("/api/v1/ui/bootstrap").json()
        assert bootstrap["execution_mode"] == "live"
        assert bootstrap["readiness"]["model"] == "deepseek-flash"
        assert not bootstrap["readiness"]["dispatch_enabled"]
        assert not bootstrap["profiles"][0]["enabled"]
        response = client.post("/api/v1/planning-requests", json={})
        assert (
            response.status_code == 409
            and response.json()["error"]["code"] == "WORKBENCH_AUTHORIZATION_REQUIRED"
        )
        response = client.post("/api/v1/planning-requests/any/memory-extractions", json={})
        assert response.json()["error"]["code"] == "WORKBENCH_FEATURE_DISABLED"
        project = client.post(
            "/api/v1/projects", json={"name": "sample", "repository_path": str(root)}
        ).json()
        outside = client.post(
            "/api/v1/projects", json={"name": "outside", "repository_path": str(tmp_path)}
        )
        assert outside.status_code == 403
        assert (
            client.get(f"/api/v1/projects/{project['id']}/source-options").json()["commits"][0][
                "commit_sha"
            ]
            == sha
        )
    assert calls == []


def test_budget_quote_settlement_restart_and_policy_binding(tmp_path, monkeypatch):
    ledger = unit_ledger(tmp_path, monkeypatch)
    identity, wire = reserve(ledger, 1)
    assert ledger.summary()["reserved_micro_usd"] == 48922
    settle(ledger, identity, wire)
    assert ledger.summary()["settled_micro_usd"] == 37
    resumed = WorkbenchLedger(ledger.path, ledger.policy, ledger.worker_database)
    assert resumed.summary() == ledger.summary()
    with pytest.raises(ValueError, match="BINDING_MISMATCH"):
        WorkbenchLedger(
            ledger.path, replace(ledger.policy, max_cost_micro_usd=600000), ledger.worker_database
        )


@pytest.mark.parametrize("failure", ["money", "calls", "expired", "disabled", "context"])
def test_refuses_before_transport(tmp_path, monkeypatch, failure):
    auth = policy()
    if failure == "money":
        auth = replace(auth, max_cost_micro_usd=1)
    elif failure == "calls":
        auth = replace(auth, call_limit=1)
    elif failure == "expired":
        auth = replace(auth, not_before="2020-01-01T00:00:00Z", expires="2020-01-02T00:00:00Z")
    elif failure == "disabled":
        auth = replace(auth, dispatch_enabled=False)
    ledger = unit_ledger(tmp_path, monkeypatch, auth)
    if failure == "calls":
        identity, wire = reserve(ledger, 1)
        settle(ledger, identity, wire)
    with pytest.raises(ProviderFailure):
        if failure == "context":
            auth.quote({"max_tokens": 8000, "messages": ["x" * 140000]})
        else:
            reserve(ledger, 2)


@pytest.mark.parametrize("stage", ["reserved", "transport_entered", "failed"])
def test_restart_retains_unknown_and_never_redispatches(tmp_path, monkeypatch, stage):
    ledger = unit_ledger(tmp_path, monkeypatch)
    identity, wire = reserve(ledger, 1)
    if stage != "reserved":
        ledger.transport_started(identity, wire)
    if stage == "failed":
        ledger.failed(identity["call_id"], ProviderFailure("PROVIDER_TIMEOUT"))
    recovered = WorkbenchLedger(ledger.path, ledger.policy, ledger.worker_database)
    recovered.recover_pending()
    assert recovered.summary()["unknown_calls"] == 1
    assert recovered.summary()["reserved_micro_usd"] == 48922
    with pytest.raises(ProviderFailure):
        recovered.require_dispatch()


def test_removed_ledger_cannot_reset_budget(tmp_path, monkeypatch):
    ledger = unit_ledger(tmp_path, monkeypatch)
    ledger.path.unlink()
    with pytest.raises(FileExistsError):
        WorkbenchLedger(ledger.path, ledger.policy, ledger.worker_database)


def test_runtime_repository_root_cannot_be_expanded(tmp_path):
    auth = policy()
    WorkbenchLedger(
        tmp_path / "budget.sqlite",
        auth,
        tmp_path / "worker.sqlite",
        repository_roots=[tmp_path / "repo"],
    )
    with pytest.raises(ValueError, match="RUNTIME_BINDING_MISMATCH"):
        WorkbenchLedger(
            tmp_path / "budget.sqlite",
            auth,
            tmp_path / "worker.sqlite",
            repository_roots=[tmp_path],
        )


@pytest.mark.parametrize("invalid", ["missing_usage", "cache_sum", "model"])
def test_invalid_provider_identity_or_usage_retains_unknown(tmp_path, monkeypatch, invalid):
    ledger = unit_ledger(tmp_path, monkeypatch)
    identity, wire = reserve(ledger, 1)
    ledger.transport_started(identity, wire)
    response = {
        "model": "deepseek-flash",
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_cache_hit_tokens": 20,
            "prompt_cache_miss_tokens": 80,
        },
    }
    if invalid == "missing_usage":
        response.pop("usage")
    elif invalid == "cache_sum":
        response["usage"]["prompt_cache_miss_tokens"] = 79
    else:
        response["model"] = "unexpected-provider-model"
    ledger.response_identity(identity["call_id"], canonical(response).encode(), True)
    with pytest.raises(ProviderFailure, match="模型依赖"):
        ledger.received(identity["call_id"], {"usage": {"input_tokens": 100, "output_tokens": 10}})
    assert ledger.summary()["unknown_calls"] == 1
    assert ledger.summary()["reserved_micro_usd"] == 48922
    assert ledger.summary()["settled_micro_usd"] == 0
    with pytest.raises(ProviderFailure):
        reserve(ledger, 2)
    assert ledger.summary()["calls"] == 1


def test_process_kill_after_dispatch_keeps_unknown_and_no_replay(tmp_path, fixed_git):
    import subprocess
    import sys
    import time

    root, sha = fixed_git
    runtime = tmp_path / "killed-runtime"
    runtime.mkdir()
    auth_path = tmp_path / "authorization.json"
    auth_path.write_text(canonical(policy().record()), encoding="utf-8")
    script = """
import json,sys,threading
from pathlib import Path
import httpx
from fastapi.testclient import TestClient
from specflow.planning.workbench_runtime import workbench_app,PROFILE_ID
runtime,auth,root,sha=sys.argv[1:]
environment={"SPECFLOW_LLM_BASE_URL":"https://api.deepseek.com","SPECFLOW_LLM_API_KEY":"test-fake","SPECFLOW_LLM_MODEL":"deepseek-flash"}
def handler(request):
    (Path(runtime)/"entered.txt").write_text("dispatched",encoding="ascii")
    threading.Event().wait(60)
    raise RuntimeError("should be killed")
app=workbench_app(runtime,repository_roots=[root],policy_path=auth,environment=environment,api_key="test-local",transport=httpx.MockTransport(handler))
with TestClient(app,headers={"X-API-Key":"test-local"}) as client:
    p=client.post("/api/v1/projects",json={"name":"kill-check","repository_path":root}).json()
    payload={"project_id":p["id"],"request":"Analyze only",
             "source":{"kind":"git_commit","commit_sha":sha},"execution_profile_id":PROFILE_ID}
    r=client.post("/api/v1/planning-requests",
                  headers={"Idempotency-Key":"kill-once"},json=payload)
    assert r.status_code==202,r.text
    threading.Event().wait(60)
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(runtime), str(auth_path), str(root), sha],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        until = time.monotonic() + 20
        while not (runtime / "entered.txt").is_file():
            assert process.poll() is None, process.communicate()
            assert time.monotonic() < until, "Child did not enter mock transport"
            time.sleep(0.05)
    finally:
        process.kill()
        process.communicate(timeout=10)
    captures = []
    app = workbench_app(
        runtime,
        repository_roots=[root],
        policy_path=auth_path,
        environment=ENV,
        api_key="test-local",
        transport=httpx.MockTransport(lambda request: captures.append(request)),
    )
    with TestClient(app, headers={"X-API-Key": "test-local"}) as client:
        status = client.get("/api/v1/ui/bootstrap").json()["readiness"]
        assert not status["dispatch_enabled"]
        assert status["budget"]["calls"] == status["budget"]["unknown_calls"] == 1
        assert status["budget"]["reserved_micro_usd"] == 48922
        assert client.post("/api/v1/planning-requests", json={}).status_code == 409
    assert captures == []


def test_authorized_mock_transport_uses_worker_identity_and_shared_reviewer(tmp_path, trial_source):
    import time

    root, sha = trial_source
    auth_path = tmp_path / "authorization.json"
    auth_path.write_text(canonical(policy().record()), encoding="utf-8")
    model = ControlledTrialModel()
    captures = []
    app = None

    def handler(request):
        wire = json.loads(request.content)
        with app.state.workbench_ledger._connect() as conn:
            rows = conn.execute("SELECT * FROM calls ORDER BY rowid").fetchall()
            assert rows[-1]["state"] == "transport_entered"
            assert json.loads(rows[-1]["wire"]) == wire
        captures.append(wire)
        result = model.handle(request)
        result["usage"].update(prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=17)
        return httpx.Response(200, json=result)

    app = workbench_app(
        tmp_path / "runtime",
        repository_roots=[root],
        policy_path=auth_path,
        environment=ENV,
        api_key="local-test",
        transport=httpx.MockTransport(handler),
    )
    with TestClient(app, headers={"X-API-Key": "local-test"}) as client:
        assert client.get("/api/v1/ui/bootstrap").json()["readiness"]["dispatch_enabled"]
        project = client.post(
            "/api/v1/projects", json={"name": "wiring", "repository_path": str(root)}
        ).json()
        response = client.post(
            "/api/v1/planning-requests",
            headers={"Idempotency-Key": "wired-once"},
            json={
                "project_id": project["id"],
                "request": "配置现有用户Web默认组，不执行服务。",
                "source": {"kind": "git_commit", "commit_sha": sha},
                "execution_profile_id": PROFILE_ID,
            },
        )
        assert response.status_code == 202, response.text
        identifier = response.json()["planning_id"]
        until = time.monotonic() + 25
        while True:
            state = client.get("/api/v1/planning-requests/" + identifier).json()
            if state["status"] not in ("running", "queued"):
                break
            assert time.monotonic() < until
            time.sleep(0.02)
        assert state["status"] == "delivered", state
        assert len(captures) >= 2
        assert any(
            json.loads(w["messages"][1]["content"])["model_protocol"]["response_kind"] == "review"
            for w in captures
        )
        assert all(w["thinking"] == {"type": "disabled"} for w in captures)
        summary = app.state.workbench_ledger.summary()
        assert summary["calls"] == len(captures) and summary["reserved_micro_usd"] == 0
        assert summary["settled_micro_usd"] > 0


def test_replacement_task_shares_original_budget_and_create_is_idempotent(tmp_path, fixed_git):
    from test_delivery_feedback import DeliveryAdapter
    from test_s2 import Adapter, wait

    class Clarified(Adapter):
        def action(self, data):
            if not data["observations"]:
                return super().action(data)
            return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))

    root, sha = fixed_git
    authorization = policy()
    auth_path = tmp_path / "authorization.json"
    auth_path.write_text(canonical(authorization.record()), encoding="utf-8")
    original, replacement = DeliveryAdapter(schema_first=True), Clarified()
    wires = []

    def handler(request):
        wire = json.loads(request.content)
        wires.append(wire)
        data = json.loads(wire["messages"][1]["content"])
        adapter = original if data["request"] == "original" else replacement
        result = adapter.complete(wire)
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": result["content"]}}],
                "usage": {
                    "prompt_tokens": 17,
                    "completion_tokens": 23,
                    "total_tokens": 40,
                    "prompt_cache_hit_tokens": 0,
                    "prompt_cache_miss_tokens": 17,
                },
            },
        )

    app = workbench_app(
        tmp_path / "runtime",
        repository_roots=[root],
        policy_path=auth_path,
        environment=ENV,
        api_key="local-test",
        transport=httpx.MockTransport(handler),
    )
    with TestClient(app, headers={"X-API-Key": "local-test"}) as client:
        project = client.post(
            "/api/v1/projects", json={"name": "sample", "repository_path": str(root)}
        ).json()
        body = {
            "project_id": project["id"],
            "request": "original",
            "source": {"kind": "git_commit", "commit_sha": sha},
            "execution_profile_id": PROFILE_ID,
        }
        first = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "original"}
        ).json()
        old = wait(client, first["planning_id"], ("blocked_runtime",))
        assert old["reason"] == "PLAN_NOT_READY"
        before = app.state.workbench_ledger.summary()
        assert before["calls"] == 4 and before["unknown_calls"] == 0
        clarified = {**body, "request": "已澄清需求，替代失败任务 " + first["planning_id"]}
        headers = {"Idempotency-Key": "replacement-once"}
        created = client.post("/api/v1/planning-requests", json=clarified, headers=headers)
        assert created.status_code == 202, created.text
        new = wait(client, created.json()["planning_id"], ("delivered",))
        count = len(wires)
        duplicate = client.post("/api/v1/planning-requests", json=clarified, headers=headers)
        assert duplicate.status_code == 202 and duplicate.json() == created.json()
        assert len(wires) == count == 7
        assert client.get(f"/api/v1/planning-requests/{first['planning_id']}").json() == old
        after = app.state.workbench_ledger.summary()
        assert after["calls"] == old["budget"]["model_calls"] + new["budget"]["model_calls"] == 7
        assert after["settled_micro_usd"] > before["settled_micro_usd"] > 0
        assert after["reserved_micro_usd"] == after["unknown_calls"] == 0
        assert after["max_calls"] == authorization.call_limit == 24
        assert after["max_cost_micro_usd"] == authorization.max_cost_micro_usd == 500000
