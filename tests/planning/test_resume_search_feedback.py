"""Search progress and one-correction boundaries through API, Worker and mocked HTTP."""

import json
import subprocess

import pytest
from fastapi.testclient import TestClient
from test_minimal_recovery import ReplayModel, call_rows
from test_runtime_evaluation import runtime, submit_and_wait
from test_runtime_evaluation import trial_source as trial_source
from test_s1 import fixed_git as fixed_git
from test_s2 import wait

from specflow.planning.controlled_trial import ControlledTrialModel


def search(**arguments):
    return ControlledTrialModel.action("read_tool", arguments={"tool": "search", **arguments})


def pause():
    return ControlledTrialModel.action(
        "ask_questions",
        questions=[
            {
                "id": "synthetic-policy",
                "prompt": "是否继续合成调查？",
                "reason": "受控测试在明确的业务等待边界停止。",
                "consequences": "仅决定后续合成步骤，不推断源码事实。",
                "options": ["继续", "停止"],
            }
        ],
    )


def data(capture):
    return json.loads(capture["wire"]["messages"][1]["content"])


def audit(app):
    calls, checkpoint, candidates, reviews = call_rows(app.state.contract_reviews.planning)
    tools = [row for row in calls if json.loads(row["body"])["kind"] == "tool"]
    rejected = [
        row
        for row in calls
        if json.loads(row["body"]).get("acceptance", {}).get("accepted") is False
    ]
    assert not candidates and not reviews
    return tools, rejected, checkpoint


def test_exact_search_repeat_is_preflighted_with_real_cursor_paths_and_original_reads(
    tmp_path, trial_source
):
    first = search(query="readme", limit=1)
    duplicate = search(query="readme", limit=1, cursor=0, path_contains="")
    model = ReplayModel(
        [
            first,
            duplicate,
            search(query="readme", limit=1, cursor=1),
            ControlledTrialModel.action(
                "read_tool", arguments={"tool": "read_file", "path": "readme.md"}
            ),
            pause(),
        ]
    )
    app, _, ledger, captures, sha = runtime(tmp_path, trial_source, model=model)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["phase"] == "waiting_user", status
        assert len(captures) == status["budget"]["model_calls"] == 5
        assert status["budget"]["tool_actions"] == 3
        tools, rejected, checkpoint = audit(app)
        assert len(tools) == 3 and len(rejected) == 1
        assert checkpoint["pending_tool"] is None
        original = data(captures[1])["observations"][-1]["result"]
        feedback = data(captures[2])["protocol_feedback"]
        assert feedback["code"] == "NO_PROGRESS" and feedback["field"] == "arguments"
        assert feedback["next_cursor"] == original["next_cursor"] == 1
        assert feedback["duplicate_request"]["query"] == "readme"
        assert feedback["duplicate_request"]["path_contains"] == ""
        assert feedback["duplicate_request"]["cursor"] == 0
        assert feedback["duplicate_request"]["limit"] == 1
        assert {item["path"] for item in feedback["readable_paths"]} == {"readme.md"}
        assert all("read_file" in item["read_tools"] for item in feedback["readable_paths"])
        assert "readme.md" in original["path_matches"]
        assert data(captures[2])["search_progress"]["body_evidence_count"] == 0
        assert data(captures[2])["model_protocol"]["reference_domain"]["body_evidence_ids"] == []
        final = data(captures[-1])
        assert len(final["search_progress"]["completed_searches"]) == 2
        assert final["search_progress"]["body_evidence_count"] == 1
        assert len(final["model_protocol"]["reference_domain"]["body_evidence_ids"]) == 1
        assert all(
            json.loads(row["body"])["projection"]["payload"].get("intent_call_id")
            != rejected[0]["id"]
            for row in tools
        )
    assert ledger.export()["summary"]["reserved_units"] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"query": "another-unmatched-literal"},
        {"path_contains": "readme"},
        {"cursor": 1},
        {"limit": 2},
    ],
    ids=["new-query", "new-path-scope", "next-page", "larger-coverage"],
)
def test_new_search_coverage_is_not_rejected(tmp_path, trial_source, change):
    arguments = {"query": "unmatched-literal", "limit": 1}
    model = ReplayModel([search(**arguments), search(**{**arguments, **change}), pause()])
    app, _, _, captures, sha = runtime(tmp_path, trial_source, model=model)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["phase"] == "waiting_user", status
        tools, rejected, checkpoint = audit(app)
        assert len(captures) == 3 and len(tools) == 2 and not rejected
        assert status["budget"]["tool_actions"] == 2
        assert checkpoint["pending_tool"] is None
        assert all(data(capture)["protocol_feedback"] is None for capture in captures)
        progress = data(captures[-1])["search_progress"]
        assert len(progress["completed_searches"]) == 2
        assert progress["body_evidence_count"] == 0


