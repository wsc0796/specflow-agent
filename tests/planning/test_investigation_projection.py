"""Offline investigation guidance and factual evidence gaps on the existing S3 loop."""

import copy
import json

from fastapi.testclient import TestClient
from test_minimal_recovery import call_rows
from test_runtime_evaluation import runtime, submit_and_wait
from test_runtime_evaluation import trial_source as trial_source
from test_s1 import fixed_git as fixed_git

from specflow.planning.controlled_trial import ControlledTrialModel
from specflow.planning.search_feedback import search_progress


def wire_data(capture):
    return json.loads(capture["wire"]["messages"][1]["content"])


def todo(key="source", questions=()):
    return {
        "id": key,
        "objective": "核对已有行为与当前目标范围",
        "finish_condition": "取得相关正文并核对操作验收",
        "depends_on": [],
        "question_ids": list(questions),
        "status": "pending",
    }


def test_changing_queries_and_unrelated_body_do_not_complete_an_investigation():
    observations, arguments = [], {}
    goals = [todo()]
    for index, query in enumerate(("first literal", "different literal")):
        call = f"search-{index}"
        arguments[call] = {"tool": "search", "query": query, "cursor": 0, "limit": 1}
        observations.append(
            {
                "call_id": call,
                "result": {
                    "tool": "search",
                    "coverage_start": 0,
                    "coverage_end": 1,
                    "total_files": 4,
                    "next_cursor": 1,
                    "truncated": True,
                    "path_matches": ["unrelated.txt"],
                    "evidence": [],
                },
            }
        )
    before = copy.deepcopy(goals)
    progress = search_progress(observations, arguments, todos=goals)
    assert len(progress["completed_searches"]) == 2
    assert progress["gaps"]["accepted_body_missing"] and progress["gaps"]["candidates_without_body"]
    assert progress["gaps"]["pending_todo_ids"] == ["source"]
    observations.append(
        {
            "call_id": "body",
            "result": {
                "tool": "read_file",
                "evidence": [
                    {
                        "evidence_id": "accepted-unrelated",
                        "path": "unrelated.txt",
                        "start_line": 3,
                        "end_line": 5,
                    }
                ],
            },
        }
    )
    progress = search_progress(observations, arguments, todos=goals)
    assert progress["body_evidence_count"] == 1
    assert progress["body_evidence"] == [
        {
            "evidence_id": "accepted-unrelated",
            "path": "unrelated.txt",
            "start_line": 3,
            "end_line": 5,
        }
    ]
    assert progress["gaps"]["body_relevance_and_goal_coverage"] == "not_determined"
    assert progress["gaps"]["business_completion"] == "not_determined"
    assert progress["current_todos"][0]["status"] == "pending" and goals == before


def test_projection_is_bounded_and_marks_all_clipped_collections():
    observations, arguments = [], {}
    for index in range(25):
        call = f"s{index}"
        arguments[call] = {"tool": "search", "query": str(index), "limit": 1}
        observations.append(
            {
                "call_id": call,
                "result": {
                    "tool": "search",
                    "coverage_start": 0,
                    "coverage_end": 1,
                    "total_files": 1,
                    "next_cursor": None,
                    "truncated": False,
                    "path_matches": [f"source-{index}.txt"],
                    "evidence": [],
                },
            }
        )
        observations.append(
            {
                "call_id": f"b{index}",
                "result": {
                    "tool": "read_file",
                    "evidence": [
                        {
                            "evidence_id": f"e{index}",
                            "path": f"source-{index}.txt",
                            "start_line": 1,
                            "end_line": 2,
                        }
                    ],
                },
            }
        )
    goals = [{**todo(str(i)), "objective": "x" * 500} for i in range(15)]
    blockers = [
        {"id": str(i), "prompt": "p" * 500, "options": ["a", "b"], "blocking": True}
        for i in range(15)
    ]
    result = search_progress(observations, arguments, todos=goals, unanswered_blockers=blockers)
    assert len(result["completed_searches"]) == len(result["readable_paths"]) == 20
    assert (
        len(result["body_evidence"])
        == len(result["current_todos"])
        == len(result["unanswered_blockers"])
        == 12
    )
    assert result["body_evidence_count"] == 25 and all(result["truncation"].values())
    assert len(result["current_todos"][0]["objective"]) == 240


