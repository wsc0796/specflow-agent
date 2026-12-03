"""Current-source controls through the real planning API and worker."""

import json
from copy import deepcopy

import pytest
from test_applicability_gate import GuardAdapter, activities, approve_guard, create_reuse
from test_governance_runtime import seed
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait

from specflow.planning.governance_protocol import GOVERNANCE_VERSION

OLD_ACTION = "将入口名称改为「星河工作台」。"
CURRENT_ACTION = "保留当前管理员配置。"


class RejectedActionAdapter(GuardAdapter):
    def __init__(self, *, adopt=False, wording=OLD_ACTION, partial=False, no_originals=False):
        super().__init__()
        self.adopt, self.wording = adopt, wording
        self.partial, self.no_originals = partial, no_originals
        self.drafts = []

    def action(self, data):
        if self.entry is not None and self.no_originals and not data["observations"]:
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "directory",
                    "level": "L2",
                    "path_prefix": "memory/" + self.entry,
                },
            )
        value = (
            self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))
            if self.entry is not None and self.no_originals
            else super().action(data)
        )
        for proposal in value.get("memory_proposals", []):
            proposal["text"] = OLD_ACTION
        if self.entry is None:
            return value
        if value.get("memory_uses") and not self.adopt:
            value["memory_uses"][0]["outcome"] = "rejected"
            value["memory_uses"][0]["reason"] = "当前任务不采用旧入口名称建议。"
        if value["action"] == "propose_plan":
            plan = value["plan"]
            plan["recommendation"] = CURRENT_ACTION + self.wording
            plan["steps"] = [CURRENT_ACTION, self.wording]
            item = deepcopy(plan["work_items"][0])
            item.update(id="old-name", title=self.wording, purpose="按历史候选调整入口。")
            item["acceptance"][0]["criterion"] = self.wording
            plan["work_items"].append(item)
            if self.partial:
                value["delivery"] = "partial"
                plan["remaining_scope"] = ["另行确认后续范围；不把剩余工作标成完成。"]
            self.drafts.append(deepcopy(plan))
        return value


@pytest.mark.parametrize(
    "wording", [OLD_ACTION, "入口应显示「星河工作台」。", "按旧建议改入口名称。"]
)
def test_rejected_action_rebuilds_nonempty_candidate(app_client, fixed_git, wording):
    adapter = RejectedActionAdapter(wording=wording)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        adapter.entry = entry["id"]
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "failed"))
        assert state["phase"] == "delivered", state
        response = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan")
        assert response.status_code == 200, response.text
        envelope = response.json()
        plan = envelope["payload"]
        assert envelope["status"] == "complete"
        assert plan["work_items"] and CURRENT_ACTION in plan["steps"]
        assert plan["recommendation"] == CURRENT_ACTION
        assert all("星河工作台" not in item["title"] for item in plan["work_items"])
        assert "星河工作台" not in str(plan["acceptance"])
        assert wording in str(adapter.drafts[0])
        assert any("拒用" in text and OLD_ACTION in text for text in plan["limitations"])


def test_current_adoption_preserves_action(app_client, fixed_git):
    adapter = RejectedActionAdapter(adopt=True)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "failed"))
        assert state["phase"] == "delivered", state
        envelope = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").json()
        assert OLD_ACTION in envelope["payload"]["steps"]


@pytest.mark.parametrize("deny", [False, True])
def test_current_request_support_and_denial_override_history(app_client, fixed_git, deny):
    adapter = RejectedActionAdapter(adopt=deny)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        body["request"] += "本期不要" + OLD_ACTION if deny else "本期明确要求：" + OLD_ACTION
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "failed"))
        assert state["phase"] == "delivered", state
        plan = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").json()[
            "payload"
        ]
        assert (OLD_ACTION in plan["steps"]) is not deny
        assert CURRENT_ACTION in plan["steps"]


@pytest.mark.parametrize("mixed", [False, True])
def test_refusal_does_not_authorize_a_later_demand(app_client, fixed_git, mixed):
    wording = "旧建议“" + OLD_ACTION + "”已拒用，本次不执行，不作为验收或依据。"
    if mixed:
        wording += "但是该操作仍必须执行。"
    adapter = RejectedActionAdapter(wording=wording)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        adapter.entry = entry["id"]
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "failed", "blocked_runtime"))
        assert state["phase"] == ("blocked_runtime" if mixed else "delivered"), state
        if mixed:
            assert state["status"] == "failed"
            assert state["reason"] == "PLAN_ACTION_SOURCE_UNCLEAR"
            assert len(adapter.drafts) == 2


def test_partial_effective_actions_use_the_same_guard(app_client, fixed_git):
    adapter = RejectedActionAdapter(partial=True)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        adapter.entry = entry["id"]
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("blocked_runtime", "delivered"))
        assert state["phase"] == "blocked_runtime"
        response = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan")
        assert response.status_code == 200, response.text
        envelope = response.json()
        assert envelope["status"] == "partial"
        assert envelope["payload"]["work_items"] and envelope["payload"]["remaining_scope"]
        assert envelope["payload"]["steps"] == [CURRENT_ACTION]
        assert envelope["payload"]["recommendation"] == CURRENT_ACTION


def test_approval_withdrawn_after_candidate_cannot_publish(app_client, fixed_git):
    adapter = RejectedActionAdapter(adopt=True)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        history, body, entry = seed(client, app, fixed_git)
        historical_plan = client.get(
            f"/api/v1/planning-requests/{history['planning_id']}/plan"
        ).content
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        captured = []

        def withdraw(data):
            if "candidate_plan" in data and not captured:
                domain = app.state.contract_reviews.planning
                with domain.store.read() as conn:
                    row = conn.exec_driver_sql(
                        "SELECT body,content_hash FROM planning_candidates WHERE id=?",
                        (data["candidate_id"],),
                    ).one()
                captured.append((data["candidate_id"], row[0], row[1]))
                response = approve_guard(
                    client,
                    body["project_id"],
                    entry,
                    "withdraw-before-publish",
                    operation="withdraw",
                )
                assert response.status_code == 201, response.text

        adapter.before_response = withdraw
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("blocked_runtime", "delivered"))
        assert state["phase"] == "blocked_runtime", state
        assert state["reason"] == "PLAN_ACTION_SOURCE_UNCLEAR"
        assert captured
        with app.state.contract_reviews.planning.store.read() as conn:
            row = conn.exec_driver_sql(
                "SELECT body,content_hash FROM planning_candidates WHERE id=?", (captured[0][0],)
            ).one()
        assert tuple(row) == captured[0][1:]
        assert OLD_ACTION in json.loads(row[0])["plan"]["steps"]
        assert (
            client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/planning-requests/{history['planning_id']}/plan").content
            == historical_plan
        )


def test_missing_originals_never_becomes_empty_complete(app_client, fixed_git):
    adapter = RejectedActionAdapter(no_originals=True)
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        adapter.entry = entry["id"]
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("blocked_runtime", "delivered"))
        assert state["phase"] == "blocked_runtime", state
        assert state["reason"] == "PLAN_EVIDENCE_INVALID"
        assert (
            client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").status_code
            == 404
        )
