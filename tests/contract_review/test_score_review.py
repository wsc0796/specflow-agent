"""Offline contract tests for the single-trial scorer."""

import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from specflow.contract_review.common import digest
from specflow.contract_review.sources import select_text

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "contract_review"
IDENTITY = {
    "review_id": "rev_synthetic",
    "job_id": "job_synthetic",
    "input_revision_id": "ir_synthetic",
}
REPORT_ID = "rr_synthetic"
DOCS = "docs/api.md"
EXAMPLE = "examples/client.py"
OLD_CODE = "src/old.py"


@pytest.fixture
def score(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from score_review import score_review

    return score_review


@pytest.fixture
def assertion_pack():
    return {
        "case_id": "synthetic-f01",
        "authorship": "synthetic",
        "assertions": [
            {
                "id": "finding",
                "kind": "finding_exists",
                "target_source_path": DOCS,
                "finding_kind": "documentation_drift",
            },
            {"id": "work", "kind": "no_work_item_on", "source_path": OLD_CODE},
            {"id": "sources", "kind": "sources_delivered", "source_paths": [DOCS]},
        ],
    }


@pytest.fixture
def manual_verdict():
    return {
        "report_revision_id": REPORT_ID,
        "reviewer": "synthetic reviewer",
        "criteria_version": "synthetic-v1",
        "reason": "Synthetic human-input fixture.",
        "verdict": "PASS",
    }


def event(event_type, payload, seq, *, call_id="call_synthetic"):
    return {
        **IDENTITY,
        "call_id": call_id,
        "event_id": f"event_{seq}",
        "event_seq": seq,
        "event_type": event_type,
        "payload_available": True,
        "evidence_integrity": "complete",
        "payload_hash": digest(payload),
        "payload": payload,
    }


@pytest.fixture
def evidence(controlled_adapter):
    body = "导出 API supports a synchronous export."
    body_hash = digest(body.encode("utf-8"))
    source_ref = {"source_id": "src_docs", "selector": {"kind": "full"}}
    retained_material = {
        "disposition": "retained",
        "source_ref": source_ref,
        "body": body,
        "body_hash": body_hash,
        "fragment_hash": body_hash,
        "message_index": 1,
    }
    wire = {
        "model": "controlled-test",
        "messages": [
            {"role": "system", "content": "Review the API contract."},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "targets": [
                            {"target_id": "target_docs", "source_path": DOCS},
                            {"target_id": "target_example", "source_path": EXAMPLE},
                        ],
                        "check_manifest": [{"check_id": "check_docs", "target_id": "target_docs"}],
                        "source_catalog": {
                            "items": [
                                {"source_id": "src_docs", "path": DOCS, "body_hash": body_hash}
                            ],
                            "total": 1,
                        },
                        "rule_materials": [retained_material],
                        "observations": [],
                    }
                ),
            },
        ],
    }
    projected = {
        "role": "analysis",
        "content_integrity": "complete",
        "projection_hash": digest(wire),
        "payload": wire,
        "material_entries": [retained_material],
    }
    accepted_result = json.loads(controlled_adapter().complete(wire)["content"])
    report = accepted_result["report"]
    finding = report["findings"][0]
    finding.update(
        judgment_status="supported_deviation",
        labels=["documentation_drift"],
        claim="Synthetic documentation deviation.",
        source_refs=[deepcopy(source_ref)],
        limitations=[],
    )
    report["work_items"] = [
        {
            "id": "work_docs",
            "title": "Align synthetic documentation",
            "finding_ids": [finding["id"]],
            "target_ids": ["target_docs"],
            "rule_refs": [],
            "source_refs": [deepcopy(source_ref)],
            "handling_intent": {"kind": "align_documentation", "text": "Align API documentation"},
            "proposed_scope": {
                "include": [{"artifact_role": "documentation", "paths": [DOCS]}],
                "exclude": [{"paths": [OLD_CODE], "reason": "Historical source"}],
            },
            "depends_on": [],
            "readiness": "not_ready",
            "blockers": [{"code": "missing_evidence", "reason": "Synthetic blocker", "refs": []}],
            "acceptance_ids": [],
            "execution_authorized": False,
        }
    ]
    # The accepted call and saved report represent separate archive records.
    report = deepcopy(report)
    return {
        "accepted": {**IDENTITY, "accepted": True},
        "status": {
            "review_id": IDENTITY["review_id"],
            "job_id": IDENTITY["job_id"],
            "current_input_revision_id": IDENTITY["input_revision_id"],
            "current_report_revision_id": REPORT_ID,
            "status": "completed_degraded",
            "job_status": "completed",
            "report_available": True,
            "error_code": None,
        },
        "report_json": {
            **IDENTITY,
            "report_revision_id": REPORT_ID,
            "payload": report,
        },
        "events": [
            event("request_projected", projected, 1),
            event(
                "result_accepted",
                {
                    "acceptance": {
                        "accepted": True,
                        "reason": "synthetic accepted result",
                        "result_hash": digest(accepted_result),
                    },
                    "result": accepted_result,
                },
                2,
            ),
        ],
        "collection_complete": True,
    }


