"""Reference identity/projection checks keep their rejection semantics and provenance."""

import copy
import json

import pytest
from pydantic import ValidationError

from specflow.contract_review.common import digest
from specflow.contract_review.dynamic_runner import correction
from specflow.contract_review.protocol import (
    ADOPTION_DOMAIN,
    EXTERNAL_EVIDENCE_DOMAIN,
    OBSERVATION_DOMAIN,
    SOURCE_DOMAIN,
    ActionReason,
)
from specflow.contract_review.report_validation import (
    ProtocolViolation,
    validate_material_refs,
    validate_report,
    validate_source_refs,
)


def material_context():
    body = "first line\nsecond line\n"
    sources = {"source1": {"body": body, "body_hash": digest(body.encode())}}
    read = {"source_id": "source1", "selector": {"kind": "lines", "start_line": 1, "end_line": 1}}
    return sources, [read]


@pytest.mark.parametrize(
    "reference,message,field,identifier,domain",
    [
        (
            {
                "kind": "source",
                "source_ref": {"source_id": "foreign", "selector": {"kind": "full"}},
            },
            "Source belongs to another input",
            "source_ref",
            "foreign",
            SOURCE_DOMAIN,
        ),
        (
            {
                "kind": "source",
                "source_ref": {"source_id": "source1", "selector": {"kind": "full"}},
            },
            "Referenced body was not projected",
            "source_ref",
            "source1",
            SOURCE_DOMAIN,
        ),
        (
            {"kind": "rule", "adoption_id": "foreign"},
            "Unknown adoption",
            "adoption_id",
            "foreign",
            ADOPTION_DOMAIN,
        ),
        (
            {"kind": "observation", "observation_id": "foreign"},
            "Unknown accepted observation",
            "observation_id",
            "foreign",
            OBSERVATION_DOMAIN,
        ),
    ],
)
def test_material_error_identifies_the_second_reference(
    reference, message, field, identifier, domain
):
    sources, reads = material_context()
    values = [{"kind": "observation", "observation_id": "visible"}, reference]
    with pytest.raises(ProtocolViolation) as caught:
        validate_material_refs(
            values,
            {"adoption_records": []},
            sources,
            reads,
            {"visible": {}},
            path=("reason", "evidence_refs"),
        )
    error = caught.value
    assert str(error) == message
    assert error.path == ("reason", "evidence_refs", 1, field)
    assert error.value == identifier
    assert error.allowed == domain


def test_visible_materials_still_pass_and_missing_path_keeps_plain_error():
    sources, reads = material_context()
    body = "published rule"
    rule = {
        "adoption_id": "adoption1",
        "origin": {"kind": "project_decision", "project_decision_id": "pd1"},
        "body_ref": {"project_decision_id": "pd1"},
        "body": body,
        "body_hash": digest(body.encode()),
    }
    validate_material_refs(
        [
            {"kind": "source", "source_ref": reads[0]},
            {"kind": "observation", "observation_id": "visible"},
            {"kind": "rule", "adoption_id": "adoption1"},
        ],
        {"adoption_records": [rule]},
        sources,
        reads,
        {"visible": {}},
        path=("reason", "evidence_refs"),
    )
    with pytest.raises(ValueError, match="Unknown adoption") as caught:
        validate_material_refs(
            [{"kind": "rule", "adoption_id": "foreign"}], {"adoption_records": []}, sources, reads
        )
    assert type(caught.value) is ValueError


@pytest.mark.parametrize("damage", ["hash", "duplicate"])
def test_integrity_and_uniqueness_rejections_are_not_weakened(damage):
    sources, reads = material_context()
    refs = copy.deepcopy(reads)
    if damage == "hash":
        sources["source1"]["body"] = "altered"
        expected = "Source body damaged"
    else:
        refs.append(copy.deepcopy(refs[0]))
        expected = "Duplicate source reference"
    with pytest.raises(ValueError, match=expected):
        validate_source_refs(refs, sources, reads, path=("source_refs",))


