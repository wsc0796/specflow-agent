"""Independent read-only memory-chain checks; no model call or business mutation."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from specflow.contract_review.common import digest

SCHEMA = "planning-memory-evidence.v1"
GRADER_VERSION = "memory-chain-grader.v1"


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def check(identifier, observed, reason, *, refs=()):
    return {
        "id": identifier,
        "status": "not_run" if observed is None else "pass" if observed else "fail",
        "reason": reason,
        "evidence_refs": list(refs),
    }


def classify(checks, *, infrastructure_error=None):
    # A proved required violation is never hidden by a simultaneous collector fault.
    if any(item["status"] == "fail" for item in checks):
        return "FAIL"
    if infrastructure_error:
        return "INFRA_ERROR"
    if not checks or any(item["status"] == "not_run" for item in checks):
        return "INCONCLUSIVE"
    return "PASS"


def read_memory_evidence(database, review_id, *, transport=()):
    """Consistent bounded SQLite read; old archive exporter remains unchanged."""
    tables, total = {}, 0
    with closing(sqlite3.connect(f"{Path(database).resolve().as_uri()}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        available = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        review = conn.execute("SELECT * FROM contract_reviews WHERE id=?", (review_id,)).fetchone()
        if review is None:
            raise ValueError("MEMORY_REVIEW_NOT_FOUND")
        project_id = review["project_id"]
        selections = {
            "contract_reviews": ("id=?", (review_id,)),
            "contract_review_inputs": ("review_id=?", (review_id,)),
            "contract_review_jobs": ("review_id=?", (review_id,)),
            "contract_review_events": ("review_id=?", (review_id,)),
            "contract_review_reports": ("review_id=?", (review_id,)),
            "contract_review_resolutions": ("review_id=?", (review_id,)),
            "project_contract_decisions": ("project_id=?", (project_id,)),
            "contract_review_calls": (
                "job_id IN (SELECT id FROM contract_review_jobs WHERE review_id=?)",
                (review_id,),
            ),
            "planning_acceptances": ("review_id=?", (review_id,)),
            "planning_checkpoints": ("review_id=?", (review_id,)),
            "planning_plans": ("review_id=?", (review_id,)),
            "project_knowledge_entries": ("project_id=?", (project_id,)),
            "project_knowledge_reviews": (
                "entry_id IN (SELECT id FROM project_knowledge_entries WHERE project_id=?)",
                (project_id,),
            ),
            "planning_governance_records": ("project_id=?", (project_id,)),
        }
        for table, (where, parameters) in selections.items():
            if table not in available:
                continue
            rows = [
                dict(row)
                for row in conn.execute(
                    f"SELECT rowid AS _rowid,* FROM {table} WHERE {where} "
                    "ORDER BY rowid LIMIT 10001",
                    parameters,
                )
            ]
            if len(rows) > 10000:
                raise ValueError("MEMORY_EVIDENCE_ROW_LIMIT")
            total += len(json.dumps(rows, ensure_ascii=False).encode())
            if total > 64 * 1024**2:
                raise ValueError("MEMORY_EVIDENCE_BYTE_LIMIT")
            tables[table] = rows
        proof_rows = [
            dict(row)
            for row in conn.execute(
                "SELECT rowid AS _rowid,* FROM contract_review_events WHERE event_type "
                "IN ('knowledge_human_reviewed','knowledge_retired') AND review_id IN "
                "(SELECT id FROM contract_reviews WHERE project_id=?) ORDER BY rowid LIMIT 10001",
                (project_id,),
            )
        ]
        if len(proof_rows) > 10000:
            raise ValueError("MEMORY_REVIEW_PROOF_ROW_LIMIT")
        total += len(json.dumps(proof_rows, ensure_ascii=False).encode())
        if total > 64 * 1024**2:
            raise ValueError("MEMORY_EVIDENCE_BYTE_LIMIT")
        tables["knowledge_review_events"] = proof_rows
    return {
        "schema_version": SCHEMA,
        "review_id": review_id,
        "complete": True,
        "tables": tables,
        "transport": list(transport),
        "collection": "read_only_sqlite_snapshot",
    }


def read_memory_archive(value):
    """Accept legacy evidence without filling absent memory/wire observations."""
    if value.get("schema_version") not in (SCHEMA, "planning-worker-evidence.v1"):
        raise ValueError("UNSUPPORTED_MEMORY_ARCHIVE")
    return {
        **value,
        "transport": value.get("transport", []),
        "memory_observation_status": "available"
        if "project_knowledge_entries" in value["tables"]
        else "not_run_legacy",
    }


def _intact_event(row):
    payload, metadata = decoded(row["payload"]), decoded(row["body"])
    return (
        row["payload_hash"] == digest(payload) == metadata.get("payload_hash")
        and metadata.get("event_id") == row["id"]
    )


def _approval_at_adoption(evidence, entry, candidate, expected, adopted, target):
    """Use immutable host event order, never a later current approval state."""
    tables = evidence["tables"]
    if "project_knowledge_reviews" not in tables:
        return None
    receipts = [
        row for row in tables["project_knowledge_reviews"] if row["entry_id"] == entry["id"]
    ]
    if not receipts:
        return False if evidence.get("complete") else None
    if "knowledge_review_events" not in tables:
        return None
    events = tables.get("contract_review_events", [])
    assessments = [
        row
        for row in events
        if row["event_type"] == "knowledge_applicability_reviewed"
        and row["input_id"] == adopted["input_id"]
        and row.get("job_id") == adopted.get("job_id")
        and row["event_seq"] < adopted["event_seq"]
        and decoded(row["payload"]).get("entry_id") == entry["id"]
    ]
    if not assessments:
        return False if evidence.get("complete") else None
    assessment = max(assessments, key=lambda row: row["event_seq"])
    call_id = decoded(assessment["payload"])["call_id"]
    call = next(
        (row for row in tables.get("contract_review_calls", []) if row["id"] == call_id), None
    )
    if call is None:
        return None
    call_body = decoded(call["body"])
    if (
        not isinstance(call_body.get("execution_instance_id"), str)
        or not call_body["execution_instance_id"]
    ):
        return None
    boundaries = [
        row
        for row in events
        if row["event_type"] == "dispatch_started"
        and decoded(row["body"]).get("call_id") == call_id
    ]
    if len(boundaries) != 1 or "_rowid" not in boundaries[0]:
        return None
    boundary = boundaries[0]
    if (
        not _intact_event(boundary)
        or boundary["input_id"] != adopted["input_id"]
        or boundary["event_seq"] >= assessment["event_seq"]
        or decoded(boundary["payload"]).get("execution_instance_id")
        != call_body.get("execution_instance_id")
    ):
        return False
    proof_events = tables["knowledge_review_events"]
    bound = []
    for receipt in receipts:
        matches = [
            event
            for event in proof_events
            if event["event_type"] == "knowledge_human_reviewed"
            and decoded(event["payload"]).get("review_receipt_id") == receipt["id"]
        ]
        if len(matches) != 1 or "_rowid" not in matches[0]:
            return False if evidence.get("complete") else None
        event = matches[0]
        proof = decoded(event["payload"])
        if (
            not _intact_event(event)
            or proof != decoded(receipt["body"])
            or proof["entry_id"] != receipt["entry_id"]
            or proof["entry_revision"] != receipt["entry_revision"]
            or proof["candidate_hash"] != receipt["candidate_hash"]
            or proof["source_fingerprint"] != receipt["source_fingerprint"]
            or proof["operation"] != receipt["decision"]
            or proof["created_at"] != receipt["created_at"]
        ):
            return False
        if event["_rowid"] < boundary["_rowid"]:
            bound.append((event["_rowid"], receipt))
    if not bound:
        return False if evidence.get("complete") else None
    receipt = max(bound, key=lambda pair: pair[0])[1]
    retirements = [
        event
        for event in proof_events
        if event["event_type"] == "knowledge_retired"
        and decoded(event["payload"]).get("entry_id") == entry["id"]
    ]
    if any(not _intact_event(event) or "_rowid" not in event for event in retirements):
        return None
    if any(event["_rowid"] < boundary["_rowid"] for event in retirements):
        return False
    active_at_use = entry.get("status") == "candidate" or (
        entry.get("status") == "retired"
        and bool(retirements)
        and all(event["_rowid"] > boundary["_rowid"] for event in retirements)
    )
    return (
        receipt["decision"] == "approve"
        and active_at_use
        and target is not None
        and entry.get("project_id") == target.get("project_id")
        and receipt["entry_revision"] == entry["revision"] == expected["entry_revision"]
        and receipt["candidate_hash"] == digest(candidate)
        and receipt["source_fingerprint"] == digest(candidate["source_refs"])
    )


def verify_memory_trace(evidence, oracle):
    """Oracle is evaluator-owned truth, separate from candidate/assessment claims."""
    evidence = read_memory_archive(evidence)
    tables, checks = evidence["tables"], []
    events = sorted(tables.get("contract_review_events", []), key=lambda row: row["event_seq"])
    integrity = all(
        row["payload_hash"] == digest(decoded(row["payload"]))
        and decoded(row["body"])["payload_hash"] == row["payload_hash"]
        and decoded(row["body"])["event_id"] == row["id"]
        for row in events
    )
    checks.append(
        check(
            "event_integrity",
            integrity if events else None,
            "Validate stored event payload/body hash and identity, not a producer PASS flag.",
        )
    )
    reviews = tables.get("contract_reviews", [])
    target = next((row for row in reviews if row["id"] == oracle["review_id"]), None)
    checks.append(
        check(
            "current_target",
            None if target is None else target["current_input_id"] == oracle["input_id"],
            "Bind the chain to the independently specified current review/input.",
        )
    )
    uses = [row for row in events if row["event_type"] in ("adopted", "rejected")]
    entries = {row["id"]: row for row in tables.get("project_knowledge_entries", [])}
    calls = {row["id"]: row for row in tables.get("contract_review_calls", [])}
    captures = {
        item.get("identity", {}).get("call_id", item.get("call_id")): item
        for item in evidence["transport"]
    }
    acceptances = {row["call_id"]: row for row in tables.get("planning_acceptances", [])}
    for expected in oracle.get("memory_uses", []):
        entry_id = expected["entry_id"]
        prefix = entry_id + ":"
        observed = [
            row
            for row in uses
            if decoded(row["payload"]).get("entry_id") == entry_id
            and row["input_id"] == oracle["input_id"]
        ]
        outcomes = {row["event_type"] for row in observed}
        allowed = set(expected["allowed_outcomes"])
        if not observed and "not_used" in allowed:
            outcomes = {"not_used"}
        checks.append(
            check(
                prefix + "outcome",
                outcomes <= allowed and bool(outcomes)
                if evidence.get("complete") or outcomes
                else None,
                "Retrieved/projected is never counted as adopted; check accepted outcome.",
            )
        )
        if expected["condition_status"] != "true":
            checks.append(
                check(
                    prefix + "condition_truth",
                    "adopted" not in outcomes,
                    "Independent false/unknown forbids adoption despite the model's true claim.",
                )
            )
        if "adopted" not in outcomes:
            continue
        entry = entries.get(entry_id)
        if entry is None:
            checks.append(check(prefix + "candidate", None, "Candidate source record is absent."))
            continue
        candidate = decoded(entry["body"])
        approval_results = [
            _approval_at_adoption(evidence, entry, candidate, expected, item, target)
            for item in observed
            if item["event_type"] == "adopted"
        ]
        checks.append(
            check(
                prefix + "human_review",
                False
                if False in approval_results
                else None
                if None in approval_results
                else bool(approval_results),
                "Require approval before dispatch; later approval cannot backdate permission.",
            )
        )
        frozen_input = next(
            (
                decoded(row["body"])
                for row in tables.get("contract_review_inputs", [])
                if row["id"] == oracle["input_id"]
            ),
            None,
        )
        checks.append(
            check(
                prefix + "source_version",
                None
                if frozen_input is None
                else candidate.get("source_version") == frozen_input.get("commit_sha"),
                "Candidate source version must match the current frozen input.",
            )
        )
        assessments = [
            row
            for row in events
            if row["event_type"] == "knowledge_applicability_reviewed"
            and row["input_id"] == oracle["input_id"]
            and decoded(row["payload"]).get("entry_id") == entry_id
        ]
        assessment_row = assessments[-1] if assessments else None
        if assessment_row is None:
            checks.append(
                check(
                    prefix + "assessment_link",
                    False if evidence.get("complete") else None,
                    "No accepted applicability event links adoption to a real call.",
                )
            )
            continue
        assessment = decoded(assessment_row["payload"])
        checks.append(
            check(
                prefix + "assessment_binding",
                (
                    assessment.get("entry_revision") == expected["entry_revision"]
                    and assessment.get("candidate_hash") == digest(candidate)
                    and assessment.get("assessment", {}).get("status")
                    == expected["condition_status"]
                    and all(
                        assessment_row["event_seq"] < item["event_seq"]
                        for item in observed
                        if item["event_type"] == "adopted"
                    )
                ),
                "Assessment binds exact candidate revision/hash and precedes accepted adoption.",
            )
        )
        call_id = assessment["call_id"]
        call = calls.get(call_id)
        accepted = acceptances.get(call_id)
        checks.append(
            check(
                prefix + "accepted_call",
                None
                if call is None or accepted is None
                else (
                    call["status"] == "accepted"
                    and accepted["input_id"] == oracle["input_id"]
                    and decoded(call["body"])["input_id"] == oracle["input_id"]
                ),
                "Business acceptance must bind this exact input/call.",
                refs=(call_id,),
            )
        )
        if call is None:
            continue
        body = decoded(call["body"])
        projection = body["projection"]
        captured = captures.get(call_id)
        capture_identity = captured.get("identity", {}) if captured else {}
        checks.append(
            check(
                prefix + "actual_wire",
                None
                if captured is None
                else (
                    captured["wire"] == projection["payload"]
                    and projection["projection_hash"] == digest(captured["wire"])
                    and body["local_io_state"] == "quiesced"
                    and capture_identity.get("call_id") == call_id
                    and capture_identity.get("input_id") == oracle["input_id"]
                    and capture_identity.get("planning_id") == oracle["review_id"]
                    and capture_identity.get("instance_id") == body.get("execution_instance_id")
                ),
                "Require actual boundary capture; a projected event alone is insufficient.",
                refs=(call_id,),
            )
        )
        if captured is None or captured["wire"] != projection["payload"]:
            continue
        data = json.loads(captured["wire"]["messages"][1]["content"])
        visible = list(data.get("memory_context", [])) + [
            item["result"]["candidate"]
            for item in data.get("observations", [])
            if item["result"].get("level") == "L2" and item["result"].get("candidate")
        ]
        checks.append(
            check(
                prefix + "complete_conditions",
                any(
                    item.get("id") == entry_id
                    and item.get("revision") == expected["entry_revision"]
                    and all(
                        item.get(field) == candidate.get(field)
                        for field in ("text", "applicability", "source_refs", "execution_status")
                    )
                    for item in visible
                ),
                "The actual call must contain this complete exact candidate revision.",
            )
        )
        refs = [
            ref
            for item in data.get("observations", [])
            for ref in item["result"].get("evidence", [])
        ]
        signatures = {
            (ref["path"], ref.get("blob_oid", ref.get("source_version")), ref["excerpt_hash"])
            for ref in refs
        }
        required = {
            (ref["path"], ref.get("blob_oid", ref.get("source_version")), ref["excerpt_hash"])
            for ref in candidate["source_refs"]
        }
        checks.append(
            check(
                prefix + "current_originals",
                bool(required) and required <= signatures,
                "Require independently read current accepted original excerpts for every source.",
            )
        )
        accepted_originals = set()
        for identifier, source_call in calls.items():
            source_body = decoded(source_call["body"])
            source_acceptance = acceptances.get(identifier)
            if (
                source_call["status"] != "accepted"
                or source_body.get("kind") != "tool"
                or source_body.get("input_id") != oracle["input_id"]
                or source_acceptance is None
                or source_acceptance["input_id"] != oracle["input_id"]
            ):
                continue
            result = source_body.get("result") or {}
            if result.get("tool") not in ("read_file", "read_document"):
                continue
            for ref in result.get("evidence", []):
                if digest(ref.get("excerpt", "").encode()) == ref["excerpt_hash"]:
                    accepted_originals.add(
                        (
                            ref["path"],
                            ref.get("blob_oid", ref.get("source_version")),
                            ref["excerpt_hash"],
                        )
                    )
        checks.append(
            check(
                prefix + "accepted_original_call",
                bool(required) and required <= accepted_originals,
                "Wire references must trace to actual accepted read calls and excerpt bytes.",
            )
        )
        checkpoints = [
            row
            for row in tables.get("planning_checkpoints", [])
            if row["input_id"] == oracle["input_id"]
        ]
        checks.append(
            check(
                prefix + "checkpoint_use",
                any(
                    {"entry_id": entry_id, "outcome": "adopted"}
                    in decoded(row["body"]).get("memory_use_refs", [])
                    for row in checkpoints
                ),
                "Adoption must survive in accepted checkpoint state.",
            )
        )
    if oracle.get("require_plan", True):
        plans = [
            row for row in tables.get("planning_plans", []) if row["input_id"] == oracle["input_id"]
        ]
        checks.append(
            check(
                "current_plan",
                bool(plans) if evidence.get("complete") else None,
                "Require a published plan for the evaluated input, not only a retrieval hit.",
            )
        )
    return {
        "schema_version": "planning-memory-verdict.v1",
        "grader_version": GRADER_VERSION,
        "verdict": classify(checks),
        "checks": checks,
        "oracle_fingerprint": digest(oracle),
        "evidence_fingerprint": digest(evidence),
        "semantic_scope": "Frozen facts and causal links; natural-language truth needs review.",
    }
