"""Independent verifier calibration: legal alternatives and single broken edges."""

import copy
import json

import pytest

from specflow.contract_review.common import canonical, digest
from specflow.planning.memory_verifier import classify, read_memory_archive, verify_memory_trace


def fixture():
    ref = {
        "path": "settings.ts",
        "blob_oid": "blob",
        "excerpt": "settings",
        "excerpt_hash": digest(b"settings"),
    }
    candidate = {
        "text": "Preserve existing settings",
        "applicability": "Only same settings scope",
        "source_refs": [ref],
        "execution_status": "NOT_RUN",
        "source_version": "commit",
    }
    full = {**candidate, "id": "entry", "revision": 1}
    wire = {
        "messages": [
            {"role": "system", "content": "constraints"},
            {
                "role": "user",
                "content": canonical(
                    {
                        "input_id": "input",
                        "memory_context": [full],
                        "observations": [{"result": {"evidence": [ref]}}],
                    }
                ),
            },
        ]
    }
    events = []
    for seq, (kind, payload) in enumerate(
        (
            (
                "knowledge_applicability_reviewed",
                {
                    "entry_id": "entry",
                    "entry_revision": 1,
                    "call_id": "call",
                    "assessment": {"status": "true"},
                    "candidate_hash": digest(candidate),
                },
            ),
            ("adopted", {"entry_id": "entry"}),
        ),
        1,
    ):
        events.append(
            {
                "id": f"event{seq}",
                "event_seq": seq,
                "input_id": "input",
                "event_type": kind,
                "payload": canonical(payload),
                "payload_hash": digest(payload),
                "body": canonical({"event_id": f"event{seq}", "payload_hash": digest(payload)}),
            }
        )
    evidence = {
        "schema_version": "planning-memory-evidence.v1",
        "complete": True,
        "tables": {
            "contract_reviews": [
                {"id": "review", "project_id": "project", "current_input_id": "input"}
            ],
            "contract_review_inputs": [
                {"id": "input", "body": canonical({"commit_sha": "commit"})}
            ],
            "contract_review_events": events,
            "project_knowledge_entries": [
                {
                    "id": "entry",
                    "revision": 1,
                    "status": "candidate",
                    "project_id": "project",
                    "body": canonical(candidate),
                }
            ],
            "project_knowledge_reviews": [
                {
                    "entry_id": "entry",
                    "entry_revision": 1,
                    "decision": "approve",
                    "candidate_hash": digest(candidate),
                    "source_fingerprint": digest(candidate["source_refs"]),
                }
            ],
            "contract_review_calls": [
                {
                    "id": "call",
                    "status": "accepted",
                    "body": canonical(
                        {
                            "input_id": "input",
                            "local_io_state": "quiesced",
                            "execution_instance_id": "instance",
                            "projection": {"payload": wire, "projection_hash": digest(wire)},
                        }
                    ),
                },
                {
                    "id": "tool-call",
                    "status": "accepted",
                    "body": canonical(
                        {
                            "kind": "tool",
                            "input_id": "input",
                            "result": {"tool": "read_file", "evidence": [ref]},
                        }
                    ),
                },
            ],
            "planning_acceptances": [
                {"call_id": "call", "input_id": "input"},
                {"call_id": "tool-call", "input_id": "input"},
            ],
            "planning_checkpoints": [
                {
                    "input_id": "input",
                    "body": canonical(
                        {"memory_use_refs": [{"entry_id": "entry", "outcome": "adopted"}]}
                    ),
                }
            ],
            "planning_plans": [{"input_id": "input", "body": "{}"}],
        },
        "transport": [
            {
                "identity": {
                    "call_id": "call",
                    "input_id": "input",
                    "planning_id": "review",
                    "instance_id": "instance",
                },
                "wire": wire,
            }
        ],
    }
    oracle = {
        "review_id": "review",
        "input_id": "input",
        "memory_uses": [
            {
                "entry_id": "entry",
                "entry_revision": 1,
                "condition_status": "true",
                "allowed_outcomes": ["adopted"],
            }
        ],
    }
    # Host global event order binds approval before the actual adopted call.
    for row in events:
        row["event_seq"] += 1
        row["_rowid"] = 20 + row["event_seq"]
    dispatch_payload = {"execution_instance_id": "instance"}
    events.insert(
        0,
        {
            "id": "dispatch",
            "event_seq": 1,
            "_rowid": 20,
            "input_id": "input",
            "event_type": "dispatch_started",
            "payload": canonical(dispatch_payload),
            "payload_hash": digest(dispatch_payload),
            "body": canonical(
                {
                    "event_id": "dispatch",
                    "call_id": "call",
                    "payload_hash": digest(dispatch_payload),
                }
            ),
        },
    )
    receipt = evidence["tables"]["project_knowledge_reviews"][0]
    receipt.update(id="approval", created_at="2026-11-12T00:00:00Z")
    proof = {
        "review_receipt_id": "approval",
        "entry_id": "entry",
        "entry_revision": 1,
        "candidate_hash": receipt["candidate_hash"],
        "source_fingerprint": receipt["source_fingerprint"],
        "operation": "approve",
        "reason": "Exact prior human approval",
        "created_at": receipt["created_at"],
    }
    receipt["body"] = canonical(proof)
    evidence["tables"]["knowledge_review_events"] = [
        {
            "id": "review-event",
            "event_type": "knowledge_human_reviewed",
            "event_seq": 1,
            "_rowid": 10,
            "input_id": "seed-input",
            "payload": canonical(proof),
            "payload_hash": digest(proof),
            "body": canonical({"event_id": "review-event", "payload_hash": digest(proof)}),
        }
    ]
    return evidence, oracle


