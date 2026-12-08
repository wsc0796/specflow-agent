"""Required-source preservation and legacy-intent compatibility for extraction context."""

import json
import time
from copy import deepcopy

import pytest
from test_automatic_experience import await_entries
from test_experience_boundaries import SlowExtraction, extraction_state
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get
from test_s3 import s3_create

from specflow.contract_review.common import canonical, digest
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.protocol import registered_profile


@pytest.fixture
def projection_case():
    def observation(call, path, excerpt):
        ref = {
            "evidence_id": "e-" + call,
            "path": path,
            "source_id": "source-" + call,
            "blob_oid": ("a" if call == "short" else "b") * 40,
            "start_line": 1,
            "end_line": 1,
            "excerpt": excerpt,
            "excerpt_hash": digest(excerpt.encode()),
        }
        return {
            "call_id": call,
            "result": {"tool": "read_file", "status": "readable", "evidence": [ref]},
        }

    small = observation(
        "short", "settings.ts", "不得自行启用；只有明确批准才允许；管理员例外另定。"
    )
    large = observation("large", "optional.txt", "长背景" + "x" * 50000)
    business = {
        "constraints": ["不得自动采用；只有当前同版本才适用；管理员例外待确认。"],
        "recommendation": "先核对明确条件，不用背景目录代替已接受的必要原文。",
        "evidence_refs": ["e-short"],
        "work_items": [],
    }
    original = {
        "plan_id": "plan-1",
        "payload": deepcopy(business),
        "evidence": [
            deepcopy(small["result"]["evidence"][0]),
            deepcopy(large["result"]["evidence"][0]),
        ],
    }
    source = {
        "kind": "plan_review",
        "receipt_id": "plan-1",
        "payload": original,
        "fingerprint": digest(original),
    }
    data = {
        "intent_id": "intent-1",
        "input_id": "input-1",
        "rules_version": "rules-1",
        "profile_id": "gov-test",
        "request": "必须保留否定、例外、条件和待决问题；不执行修改。",
        "answers": [{"answer_id": "answer-1", "text": "不允许自动启用。"}],
        "rules_basis": {"active": [{"id": "rule-1", "text": "仅同版本适用；例外须明确批准。"}]},
        "questions": [{"id": "question-1", "prompt": "是否批准管理员例外？", "status": "open"}],
        "todos": [{"id": "todo-1", "status": "done", "evidence_refs": ["e-short"]}],
        "conclusions": [
            {"id": "conclusion-1", "statement": "短必要原文已核对。", "evidence_refs": ["e-short"]}
        ],
        "inheritance": [{"item_id": "prior-1", "outcome": "kept", "reason": "当前约束保留。"}],
        "source_commit_sha": "c" * 40,
        "source_checkpoint_id": "checkpoint-1",
        "source_receipts": [{"kind": "plan_review", "receipt_id": "plan-1"}],
        "source_payloads": [source],
        "observations": [small, large],
        "corrects_entry_id": None,
        "reason": "实际受控来源，不能删除正式条件换取小请求。",
    }
    frozen = {
        "commit_sha": data["source_commit_sha"],
        "execution_profile": registered_profile(
            {
                "profile_id": "gov-test",
                "engine_version": "planning-engine.s3",
                "governance_version": GOVERNANCE_VERSION,
                "context_characters": 40000,
            }
        ),
    }
    return data, frozen


def freeze(data, frozen):
    # Lazy import lets the separate integration regression demonstrate the original product red.
    from specflow.planning.extraction_context import freeze_extraction_context

    return freeze_extraction_context(data, frozen)


def test_projection_preserves_formal_state_and_source_fingerprints_without_duplicate_originals(
    projection_case,
):
    data, frozen = projection_case
    before = deepcopy(data)
    result, reason = freeze(data, frozen)
    assert reason is None and data == before
    for field in (
        "request",
        "answers",
        "rules_basis",
        "questions",
        "todos",
        "conclusions",
        "inheritance",
        "source_commit_sha",
        "source_checkpoint_id",
        "source_receipts",
    ):
        assert result[field] == before[field]
    source = result["source_payloads"][0]
    assert source["payload"]["payload"] == before["source_payloads"][0]["payload"]["payload"]
    assert source["fingerprint"] == before["source_payloads"][0]["fingerprint"]
    assert source["projection"]["original_fingerprint"] == source["fingerprint"]
    assert source["projection"]["payload_fingerprint"] == digest(source["payload"])
    assert "x" * 10000 not in canonical(source["payload"])
    assert result["observations"] == [before["observations"][0]]
    manifest = result["extraction_context"]
    assert manifest["version"] == "planning-extraction-context.v2"
    assert manifest["required_call_ids"] == manifest["selected_call_ids"] == ["short"]
    assert manifest["omitted_call_ids"] == ["large"]
    assert len(manifest["evidence"]) == 2
    for entry in manifest["evidence"]:
        assert {
            "call_id",
            "evidence_id",
            "path",
            "source_id",
            "blob_oid",
            "excerpt_hash",
            "start_line",
            "end_line",
            "required",
            "included",
            "reason",
            "lookup",
        } <= entry.keys()
        assert entry["reason"] and entry["lookup"] and "excerpt" not in entry


