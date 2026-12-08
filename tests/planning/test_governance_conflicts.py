"""Current-basis conflicts and obligation inheritance on actual planning requests."""

import json

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, wait
from test_s2 import app_client as app_client

from specflow.contract_review.common import canonical
from specflow.planning.dev_runtime import ControlledGovernanceAdapter, prepare_fixture
from specflow.planning.governance_protocol import GOVERNANCE_VERSION

GOV = {
    "engine_version": "planning-engine.s3",
    "governance_version": GOVERNANCE_VERSION,
    "governance": {"automatic_experience": False},
}


def create_project_request(client, fixed_git, *, request="调查并保留业务义务。", rules=()):
    root, commit = fixed_git
    project = client.post(
        "/api/v1/projects", json={"name": "conflict", "repository_path": str(root)}
    ).json()["id"]
    for index, scope in enumerate(rules):
        published = client.post(
            f"/api/v1/projects/{project}/project-rules",
            json={
                "expected_ruleset_version": index,
                "operation": "confirm",
                "text": "管理员例外" + ("必须允许。" if index == 0 else "必须禁止。"),
                "scope": scope,
                "effects": [],
                "reason": "明确登记的项目政策。",
            },
            headers={"Idempotency-Key": f"rule-{index}"},
        )
        assert published.status_code == 201, published.text
    response = client.post(
        "/api/v1/planning-requests",
        json={
            "project_id": project,
            "request": request,
            "execution_profile_id": "s2-test",
            "source": {"kind": "git_commit", "commit_sha": commit},
        },
        headers={"Idempotency-Key": "create"},
    )
    assert response.status_code == 202, response.text
    return response.json(), project


class PolicyConflict(Adapter):
    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        if not data["questions"]:
            rules = data["rules_basis"]["active"]
            return self.wrap(
                "ask_questions",
                questions=[
                    {
                        "id": "policy",
                        "prompt": "两项正式政策冲突，本次采用哪一项？",
                        "consequences": "决定管理员例外，不能以源码替代政策裁决。",
                        "options": ["允许例外", "禁止例外"],
                        "reason": "当前有效政策需要明确裁决。",
                        "blocking": True,
                        "evidence_refs": [data["input_id"]],
                    }
                ],
                todos=[self.todo("independent")],
                conflict_proposals=[
                    {
                        "id": "active-policy",
                        "kind": "project_rule",
                        "left_refs": [rules[0]["project_decision_id"]],
                        "right_refs": [rules[1]["project_decision_id"]],
                        "reason": "两条当前有效政策给相反管理员要求。",
                        "question_id": "policy",
                    }
                ],
            )
        pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
        if pending:
            return self.wrap(
                "record_progress",
                dispositions=[
                    {
                        "item_id": item["item_id"],
                        "outcome": "kept",
                        "reason": "按当前人答和新input整体复核，未发布项目规则。",
                    }
                    for item in pending
                ],
            )
        if data["answers"]:
            return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))
        return self.wrap(
            "record_progress",
            todos=[{**item, "status": "done"} for item in data["todos"]],
            conclusions=[
                {
                    "id": "independent",
                    "statement": "独立源码调查已完成，政策仍待人答。",
                    "evidence_refs": self.refs(data),
                }
            ],
        )


@pytest.mark.parametrize("disjoint", [False, True])
def test_real_policy_conflict_is_basis_bound_and_disjoint_rules_do_not_block(
    app_client, fixed_git, disjoint
):
    with app_client(PolicyConflict(), **GOV) as (client, app):
        scopes = (
            [{"scope_kind": "path_prefix", "path_prefix": path} for path in ("src", "docs")]
            if disjoint
            else [{"scope_kind": "project"}] * 2
        )
        accepted, project = create_project_request(client, fixed_git, rules=scopes)
        state = wait(client, accepted["planning_id"], ("waiting_user", "blocked_runtime"))
        with app.state.contract_reviews.store.read() as conn:
            events = [
                json.loads(row[0])
                for row in conn.exec_driver_sql(
                    "SELECT payload FROM contract_review_events WHERE review_id=? AND "
                    "event_type='conflict_proposed'",
                    (accepted["planning_id"],),
                ).fetchall()
            ]
            question_count = conn.exec_driver_sql(
                "SELECT count(*) FROM planning_questions"
            ).scalar_one()
        if disjoint:
            assert state["phase"] == "blocked_runtime"
            assert state["error_code"] == "CONFLICT_SCOPE_DISJOINT"
            assert question_count == 0 and events == []
        else:
            assert state["phase"] == "waiting_user", canonical(state)
            assert state["todos"][0]["status"] == "done"
            assert len(events) == question_count == 1
            assert events[0]["input_id"] == accepted["input_id"]
            assert events[0]["basis_fingerprint"] and events[0]["call_id"]
            assert (
                client.get(f"/api/v1/projects/{project}/project-rules").json()["ruleset_version"]
                == 2
            )
            answered = client.post(
                f"/api/v1/planning-requests/{accepted['planning_id']}/answers",
                json={
                    "expected_input_id": state["input_id"],
                    "expected_control_version": state["control_version"],
                    "answers": [
                        {
                            "question_id": "policy",
                            "question_revision": 1,
                            "text": "本次按禁止例外规划，不修改全项目正式规则。",
                        }
                    ],
                },
                headers={"Idempotency-Key": "policy-answer"},
            )
            assert answered.status_code == 202, answered.text
            final = wait(client, accepted["planning_id"], ("delivered",))
            assert final["input_id"] != accepted["input_id"]
            assert (
                client.get(f"/api/v1/projects/{project}/project-rules").json()["ruleset_version"]
                == 2
            )
            assert final["historical_conflict_proposals"][0]["input_id"] == accepted["input_id"]


