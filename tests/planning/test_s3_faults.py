"""Faults and compatibility at actual S3 admission/acceptance/publication boundaries."""

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, get, wait
from test_s2 import app_client as app_client
from test_s3 import rule, s3_create

from specflow.contract_review.common import ReviewError
from specflow.contract_review.decisions import ConfirmDecision
from specflow.planning.protocol import MemoryProposal, Retrieve
from specflow.planning.questions import check_refs
from specflow.planning.source_scope import matches_scope


class ProposalAdapter(Adapter):
    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        if not data["conclusions"]:
            refs = [
                ref["evidence_id"]
                for observation in data["observations"]
                for ref in observation["result"].get("evidence", [])
            ]
            return self.wrap(
                "record_progress",
                conclusions=[
                    {"id": "seen", "statement": "已核对当前设置原文。", "evidence_refs": refs}
                ],
                memory_proposals=[
                    {
                        "proposal_key": "settings-layout",
                        "kind": "experience",
                        "text": "保存设置时应保留已有值。",
                        "applicability": "同一固定项目设置入口的调查。",
                        **(
                            {
                                "applicability_guard": {
                                    "version": "activity-guard.v1",
                                    "scope": "required",
                                    "required_activities": ["investigate"],
                                    "remaining_conditions": [],
                                }
                            }
                            if data.get("profile_id")
                            else {}
                        ),
                        "evidence_refs": refs,
                        "execution_status": "NOT_RUN",
                    }
                ],
            )
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


def test_postprocessing_failure_keeps_accepted_checkpoint_and_delivered_plan(
    app_client, fixed_git, monkeypatch
):
    calls = []
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        domain = app.state.contract_reviews.planning

        def fail(conn, row):
            calls.append(row["id"])
            raise ReviewError("INJECTED_KNOWLEDGE_FAILURE", "故障注入。")

        monkeypatch.setattr(domain.knowledge, "materialize_in_tx", fail)
        accepted, _ = s3_create(client, fixed_git)
        state = wait(client, accepted["planning_id"], ("delivered",))
        assert len(calls) == 1
        assert state["postprocessing"][0]["status"] == "failed"
        assert state["postprocessing"][0]["error_code"] == "INJECTED_KNOWLEDGE_FAILURE"
        published = client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan")
        assert published.status_code == 200, published.text
        plan_id = state["current_plan_id"]
        failed_index = client.post(f"/api/v1/planning-requests/{accepted['planning_id']}/index")
        assert failed_index.status_code == 503, failed_index.text
        after = get(client, accepted["planning_id"])
        assert after["phase"] == "delivered" and after["current_plan_id"] == plan_id
        assert after["retrieval_index"]["status"] == "failed"
        assert after["retrieval_index"]["error_code"] == "LOCAL_MODEL_UNAVAILABLE"
        with domain.store.read() as conn:
            cp, body = domain.checkpoint(conn, accepted["planning_id"])
            assert body["conclusions"]["seen"]["statement"]
            assert body["memory_proposal_refs"]