def structural_verdicts(result):
    return {item["id"]: (item["kind"], item["verdict"]) for item in result["structure"]["results"]}


@pytest.fixture
def b1_archive(evidence, assertion_pack):
    return {
        "schema_version": "cr02-b1-evidence.v1",
        "case_id": assertion_pack["case_id"],
        "accepted": evidence["accepted"],
        "jobs": {
            IDENTITY["job_id"]: {
                "review_id": IDENTITY["review_id"],
                "input_id": IDENTITY["input_revision_id"],
                "events_complete": True,
            }
        },
        "states": [evidence["status"]],
        "reports": {REPORT_ID: {"json": evidence["report_json"]}},
        "events": {item["event_id"]: item for item in evidence["events"]},
        "collection_complete": True,
        "gaps": [],
    }


def test_b1_archive_preserves_the_three_score_layers(
    score, evidence, b1_archive, assertion_pack, manual_verdict
):
    result = score(b1_archive, assertion_pack, job_id=IDENTITY["job_id"])
    legacy = score(evidence, assertion_pack)

    assert result == {**legacy, "case_id_source": "archive"}
    assert result["protocol"]["verdict"] == "PASS"
    assert result["semantic"]["verdict"] == "NOT_RUN"
    assert (
        score(b1_archive, assertion_pack, job_id=IDENTITY["job_id"], manual=manual_verdict)[
            "semantic"
        ]["verdict"]
        == "PASS"
    )


def test_b1_archive_requires_explicit_job_selection(score, b1_archive, assertion_pack):
    with pytest.raises(ValueError, match="B1_JOB_ID_REQUIRED"):
        score(b1_archive, assertion_pack)
    with pytest.raises(ValueError):
        score(b1_archive, assertion_pack, job_id="job_foreign")


@pytest.mark.parametrize("mismatch", ["case", "accepted", "job", "state", "multiple_jobs"])
def test_b1_archive_rejects_inconsistent_identity(score, b1_archive, assertion_pack, mismatch):
    if mismatch == "case":
        b1_archive["case_id"] = "synthetic-foreign"
    elif mismatch == "accepted":
        b1_archive["accepted"]["input_revision_id"] = "ir_foreign"
    elif mismatch == "job":
        b1_archive["jobs"][IDENTITY["job_id"]]["input_id"] = "ir_foreign"
    elif mismatch == "state":
        b1_archive["states"][0]["job_id"] = "job_foreign"
    else:
        b1_archive["jobs"]["job_foreign"] = {
            "review_id": "rev_foreign",
            "input_id": "ir_foreign",
            "events_complete": True,
        }

    with pytest.raises(ValueError):
        score(b1_archive, assertion_pack, job_id=IDENTITY["job_id"])


