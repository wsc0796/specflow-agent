"""Frozen budgets through HTTP, shared Worker, strict acceptance and publication.

Only provider I/O is simulated. Live profiles freeze their task grant at creation;
the ordinary test profile instead has a 36-call cumulative grant across jobs.
"""

import json
import os
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_delivery_feedback import DeliveryAdapter
from test_s2 import Adapter, command, create, get, wait
from test_s2 import app_client as app_client
from test_s2 import fixed_git as fixed_git
from test_workbench_runtime import ENV, policy

from specflow.contract_review.common import canonical
from specflow.planning import workbench_runtime


@pytest.fixture
def live_budget(tmp_path, fixed_git, monkeypatch):
    @contextmanager
    def start(adapter, grant, **policy_changes):
        root, sha = fixed_git
        authorization = replace(policy(), **policy_changes)
        auth_path = tmp_path / "authorization.json"
        auth_path.write_text(canonical(authorization.record()), encoding="utf-8")
        register = workbench_runtime.registered_profile

        def frozen_profile(raw):
            return register({**raw, "model_call_limit": grant})

        # Set the registered profile before intake. Never mutate an existing account.
        monkeypatch.setattr(workbench_runtime, "registered_profile", frozen_profile)
        wires = []

        def handler(request):
            wire = json.loads(request.content)
            with app.state.workbench_ledger._connect() as conn:
                row = conn.execute("SELECT * FROM calls ORDER BY rowid DESC LIMIT 1").fetchone()
                assert row["state"] == "transport_entered"
                assert json.loads(row["wire"]) == wire
            wires.append(wire)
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

        app = workbench_runtime.workbench_app(
            tmp_path / "runtime",
            repository_roots=[root],
            policy_path=auth_path,
            environment=ENV,
            api_key="local-test",
            transport=httpx.MockTransport(handler),
        )
        with TestClient(app, headers={"X-API-Key": "local-test"}) as client:
            project = client.post(
                "/api/v1/projects", json={"name": "budget", "repository_path": str(root)}
            )
            assert project.status_code == 201, project.text
            response = client.post(
                "/api/v1/planning-requests",
                headers={"Idempotency-Key": "budget-create"},
                json={
                    "project_id": project.json()["id"],
                    "request": "仅调查固定源码，形成可复核方案，不执行修改。",
                    "source": {"kind": "git_commit", "commit_sha": sha},
                    "execution_profile_id": workbench_runtime.PROFILE_ID,
                },
            )
            assert response.status_code == 202, response.text
            yield client, app, response.json()["planning_id"], wires

    return start


def snapshot(client, app, identifier):
    domain = app.state.contract_reviews.planning
    with domain.store.read() as conn:
        cp, state = domain.checkpoint(conn, identifier)
        tables = {}
        for table in (
            "contract_review_inputs",
            "contract_review_jobs",
            "contract_review_calls",
            "contract_review_budget_entries",
            "planning_candidates",
            "planning_reviews",
            "planning_plans",
        ):
            tables[table] = [
                dict(row) for row in conn.exec_driver_sql(f"SELECT * FROM {table}").mappings()
            ]
    result = {
        "api": get(client, identifier),
        "checkpoint": dict(cp),
        "checkpoint_state": state,
        "tables": tables,
        "plan": client.get(f"/api/v1/planning-requests/{identifier}/plan").json(),
    }
    if hasattr(app.state, "workbench_ledger"):
        result["shared_budget"] = app.state.workbench_ledger.summary()
    return result


def evidence(name, **values):
    directory = os.environ.get("SPECFLOW_DELIVERY_EVIDENCE")
    if directory:
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        (path / (name + ".json")).write_text(canonical(values), encoding="utf-8")


def resume(client, identifier, state):
    return command(
        client,
        identifier,
        "resume",
        {
            "expected_input_id": state["input_id"],
            "expected_control_version": state["control_version"],
            "reason": "继续已读取原文的同一调查，保留原累计额度。",
        },
        "budget-resume",
    )


def assert_published(snapshot_value):
    plan = snapshot_value["plan"]
    candidate = snapshot_value["tables"]["planning_candidates"][-1]
    review = snapshot_value["tables"]["planning_reviews"][-1]
    verdict = json.loads(review["body"])
    assert plan["status"] == "complete" and plan["job_finished"]
    assert plan["review_receipt_id"] == review["id"]
    assert verdict["outcome"] == "accept" and verdict["issues"] == []
    for key, expected in {
        "candidate_id": candidate["id"],
        "candidate_hash": candidate["content_hash"],
        "input_id": candidate["input_id"],
        "rules_version": candidate["rules_version"],
        "basis_sequence": candidate["basis_sequence"],
    }.items():
        assert verdict[key] == expected
        assert plan["candidate_basis_sequence" if key == "basis_sequence" else key] == expected
    assert len(snapshot_value["tables"]["planning_plans"]) == 1
    assert json.loads(snapshot_value["tables"]["planning_plans"][0]["body"]) == plan