@pytest.fixture
def report_context(controlled_adapter):
    target = {"target_id": "target1", "source_path": "docs/api.md"}
    check = {"check_id": "check1", "target_id": "target1"}
    wire = {
        "model": "controlled-test",
        "messages": [
            {"role": "system", "content": ""},
            {
                "role": "user",
                "content": json.dumps({"targets": [target], "check_manifest": [check]}),
            },
        ],
    }
    report = json.loads(controlled_adapter().complete(wire)["content"])["report"]
    report["work_items"] = [
        {
            "id": "w",
            "title": "Obtain evidence",
            "finding_ids": ["f0"],
            "target_ids": ["target1"],
            "rule_refs": [],
            "source_refs": [],
            "handling_intent": {"kind": "obtain_evidence", "text": "Missing evidence"},
            "proposed_scope": {
                "include": [{"artifact_role": "documentation", "paths": ["docs/api.md"]}],
                "exclude": [],
            },
            "depends_on": [],
            "readiness": "not_ready",
            "blockers": [
                {"code": "missing_evidence", "reason": "Controlled evidence gap", "refs": []}
            ],
            "acceptance_ids": ["ac"],
            "execution_authorized": False,
        }
    ]
    report["acceptance_items"] = [
        {
            "id": "ac",
            "work_item_id": "w",
            "finding_ids": ["f0"],
            "target_ids": ["target1"],
            "rule_refs": [],
            "source_refs": [],
            "given": "Frozen input",
            "when": "Review",
            "then": "Preserve evidence gap",
            "verification_method": {
                "kind": "static_review",
                "procedure": "Read evidence",
                "required_environment": "Controlled",
            },
            "expected_evidence": ["review"],
            "evidence_refs": [],
            "execution_status": "NOT_RUN",
        }
    ]
    frozen = {
        "input_revision_id": "input1",
        "target_manifest": [target],
        "check_manifest": [check],
        "adoption_records": [],
        "verification_evidence_adoptions": [],
    }
    validate_report(report, frozen, {}, [])
    return report, frozen


@pytest.mark.parametrize(
    "collection,field",
    [("findings", "verification_evidence_refs"), ("acceptance_items", "evidence_refs")],
)
@pytest.mark.parametrize("adopted", [False, True])
def test_external_evidence_must_be_both_adopted_and_projected(
    report_context, collection, field, adopted
):
    report, frozen = report_context
    report[collection][0][field] = ["external1"]
    if adopted:
        frozen["verification_evidence_adoptions"] = [
            {
                "evidence_id": "external1",
                "adopting_input_revision_id": "input1",
                "target_checks": [{"target_id": "target1", "applicability": "applicable"}],
            }
        ]
    with pytest.raises(ProtocolViolation) as caught:
        validate_report(report, frozen, {}, [])
    assert str(caught.value) == (
        "Unknown projected evidence" if adopted else "Unknown adopted evidence"
    )
    assert caught.value.path == (collection, 0, field, 0)
    assert caught.value.value == "external1"
    assert caught.value.allowed == EXTERNAL_EVIDENCE_DOMAIN
    if adopted:
        result, quality = validate_report(
            report, frozen, {}, [], projected_evidence_ids=["external1"]
        )
        assert result[collection][0][field] == ["external1"]
        assert quality["level"] == "degraded"


def test_unknown_observation_identifies_finding_field(report_context):
    report, frozen = report_context
    report["findings"][0]["observation_refs"] = ["missing"]
    with pytest.raises(ProtocolViolation) as caught:
        validate_report(report, frozen, {}, [])
    assert caught.value.path == ("findings", 0, "observation_refs", 0)
    assert caught.value.allowed == OBSERVATION_DOMAIN


def test_feedback_prefix_and_size_limits_do_not_mutate_original_error():
    error = ProtocolViolation(
        "m" * 250, path=("findings", 0), value="x" * 150, allowed=SOURCE_DOMAIN
    )
    feedback = correction(error.under("report"), "ACTION_SCHEMA_INVALID")
    assert feedback["issues"] == [
        {
            "path": ["report", "findings", 0],
            "type": "protocol_violation",
            "message": "m" * 200,
            "value": "x" * 120,
            "allowed": SOURCE_DOMAIN,
        }
    ]
    assert error.path == ("findings", 0)


def test_optional_feedback_fields_and_pydantic_inputs_remain_separate():
    issue = correction(ProtocolViolation("bad", path=("field",)), "ACTION_SCHEMA_INVALID")[
        "issues"
    ][0]
    assert set(issue) == {"path", "type", "message"}
    sentinel = "RAW_INPUT_MUST_NOT_BE_ECHOED"
    with pytest.raises(ValidationError) as caught:
        ActionReason.model_validate(
            {"gap": "test", "evidence_refs": sentinel, "expected_information": "test"}
        )
    feedback = correction(caught.value, "ACTION_SCHEMA_INVALID")
    assert sentinel not in json.dumps(feedback)
    assert all(set(item) == {"path", "type", "message"} for item in feedback["issues"])