def test_current_todo_user_decision_and_unrelated_read_are_separate(tmp_path, trial_source):
    class InspectModel(ControlledTrialModel):
        def output(self, data):
            if not data["questions"]:
                return self.action(
                    "ask_questions",
                    questions=[
                        {
                            "id": "policy",
                            "prompt": "是否纳入既有对象？",
                            "reason": "属于本次业务范围决定",
                            "consequences": "改变后续操作对象范围",
                            "options": ["纳入", "排除"],
                        }
                    ],
                    todos=[todo(), todo("policy-work", ["policy"])],
                )
            if not data["observations"]:
                return self.action("read_tool", arguments={"tool": "list_tree", "limit": 50})
            if len(data["observations"]) == 1:
                return self.action(
                    "read_tool", arguments={"tool": "read_file", "path": "readme.md"}
                )
            return self.action("record_progress", todos=[{**todo(), "status": "done"}])

    app, _, _, captures, sha = runtime(tmp_path, trial_source, model=InspectModel())
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["phase"] == "waiting_user", status
        _, checkpoint, candidates, reviews = call_rows(app.state.contract_reviews.planning)
        assert (
            not candidates
            and not reviews
            and checkpoint["todos"]["policy-work"]["status"] == "pending"
        )
    initial, last = wire_data(captures[0]), wire_data(captures[-1])
    assert not initial["search_progress"]["current_todos"]  # no compulsory first record_progress
    progress = last["search_progress"]
    assert progress["unanswered_blockers"][0]["id"] == "policy"
    assert progress["unanswered_blockers"][0]["options"] == ["纳入", "排除"]
    assert progress["body_evidence_count"] == 1
    assert progress["gaps"]["business_completion"] == "not_determined"
    assert all(item["status"] == "pending" for item in progress["current_todos"])
    assert last["remaining_budget"]["review_requires_model_call"] is True
    rules = last["model_protocol"]["rules"]["configuration_plan"]
    assert "Todo.objective" in rules and "finish_condition" in rules and "ask_questions" in rules
    assert "模型判断" in last["model_protocol"]["reference_domain"]["rule"]


def test_body_goals_can_use_existing_candidate_review_publish_loop(tmp_path, trial_source):
    class GoalModel(ControlledTrialModel):
        def output(self, data):
            if data["model_protocol"]["response_kind"] == "review":
                return super().output(data)
            if not data["todos"]:
                return self.action("record_progress", todos=[todo()])
            if self.stage >= 7 and data["todos"][0]["status"] != "done":
                refs = data["model_protocol"]["reference_domain"]["body_evidence_ids"]
                return self.action(
                    "record_progress",
                    todos=[{**todo(), "status": "done"}],
                    conclusions=[
                        {
                            "id": "judgment",
                            "statement": "受控样本判断；仍需独立语义复核",
                            "evidence_refs": refs,
                        }
                    ],
                )
            return super().output(data)

    app, _, ledger, captures, sha = runtime(tmp_path, trial_source, model=GoalModel())
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        accepted, status = submit_and_wait(client, trial_source[0], sha)
        assert status["status"] == "delivered", status
        _, checkpoint, candidates, reviews = call_rows(app.state.contract_reviews.planning)
        assert len(candidates) == len(reviews) == 1
        review = json.loads(reviews[0]["body"])
        assert review["candidate_id"] == candidates[0]["id"] and review["outcome"] == "accept"
        plan = client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()
        assert plan["payload"]["execution_status"] == "NOT_RUN"
        assert checkpoint["conclusions"]["judgment"]["statement"].startswith("受控样本判断")
    evidence = wire_data(captures[-1])["search_progress"]["body_evidence"]
    assert evidence and all(
        {"evidence_id", "path", "start_line", "end_line"} <= set(e) for e in evidence
    )
    assert ledger.export()["summary"]["real_remote_requests"] == 0


def test_no_body_still_cannot_publish_with_only_user_input_references(tmp_path, trial_source):
    class NoBodyModel(ControlledTrialModel):
        def output(self, data):
            if not data["observations"]:
                return self.action("read_tool", arguments={"tool": "list_tree"})
            plan = self.plan(data)
            plan["evidence_refs"] = [data["input_id"]]
            for acceptance in plan["acceptance"]:
                acceptance["evidence_refs"] = [data["input_id"]]
            return self.action("propose_plan", delivery="complete", plan=plan)

    app, _, _, captures, sha = runtime(tmp_path, trial_source, model=NoBodyModel())
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["status"] == "failed" and status["error_code"] == "PLAN_EVIDENCE_INVALID", (
            status
        )
        _, _, candidates, reviews = call_rows(app.state.contract_reviews.planning)
        assert not candidates and not reviews
    assert len(captures) == 3  # Original single correction, no new loop.