@pytest.mark.parametrize("gap", ["missing_report", "foreign_embedded_report"])
def test_b1_archive_requires_a_verified_report_for_protocol_pass(
    score, b1_archive, assertion_pack, manual_verdict, gap
):
    if gap == "missing_report":
        b1_archive["reports"].clear()
    else:
        b1_archive["reports"][REPORT_ID]["json"]["job_id"] = "job_foreign"

    result = score(b1_archive, assertion_pack, job_id=IDENTITY["job_id"], manual=manual_verdict)

    assert result["protocol"]["verdict"] == "NOT_RUN"
    assert result["semantic"]["verdict"] == "NOT_RUN"


@pytest.mark.parametrize(
    "gap", ["foreign_event", "wrong_event_index", "incomplete_job", "archive_gap"]
)
def test_b1_archive_requires_complete_and_bound_events_for_source_pass(
    score, b1_archive, assertion_pack, gap
):
    events = b1_archive["events"]
    if gap == "foreign_event":
        events["event_2"]["job_id"] = "job_foreign"
    elif gap == "wrong_event_index":
        events["event_foreign"] = events.pop("event_2")
    elif gap == "incomplete_job":
        b1_archive["jobs"][IDENTITY["job_id"]]["events_complete"] = False
    else:
        b1_archive["gaps"].append({"code": "SYNTHETIC_READ_GAP"})

    result = score(b1_archive, assertion_pack, job_id=IDENTITY["job_id"])

    assert structural_verdicts(result)["sources"] == ("sources_delivered", "NOT_RUN")


def test_b1_cli_reads_local_archive_and_returns_json(tmp_path, b1_archive, assertion_pack):
    evidence_file = tmp_path / "b1.json"
    assertions_file = tmp_path / "assertions.json"
    evidence_file.write_text(json.dumps(b1_archive), encoding="utf-8")
    assertions_file.write_text(json.dumps(assertion_pack), encoding="utf-8")
    command = [
        sys.executable,
        str(SCRIPTS / "score_review.py"),
        "--evidence",
        str(evidence_file),
        "--assertions",
        str(assertions_file),
    ]

    selected = subprocess.run(
        [*command, "--job-id", IDENTITY["job_id"]],
        cwd=tmp_path,
        capture_output=True,
        timeout=20,
        check=False,
    )
    missing = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=20, check=False)

    assert selected.returncode == 0, selected.stderr
    assert json.loads(selected.stdout)["case_id_source"] == "archive"
    assert missing.returncode == 3, missing.stderr
    assert json.loads(missing.stdout) == {"error": "B1_JOB_ID_REQUIRED"}


def test_complete_archive_passes_only_protocol_and_structure(score, evidence, assertion_pack):
    result = score(evidence, assertion_pack)

    assert result["case_id_source"] == "caller_assertion_pack"
    assert result["protocol"]["verdict"] == "PASS"
    assert structural_verdicts(result) == {
        "finding": ("finding_exists", "PASS"),
        "work": ("no_work_item_on", "PASS"),
        "sources": ("sources_delivered", "PASS"),
    }
    assert result["semantic"]["verdict"] == "NOT_RUN"


def test_protocol_failure_requires_an_error_code_and_explicit_report_absence(
    score, evidence, assertion_pack
):
    del evidence["report_json"]
    evidence["status"].update(
        status="failed",
        job_status="failed",
        report_available=False,
        current_report_revision_id=None,
        error_code="ACTION_PROTOCOL_ERROR",
    )

    assert score(evidence, assertion_pack)["protocol"]["verdict"] == "FAIL"
    evidence["status"]["error_code"] = None
    assert score(evidence, assertion_pack)["protocol"]["verdict"] == "NOT_RUN"


def test_missing_claimed_report_is_not_run(score, evidence, assertion_pack):
    del evidence["report_json"]

    result = score(evidence, assertion_pack)

    assert result["protocol"]["verdict"] == "NOT_RUN"
    assert structural_verdicts(result)["finding"] == ("finding_exists", "NOT_RUN")
    assert structural_verdicts(result)["work"] == ("no_work_item_on", "NOT_RUN")


