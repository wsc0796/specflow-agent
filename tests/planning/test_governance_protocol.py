"""The opt-in protocol must add real constraints without changing frozen consumers."""

import pytest
from pydantic import ValidationError

from specflow.contract_review.common import canonical, digest
from specflow.planning.governance_protocol import GOVERNANCE_VERSION, GovernedMemoryUse
from specflow.planning.model_protocol import model_protocol
from specflow.planning.protocol import S3_ACTION, S3Profile, action_adapter, registered_profile


def test_old_s3_profile_is_byte_exact_without_governance_defaults():
    raw = {"profile_id": "old", "engine_version": "planning-engine.s3"}
    before = S3Profile.model_validate(raw).model_dump()
    actual = registered_profile(raw)
    assert canonical(actual) == canonical(before)
    assert digest(actual) == digest(before)
    assert "governance_version" not in actual and "governance" not in actual
    assert action_adapter({"execution_profile": actual}) is S3_ACTION


def test_governance_is_explicit_and_automatic_features_are_enabled():
    raw = {
        "profile_id": "governed",
        "engine_version": "planning-engine.s3",
        "governance_version": GOVERNANCE_VERSION,
    }
    profile = registered_profile(raw)
    assert profile["governance"] == {
        "semantic_compression": True,
        "automatic_experience": True,
        "require_memory_review": True,
        "summary_trigger_fraction": 0.65,
        "summary_min_new_observations": 2,
        "summary_calls_per_job": 1,
        "extraction_calls_per_job": 1,
    }
    assert action_adapter({"execution_profile": profile}) is not S3_ACTION
    assert profile["dependency_retry_limit"] == 0


@pytest.mark.parametrize(
    "patch",
    [
        {"governance_version": "planning-governance.unknown"},
        {"engine_version": "planning-engine.s2"},
        {"governance": {"summary_trigger_fraction": 0.99}},
    ],
)
def test_invalid_governance_registration_is_rejected(patch):
    raw = {
        "profile_id": "governed",
        "engine_version": "planning-engine.s3",
        "governance_version": GOVERNANCE_VERSION,
        **patch,
    }
    with pytest.raises((ValueError, ValidationError)):
        registered_profile(raw)


@pytest.mark.parametrize("status", ["false", "unknown"])
def test_adoption_cannot_contradict_its_applicability_claim(status):
    with pytest.raises(ValidationError):
        GovernedMemoryUse.model_validate(
            {
                "entry_id": "entry",
                "outcome": "adopted",
                "reason": "not applicable",
                "current_evidence_refs": ["evidence"],
                "assessment": {"status": status, "condition_refs": ["input"]},
            }
        )


def test_governed_action_requires_assessment_but_old_action_stays_compatible():
    value = {
        "schema_version": "planning.s2.v1",
        "action": "record_progress",
        "memory_uses": [{"entry_id": "entry", "outcome": "rejected", "reason": "scope changed"}],
    }
    S3_ACTION.validate_python(value)
    profile = registered_profile(
        {
            "profile_id": "governed",
            "engine_version": "planning-engine.s3",
            "governance_version": GOVERNANCE_VERSION,
        }
    )
    with pytest.raises(ValidationError):
        action_adapter({"execution_profile": profile}).validate_python(value)


def test_actual_model_grammar_uses_the_governed_acceptance_schema_only_when_opted_in():
    data = {"input_id": "input", "rules_version": "rules", "observations": []}
    old = model_protocol(data, "analysis")
    assert old["response_schema"] == S3_ACTION.json_schema()
    new = model_protocol(
        data,
        "analysis",
        frozen={"execution_profile": {"governance_version": GOVERNANCE_VERSION}},
    )
    assert new["version"] == "planning-model-protocol.governance.v1"
    assert "ApplicabilityAssessment" in new["response_schema"]["$defs"]
    summary = model_protocol(
        data,
        "summary",
        frozen={"execution_profile": {"governance_version": GOVERNANCE_VERSION}},
    )
    assert summary["response_kind"] == "summary"
    assert summary["response_schema"]["required"] == ["summary", "covered_call_ids"]
    assert summary["action_json_example"] is None
