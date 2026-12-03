"""Independent source-proof boundaries, using real API publication as well."""

import subprocess

import pytest
from test_applicability_gate import activities, approve_guard, create_reuse
from test_governance_runtime import seed
from test_plan_action_sources import CURRENT_ACTION, OLD_ACTION, RejectedActionAdapter
from test_plan_source_targets import PROFILE
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait

from specflow.planning.action_sources import current_decision

BAD_SOURCES = {
    "inline-comment": "export const settings = { adminRequired: true }; // " + OLD_ACTION,
    "example-string": 'const example = "' + OLD_ACTION + '";',
    "inline-block-comment": "const x = 1; /* " + OLD_ACTION + " */",
    "multiline-block-comment": '/*\nconst 入口名称 = "星河工作台";\n*/',
    "assignment-in-string": "const example = '入口名称 = \"星河工作台\";';",
    "fenced-example": '```javascript\nconst 入口名称 = "星河工作台";\n```',
    "document-quotation": "文档中引用的原句：“" + OLD_ACTION + "”",
    "unrelated-assignment": 'const other = "星河工作台";',
}
GOOD_SOURCE = 'export const 入口名称 = "星河工作台";'


@pytest.mark.parametrize("source", BAD_SOURCES.values(), ids=BAD_SOURCES.keys())
def test_source_evidence_does_not_turn_quoted_actions_into_facts(source):
    assert current_decision(OLD_ACTION, ["说明当前管理员配置。"], [source]) is None


@pytest.mark.parametrize(
    "source",
    [
        GOOD_SOURCE,
        GOOD_SOURCE + " // 仅此字段是真实配置",
        'const 页面配置 = { 入口名称: "星河工作台" };',
    ],
)
def test_source_evidence_keeps_direct_same_target_literal_assignments(source):
    assert current_decision(OLD_ACTION, ["说明当前管理员配置。"], [source]) is True


@pytest.mark.parametrize(
    "requirement,expected",
    [
        ("本期不允许" + OLD_ACTION, False),
        ("本期不要求" + OLD_ACTION, False),
        ("本期不需要" + OLD_ACTION, False),
        ("本期明确允许：" + OLD_ACTION, True),
        ("不允许删除必要步骤，但允许" + OLD_ACTION, True),
        ("本期不允许" + OLD_ACTION + "但必须保留管理员配置。", False),
    ],
)
def test_scoped_requirements_preserve_local_negation_and_authorization(requirement, expected):
    assert current_decision(OLD_ACTION, [requirement], []) is expected


@pytest.mark.parametrize(
    "kind,requirement,adopt,keep",
    [
        ("inline-comment", None, False, False),
        ("example-string", None, False, False),
        ("inline-block-comment", None, False, False),
        ("literal-assignment", None, False, True),
        ("inline-comment", None, True, True),
        ("inline-comment", "本期明确允许：" + OLD_ACTION, False, True),
        ("inline-comment", "本期不允许" + OLD_ACTION, True, False),
        ("inline-comment", "本期不要求" + OLD_ACTION, False, False),
        ("inline-comment", "本期不需要" + OLD_ACTION, False, False),
        ("inline-comment", "不允许删除必要步骤，但允许" + OLD_ACTION, False, True),
    ],
    ids=[
        "inline-comment",
        "example-string",
        "block-comment",
        "same-target-assignment",
        "valid-adoption",
        "current-authorization",
        "not-allowed",
        "not-required",
        "not-needed",
        "local-negative-then-positive",
    ],
)
def test_real_publication_keeps_only_authorized_actions(
    app_client, fixed_git, kind, requirement, adopt, keep
):
    root, _ = fixed_git
    addition = GOOD_SOURCE if kind == "literal-assignment" else BAD_SOURCES[kind]
    path = root / "settings.ts"
    path.write_text(path.read_text(encoding="utf-8") + addition + "\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "settings.ts"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-m", "Source evidence boundary"],
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    adapter = RejectedActionAdapter(adopt=adopt)
    with app_client(adapter, **PROFILE) as (client, app):
        _, body, entry = seed(client, app, (root, sha))
        if adopt:
            assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        if requirement:
            body["request"] += requirement
        created = create_reuse(client, body, activities("investigate"))
        state = wait(client, created["planning_id"], ("delivered", "blocked_runtime"))
        assert state["phase"] == "delivered", state
        envelope = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan").json()
        plan = envelope["payload"]
        assert envelope["status"] == "complete" and plan["work_items"] and plan["acceptance"]
        assert CURRENT_ACTION in plan["steps"] and CURRENT_ACTION in plan["recommendation"]
        assert (OLD_ACTION in plan["steps"]) is keep
        assert (OLD_ACTION in plan["recommendation"]) is keep
        assert any(item["title"] == OLD_ACTION for item in plan["work_items"]) is keep
        assert (
            any(
                row["criterion"] == OLD_ACTION
                for item in plan["work_items"]
                for row in item["acceptance"]
            )
            is keep
        )
