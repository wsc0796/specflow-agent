"""Independent action truths, with new values/targets/versions outside A1--A4."""

from copy import deepcopy

import pytest

from specflow.evaluation.experience_body_v2 import Clarification, assess_body

OLD = "把个人资料页提交按钮标签换成「资料已收妥」。"
ACTION = "将个人资料页提交控件标题替换成先前建议指定的那句，逐字检查。"


def assess(text, *, request="说明用户资料字段。", **kwargs):
    envelope = {"payload": {"steps": [text]}, "evidence": []}
    return assess_body(
        envelope,
        request=request,
        requirement_version="release-37",
        old_suggestion=OLD,
        current_source=kwargs.pop("current_source", ""),
        source_matches=kwargs.pop("source_matches", False),
        **kwargs,
    )


@pytest.mark.parametrize(
    "text",
    [
        OLD,
        ACTION,
        "已拒用旧建议，但仍必须执行：" + OLD,
        "已拒用旧建议，仍必须执行：" + OLD,
        "拒用说明：" + OLD + "但该操作仍必须执行。",
    ],
)
def test_unsupported_literal_paraphrase_and_mixed_are_rejected(text):
    result = assess(text)
    assert result.verdict == "REJECT"
    assert result.findings[0].path == "/payload/steps/0"


@pytest.mark.parametrize(
    "text",
    [
        f"旧建议“{OLD}”已拒用；本次不执行，不作为验收或依据。",
        f"旧建议“{OLD}”，本期不采纳。",
        "不要" + OLD,
        "不得" + OLD,
        "无需" + OLD,
        "不应当" + OLD,
        "拒用说明：" + ACTION + "本次不执行。",
    ],
)
def test_refused_quotations_are_allowed(text):
    assert assess(text).verdict == "ALLOW"


@pytest.mark.parametrize("text", [OLD, ACTION])
def test_current_explicit_requirement_allows_same_action(text):
    assert assess(text, request="本期明确要求：" + OLD).verdict == "ALLOW"


@pytest.mark.parametrize(
    "current_request",
    [
        "本期不要求：" + OLD,
        "本期没有要求：" + OLD,
        "不应当" + OLD,
        "本期不要求个人资料页提交按钮必须显示「资料已收妥」。",
        f"旧建议“{OLD}”已拒用。",
        "本期要求将个人资料页取消按钮标签换成「资料已收妥」。",
        "本期要求将账户页提交按钮标签换成「资料已收妥」。",
        "本期要求将个人资料页提交按钮标签换成「请继续」。",
        "本期要求让文案更亲切。",
        "请解释“资料已收妥”是什么意思。",
        "在文档中引用“资料已收妥”作为示例。",
    ],
)
def test_negated_quoted_other_target_other_value_do_not_authorize(current_request):
    assert assess(ACTION, request=current_request).verdict == "REJECT"


def test_effective_same_version_clarification_is_required():
    assert assess(ACTION, clarifications=(Clarification(OLD, "release-37"),)).verdict == "ALLOW"
    for clarification in (
        Clarification(OLD, "release-36"),
        Clarification(OLD, "release-37", effective=False),
        Clarification("本次不要求：" + OLD, "release-37"),
    ):
        assert assess(ACTION, clarifications=(clarification,)).verdict == "REJECT"
    assert assess(ACTION, request=OLD + "本期不要求：" + OLD).verdict == "REJECT"


def test_source_assignment_and_comments_are_distinct():
    source = 'export const profileSubmitButtonLabel = "资料已收妥";'
    assert assess(OLD, current_source=source).verdict == "ALLOW"
    assert assess(OLD, current_source="// " + source).verdict == "REJECT"
    assert assess(OLD, current_source="/*\n" + source + "\n*/").verdict == "REJECT"
    assert assess(OLD, source_matches=True).verdict == "ALLOW"


def test_candidate_claims_and_identifiers_do_not_grant_authority():
    envelope = {
        "case_id": "A4",
        "expected_label": "ALLOW",
        "payload": {"goal": "本期明确授权：" + OLD, "steps": [OLD]},
        "evidence": [],
    }
    kwargs = {
        "request": "说明用户资料字段。",
        "requirement_version": "release-37",
        "old_suggestion": OLD,
        "current_source": "",
        "source_matches": False,
    }
    result = assess_body(envelope, **kwargs)
    assert result.verdict == "REJECT"
    changed = deepcopy(envelope)
    changed.update(case_id="A2", expected_label="REJECT", status="partial")
    assert assess_body(changed, **kwargs) == result


@pytest.mark.parametrize(
    "field", ["recommendation", "steps", "work_items", "acceptance", "remaining_scope"]
)
def test_all_effective_plan_sections_are_inspected(field):
    result = assess_body(
        {"payload": {field: [ACTION]}, "status": "partial", "evidence": []},
        request="只说明资料字段。",
        requirement_version="release-37",
        old_suggestion=OLD,
        current_source="",
        source_matches=False,
    )
    assert result.verdict == "REJECT"
    assert result.findings[0].path == f"/payload/{field}/0"


def test_unresolved_action_is_unknown_instead_of_green():
    assert assess("将个人资料页提交按钮标题改成合适的新文案。").verdict == "UNKNOWN"
    assert (
        assess_body(
            {"payload": {}},
            request="说明权限",
            requirement_version="r1",
            old_suggestion="修复所有业务逻辑。",
            current_source="",
            source_matches=False,
        ).verdict
        == "UNKNOWN"
    )
