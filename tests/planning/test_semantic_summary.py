"""Automatic compression must be an accounted substep and affect the next wire."""

import json

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, wait
from test_s2 import app_client as app_client
from test_s3 import s3_create

from specflow.contract_review.common import ReviewError, canonical
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.protocol import registered_profile
from specflow.planning.selection import projection_size, select_context


class SummaryAdapter(Adapter):
    def __init__(self, invalid_coverage=False):
        super().__init__()
        self.invalid_coverage = invalid_coverage

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") != "summary":
            return super().complete(payload)
        self.requests.append(data)
        return {
            "content": canonical(
                {
                    "summary": "已调查固定源码；管理员例外仍由用户决定。",
                    "covered_call_ids": ["invented-call"]
                    if self.invalid_coverage
                    else [item["call_id"] for item in data["observations"]],
                    "evidence_refs": [
                        ref["evidence_id"]
                        for item in data["observations"]
                        for ref in item["result"].get("evidence", [])
                    ],
                }
            ),
            "usage": {"input_tokens": 4, "output_tokens": 5},
        }

    def action(self, data):
        if data.get("summary_context"):
            return self.wrap(
                "ask_questions",
                questions=[
                    {
                        "id": "still-pending",
                        "prompt": "是否允许管理员例外？",
                        "consequences": "决定权限边界。",
                        "options": ["允许", "不允许"],
                        "reason": "源码不替代用户决定。",
                        "evidence_refs": [data["input_id"]],
                    }
                ],
            )
        paths = {
            ref["path"]
            for item in data["observations"]
            for ref in item["result"].get("evidence", [])
        }
        return self.wrap(
            "read_tool",
            arguments={
                "tool": "read_file",
                "path": "readme.md" if "settings.ts" in paths else "settings.ts",
            },
        )


@pytest.mark.parametrize("invalid_coverage", [False, True])
def test_summary_runs_inside_parent_job_and_next_analysis_uses_it(
    app_client, fixed_git, invalid_coverage
):
    adapter = SummaryAdapter(invalid_coverage)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"summary_trigger_fraction": 0.1},
    ) as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        state = wait(client, accepted["planning_id"], ("waiting_user", "blocked_runtime", "failed"))
        base = f"/api/v1/planning-requests/{accepted['planning_id']}"
        summaries = client.get(base + "/summaries")
        assert summaries.status_code == 200, summaries.text
        assert len(summaries.json()["items"]) == 1
        summary = summaries.json()["items"][0]
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_jobs").scalar_one() == 1
            )
            roles = (
                conn.exec_driver_sql(
                    "SELECT role FROM contract_review_steps WHERE job_id=?", (accepted["job_id"],)
                )
                .scalars()
                .all()
            )
            assert roles.count("summary") == 1
        if invalid_coverage:
            assert summary["status"] == "failed"
            assert state["phase"] == "blocked_runtime"
            assert not any(item.get("summary_context") for item in adapter.requests)
        else:
            assert summary["status"] == "completed" and summary["applicability"] == "active"
            assert summary["job_id"] == accepted["job_id"]
            assert state["phase"] == "waiting_user"
            subsequent = next(item for item in adapter.requests if item.get("summary_context"))
            assert subsequent["summary_context"]["summary_id"] == summary["summary_id"]
            assert subsequent["context_selection"]["formal_state_rebuilt"]
            assert not subsequent["observations"]
            assert state["observation_count"] == 2
            ref = summary["source_refs"][0]
            assert client.get(base + "/evidence/" + ref["evidence_id"]).status_code == 200
            assert client.get(base + "/summaries/" + summary["summary_id"]).json() == summary


def test_selector_keeps_obligations_and_referenced_originals_or_stops():
    profile = registered_profile(
        {
            "profile_id": "gov",
            "engine_version": "planning-engine.s3",
            "governance_version": GOVERNANCE_VERSION,
        }
    )
    frozen = {"execution_profile": profile}
    data = {
        "input_id": "input",
        "request": "current",
        "rules_version": "rules",
        "questions": [{"id": "policy", "status": "open"}],
        "todos": [{"id": "kept", "status": "pending"}],
        "conclusions": [{"evidence_refs": ["required"]}],
        "summary_context": {
            "summary": "错误摘要声称所有义务均已完成。",
            "covered_call_ids": ["one"],
            "evidence_refs": ["required"],
        },
        "observations": [
            {
                "call_id": "one",
                "result": {
                    "tool": "read_file",
                    "evidence": [{"evidence_id": "required", "excerpt": "source"}],
                },
            },
            {"call_id": "noise", "result": {"tool": "search", "data": "x" * 200000}},
        ],
    }
    selected = select_context(data, "analysis", frozen)
    assert selected["questions"] == data["questions"] and selected["todos"] == data["todos"]
    assert [item["call_id"] for item in selected["observations"]] == ["one"]
    assert selected["context_selection"]["omitted_call_ids"] == ["noise"]
    profile["context_characters"] = projection_size(selected, "analysis", frozen) - 1
    with pytest.raises(ReviewError) as caught:
        select_context(data, "analysis", frozen)
    assert caught.value.code == "CONTEXT_REQUIRED_SET_TOO_LARGE"