@pytest.mark.parametrize(
    "field", ["answers", "rules_basis", "questions", "todos", "conclusions", "inheritance"]
)
def test_every_formal_state_reference_is_required_and_cannot_be_truncated(projection_case, field):
    data, frozen = projection_case
    data[field] = [
        {"id": "required-state", "evidence_refs": ["e-large"], "text": "不得丢弃这一必要条件。"}
    ]
    if field == "answers":
        data[field][0]["answer_id"] = "answer-required-state"
    result, reason = freeze(data, frozen)
    assert reason == "CONTEXT_REQUIRED_SET_TOO_LARGE"
    assert result[field] == data[field]
    assert "large" in result["extraction_context"]["required_call_ids"]
    assert (
        next(item for item in result["observations"] if item["call_id"] == "large")
        == data["observations"][1]
    )


def test_explicit_investigation_receipt_requires_its_exact_full_original(projection_case):
    data, frozen = projection_case
    original = deepcopy(data["observations"][1]["result"])
    data["source_receipts"] = [{"kind": "investigation", "receipt_id": "large"}]
    data["source_payloads"] = [
        {
            "kind": "investigation",
            "receipt_id": "large",
            "payload": original,
            "fingerprint": digest(original),
        }
    ]
    result, reason = freeze(data, frozen)
    assert reason == "CONTEXT_REQUIRED_SET_TOO_LARGE"
    assert result["source_receipts"] == data["source_receipts"]
    assert "large" in result["extraction_context"]["required_call_ids"]
    assert (
        next(item for item in result["observations"] if item["call_id"] == "large")
        == data["observations"][1]
    )


@pytest.mark.parametrize(
    "reference_kind",
    ["evidence_id", "source_id", "stable_original", "stable_original_without_lines"],
)
def test_corrected_entry_original_and_applicability_conditions_remain_required(
    projection_case, reference_kind
):
    data, frozen = projection_case
    original = deepcopy(data["observations"][1]["result"]["evidence"][0])
    if reference_kind == "evidence_id":
        reference = {"evidence_id": original["evidence_id"]}
    elif reference_kind == "source_id":
        reference = {"source_id": original["source_id"]}
    elif reference_kind == "stable_original":
        reference = {
            key: original[key]
            for key in ("path", "blob_oid", "excerpt_hash", "start_line", "end_line")
        }
    else:
        reference = {key: original[key] for key in ("path", "blob_oid", "excerpt_hash")}
    data["corrects_entry_id"] = "entry-1"
    data["corrects_entry"] = {
        "id": "entry-1",
        "text": "不得按旧顺序机械执行。",
        "applicability": "仅同版本且条件已重新确认。",
        "conditions": ["先确认用户决定；例外未批准不能启用。"],
        "source_refs": [reference],
    }
    result, reason = freeze(data, frozen)
    assert reason == "CONTEXT_REQUIRED_SET_TOO_LARGE"
    for field in ("id", "text", "applicability", "conditions"):
        assert result["corrects_entry"][field] == data["corrects_entry"][field]
    assert "large" in result["extraction_context"]["required_call_ids"]
    assert (
        next(item for item in result["observations"] if item["call_id"] == "large")
        == data["observations"][1]
    )


def test_required_reference_without_original_blocks_instead_of_silent_omission(projection_case):
    data, frozen = projection_case
    data["conclusions"][0]["evidence_refs"].append("pe_missing_original")
    result, reason = freeze(data, frozen)
    assert reason == "CONTEXT_REQUIRED_SOURCE_MISSING"
    assert result["conclusions"] == data["conclusions"]
    assert "pe_missing_original" in canonical(result["extraction_context"])


def test_matching_source_id_cannot_override_conflicting_original_metadata(projection_case):
    data, frozen = projection_case
    original = data["observations"][1]["result"]["evidence"][0]
    data["corrects_entry_id"] = "entry-conflicting-blob"
    data["corrects_entry"] = {
        "id": "entry-conflicting-blob",
        "text": "来源身份相同也必须核对当前原文版本。",
        "applicability": "只有准确blob匹配才可继续。",
        "source_refs": [
            {"source_id": original["source_id"], "path": original["path"], "blob_oid": "f" * 40}
        ],
    }
    result, reason = freeze(data, frozen)
    assert reason == "CONTEXT_REQUIRED_SOURCE_MISSING"
    assert result["corrects_entry"]["text"] == data["corrects_entry"]["text"]
    assert (
        result["extraction_context"]["missing_condition_sources"]
        == data["corrects_entry"]["source_refs"]
    )


