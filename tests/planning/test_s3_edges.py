"""Revision, retirement race and one physical encoder across admitted API calls."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait
from test_s3 import s3_create
from test_s3_faults import ContractEncoder, ProposalAdapter
from test_s3_lifecycle import GOV, ConsumeAdapter, prepare_approved_candidate, second_request

from specflow.contract_review.common import ReviewError
from specflow.planning.protocol import RetireKnowledge


def test_missing_document_resume_fails_before_dispatch(app_client, fixed_git, tmp_path):
    document = tmp_path / "guide.md"
    document.write_text("Immutable required original.", encoding="utf-8")
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git, document)
        key = accepted["planning_id"]
        state = get(client, key)
        paused = client.post(
            f"/api/v1/planning-requests/{key}/pause",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "reason": "暂停后核验恢复。",
            },
            headers={"Idempotency-Key": "pause"},
        )
        assert paused.status_code == 202
        state = get(client, key)
        domain = app.state.contract_reviews.planning
        with domain.store.transaction() as conn:
            conn.exec_driver_sql("DELETE FROM planning_document_snapshots")
            count = conn.exec_driver_sql("SELECT count(*) FROM contract_review_jobs").scalar_one()
        resumed = client.post(
            f"/api/v1/planning-requests/{key}/resume",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "reason": "尝试恢复缺失原文。",
            },
            headers={"Idempotency-Key": "resume"},
        )
        assert resumed.status_code == 409
        assert resumed.json()["error"]["code"] == "CHECKPOINT_REFERENCE_MISSING"
        with domain.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_jobs").scalar_one()
                == count
            )


class RevisionAdapter(ProposalAdapter):
    def __init__(self, parent):
        super().__init__()
        self.parent = parent

    def action(self, data):
        value = super().action(data)
        if value["action"] == "record_progress":
            proposal = value["memory_proposals"][0]
            proposal.update(
                supersedes_id=self.parent,
                logical_path="notes/revised.md",
                text="根据当前原文修订的设置调查线索；执行仍NOT_RUN。",
            )
        return value


def test_revision_keeps_history_and_invalidates_logical_directory(app_client, fixed_git):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        first, body = s3_create(client, fixed_git)
        wait(client, first["planning_id"], ("delivered",))
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        assert (
            client.post(f"/api/v1/planning-requests/{first['planning_id']}/index").status_code
            == 200
        )
        old = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"][0]
        app.state.contract_reviews.worker.adapter = RevisionAdapter(old["id"])
        key = second_request(client, body, "revise-memory")
        state = wait(client, key, ("delivered",))
        entries = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"]
        assert len(entries) == 2
        previous = next(item for item in entries if item["id"] == old["id"])
        revised = next(item for item in entries if item["supersedes_id"] == old["id"])
        assert previous["status"] == "retired" and previous["source_refs"] == old["source_refs"]
        assert revised["revision"] == 2 and revised["logical_path"] == "notes/revised.md"
        assert revised["execution_status"] == "NOT_RUN"
        assert get(client, first["planning_id"])["retrieval_index"]["status"] == "stale"
        directory = client.get(
            f"/api/v1/planning-requests/{key}/directory",
            params=[("level", "L1"), ("path_prefixes", "notes"), ("path_prefixes", "settings.ts")],
        )
        assert directory.status_code == 200, directory.text
        assert {item["path"] for item in directory.json()["entries"]} == {
            "notes/revised.md",
            "settings.ts",
        }
        with domain.store.read() as conn:
            frozen = json.loads(
                domain.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=state["input_id"],
                )["body"]
            )
            catalog = json.loads(
                domain.store.row(
                    conn,
                    "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                    id=frozen["snapshot_id"],
                )["manifest"]
            )
        with pytest.raises(ReviewError) as error:
            domain.execute_tool(
                {
                    "review_id": key,
                    "project_id": body["project_id"],
                    "input_id": frozen["input_revision_id"],
                    "frozen": frozen,
                },
                catalog,
                {"tool": "read_file", "path": "notes/revised.md", "start_line": 1, "end_line": 10},
            )
        assert error.value.code == "SOURCE_OUT_OF_SCOPE"


def test_retired_candidate_actual_adoption_attempt_is_rejected(app_client, fixed_git):
    with app_client(ProposalAdapter(), **GOV) as (client, app):
        first, body = s3_create(client, fixed_git)
        wait(client, first["planning_id"], ("delivered",))
        prepare_approved_candidate(client, body)
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        old = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"][0]
        adapter = ConsumeAdapter()
        retired = []

        def withdraw_before_adoption(data):
            if len(data["observations"]) == 3 and not retired:
                domain.knowledge.retire(
                    body["project_id"],
                    old["id"],
                    RetireKnowledge(expected_revision=1, reason="采用前已明确退役。"),
                    "retire-between",
                )
                retired.append(True)

        adapter.before_response = withdraw_before_adoption
        app.state.contract_reviews.worker.adapter = adapter
        key = second_request(client, body, "retired-consume")
        state = wait(client, key, ("blocked_runtime",))
        assert state["error_code"] == "KNOWLEDGE_APPLICABILITY_UNKNOWN"
        assert state["current_plan_id"] is None and retired
        with domain.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_events WHERE "
                    "review_id=? AND event_type='adopted'",
                    (key,),
                ).scalar_one()
                == 0
            )


def test_api_encoder_busy_releases_only_after_physical_return(app_client, fixed_git):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        base = f"/api/v1/planning-requests/{accepted['planning_id']}"
        assert client.post(base + "/index").status_code == 200
        entered, release, calls = threading.Event(), threading.Event(), []

        class BlockingEncoder(ContractEncoder):
            def encode(self, texts):
                calls.append(texts)
                entered.set()
                assert release.wait(10)
                return super().encode(texts)

        domain.retrieval._encoder = BlockingEncoder()
        query = {"tool": "retrieve", "query": "settings", "mode": "hybrid"}
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(client.post, base + "/retrieval", json=query)
            assert entered.wait(10)
            try:
                busy = client.post(base + "/retrieval", json=query)
                assert busy.status_code == 429, busy.text
                assert busy.json()["error"]["code"] == "LOCAL_ENCODER_BUSY"
                assert len(calls) == 1
            finally:
                release.set()
            assert first.result().status_code == 200
        assert client.post(base + "/retrieval", json=query).status_code == 200
        assert len(calls) == 2

        class BrokenEncoder(ContractEncoder):
            def encode(self, texts):
                raise RuntimeError("Known local failure")

        domain.retrieval._encoder = BrokenEncoder()
        failed = client.post(base + "/retrieval", json=query)
        assert (
            failed.status_code == 503 and failed.json()["error"]["code"] == "LOCAL_EMBEDDING_FAILED"
        )
        domain.retrieval._encoder = ContractEncoder()
        assert client.post(base + "/retrieval", json=query).status_code == 200