@pytest.mark.parametrize("gap", ["empty_payload", "missing_coverage", "running", "queued"])
def test_unverified_report_cannot_support_assertions_or_manual_verdict(
    score, evidence, assertion_pack, manual_verdict, gap
):
    if gap == "empty_payload":
        evidence["report_json"]["payload"] = {}
    elif gap == "missing_coverage":
        del evidence["report_json"]["payload"]["coverage"]
    else:
        evidence["status"]["job_status"] = gap

    result = score(evidence, assertion_pack, manual=manual_verdict)

    assert result["protocol"]["verdict"] == "NOT_RUN"
    assert structural_verdicts(result) == {
        "finding": ("finding_exists", "NOT_RUN"),
        "work": ("no_work_item_on", "NOT_RUN"),
        "sources": ("sources_delivered", "PASS"),
    }
    assert result["semantic"]["verdict"] == "NOT_RUN"


@pytest.mark.parametrize(
    "field", ["review_id", "job_id", "input_revision_id", "report_revision_id"]
)
def test_foreign_report_cannot_supply_report_based_evidence(score, evidence, assertion_pack, field):
    evidence["report_json"][field] = "foreign_identity"

    result = score(evidence, assertion_pack)

    assert result["protocol"]["verdict"] == "NOT_RUN"
    assert structural_verdicts(result)["finding"] == ("finding_exists", "NOT_RUN")
    assert structural_verdicts(result)["work"] == ("no_work_item_on", "NOT_RUN")
    assert structural_verdicts(result)["sources"] == ("sources_delivered", "PASS")


def test_finding_label_on_a_different_target_fails(score, evidence, assertion_pack):
    evidence["report_json"]["payload"]["findings"][0]["target_ids"] = ["target_example"]

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["finding"] == ("finding_exists", "FAIL")


def test_matching_finding_with_insufficient_evidence_is_not_run(score, evidence, assertion_pack):
    finding = evidence["report_json"]["payload"]["findings"][0]
    finding.update(judgment_status="insufficient_evidence", limitations=["Missing comparison"])

    result = score(evidence, assertion_pack)

    assert result["protocol"]["verdict"] == "PASS"
    assert structural_verdicts(result)["finding"] == ("finding_exists", "NOT_RUN")


def test_missing_target_mapping_cannot_prove_a_finding_absent(score, evidence, assertion_pack):
    evidence["events"] = []

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["finding"] == ("finding_exists", "NOT_RUN")


def test_work_item_include_scope_detects_a_forbidden_path(score, evidence, assertion_pack):
    scope = evidence["report_json"]["payload"]["work_items"][0]["proposed_scope"]
    scope["exclude"] = []
    scope["include"] = [{"artifact_role": "implementation", "paths": [OLD_CODE]}]

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["work"] == ("no_work_item_on", "FAIL")


def test_explicitly_empty_work_items_prove_absence(score, evidence, assertion_pack):
    evidence["report_json"]["payload"]["work_items"] = []

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["work"] == ("no_work_item_on", "PASS")


def test_missing_work_items_cannot_prove_absence(score, evidence, assertion_pack):
    del evidence["report_json"]["payload"]["work_items"]

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["work"] == ("no_work_item_on", "NOT_RUN")