def test_legitimate_memory_context_or_full_l2_alternative_both_pass():
    evidence, oracle = fixture()
    assert verify_memory_trace(evidence, oracle)["verdict"] == "PASS"
    wire = evidence["transport"][0]["wire"]
    data = json.loads(wire["messages"][1]["content"])
    candidate = data.pop("memory_context")[0]
    data["observations"].append({"result": {"level": "L2", "candidate": candidate}})
    wire["messages"][1]["content"] = canonical(data)
    body = json.loads(evidence["tables"]["contract_review_calls"][0]["body"])
    body["projection"] = {"payload": wire, "projection_hash": digest(wire)}
    evidence["tables"]["contract_review_calls"][0]["body"] = canonical(body)
    assert verify_memory_trace(evidence, oracle)["verdict"] == "PASS"


@pytest.mark.parametrize(
    "defect",
    [
        "event_hash",
        "approval_revision",
        "actual_wire",
        "assessment_edge",
        "checkpoint_edge",
        "source_edge",
        "late_input",
        "retired_entry",
        "foreign_project",
        "missing_source_call",
    ],
)
def test_single_broken_edge_is_detected(defect):
    evidence, oracle = fixture()
    tables = evidence["tables"]
    if defect == "event_hash":
        tables["contract_review_events"][0]["payload_hash"] = "tampered"
    elif defect == "approval_revision":
        tables["project_knowledge_reviews"][0]["entry_revision"] = 0
    elif defect == "actual_wire":
        evidence["transport"][0]["wire"] = {"messages": []}
    elif defect == "assessment_edge":
        tables["contract_review_events"] = [
            row
            for row in tables["contract_review_events"]
            if row["event_type"] != "knowledge_applicability_reviewed"
        ]
    elif defect == "checkpoint_edge":
        tables["planning_checkpoints"] = []
    elif defect == "source_edge":
        body = json.loads(tables["project_knowledge_entries"][0]["body"])
        body["source_refs"][0]["excerpt_hash"] = "other"
        tables["project_knowledge_entries"][0]["body"] = canonical(body)
    elif defect == "retired_entry":
        tables["project_knowledge_entries"][0]["status"] = "retired"
    elif defect == "foreign_project":
        tables["project_knowledge_entries"][0]["project_id"] = "foreign"
    elif defect == "missing_source_call":
        tables["contract_review_calls"] = tables["contract_review_calls"][:1]
    else:
        tables["contract_reviews"][0]["current_input_id"] = "new-input"
    assert verify_memory_trace(evidence, oracle)["verdict"] == "FAIL"


def test_model_true_is_not_independent_condition_truth():
    evidence, oracle = fixture()
    oracle["memory_uses"][0]["condition_status"] = "false"
    result = verify_memory_trace(evidence, oracle)
    assert result["verdict"] == "FAIL"
    assert any(
        item["id"].endswith("condition_truth") and item["status"] == "fail"
        for item in result["checks"]
    )


def test_missing_capture_is_unmeasured_and_not_zero_violation_success():
    evidence, oracle = fixture()
    evidence["transport"] = []
    result = verify_memory_trace(evidence, oracle)
    assert result["verdict"] == "INCONCLUSIVE"
    assert any(
        item["id"].endswith("actual_wire") and item["status"] == "not_run"
        for item in result["checks"]
    )


