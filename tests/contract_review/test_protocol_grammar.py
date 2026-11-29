"""Model-visible grammar explains references and respects disabled delegation."""

import pytest

from specflow.contract_review.actions import PARENT_ACTION, parse_action
from specflow.contract_review.common import ReviewError
from specflow.contract_review.profiles import dynamic_profile, grammar
from specflow.contract_review.protocol import (
    EXTERNAL_EVIDENCE_DOMAIN,
    OBSERVATION_DOMAIN,
    REASON_EVIDENCE_NOTE,
)


def test_grammar_explains_the_distinct_reference_domains():
    rendered = grammar(PARENT_ACTION.json_schema())
    notes = rendered.split("FIELD_NOTES:\n", 1)[1].splitlines()
    assert f"ActionReason.evidence_refs: {REASON_EVIDENCE_NOTE}" in notes
    assert f"AcceptanceItem.evidence_refs: {EXTERNAL_EVIDENCE_DOMAIN}" in notes
    assert f"Finding.verification_evidence_refs: {EXTERNAL_EVIDENCE_DOMAIN}" in notes
    assert f"Finding.observation_refs: {OBSERVATION_DOMAIN}" in notes
    assert len(notes) == len(set(notes))


def test_grammar_without_descriptions_preserves_the_existing_format():
    schema = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
    assert grammar(schema) == "ROOT={a:string(0..*)}"


@pytest.mark.parametrize("delegation", [False, True])
def test_actual_analysis_prompt_contains_reference_guidance(delegation):
    prompt = dynamic_profile("grammar-notes", "controlled-test", delegation=delegation)[
        "analysis_prompt"
    ]
    assert f"ActionReason.evidence_refs: {REASON_EVIDENCE_NOTE}" in prompt
    assert f"AcceptanceItem.evidence_refs: {EXTERNAL_EVIDENCE_DOMAIN}" in prompt
    assert f"Finding.verification_evidence_refs: {EXTERNAL_EVIDENCE_DOMAIN}" in prompt


def test_disabled_delegation_hides_actions_and_reviews_without_changing_report_protocol():
    profile = dynamic_profile("grammar-off", "controlled-test", delegation=False)
    prompt = profile["analysis_prompt"]
    action_grammar = prompt.split("ROOT=", 1)[1].split("\nTOOLS:", 1)[0]
    assert "DelegateAction" not in action_grammar
    assert "delegate_task" not in action_grammar
    assert "child_result_reviews" not in action_grammar
    assert "adopted_child_result_refs" in action_grammar
    assert "本输入未启用委派" in prompt
    assert "report.adopted_child_result_refs 必须为 []" in prompt
    assert "委派可选" not in prompt
    assert profile["action_protocol"] == "contract-review-action.v2.1"
    assert profile["report_protocol"] == "contract-review-report-payload.v2.1"


def test_disabled_prompt_generation_does_not_mutate_enabled_delegation():
    before = dynamic_profile("grammar-on", "controlled-test", delegation=True)
    dynamic_profile("grammar-off", "controlled-test", delegation=False)
    after = dynamic_profile("grammar-on", "controlled-test", delegation=True)
    assert after == before
    assert "DelegateAction" in after["analysis_prompt"]
    assert "child_result_reviews" in after["analysis_prompt"]
    assert "委派可选" in after["analysis_prompt"]


@pytest.mark.parametrize(
    "raw",
    [{"action": "delegate_task"}, {"action": "tool_call", "child_result_reviews": []}],
)
def test_disabled_delegation_still_rejects_forbidden_model_output(raw):
    with pytest.raises(ReviewError) as caught:
        parse_action(raw, delegation=False)
    assert caught.value.code == "OPTION_NOT_ENABLED"
