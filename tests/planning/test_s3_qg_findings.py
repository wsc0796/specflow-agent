"""Independent QG counterexamples; run red on the frozen review candidate first."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_s1 import fixed_git as fixed_git
from test_s2 import PROFILE, get, wait
from test_s2 import app_client as app_client
from test_s3 import s3_create
from test_s3_faults import ContractEncoder, ProposalAdapter

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.planning import retrieval as retrieval_module


def test_refresh_rejects_duplicate_document_keys_without_unreadable_candidates(
    app_client, fixed_git, tmp_path
):
    first = tmp_path / "first.md"
    second = tmp_path / "second.md"
    first.write_text("FIRST_UNIQUE_ORIGINAL", encoding="utf-8")
    second.write_text("SECOND_UNIQUE_ORIGINAL", encoding="utf-8")
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git, first)
        key = accepted["planning_id"]
        state = get(client, key)
        base = f"/api/v1/planning-requests/{key}"
        result = client.post(
            base + "/refresh",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "source": body["source"],
                "documents": [
                    {"document_key": "guide/policy.md", "path": str(first)},
                    {"document_key": "guide/policy.md", "path": str(second)},
                ],
                "reason": "QG反例：两个不同原文声明同一逻辑键。",
            },
            headers={"Idempotency-Key": "duplicate-key-refresh"},
        )
        trace = {"refresh_status": result.status_code}
        if result.status_code == 202:
            domain = app.state.contract_reviews.planning
            domain.retrieval._encoder = ContractEncoder()
            with domain.store.read() as conn:
                frozen = json.loads(
                    domain.store.row(
                        conn,
                        "SELECT body FROM contract_review_inputs WHERE id=:id",
                        id=result.json()["input_id"],
                    )["body"]
                )
                catalog = json.loads(
                    domain.store.row(
                        conn,
                        "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                        id=frozen["snapshot_id"],
                    )["manifest"]
                )
            read = domain.execute_tool(
                {
                    "review_id": key,
                    "project_id": body["project_id"],
                    "input_id": result.json()["input_id"],
                    "frozen": frozen,
                },
                catalog,
                {
                    "tool": "read_document",
                    "document_key": "guide/policy.md",
                    "start_line": 1,
                    "end_line": 10,
                },
            )
            built = client.post(base + "/index")
            assert built.status_code == 200, built.text
            searched = client.post(
                base + "/retrieval",
                json={"tool": "retrieve", "query": "SECOND_UNIQUE_ORIGINAL", "mode": "keyword"},
            )
            assert searched.status_code == 200, searched.text
            trace.update(
                document_count=len(frozen["source_bundle"]),
                read_by_key=read["evidence"][0]["excerpt"],
                retrieved=searched.json()["candidates"],
            )
        print(json.dumps(trace, ensure_ascii=False))
        assert result.status_code == 422, trace


def test_retrieval_does_not_return_candidate_retired_during_encode(app_client, fixed_git):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        key = accepted["planning_id"]
        wait(client, key, ("delivered",))
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        base = f"/api/v1/planning-requests/{key}"
        assert client.post(base + "/index").status_code == 200
        entry = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"][0]
        entered, release = threading.Event(), threading.Event()

        class BlockEncoder(ContractEncoder):
            def encode(self, texts):
                entered.set()
                assert release.wait(10)
                return super().encode(texts)

        domain.retrieval._encoder = BlockEncoder()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                client.post,
                base + "/retrieval",
                json={"tool": "retrieve", "query": "settings", "mode": "hybrid"},
            )
            assert entered.wait(10)
            try:
                retired = client.post(
                    f"/api/v1/projects/{body['project_id']}/knowledge/{entry['id']}/retire",
                    json={"expected_revision": entry["revision"], "reason": "编码过程中显式退役。"},
                    headers={"Idempotency-Key": "retire-during-encode"},
                )
                assert retired.status_code == 200, retired.text
            finally:
                release.set()
            result = pending.result()
        candidates = result.json().get("candidates", [])
        trace = {
            "retired_entry_id": entry["id"],
            "retrieval_status": result.status_code,
            "returned_source_ids": [item["source_id"] for item in candidates],
        }
        print(json.dumps(trace))
        if result.status_code == 200:
            assert all(item["source_id"] != entry["id"] for item in candidates), trace
        else:
            assert result.status_code == 409, result.text


@pytest.mark.parametrize("mode", ["literal", "keyword"])
def test_all_ranking_modes_share_final_candidate_fence(app_client, fixed_git, monkeypatch, mode):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        key = accepted["planning_id"]
        wait(client, key, ("delivered",))
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        base = f"/api/v1/planning-requests/{key}"
        assert client.post(base + "/index").status_code == 200
        entry = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"][0]
        entered, release = threading.Event(), threading.Event()
        rank = retrieval_module.rank

        def blocked_rank(*args, **kwargs):
            entered.set()
            assert release.wait(10)
            return rank(*args, **kwargs)

        monkeypatch.setattr(retrieval_module, "rank", blocked_rank)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                client.post,
                base + "/retrieval",
                json={"tool": "retrieve", "query": "settings", "mode": mode},
            )
            assert entered.wait(10)
            try:
                retired = client.post(
                    f"/api/v1/projects/{body['project_id']}/knowledge/{entry['id']}/retire",
                    json={"expected_revision": 1, "reason": "排名期间退役。"},
                    headers={"Idempotency-Key": "retire-while-ranking"},
                )
                assert retired.status_code == 200
            finally:
                release.set()
            result = pending.result()
        assert result.status_code == 409, result.text


def test_cached_git_retrieval_and_directory_recheck_reduced_root_authorization(
    app_client, fixed_git, tmp_path
):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        app.state.contract_reviews.planning.retrieval._encoder = ContractEncoder()
        base = f"/api/v1/planning-requests/{accepted['planning_id']}"
        assert client.post(base + "/index").status_code == 200
        query = {"tool": "retrieve", "query": "settings", "mode": "keyword"}
        before = client.post(base + "/retrieval", json=query)
        assert before.status_code == 200 and before.json()["candidates"]
    newly_allowed = tmp_path / "new-allowlist-root"
    newly_allowed.mkdir()
    security = ApiSecurity(api_key="s2-key", allowed_repository_roots=(str(newly_allowed),))
    with pytest.raises(HTTPException) as denied:
        security.validate_repository_path(str(fixed_git[0]))
    assert denied.value.status_code == 403
    restarted = create_app(
        f"sqlite:///{(tmp_path / 's2.sqlite').as_posix()}",
        tmp_path / "artifacts",
        security,
        include_run_api=False,
        planning_profiles={"s2-test": {**PROFILE, "engine_version": "planning-engine.s3"}},
    )
    with TestClient(restarted) as client:
        client.headers["X-API-Key"] = "s2-key"
        result = client.post(base + "/retrieval", json=query)
        directory = client.get(base + "/directory")
        print(
            json.dumps(
                {
                    "current_root_validator": 403,
                    "retrieval_status": result.status_code,
                    "returned_snippets": [
                        item["snippet"] for item in result.json().get("candidates", [])
                    ],
                    "directory_status": directory.status_code,
                },
                ensure_ascii=False,
            )
        )
        assert result.status_code == 403, result.text
        assert directory.status_code == 403, directory.text
