"""Actual Worker retrieval, original verification, use events and explicit retirement."""

import json

from test_automatic_experience import await_entries
from test_governance_runtime import approve
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, get, wait
from test_s2 import app_client as app_client
from test_s3 import s3_create
from test_s3_faults import ContractEncoder, ProposalAdapter

from specflow.planning.governance_protocol import GOVERNANCE_VERSION

GOV = {
    "engine_version": "planning-engine.s3",
    "governance_version": GOVERNANCE_VERSION,
    "governance": {"semantic_compression": False, "automatic_experience": False},
}


def prepare_approved_candidate(client, body):
    entry = await_entries(client, body["project_id"], 1)[0]
    assert approve(client, body["project_id"], entry).status_code == 201
    body["task_activities"] = {"version": "task-activities.v1", "activities": ["investigate"]}
    return entry


class ConsumeAdapter(Adapter):
    def __init__(self, bad=False):
        super().__init__()
        self.bad = bad

    def action(self, data):
        observations = data["observations"]
        if not observations:
            return self.wrap("read_tool", arguments={"tool": "build_index"})
        if len(observations) == 1:
            return self.wrap(
                "read_tool", arguments={"tool": "retrieve", "query": "settings", "mode": "hybrid"}
            )
        candidate = next(
            item
            for item in observations[1]["result"]["candidates"]
            if item["source_kind"] == "candidate_memory"
        )
        if not any(item["result"].get("candidate") for item in observations):
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "directory",
                    "level": "L2",
                    "path_prefix": "memory/" + candidate["source_id"],
                },
            )
        if (
            not any(item["result"].get("tool") == "read_file" for item in observations)
            and not self.bad
        ):
            reference = candidate["source_refs"][0]
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "read_file",
                    "path": reference["path"],
                    "start_line": reference["start_line"],
                    "end_line": reference["end_line"],
                },
            )
        if not data["memory_uses"]:
            refs = [
                ref["evidence_id"]
                for observation in observations
                if observation["result"].get("tool") == "read_file"
                for ref in observation["result"].get("evidence", [])
            ]
            return self.wrap(
                "record_progress",
                memory_uses=[
                    {
                        "entry_id": candidate["source_id"],
                        "outcome": "adopted",
                        "reason": "对照当前原文后才作为调查线索采用。",
                        "current_evidence_refs": refs,
                        "assessment": {
                            "status": "true",
                            "condition_refs": [data["input_id"], *refs],
                        },
                    }
                ],
            )
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


def second_request(client, body, key):
    response = client.post("/api/v1/planning-requests", json=body, headers={"Idempotency-Key": key})
    assert response.status_code == 202, response.text
    return response.json()["planning_id"]


def test_worker_retrieves_verifies_adopts_and_retirement_invalidates_index(app_client, fixed_git):
    with app_client(ProposalAdapter(), **GOV) as (client, app):
        first, body = s3_create(client, fixed_git)
        wait(client, first["planning_id"], ("delivered",))
        prepare_approved_candidate(client, body)
        domain = app.state.contract_reviews.planning
        app.state.contract_reviews.worker.adapter = ConsumeAdapter()
        domain.retrieval._encoder = ContractEncoder()
        key = second_request(client, body, "consume")
        state = wait(client, key, ("delivered",))
        with domain.store.read() as conn:
            events = [
                json.loads(row[0])
                for row in conn.exec_driver_sql(
                    "SELECT body FROM contract_review_events WHERE review_id=? ORDER BY event_seq",
                    (key,),
                )
            ]
        serialized = json.dumps(events)
        for event_type in ("retrieved", "projected", "adopted"):
            assert event_type in serialized
        entry = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"][0]
        result = client.post(
            f"/api/v1/projects/{body['project_id']}/knowledge/{entry['id']}/retire",
            json={"expected_revision": entry["revision"], "reason": "明确退役旧调查经验。"},
            headers={"Idempotency-Key": "retire"},
        )
        assert result.status_code == 200, result.text
        after = get(client, key)
        assert after["current_plan_id"] == state["current_plan_id"]
        assert after["retrieval_index"]["status"] == "stale"
        failed = client.post(
            f"/api/v1/planning-requests/{key}/retrieval",
            json={"tool": "retrieve", "query": "settings"},
        )
        assert failed.status_code == 409, failed.text
        rebuilt = client.post(f"/api/v1/planning-requests/{key}/index?rebuild=true")
        assert rebuilt.status_code == 200, rebuilt.text
        candidates = client.post(
            f"/api/v1/planning-requests/{key}/retrieval",
            json={"tool": "retrieve", "query": "settings"},
        ).json()["candidates"]
        assert all(item["source_id"] != entry["id"] for item in candidates)


def test_actual_attempt_to_adopt_without_current_original_is_rejected(app_client, fixed_git):
    with app_client(ProposalAdapter(), **GOV) as (client, app):
        first, body = s3_create(client, fixed_git)
        wait(client, first["planning_id"], ("delivered",))
        prepare_approved_candidate(client, body)
        domain = app.state.contract_reviews.planning
        app.state.contract_reviews.worker.adapter = ConsumeAdapter(bad=True)
        domain.retrieval._encoder = ContractEncoder()
        key = second_request(client, body, "bad-consume")
        state = wait(client, key, ("blocked_runtime",))
        assert state["error_code"] == "KNOWLEDGE_CURRENT_SOURCE_REQUIRED"
        assert state["current_plan_id"] is None
        with domain.store.read() as conn:
            events = [
                json.loads(row[0])
                for row in conn.exec_driver_sql(
                    "SELECT body FROM contract_review_events WHERE review_id=?", (key,)
                )
            ]
            assert not any(event["event_type"] == "adopted" for event in events)
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM project_contract_decisions").scalar_one()
                == 0
            )