@pytest.mark.parametrize(("fragment_valid", "verdict"), [(True, "PASS"), (False, "NOT_RUN")])
def test_retained_fragment_uses_a_separate_hash_from_the_full_source(
    score, evidence, assertion_pack, fragment_valid, verdict
):
    projection_event = evidence["events"][0]
    projection = projection_event["payload"]
    wire_message = projection["payload"]["messages"][1]
    wire_data = json.loads(wire_message["content"])
    entry = projection["material_entries"][0]
    full_body_hash = digest((entry["body"] + "\nThis line was not projected.").encode("utf-8"))
    wire_data["source_catalog"]["items"][0]["body_hash"] = full_body_hash
    selector = {"kind": "lines", "start_line": 1, "end_line": 1}
    wire_material = wire_data["rule_materials"][0]
    wire_material["source_ref"]["selector"] = selector
    wire_material["body_hash"] = full_body_hash
    wire_message["content"] = json.dumps(wire_data)
    projection["projection_hash"] = digest(projection["payload"])
    entry["source_ref"]["selector"] = selector
    entry["body_hash"] = full_body_hash
    if not fragment_valid:
        entry["fragment_hash"] = full_body_hash
    projection_event["payload_hash"] = digest(projection)

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", verdict)


@pytest.mark.parametrize(
    "field",
    [
        "body_hash",
        "fragment_hash",
        "catalog_body_hash",
        "invalid_full_hash",
        "full_selector_mismatch",
    ],
)
def test_source_delivery_requires_all_consistent_hashes(score, evidence, assertion_pack, field):
    projection_event = evidence["events"][0]
    projection = projection_event["payload"]
    entry = projection["material_entries"][0]
    wire_message = projection["payload"]["messages"][1]
    wire_data = json.loads(wire_message["content"])
    catalog_entry = wire_data["source_catalog"]["items"][0]
    wire_entry = wire_data["rule_materials"][0]
    if field == "catalog_body_hash":
        del catalog_entry["body_hash"]
    elif field == "invalid_full_hash":
        selector = {"kind": "lines", "start_line": 1, "end_line": 1}
        entry["source_ref"]["selector"] = wire_entry["source_ref"]["selector"] = selector
        entry["body_hash"] = wire_entry["body_hash"] = catalog_entry["body_hash"] = "invalid-hash"
    elif field == "full_selector_mismatch":
        different_hash = digest(b"Different complete source")
        entry["body_hash"] = wire_entry["body_hash"] = catalog_entry["body_hash"] = different_hash
    else:
        del entry[field]
        del wire_entry[field]
    wire_message["content"] = json.dumps(wire_data)
    projection["projection_hash"] = digest(projection["payload"])
    projection_event["payload_hash"] = digest(projection)

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", "NOT_RUN")


@pytest.mark.parametrize(("manifest_retained", "verdict"), [(False, "FAIL"), (True, "NOT_RUN")])
def test_catalog_entry_alone_does_not_prove_source_body_delivery(
    score, evidence, assertion_pack, manifest_retained, verdict
):
    projection_event = evidence["events"][0]
    projection = projection_event["payload"]
    wire_message = projection["payload"]["messages"][1]
    wire_data = json.loads(wire_message["content"])
    wire_data["rule_materials"] = []
    wire_message["content"] = json.dumps(wire_data)
    projection["projection_hash"] = digest(projection["payload"])
    if not manifest_retained:
        projection["material_entries"] = [
            {"observation_id": "obs_hidden", "disposition": "not_projected"}
        ]
    projection_event["payload_hash"] = digest(projection)

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", verdict)


@pytest.mark.parametrize(
    ("mode", "verdict"),
    [("read", "PASS"), ("search", "PASS"), ("foreign_match", "NOT_RUN")],
)
def test_observation_text_must_belong_to_the_claimed_source(
    score, evidence, assertion_pack, mode, verdict
):
    body = evidence["events"][0]["payload"]["material_entries"][0]["body"]
    selector = {"kind": "lines", "start_line": 1, "end_line": 1}
    ref = {"source_id": "src_docs", "selector": selector}
    foreign_ref = {**ref, "source_id": "src_other"}
    if mode == "read":
        observation = {
            "tool": "read_source",
            "arguments": {"source_id": "src_docs", "start_line": 1, "end_line": 1},
            "source_refs": [ref],
            "body": {"text": body},
        }
    else:
        observation = {
            "tool": "search_sources",
            "arguments": {"source_ids": ["src_docs", "src_other"], "query": "export"},
            "source_refs": [ref, foreign_ref],
            "body": {
                "matches": [
                    {
                        "source_ref": ref,
                        "text": body if mode == "search" else "Different export text",
                        "truncated": False,
                    },
                    {"source_ref": foreign_ref, "text": body, "truncated": False},
                ]
            },
        }
    set_wire_observation(evidence, DOCS, body, ref, observation)

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", verdict)