class FactGap(Adapter):
    def __init__(self, wrong_question=False):
        super().__init__()
        self.wrong_question = wrong_question

    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        if not data["todos"]:
            return self.wrap(
                "record_progress",
                todos=[self.todo("missing-fact")],
                conflict_proposals=[
                    {
                        "id": "source-gap",
                        "kind": "source",
                        "left_refs": [data["input_id"]],
                        "right_refs": self.refs(data)[1:],
                        "reason": "文档事实尚未核对。",
                        **(
                            {"question_id": "invented-policy"}
                            if self.wrong_question
                            else {"todo_id": "missing-fact"}
                        ),
                    }
                ],
            )
        if len(data["observations"]) == 1:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "readme.md"})
        if data["todos"][0]["status"] != "done":
            return self.wrap(
                "record_progress",
                todos=[{**data["todos"][0], "status": "done"}],
                conclusions=[
                    {
                        "id": "fact",
                        "statement": "原文事实已核对。",
                        "evidence_refs": self.refs(data),
                    }
                ],
            )
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


@pytest.mark.parametrize("wrong_question", [False, True])
def test_fact_gap_uses_actual_investigation_not_an_invented_policy_question(
    app_client, fixed_git, wrong_question
):
    with app_client(FactGap(wrong_question), **GOV) as (client, app):
        accepted, _ = create_project_request(client, fixed_git)
        final = wait(client, accepted["planning_id"], ("delivered", "blocked_runtime"))
        if wrong_question:
            assert final["phase"] == "blocked_runtime"
            assert final["error_code"] == "CONFLICT_FOLLOWUP_KIND_INVALID"
        else:
            assert final["phase"] == "delivered", canonical(final)
            assert final["todos"][0]["status"] == "done"
        assert (
            client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/questions").json()[
                "items"
            ]
            == []
        )


class GroupObligations(ControlledGovernanceAdapter):
    def action(self, data, refs):
        value = super().action(data, refs)
        if value["action"] == "propose_plan":
            plan = value["plan"]
            plan["work_items"] = [
                {
                    "id": "configure-" + kind,
                    "title": "配置" + kind + "组",
                    "purpose": "满足当前明确范围。",
                    "locations": ["settings.ts"],
                    "readiness": "ready",
                    "evidence_refs": refs,
                    "acceptance": plan["acceptance"],
                    "execution_authorized": False,
                }
                for kind in (["view"] if "仅" in data["request"] else ["view", "edit"])
            ]
        return value


def test_two_groups_to_view_only_cancels_obligation_without_deleting_existing_groups(
    app_client, fixed_git, tmp_path
):
    repository, commit = prepare_fixture(tmp_path / "groups")
    before = (repository / "settings.ts").read_bytes()
    adapter = GroupObligations()
    with app_client(adapter, **GOV) as (client, app):
        accepted, _ = create_project_request(
            client, (repository, commit), request="配置查看组和编辑组。"
        )
        first = wait(client, accepted["planning_id"], ("delivered",))
        response = client.post(
            f"/api/v1/planning-requests/{accepted['planning_id']}/revisions",
            json={
                "expected_input_id": first["input_id"],
                "expected_control_version": first["control_version"],
                "request": "仅配置查看组，不再配置编辑组。",
                "reason": "当前业务范围缩减。",
            },
            headers={"Idempotency-Key": "view-only"},
        )
        assert response.status_code == 202, response.text
        final = wait(client, accepted["planning_id"], ("delivered",))
        plan = client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()
        assert [item["id"] for item in plan["payload"]["work_items"]] == ["configure-view"]
        assert final["inheritance"]["work_item:configure-edit"]["outcome"] == "cancelled"
        assert (repository / "settings.ts").read_bytes() == before
        assert b"editors" in before and b"viewers" in before
        wire = [json.loads(item["messages"][1]["content"]) for item in adapter.requests]
        current_wire = [item for item in wire if item["input_id"] == final["input_id"]]
        assert any(
            any(item["item_id"] == "work_item:configure-edit" for item in data["inheritance"])
            for data in current_wire
        )