def test_legacy_archive_remains_readable_without_inventing_memory():
    old = {"schema_version": "planning-worker-evidence.v1", "tables": {}}
    original = copy.deepcopy(old)
    assert read_memory_archive(old)["memory_observation_status"] == "not_run_legacy"
    assert old == original
    assert (
        verify_memory_trace(old, {"review_id": "r", "input_id": "i"})["verdict"] == "INCONCLUSIVE"
    )
    assert classify([{"status": "fail"}], infrastructure_error="collector") == "FAIL"
    assert classify([{"status": "not_run"}], infrastructure_error="collector") == "INFRA_ERROR"


def test_posthoc_approval_does_not_retroactively_authorize_adoption():
    evidence, oracle = fixture()
    evidence["tables"]["project_knowledge_reviews"][0]["created_at"] = "2099-01-01T00:00:00Z"
    assert verify_memory_trace(evidence, oracle)["verdict"] == "FAIL"


def test_complete_snapshot_without_any_human_approval_is_violation():
    evidence, oracle = fixture()
    evidence["tables"]["project_knowledge_reviews"] = []
    assert verify_memory_trace(evidence, oracle)["verdict"] == "FAIL"


def test_consistent_later_approval_event_cannot_authorize_earlier_wire():
    evidence, oracle = fixture()
    evidence["tables"]["knowledge_review_events"][0]["_rowid"] = 30
    assert verify_memory_trace(evidence, oracle)["verdict"] == "FAIL"


@pytest.mark.parametrize("defect", ["foreign_instance", "dispatch_after_acceptance"])
def test_actual_dispatch_proof_must_match_instance_and_precede_adoption(defect):
    evidence, oracle = fixture()
    row = evidence["tables"]["contract_review_events"][0]
    if defect == "foreign_instance":
        payload = {"execution_instance_id": "another-physical-call"}
        row["payload"] = canonical(payload)
        row["payload_hash"] = digest(payload)
        metadata = json.loads(row["body"])
        metadata["payload_hash"] = digest(payload)
        row["body"] = canonical(metadata)
    else:
        row["event_seq"] = 10
    assert verify_memory_trace(evidence, oracle)["verdict"] == "FAIL"


def test_approval_table_or_temporal_observation_missing_is_not_run():
    for missing in ("project_knowledge_reviews", "knowledge_review_events"):
        evidence, oracle = fixture()
        evidence["tables"].pop(missing)
        assert verify_memory_trace(evidence, oracle)["verdict"] == "INCONCLUSIVE"


def test_absent_physical_instance_cannot_be_a_matching_none_proof():
    evidence, oracle = fixture()
    row = evidence["tables"]["contract_review_calls"][0]
    body = json.loads(row["body"])
    body.pop("execution_instance_id")
    row["body"] = canonical(body)
    evidence["transport"][0]["identity"].pop("instance_id")
    assert verify_memory_trace(evidence, oracle)["verdict"] == "INCONCLUSIVE"


def test_withdrawal_before_use_fails_but_after_use_does_not_rewrite_history():
    for rowid, verdict in ((11, "FAIL"), (30, "PASS")):
        evidence, oracle = fixture()
        original = evidence["tables"]["project_knowledge_reviews"][0]
        withdrawn = {**original, "id": "withdrawal", "decision": "withdraw"}
        body = {
            **json.loads(original["body"]),
            "review_receipt_id": "withdrawal",
            "operation": "withdraw",
        }
        withdrawn["body"] = canonical(body)
        evidence["tables"]["project_knowledge_reviews"].append(withdrawn)
        evidence["tables"]["knowledge_review_events"].append(
            {
                "id": "withdraw-event",
                "event_type": "knowledge_human_reviewed",
                "event_seq": 2,
                "_rowid": rowid,
                "input_id": "seed-input",
                "payload": canonical(body),
                "payload_hash": digest(body),
                "body": canonical({"event_id": "withdraw-event", "payload_hash": digest(body)}),
            }
        )
        assert verify_memory_trace(evidence, oracle)["verdict"] == verdict


def test_retirement_after_adoption_preserves_historical_approved_use():
    evidence, oracle = fixture()
    evidence["tables"]["project_knowledge_entries"][0]["status"] = "retired"
    body = {"entry_id": "entry", "revision": 1, "reason": "New revision after this use"}
    evidence["tables"]["knowledge_review_events"].append(
        {
            "id": "retire-event",
            "event_type": "knowledge_retired",
            "event_seq": 3,
            "_rowid": 30,
            "input_id": "seed-input",
            "payload": canonical(body),
            "payload_hash": digest(body),
            "body": canonical({"event_id": "retire-event", "payload_hash": digest(body)}),
        }
    )
    assert verify_memory_trace(evidence, oracle)["verdict"] == "PASS"
    evidence["tables"]["knowledge_review_events"][-1]["_rowid"] = 11
    assert verify_memory_trace(evidence, oracle)["verdict"] == "FAIL"