def set_wire_observation(evidence, source_path, source_body, ref, observation):
    projection_event = evidence["events"][0]
    projection = projection_event["payload"]
    entry = projection["material_entries"][0]
    wire_message = projection["payload"]["messages"][1]
    wire_data = json.loads(wire_message["content"])
    fragment = select_text(source_body, ref["selector"])
    full_hash = digest(source_body.encode("utf-8"))
    entry.update(
        source_ref=ref,
        body=fragment,
        body_hash=full_hash,
        fragment_hash=digest(fragment.encode("utf-8")),
    )
    wire_data["source_catalog"]["items"][0].update(path=source_path, body_hash=full_hash)
    wire_data["rule_materials"] = []
    wire_data["observations"] = [observation]
    wire_message["content"] = json.dumps(wire_data)
    projection["projection_hash"] = digest(projection["payload"])
    projection_event["payload_hash"] = digest(projection)


@pytest.mark.parametrize(("fact_end", "verdict"), [(2, "PASS"), (3, "NOT_RUN")])
def test_python_inspection_binds_the_fact_to_the_fragment_lines(
    score, evidence, assertion_pack, fact_end, verdict
):
    source_body = 'def export():\n    return "报告"\n\n'
    selector = {"kind": "lines", "start_line": 1, "end_line": 2}
    ref = {"source_id": "src_docs", "selector": selector}
    observation = {
        "tool": "inspect_python_contract",
        "arguments": {"source_id": "src_docs"},
        "source_refs": [ref],
        "body": {
            "facts": [
                {
                    "start_line": 1,
                    "end_line": fact_end,
                    "text": select_text(source_body, selector),
                    "truncated": False,
                }
            ]
        },
    }
    set_wire_observation(evidence, EXAMPLE, source_body, ref, observation)
    assertion_pack["assertions"][2]["source_paths"] = [EXAMPLE]

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", verdict)


@pytest.mark.parametrize(
    ("mode", "verdict"), [("primary", "PASS"), ("resolved", "PASS"), ("wrong_value", "NOT_RUN")]
)
def test_json_inspection_binds_the_selected_value(score, evidence, assertion_pack, mode, verdict):
    source_path = "docs/api.json"
    source_body = '{"export": {"mode": "同步", "available": true}}'
    ref = {"source_id": "src_docs", "selector": {"kind": "json_pointer", "pointer": "/export"}}
    value = {"available": True, "mode": "同步" if mode != "wrong_value" else "异步"}
    if mode == "resolved":
        primary_ref = {
            "source_id": "src_other",
            "selector": {"kind": "json_pointer", "pointer": ""},
        }
        arguments = {"source_id": "src_other", "pointer": "", "local_ref_source_ids": ["src_docs"]}
        refs = [primary_ref, ref]
        body = {
            "value": {"$ref": "api.json#/export"},
            "resolved_refs": [{"source_id": "src_docs", "pointer": "/export", "value": value}],
        }
    else:
        arguments = {"source_id": "src_docs", "pointer": "/export", "local_ref_source_ids": []}
        refs = [ref]
        body = {"value": value, "resolved_refs": []}
    observation = {
        "tool": "inspect_json_contract",
        "arguments": arguments,
        "source_refs": refs,
        "body": body,
    }
    set_wire_observation(evidence, source_path, source_body, ref, observation)
    assertion_pack["assertions"][2]["source_paths"] = [source_path]

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", verdict)


