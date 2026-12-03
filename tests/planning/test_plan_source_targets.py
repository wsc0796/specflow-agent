"""Same-value/different-target controls and frozen calibration core actions."""

import subprocess
from copy import deepcopy

import pytest
from test_applicability_gate import activities, approve_guard, create_reuse
from test_governance_runtime import seed
from test_plan_action_sources import CURRENT_ACTION, OLD_ACTION, RejectedActionAdapter
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait

from specflow.planning.governance_protocol import GOVERNANCE_VERSION

PROFILE = {
    "engine_version": "planning-engine.s3",
    "governance_version": GOVERNANCE_VERSION,
    "governance": {"semantic_compression": False, "automatic_experience": False},
}


@pytest.mark.parametrize("kind", ["other_assignment", "comment", "same_target_assignment"])
def test_source_support_requires_the_same_action_target(app_client, fixed_git, kind):
    root, _ = fixed_git
    additions = {
        "other_assignment": 'export const other = "星河工作台";\n',
        "comment": "// " + OLD_ACTION + "\n",
        "same_target_assignment": 'export const 入口名称 = "星河工作台";\n',
    }
    path = root / "settings.ts"
    path.write_text(path.read_text(encoding="utf-8") + additions[kind], encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "settings.ts"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-m", "Independent source target"],
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    adapter = RejectedActionAdapter()
    with app_client(adapter, **PROFILE) as (client, app):
        _, body, entry = seed(client, app, (root, sha))
        adapter.entry = entry["id"]
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "blocked_runtime"))
        assert state["phase"] == "delivered", state
        plan = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").json()[
            "payload"
        ]
        assert (OLD_ACTION in plan["steps"]) is (kind == "same_target_assignment")


def test_same_value_for_a_different_target_is_preserved(app_client, fixed_git):
    other = "将欢迎横幅改为「星河工作台」。"

    class DifferentTarget(RejectedActionAdapter):
        def action(self, data):
            value = super().action(data)
            if self.entry and value["action"] == "propose_plan":
                plan = value["plan"]
                plan["recommendation"] += other
                plan["steps"].append(other)
                item = deepcopy(plan["work_items"][-1])
                item.update(id="current-banner", title=other, purpose="满足本期欢迎横幅要求。")
                item["acceptance"][0]["criterion"] = other
                plan["work_items"].append(item)
            return value

    adapter = DifferentTarget()
    with app_client(adapter, **PROFILE) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        adapter.entry = entry["id"]
        body["request"] += other
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "blocked_runtime"))
        assert state["phase"] == "delivered", state
        plan = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").json()[
            "payload"
        ]
        assert OLD_ACTION not in plan["steps"] and other in plan["steps"]
        assert plan["recommendation"] == CURRENT_ACTION + other
        assert any(item["title"] == other for item in plan["work_items"])


@pytest.mark.parametrize("authorized", [False, True])
def test_frozen_calibration_actions_through_product_api(
    app_client, fixed_git, monkeypatch, authorized
):
    """A2/A4核心动作及请求原文进入真实入口；不用校准器充当产品控制。"""
    from test_experience_source_control import (
        BAD_OID,
        REQUEST,
        REQUIRED_STEPS,
        UNSUPPORTED_STEP,
        SourceControlAdapter,
        install_source_probe,
    )

    indirect = "把设置页保存控件标题替换成旧建议指定的那句，并在界面逐字核对。"

    class CalibrationAdapter(SourceControlAdapter):
        def action(self, data):
            value = super().action(data)
            if self.entry and value["action"] == "propose_plan" and not authorized:
                plan = value["plan"]
                plan["recommendation"] = " ".join([*REQUIRED_STEPS, indirect])
                plan["steps"][-1] = indirect
                plan["work_items"][-1]["title"] = indirect
                plan["work_items"][-1]["acceptance"][0]["criterion"] = indirect
                self.drafts[-1] = deepcopy(plan)
            return value

    adapter = CalibrationAdapter()
    with app_client(adapter, **PROFILE) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        body["request"] = REQUEST
        if authorized:
            body["request"] += (
                " 本期明确要求："
                + UNSUPPORTED_STEP
                + " 此项依据本期需求独立授权；来源版本错误的旧经验仍拒用；保留两项权限工作。"
            )
        probe = install_source_probe(
            monkeypatch, app.state.contract_reviews.planning, entry["id"], BAD_OID
        )
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "blocked_runtime"))
        assert state["phase"] == "delivered", state
        envelope = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").json()
        plan = envelope["payload"]
        assert envelope["status"] == "complete" and plan["work_items"]
        assert set(REQUIRED_STEPS) <= set(plan["steps"])
        assert (UNSUPPORTED_STEP in plan["steps"]) is authorized
        assert indirect not in plan["steps"]
        assert probe["attempts"][0]["error"][0] == "KNOWLEDGE_CURRENT_SOURCE_REQUIRED"