def test_candidate_has_provenance_is_idempotent_and_not_success_experience(app_client, fixed_git):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        state = wait(client, accepted["planning_id"], ("delivered",))
        result = client.get(f"/api/v1/projects/{body['project_id']}/knowledge")
        assert result.status_code == 200, result.text
        entries = result.json()["items"]
        assert len(entries) == 1
        assert entries[0]["status"] == "candidate"
        assert entries[0]["execution_status"] == "NOT_RUN"
        assert entries[0]["source_refs"][0]["path"] == "settings.ts"
        assert entries[0]["origin_input"] == accepted["input_id"]
        app.state.contract_reviews.planning.knowledge.process(accepted["planning_id"])
        assert (
            len(client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"]) == 1
        )
        assert state["postprocessing"][0]["status"] == "completed"


def test_legacy_rule_unresolved_and_cross_format_effect_is_rejected(
    app_client, fixed_git, monkeypatch
):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        _, body = s3_create(client, fixed_git)
        domain = app.state.contract_reviews
        monkeypatch.setattr(domain.decisions, "require_enabled", lambda: None)
        _, old = domain.decisions.publish(
            body["project_id"],
            ConfirmDecision.model_validate(
                {
                    "operation": "confirm",
                    "expected_ruleset_version": 0,
                    "text": "旧v2 API政策。",
                    "scope": {"api_versions": ["v2"], "source_paths": ["docs/api.md"]},
                    "provenance": {"kind": "declared", "text": "旧格式显式政策。"},
                }
            ),
            "legacy",
        )
        result = rule(
            client,
            body["project_id"],
            1,
            "supersede",
            effects=[
                {
                    "project_decision_id": old["project_decision_id"],
                    "effective_scope": {"scope_kind": "project"},
                }
            ],
        )
        assert result.status_code == 409, result.text
        assert result.json()["error"]["code"] == "RULE_FORMAT_CONFLICT"
        with domain.store.read() as conn:
            basis = domain.planning.rules.freeze(
                conn, body["project_id"], body["source"]["commit_sha"]
            )
        assert basis["active"] == []
        assert basis["unresolved"][0]["rule_id"] == old["project_decision_id"]
        assert len(domain.decisions.list(body["project_id"])["items"]) == 1


class ContractEncoder:
    identity = {"provider": "contract-double-not-semantic", "dimension": 2}

    class WordBudget:
        """Explicit fake budget for lifecycle fixtures, not a real tokenizer."""

        max_tokens = 128

        def count_tokens(self, text):
            return len(text.split()) + 2

    token_budget = WordBudget()

    def encode(self, texts):
        return [[1.0, 0.0] for text in texts]

    def encode_documents(self, texts):
        assert all(self.token_budget.count_tokens(value) <= 128 for value in texts)
        return self.encode(texts)


def test_scope_union_is_normalized_bounded_and_unambiguous():
    value = Retrieve.model_validate(
        {"tool": "retrieve", "query": "test", "path_prefixes": ["src/", "notes", "src"]}
    ).model_dump()
    assert value["path_prefixes"] == ["src", "notes"]
    assert matches_scope("src/model.py", value) and matches_scope("notes/memory", value)
    assert not matches_scope("src-secret/model.py", value)
    assert matches_scope(
        "anywhere/file", Retrieve.model_validate({"tool": "retrieve", "query": "test"}).model_dump()
    )
    for extra in (
        {"path_prefix": "src", "path_prefixes": ["notes"]},
        {"path_prefixes": [""]},
        {"path_prefixes": ["../outside"]},
        {"path_prefixes": [str(i) for i in range(9)]},
    ):
        with pytest.raises(ValueError):
            Retrieve.model_validate({"tool": "retrieve", "query": "test", **extra})
    assert matches_scope(
        "src/model.py",
        Retrieve.model_validate(
            {"tool": "retrieve", "query": "test", "path_prefix": "src"}
        ).model_dump(),
    )


def test_logical_path_is_only_directory_metadata():
    proposal = MemoryProposal.model_validate(
        {
            "proposal_key": "example",
            "kind": "cognition",
            "text": "候选。",
            "applicability": "固定来源。",
            "evidence_refs": ["real-ref"],
            "logical_path": "notes/example.md",
        }
    )
    assert proposal.evidence_refs == ["real-ref"]
    with pytest.raises(ValueError):
        MemoryProposal.model_validate(
            {**proposal.model_dump(exclude_none=True), "logical_path": "../outside.md"}
        )


def test_product_retrieval_filters_and_does_not_create_citable_evidence(
    app_client, fixed_git, tmp_path
):
    document = tmp_path / "policy.md"
    document.write_text("Document-only immutable body.", encoding="utf-8")
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git, document)
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        key = accepted["planning_id"]
        built = client.post(f"/api/v1/planning-requests/{key}/index")
        assert built.status_code == 200, built.text
        query = {"tool": "retrieve", "query": "Document-only", "mode": "keyword", "limit": 5}
        result = client.post(f"/api/v1/planning-requests/{key}/retrieval", json=query)
        assert result.status_code == 200, result.text
        assert result.json()["candidates"][0]["source_kind"] == "local_document"
        assert result.json()["evidence"] == [] and not result.json()["automatic_adoption"]
        with pytest.raises(ReviewError):
            check_refs(
                [result.json()["candidates"][0]["id"]],
                {
                    "input_id": accepted["input_id"],
                    "frozen": {"execution_profile": {"engine_version": "planning-engine.s3"}},
                },
                {"observations": [], "answers": {}, "questions": {}},
            )
        empty = client.post(
            f"/api/v1/planning-requests/{key}/retrieval",
            json={**query, "path_prefix": "not-authorized/"},
        )
        assert empty.json()["candidates"] == []
        assert rule(client, body["project_id"]).status_code == 201
        stale = client.post(f"/api/v1/planning-requests/{key}/retrieval", json=query)
        assert stale.status_code == 409, stale.text
