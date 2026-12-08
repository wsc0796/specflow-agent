"""Focused checks for the benchmark-only selector against tracked Planning contracts."""

from copy import deepcopy

import pytest
from retrieval_locator_experiment import LOCATOR_PROJECTION, select_with_locators

from specflow.contract_review.common import ReviewError
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.protocol import registered_profile
from specflow.planning.selection import projection_size
from specflow.planning.selection import select_context as stock_selection


@pytest.fixture
def scenario():
    profile = registered_profile(
        {
            "profile_id": "locator-tests",
            "engine_version": "planning-engine.s3",
            "governance_version": GOVERNANCE_VERSION,
        }
    )
    frozen = {"execution_profile": profile, "catalog_hash": "catalog"}
    formal = {
        "input_id": "input",
        "request": "调查两个当前来源。",
        "rules_version": "project:0",
        "answers": [],
        "questions": [],
        "todos": [],
        "conclusions": [{"evidence_refs": ["proof"]}],
    }
    original = {
        "call_id": "current-proof",
        "result": {"tool": "read_file", "evidence": [{"evidence_id": "proof", "excerpt": "正文"}]},
    }
    memory = {
        "call_id": "full-L2",
        "result": {
            "tool": "directory",
            "level": "L2",
            "candidate": {"match": True, "conditions": ["完整条件"]},
            "source_refs": [],
            "evidence": [],
        },
    }
    candidates = [
        {
            "id": identifier,
            "source_kind": source_kind,
            "source_id": identifier,
            "source_version": "fixed-version",
            "path": path,
            "start_line": 4,
            "end_line": 6,
            "snippet": "正文" * 2500,
        }
        for identifier, source_kind, path in (
            ("candidate-1", "git_file", "rules/main.md"),
            ("candidate-2", "local_document", "handbook/exception.md"),
            ("candidate-3", "candidate_memory", "memory/primary"),
        )
    ]
    candidates[0]["blob_oid"] = "immutable-oid"
    candidates[-1]["source_refs"] = [{"path": "rules/main.md", "excerpt": "历史预览"}]
    preview = {
        "call_id": "recent-retrieve",
        "intent_call_id": "recent-intent",
        "result": {
            "tool": "retrieve",
            "candidates": candidates,
            "evidence": [],
            "index": {"input_id": "input", "catalog_hash": "catalog"},
        },
    }
    data = {**formal, "observations": [original, memory, preview]}
    return data, frozen


def test_full_when_fit_and_compact_under_pressure(scenario):
    data, frozen = scenario
    original = deepcopy(data)
    assert select_with_locators(data, "analysis", frozen) == stock_selection(
        data, "analysis", frozen
    )
    frozen["execution_profile"]["context_characters"] = 28000
    projected = select_with_locators(data, "analysis", frozen)
    assert projected["observations"][:2] == data["observations"][:2]
    result = projected["observations"][2]["result"]
    assert "recent-retrieve" in projected["context_selection"]["selected_call_ids"]
    assert "recent-retrieve" not in projected["context_selection"]["omitted_call_ids"]
    assert result["projection"] == LOCATOR_PROJECTION
    assert projected["observations"][2]["intent_call_id"] == "recent-intent"
    assert result["evidence"] == [] and result["automatic_adoption"] is False
    assert result["returned_candidates"] == 3
    assert [item["id"] for item in result["candidates"]] == [
        "candidate-1",
        "candidate-2",
        "candidate-3",
    ]
    assert result["candidates"][0]["blob_oid"] == "immutable-oid"
    assert result["candidates"][1]["path"] == "handbook/exception.md"
    assert result["candidates"][2]["source_refs"] == [{"path": "rules/main.md"}]
    assert all("snippet" not in item for item in result["candidates"])
    assert projection_size(projected, "analysis", frozen) <= 28000
    assert data == original


@pytest.mark.parametrize(
    ("role", "case"),
    [
        ("review", "current"),
        ("analysis", "stale"),
        ("analysis", "foreign_catalog"),
        ("analysis", "covered"),
    ],
)
def test_ineligible_retrieve_has_no_compact_projection(scenario, role, case):
    data, frozen = scenario
    frozen["execution_profile"]["context_characters"] = 28000
    if case == "stale":
        data["observations"][-1]["result"]["index"]["input_id"] = "older-input"
    if case == "foreign_catalog":
        data["observations"][-1]["result"]["index"]["catalog_hash"] = "different"
    if case == "covered":
        data["summary_context"] = {"covered_call_ids": ["recent-retrieve"]}
    projected = select_with_locators(data, role, frozen)
    assert projected == stock_selection(data, role, frozen)
    if role == "review":
        assert projected["observations"] == data["observations"]
        return
    assert projected["observations"] == data["observations"][:2]
    assert projected["context_selection"]["omitted_call_ids"] == ["recent-retrieve"]


def test_protected_original_and_full_l2_never_shrink_for_locator(scenario):
    data, frozen = scenario
    projected = stock_selection(
        {**data, "observations": data["observations"][:2]}, "analysis", frozen
    )
    size = projection_size(projected, "analysis", frozen) + 40
    frozen["execution_profile"]["context_characters"] = size
    projected = select_with_locators(data, "analysis", frozen)
    assert projected["observations"] == data["observations"][:2]
    assert "recent-retrieve" in projected["context_selection"]["omitted_call_ids"]
    frozen["execution_profile"]["context_characters"] = 1000
    with pytest.raises(ReviewError) as denied:
        select_with_locators(data, "analysis", frozen)
    assert denied.value.code == "CONTEXT_REQUIRED_SET_TOO_LARGE"


def test_only_newest_retrieval_gets_a_locator_and_rank_order_survives(scenario):
    data, frozen = scenario
    older = deepcopy(data["observations"][-1])
    older["call_id"] = "older-retrieve"
    data["observations"].insert(2, older)
    only_required = stock_selection(
        {**data, "observations": data["observations"][:2]}, "analysis", frozen
    )
    capacity = projection_size(only_required, "analysis", frozen) + 650
    frozen["execution_profile"]["context_characters"] = capacity
    projected = select_with_locators(data, "analysis", frozen)
    assert projected["context_selection"]["omitted_call_ids"] == ["older-retrieve"]
    latest = projected["observations"][-1]
    assert latest["call_id"] == "recent-retrieve" and latest["result"]["returned_candidates"] == 3
    ranked = [item["id"] for item in latest["result"]["candidates"]]
    assert 0 < len(ranked) < 3
    assert ranked == ["candidate-1", "candidate-2", "candidate-3"][: len(ranked)]
    assert projection_size(projected, "analysis", frozen) <= capacity