@pytest.mark.parametrize("remaining", [2, 3])
def test_pending_investigation_needs_progress_candidate_and_reviewer(live_budget, remaining):
    adapter = DeliveryAdapter(schema_first=True)
    with live_budget(adapter, 4 + remaining) as (client, app, identifier, wires):
        before = wait(client, identifier, ("blocked_runtime",))
        assert before["reason"] == "PLAN_NOT_READY"
        assert len(wires) == before["budget"]["model_calls"] == 4
        assert before["budget"]["grant"]["model_calls"] == 4 + remaining
        assert before["ready_todo_ids"] == ["verify_source"]
        assert adapter.requests[3]["schema_feedback"]["issues"] == [
            {"loc": ["propose_plan", "type"], "type": "extra_forbidden"}
        ]
        initial = snapshot(client, app, identifier)
        assert initial["tables"]["planning_candidates"] == []
        assert len(initial["checkpoint_state"]["observations"]) == 1
        assert initial["checkpoint_state"]["observations"][0]["result"]["evidence"]
        adapter.schema_first = False
        adapter.continue_delivery = True
        response = resume(client, identifier, before)
        assert response.status_code == 202, response.text
        after = wait(client, identifier, ("blocked_runtime", "delivered"))
        final = snapshot(client, app, identifier)
        assert after["input_id"] == before["input_id"]
        assert after["job_id"] != before["job_id"]
        assert adapter.requests[4]["checkpoint_sequence"] == before["checkpoint_sequence"]
        assert adapter.requests[4]["remaining_budget"]["model_calls_including_this_request"] == (
            remaining
        )
        assert adapter.requests[4]["remaining_budget"]["review_requires_model_call"] is True
        assert adapter.requests[4]["protocol_feedback"]["code"] == "PLAN_NOT_READY"
        assert adapter.requests[4]["protocol_feedback"]["pending_todo_ids"] == ["verify_source"]
        jobs = final["tables"]["contract_review_jobs"]
        assert json.loads(jobs[-1]["body"])["model_calls"] == remaining
        assert after["budget"]["model_calls"] == 4 + remaining
        assert len(wires) == 4 + remaining
        assert final["checkpoint_state"]["todos"]["verify_source"]["status"] == "done"
        assert final["checkpoint_state"]["conclusions"]["checked"]["evidence_refs"]
        if remaining == 2:
            assert after["phase"] == "blocked_runtime"
            assert after["reason"] == after["error_code"] == "BUDGET_EXHAUSTED"
            assert final["checkpoint_state"]["candidate_id"]
            assert final["tables"]["planning_reviews"] == []
            assert final["tables"]["planning_plans"] == []
            assert after["current_plan_id"] is None
            assert all("candidate_plan" not in request for request in adapter.requests)
            assert final["shared_budget"]["calls"] < final["shared_budget"]["max_calls"]
            assert final["shared_budget"]["settled_micro_usd"] < 500000
        else:
            assert after["phase"] == "delivered"
            assert (
                adapter.requests[6]["remaining_budget"]["model_calls_including_this_request"] == 1
            )
            assert_published(final)
        assert final["shared_budget"]["reserved_micro_usd"] == 0
        assert final["shared_budget"]["unknown_calls"] == 0
        # A stale command is rejected before queueing or transport despite global capacity.
        assert resume(client, identifier, before).json() == response.json()
        stale = command(
            client,
            identifier,
            "resume",
            {
                "expected_input_id": before["input_id"],
                "expected_control_version": before["control_version"],
                "reason": "过期控制版本必须拒绝。",
            },
            "stale-budget-resume",
        )
        assert stale.status_code == 409
        assert len(wires) == 4 + remaining
        evidence(f"pending-remaining-{remaining}", before=initial, after=final, wires=wires)


class DoneBeforeBlocking(Adapter):
    continue_delivery = False

    def action(self, data):
        if not data["observations"]:
            return super().action(data)
        if not data["todos"]:
            return self.wrap("record_progress", todos=[self.todo("verify_source")])
        if data["ready_todo_ids"]:
            return self.wrap(
                "record_progress",
                todos=[{**item, "status": "done"} for item in data["todos"]],
                conclusions=[
                    {
                        "id": "checked",
                        "statement": "固定Git原文已实际读取并核对。",
                        "evidence_refs": self.refs(data),
                    }
                ],
            )
        result = self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))
        if not self.continue_delivery:
            result["type"] = "json_object"
        return result