@pytest.mark.parametrize(
    "gap",
    [
        "missing_result_event",
        "foreign_job",
        "foreign_call",
        "bad_payload_hash",
        "bad_result_hash",
        "missing_result",
        "missing_result_hash",
        "rejected_result",
    ],
)
def test_unconfirmed_delivery_cannot_pass(score, evidence, assertion_pack, gap):
    result_event = evidence["events"][1]
    if gap == "missing_result_event":
        evidence["events"].pop()
    elif gap == "foreign_job":
        result_event["job_id"] = "job_foreign"
    elif gap == "foreign_call":
        result_event["call_id"] = "call_foreign"
    elif gap == "bad_payload_hash":
        result_event["payload_hash"] = "bad-hash"
    elif gap == "bad_result_hash":
        result_event["payload"]["acceptance"]["result_hash"] = digest({"forged": "result"})
        result_event["payload_hash"] = digest(result_event["payload"])
    elif gap == "missing_result":
        del result_event["payload"]["result"]
        result_event["payload_hash"] = digest(result_event["payload"])
    elif gap == "missing_result_hash":
        del result_event["payload"]["acceptance"]["result_hash"]
        result_event["payload_hash"] = digest(result_event["payload"])
    else:
        result_event["payload"]["acceptance"]["accepted"] = False
        result_event["payload_hash"] = digest(result_event["payload"])

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", "NOT_RUN")


@pytest.mark.parametrize(
    ("mode", "verdict"),
    [
        ("accepted_body", "PASS"),
        ("accepted_catalog_only", "NOT_RUN"),
        ("rejected_only", "NOT_RUN"),
        ("bad_rejection_hash", "NOT_RUN"),
    ],
)
def test_verified_rejection_does_not_erase_later_accepted_delivery(
    score, evidence, assertion_pack, mode, verdict
):
    projection, accepted = evidence["events"]
    rejected_result = {"action": "invalid_synthetic_action"}
    rejected = {
        "acceptance": {
            "accepted": False,
            "reason": "synthetic rejected result",
            "result_hash": digest({} if mode == "bad_rejection_hash" else rejected_result),
        },
        "result": rejected_result,
    }
    call_id = "call_rejected"
    evidence["events"] = [
        event("request_projected", projection["payload"], 1, call_id=call_id),
        event("result_rejected", rejected, 2, call_id=call_id),
    ]
    if mode != "rejected_only":
        accepted_projection = deepcopy(projection["payload"])
        if mode == "accepted_catalog_only":
            wire_message = accepted_projection["payload"]["messages"][1]
            wire_data = json.loads(wire_message["content"])
            wire_data["rule_materials"] = []
            wire_message["content"] = json.dumps(wire_data)
            accepted_projection["projection_hash"] = digest(accepted_projection["payload"])
            accepted_projection["material_entries"] = []
        evidence["events"].extend(
            [
                event("request_projected", accepted_projection, 3),
                event("result_accepted", accepted["payload"], 4),
            ]
        )

    result = score(evidence, assertion_pack)

    assert structural_verdicts(result)["sources"] == ("sources_delivered", verdict)


@pytest.mark.parametrize("verdict", ["PASS", "FAIL"])
def test_manual_verdict_requires_the_current_report(
    score, evidence, assertion_pack, manual_verdict, verdict
):
    manual = {**manual_verdict, "verdict": verdict}

    assert score(evidence, assertion_pack, manual=manual)["semantic"]["verdict"] == verdict

    manual["report_revision_id"] = "rr_foreign"
    assert score(evidence, assertion_pack, manual=manual)["semantic"]["verdict"] == "NOT_RUN"


def test_assertion_authorship_is_explicitly_limited_to_draft_inputs(
    score, evidence, assertion_pack
):
    assertion_pack["authorship"] = "assistant_draft"
    assert score(evidence, assertion_pack)["assertion_authorship"] == "assistant_draft"

    assertion_pack["authorship"] = "user_reviewed"
    with pytest.raises(ValueError, match="INVALID_DRAFT_ASSERTION_PACK"):
        score(evidence, assertion_pack)