def test_format_error_then_duplicate_search_cannot_reset_one_correction(tmp_path, trial_source):
    marker = "do-not-echo-invalid-input-value"
    invalid = search(query={"private-value": marker})
    model = ReplayModel([search(query="readme"), invalid, search(query="readme", cursor=0)])
    app, _, _, captures, sha = runtime(tmp_path, trial_source, model=model)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["status"] == "failed" and status["error_code"] == "NO_PROGRESS", status
        assert len(captures) == status["budget"]["model_calls"] == 3
        assert status["budget"]["tool_actions"] == 1
        tools, rejected, checkpoint = audit(app)
        assert len(tools) == 1 and len(rejected) == 2
        assert checkpoint["pending_tool"] is None and len(checkpoint["observations"]) == 1
        assert data(captures[2])["protocol_feedback"] == "ACTION_SCHEMA_INVALID"
        feedback = data(captures[2])["schema_feedback"]
        assert feedback["code"] == "ACTION_SCHEMA_INVALID"
        assert feedback["issues"] and len(feedback["issues"]) <= 12
        assert marker not in json.dumps(feedback) and "private-value" not in json.dumps(feedback)
        assert any(issue["loc"][-1] == "query" for issue in feedback["issues"])
        for issue in feedback["issues"]:
            assert set(issue) == {"loc", "type"}
            assert isinstance(issue["type"], str) and len(issue["type"]) <= 80
            assert all(
                isinstance(part, int) or (isinstance(part, str) and len(part) <= 80)
                for part in issue["loc"]
            )
        assert {json.loads(row["body"])["acceptance"]["reason"] for row in rejected} == {
            "ACTION_SCHEMA_INVALID",
            "NO_PROGRESS",
        }


@pytest.mark.parametrize("change_source", [False, True], ids=["new-input", "new-source"])
def test_search_progress_does_not_reuse_other_input_or_source(
    tmp_path, trial_source, change_source
):
    malformed = {"schema_version": "not-a-valid-action"}
    model = ReplayModel([search(query="readme"), malformed, malformed])
    app, _, _, captures, sha = runtime(tmp_path, trial_source, model=model)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        accepted, previous = submit_and_wait(client, trial_source[0], sha)
        assert previous["status"] == "failed", previous
        first_input = previous["input_id"]
        assert len(data(captures[-1])["search_progress"]["completed_searches"]) == 1
        model.actions = iter([search(query="readme"), pause()])
        next_sha = sha
        operation = "revisions"
        command = {
            "expected_input_id": first_input,
            "expected_control_version": previous["control_version"],
            "reason": "新输入不复用先前查询覆盖。",
            "request": "新的合成请求；重新调查同一标识符。",
        }
        if change_source:
            root = trial_source[0]
            (root / "second-only.txt").write_text("new fixed source version\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-qm",
                    "Explicit second synthetic source",
                ],
                check=True,
                capture_output=True,
            )
            next_sha = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            operation = "refresh"
            command.pop("request")
            command.update(source={"kind": "git_commit", "commit_sha": next_sha}, documents=[])
        response = client.post(
            f"/api/v1/planning-requests/{accepted['planning_id']}/{operation}",
            json=command,
            headers={"Idempotency-Key": "new-search-input"},
        )
        assert response.status_code == 202, response.text
        current = wait(client, accepted["planning_id"], ("waiting_user", "blocked_runtime"))
        assert current["phase"] == "waiting_user", current
        assert current["input_id"] != first_input
        new_wires = [
            capture for capture in captures if data(capture)["input_id"] == current["input_id"]
        ]
        assert len(new_wires) == 2
        initial, after_search = map(data, new_wires)
        assert initial["search_progress"]["completed_searches"] == []
        assert initial["source"]["commit_sha"] == next_sha
        assert after_search["protocol_feedback"] is None
        assert len(after_search["search_progress"]["completed_searches"]) == 1
        assert after_search["search_progress"]["body_evidence_count"] == 0
        assert after_search["model_protocol"]["reference_domain"]["body_evidence_ids"] == []