def test_done_investigation_can_deliver_with_two_remaining_calls(live_budget):
    adapter = DoneBeforeBlocking()
    with live_budget(adapter, 7) as (client, app, identifier, wires):
        before = wait(client, identifier, ("blocked_runtime",))
        assert before["reason"] == "ACTION_SCHEMA_INVALID" and len(wires) == 5
        assert before["budget"]["model_calls"] == 5
        initial = snapshot(client, app, identifier)
        state = initial["checkpoint_state"]
        assert state["todos"]["verify_source"]["status"] == "done"
        assert state["conclusions"]["checked"]["evidence_refs"]
        assert state["questions"] == state["inheritance"] == {}
        assert state["candidate_id"] is None
        adapter.continue_delivery = True
        response = resume(client, identifier, before)
        assert response.status_code == 202, response.text
        after = wait(client, identifier, ("delivered",))
        final = snapshot(client, app, identifier)
        assert adapter.requests[5]["ready_todo_ids"] == []
        assert adapter.requests[5]["protocol_feedback"] is None
        assert adapter.requests[5]["remaining_budget"]["model_calls_including_this_request"] == 2
        assert adapter.requests[6]["remaining_budget"]["model_calls_including_this_request"] == 1
        assert after["budget"]["grant"]["model_calls"] == after["budget"]["model_calls"] == 7
        assert len(wires) == 7
        assert_published(final)
        evidence("done-remaining-2", before=initial, after=final, wires=wires)


def test_job_limit_is_separate_from_ordinary_test_task_grant(app_client, fixed_git):
    adapter = DeliveryAdapter()
    with app_client(adapter, engine_version="planning-engine.s3", model_call_limit=2) as (
        client,
        app,
    ):
        accepted, _ = create(client, fixed_git)
        identifier = accepted["planning_id"]
        before = wait(client, identifier, ("blocked_runtime",))
        assert before["reason"] == "BUDGET_EXHAUSTED"
        assert before["budget"]["grant"]["model_calls"] == 36
        assert before["budget"]["model_calls"] == len(adapter.requests) == 2
        initial = snapshot(client, app, identifier)
        adapter.continue_delivery = True
        assert resume(client, identifier, before).status_code == 202
        after = wait(client, identifier, ("blocked_runtime",))
        final = snapshot(client, app, identifier)
        assert after["reason"] == "BUDGET_EXHAUSTED"
        assert adapter.requests[2]["remaining_budget"]["model_calls_including_this_request"] == 2
        assert after["budget"]["model_calls"] == len(adapter.requests) == 4
        assert final["tables"]["planning_candidates"]
        assert final["tables"]["planning_reviews"] == []
        assert after["current_plan_id"] is None
        assert all(
            json.loads(job["body"])["model_calls"] == 2
            for job in final["tables"]["contract_review_jobs"]
        )
        evidence(
            "job-limit-2-task-grant-36", before=initial, after=final, requests=adapter.requests
        )


@pytest.mark.parametrize("boundary", ["calls", "money"])
def test_shared_guard_refuses_transport_while_job_and_task_have_capacity(live_budget, boundary):
    changes = {"call_limit": 2} if boundary == "calls" else {"max_cost_micro_usd": 48922 + 30}
    adapter = DeliveryAdapter()
    with live_budget(adapter, 12, **changes) as (client, app, identifier, wires):
        after = wait(client, identifier, ("blocked_runtime",))
        final = snapshot(client, app, identifier)
        expected = "WORKBENCH_CALL_LIMIT" if boundary == "calls" else "WORKBENCH_MONEY_LIMIT"
        assert after["reason"] == after["error_code"] == expected
        assert after["budget"]["model_calls"] < after["budget"]["grant"]["model_calls"] == 12
        assert len(wires) == (2 if boundary == "calls" else 1)
        assert final["shared_budget"]["calls"] == len(wires)
        assert final["shared_budget"]["reserved_micro_usd"] == 0
        assert final["shared_budget"]["unknown_calls"] == 0
        assert after["current_plan_id"] is None
        before_count = len(wires)
        blocked = resume(client, identifier, after)
        assert blocked.status_code == 409 and blocked.json()["error"]["code"] == expected
        assert len(wires) == before_count
        evidence(f"shared-{boundary}", after=final, wires=wires)