def test_corrected_entry_projects_only_duplicate_excerpt_and_preserves_actual_conditions(
    projection_case,
):
    data, frozen = projection_case
    original = deepcopy(data["observations"][0]["result"]["evidence"][0])
    data["corrects_entry_id"] = "entry-small"
    data["corrects_entry"] = {
        "id": "entry-small",
        "text": "不得机械复用旧结论；例外不能省略。",
        "applicability": "仅当当前规则和版本匹配时适用。",
        "conditions": ["用户确认前不得启用。"],
        "source_refs": [original],
    }
    result, reason = freeze(data, frozen)
    assert reason is None
    for field in ("id", "text", "applicability", "conditions"):
        assert result["corrects_entry"][field] == data["corrects_entry"][field]
    projected = result["corrects_entry"]["source_refs"][0]
    assert "excerpt" not in projected
    assert projected == {key: value for key, value in original.items() if key != "excerpt"}
    assert result["observations"][0]["result"]["evidence"][0] == original


def test_legacy_unknown_intent_resumes_exact_original_without_reselection_or_second_dispatch(
    app_client, fixed_git, monkeypatch
):
    from specflow.planning import experiences

    original_keys = (
        "intent_id",
        "input_id",
        "rules_version",
        "profile_id",
        "source_receipts",
        "source_payloads",
        "observations",
        "corrects_entry_id",
        "request",
        "reason",
    )
    registrations = []

    def legacy_registration(data, frozen):
        value = {key: deepcopy(data[key]) for key in original_keys}
        if "corrects_entry" in data:
            value["corrects_entry"] = deepcopy(data["corrects_entry"])
        registrations.append(deepcopy(value))
        return value, None

    monkeypatch.setattr(experiences, "freeze_extraction_context", legacy_registration)
    adapter = SlowExtraction()
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        model_timeout_seconds=0.2,
    ) as (client, app):
        try:
            accepted, body = s3_create(client, fixed_git)
            identifier = accepted["planning_id"]
            assert adapter.entered.wait(5)
            extraction = extraction_state(client, identifier, ("waiting_result",))
            assert extraction["call_remote_outcome"] == "unknown"
            task = get(client, identifier)
            plan_id = task["current_plan_id"]
            assert task["phase"] == "delivered" and plan_id
            assert len(registrations) == 1 and set(registrations[0]) == set(original_keys)
            domain = app.state.contract_reviews.planning
            with domain.store.read() as conn:
                before = json.loads(
                    domain.experiences.intent(conn, identifier, extraction["extraction_id"])["body"]
                )
                original_call = json.loads(
                    domain.store.row(
                        conn,
                        "SELECT body FROM contract_review_calls WHERE id=:id",
                        id=extraction["call_id"],
                    )["body"]
                )
            assert before["model_data"] == registrations[0]
            original_wire = original_call["projection"]["payload"]
            original_data = json.loads(original_wire["messages"][1]["content"])
            assert {
                key: value for key, value in original_data.items() if key != "model_protocol"
            } == registrations[0]

            def forbidden_reselection(*args, **kwargs):
                raise AssertionError("A persisted legacy intent must never be selected again")

            monkeypatch.setattr(experiences, "freeze_extraction_context", forbidden_reselection)
            command = {
                "expected_input_id": task["input_id"],
                "expected_control_version": task["control_version"],
                "reason": "只接受已结束的旧格式原提炼，不重选或重派。",
            }
            premature = client.post(
                f"/api/v1/planning-requests/{identifier}/resume",
                json=command,
                headers={"Idempotency-Key": "legacy-still-unknown"},
            )
            assert premature.status_code == 409
            assert premature.json()["error"]["code"] == "CALL_RESULT_UNKNOWN"
            adapter.release.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                view = client.get(
                    f"/api/v1/planning-requests/{identifier}/memory-extractions/{extraction['extraction_id']}"
                ).json()
                if view["call_status"] == "response_recorded":
                    break
                time.sleep(0.02)
            assert view["call_status"] == "response_recorded"
            route = f"/api/v1/planning-requests/{identifier}/resume"
            headers = {"Idempotency-Key": "legacy-accept-late"}
            resumed = client.post(route, json=command, headers=headers)
            assert resumed.status_code == 202, resumed.text
            assert client.post(route, json=command, headers=headers).json() == resumed.json()
            assert (
                await_entries(client, body["project_id"], 1)[0]["review_status"] == "pending_review"
            )
            final = get(client, identifier)
            assert final["current_plan_id"] == plan_id and final["phase"] == "delivered"
            with domain.store.read() as conn:
                after = json.loads(
                    domain.experiences.intent(conn, identifier, extraction["extraction_id"])["body"]
                )
                current_call = json.loads(
                    domain.store.row(
                        conn,
                        "SELECT body FROM contract_review_calls WHERE id=:id",
                        id=extraction["call_id"],
                    )["body"]
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM contract_review_steps WHERE role='extraction'"
                    ).scalar_one()
                    == 1
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_acceptances WHERE call_id=?",
                        (extraction["call_id"],),
                    ).scalar_one()
                    == 1
                )
            assert after["model_data"] == before["model_data"]
            assert current_call["projection"]["payload"] == original_wire
            assert len(registrations) == 1
        finally:
            adapter.release.set()
