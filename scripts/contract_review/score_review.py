"""Score one F01 or single-job B1 export against explicitly labeled draft assertions."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

from diagnose_review import DiagnosisError, parse, payload_data, read_bytes
from pydantic import ValidationError

from specflow.contract_review.common import canonical, digest
from specflow.contract_review.protocol import ReportPayload
from specflow.contract_review.sources import strict_json

AUTHORSHIP = ("synthetic", "assistant_draft")
KINDS = ("finding_exists", "no_work_item_on", "sources_delivered")
SUBJECT = ("review_id", "job_id", "input_revision_id")
REPORT_STATUSES = ("completed", "completed_degraded", "awaiting_decision")
SHA256 = re.compile(r"[0-9a-f]{64}")
B1_SCHEMA = "cr02-b1-evidence.v1"


def _object(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _text_list(value, *, nonempty=False):
    return (
        isinstance(value, list)
        and (not nonempty or bool(value))
        and all(_text(item) for item in value)
    )


def _verdict(verdict, reason, **details):
    return {"verdict": verdict, "reason": reason, **details}


def _subject(value):
    return tuple(value.get(key) for key in SUBJECT)


def _same_status_subject(status, subject):
    status_subject = (
        status.get("review_id"),
        status.get("job_id"),
        status.get("current_input_revision_id"),
    )
    return all(map(_text, subject)) and status_subject == subject


def _protocol(evidence, status, subject):
    if not _same_status_subject(status, subject):
        return _verdict("NOT_RUN", "STATUS_IDENTITY_UNVERIFIED"), None
    state = status.get("status")
    report = _object(evidence.get("report_json"))
    report_id = status.get("current_report_revision_id")
    if (
        state in REPORT_STATUSES
        and status.get("job_status") == "completed"
        and status.get("report_available") is True
        and _text(report_id)
        and _subject(report) == subject
        and report.get("report_revision_id") == report_id
    ):
        try:
            ReportPayload.model_validate(report.get("payload"))
        except ValidationError:
            return _verdict("NOT_RUN", "REPORT_PAYLOAD_UNVERIFIED"), None
        return _verdict("PASS", "REPORT_PRESENT", report_revision_id=report_id), report
    if (
        state == "failed"
        and status.get("job_status") in ("failed", "interrupted")
        and status.get("report_available") is False
        and report_id is None
        and evidence.get("report_json") is None
        and _text(status.get("error_code"))
    ):
        return _verdict("FAIL", "JOB_FAILED", error_code=status["error_code"]), None
    return _verdict("NOT_RUN", "REPORT_OR_TERMINAL_EVIDENCE_UNVERIFIED"), None


def _verified_event(event, subject):
    payload = event.get("payload")
    return (
        _subject(event) == subject
        and _text(event.get("event_id"))
        and _text(event.get("event_type"))
        and type(event.get("event_seq")) is int
        and event["event_seq"] > 0
        and event.get("payload_available") is True
        and event.get("evidence_integrity") == "complete"
        and not event.get("missing_evidence")
        and isinstance(payload, dict)
        and event.get("payload_hash") == digest(payload)
    )


def _delivery(evidence, subject):
    """Bind persisted model projections to a later accepted result on the same call."""
    projections, results = defaultdict(list), defaultdict(list)
    events = evidence.get("events")
    if evidence.get("collection_complete") is not True or not isinstance(events, list):
        return None
    event_ids, sequences = set(), set()
    for event in events:
        if not isinstance(event, dict) or not _verified_event(event, subject):
            return None
        event_id, seq = event["event_id"], event["event_seq"]
        if event_id in event_ids or seq in sequences:
            return None
        event_ids.add(event_id)
        sequences.add(seq)
        kind, call = event.get("event_type"), event.get("call_id")
        if kind == "request_projected":
            role = event["payload"].get("role")
            if role == "tool":
                continue
            if not _text(call) or role not in ("analysis", "review"):
                return None
            projections[call].append(event)
        elif kind in ("result_accepted", "result_rejected"):
            if not _text(call):
                return None
            results[call].append(event)
    if not projections:
        return None

    delivered, saw_rejected = [], False
    for call, candidates in projections.items():
        matches = results[call]
        if len(candidates) != 1 or len(matches) != 1:
            return None
        event, match = candidates[0], matches[0]
        result = match["payload"]
        acceptance = _object(result.get("acceptance"))
        accepted = match["event_type"] == "result_accepted"
        if (
            event["event_seq"] >= match["event_seq"]
            or acceptance.get("accepted") is not accepted
            or "result" not in result
            or acceptance.get("result_hash") != digest(result["result"])
        ):
            return None
        if not accepted:
            saw_rejected = True
            continue
        projection = event["payload"]
        wire = projection.get("payload")
        business = payload_data(wire)
        if (
            projection.get("content_integrity") != "complete"
            or business is None
            or projection.get("projection_hash") != digest(wire)
        ):
            return None
        delivered.append((business, projection.get("material_entries"), event["event_id"]))
    return delivered, saw_rejected


def _path_map(items, id_key, path_key):
    if not isinstance(items, list):
        return None
    result = {}
    for item in map(_object, items):
        identifier, path = item.get(id_key), item.get(path_key)
        if not _text(identifier) or not _text(path) or identifier in result:
            return None
        result[identifier] = path
    return result


def _findings(assertion, payload, delivery):
    if payload is None or not delivery:
        return _verdict("NOT_RUN", "FINDINGS_OR_TARGET_MAPPING_UNAVAILABLE")
    maps = [_path_map(data.get("targets"), "target_id", "source_path") for data, _, _ in delivery]
    mapping = maps[0]
    if not mapping or any(item != mapping for item in maps):
        return _verdict("NOT_RUN", "FINDINGS_OR_TARGET_MAPPING_UNAVAILABLE")
    targets = {key for key, path in mapping.items() if path == assertion["target_source_path"]}
    if not targets:
        return _verdict("NOT_RUN", "TARGET_PATH_UNVERIFIED")

    findings = payload["findings"]
    if any(not mapping.keys() >= set(finding["target_ids"]) for finding in findings):
        return _verdict("NOT_RUN", "FINDING_TARGET_UNVERIFIED")
    kind = assertion["finding_kind"]
    matches = [
        finding
        for finding in findings
        if kind in finding["labels"] and not targets.isdisjoint(finding["target_ids"])
    ]
    if not matches:
        return _verdict("FAIL", "FINDING_ABSENT")
    expected_status = (
        "legitimate_version_difference"
        if kind == "legitimate_version_difference"
        else "supported_deviation"
    )
    if not any(
        finding["judgment_status"] == expected_status
        and (finding["source_refs"] or finding["observation_refs"])
        for finding in matches
    ):
        return _verdict("NOT_RUN", "MATCHED_FINDING_NOT_SUPPORTED")
    return _verdict("PASS", "FINDING_MATCHED")


def _work_items(assertion, payload):
    if payload is None:
        return _verdict("NOT_RUN", "WORK_ITEMS_UNAVAILABLE")
    included = {
        path
        for item in payload["work_items"]
        for entry in item["proposed_scope"]["include"]
        for path in entry["paths"]
    }
    if assertion["source_path"] in included:
        return _verdict("FAIL", "FORBIDDEN_PATH_INCLUDED")
    return _verdict("PASS", "FORBIDDEN_PATH_ABSENT")


def _wire_contains_fragment(data, source_ref, body):
    for key in ("rule_materials", "cited_materials"):
        entries = data.get(key)
        if isinstance(entries, list) and any(
            item.get("source_ref") == source_ref and item.get("body") == body
            for item in map(_object, entries)
        ):
            return True
    observations = data.get("observations")
    if not isinstance(observations, list):
        return False
    for observation in map(_object, observations):
        refs = observation.get("source_refs")
        if (
            isinstance(refs, list)
            and source_ref in refs
            and _observation_contains_fragment(observation, source_ref, body)
        ):
            return True
    return False


def _observation_contains_fragment(observation, ref, body):
    content = _object(observation.get("body"))
    args = _object(observation.get("arguments"))
    source, selector = ref["source_id"], ref["selector"]
    tool = observation.get("tool")
    if tool == "read_source":
        text = content.get("text")
        return args.get("source_id") == source and isinstance(text, str) and body in text
    if tool == "search_sources":
        matches = content.get("matches")
        return isinstance(matches, list) and any(
            item.get("source_ref") == ref
            and item.get("truncated") is False
            and item.get("text") == body
            for item in map(_object, matches)
        )
    if tool == "inspect_python_contract":
        facts = content.get("facts")
        return (
            args.get("source_id") == source
            and isinstance(facts, list)
            and any(
                item.get("truncated") is False
                and item.get("text") == body
                and selector
                == {
                    "kind": "lines",
                    "start_line": item.get("start_line"),
                    "end_line": item.get("end_line"),
                }
                for item in map(_object, facts)
            )
        )
    if tool != "inspect_json_contract" or selector.get("kind") != "json_pointer":
        return False
    try:
        expected = canonical(strict_json(body))
    except ValueError:
        return False
    pointer = selector.get("pointer")
    if (
        isinstance(pointer, str)
        and args.get("source_id") == source
        and args.get("pointer") == pointer
        and "value" in content
        and canonical(content["value"]) == expected
    ):
        return True
    resolved = content.get("resolved_refs")
    return (
        isinstance(pointer, str)
        and isinstance(resolved, list)
        and any(
            item.get("source_id") == source
            and item.get("pointer") == pointer
            and "value" in item
            and canonical(item["value"]) == expected
            for item in map(_object, resolved)
        )
    )


def _sources(assertion, delivery, saw_rejected):
    if not delivery:
        return _verdict("NOT_RUN", "MODEL_DELIVERY_UNVERIFIED")
    catalogued, delivered = set(), defaultdict(set)
    source_paths = {}
    for data, material, event_id in delivery:
        items = _object(data.get("source_catalog")).get("items")
        catalog = _path_map(items, "source_id", "path")
        if catalog is None or not isinstance(material, list):
            return _verdict("NOT_RUN", "SOURCE_PROJECTION_UNVERIFIED")
        for identifier, path in catalog.items():
            if source_paths.setdefault(identifier, path) != path:
                return _verdict("NOT_RUN", "SOURCE_MAPPING_CONFLICT")
        catalogued.update(catalog.values())
        full_body_hashes = {item["source_id"]: item.get("body_hash") for item in items}
        for entry in material:
            if not isinstance(entry, dict):
                return _verdict("NOT_RUN", "SOURCE_PROJECTION_UNVERIFIED")
            source_ref = entry.get("source_ref")
            if entry.get("disposition") != "retained" or source_ref is None:
                continue
            source = _object(source_ref).get("source_id")
            body = entry.get("body")
            if not _text(source) or source not in catalog or not _text(body):
                return _verdict("NOT_RUN", "SOURCE_PROJECTION_UNVERIFIED")
            body_hash, fragment_hash = entry.get("body_hash"), entry.get("fragment_hash")
            full_hash = full_body_hashes[source]
            selector = _object(source_ref.get("selector")).get("kind")
            if (
                selector not in ("full", "lines", "json_pointer")
                or not isinstance(full_hash, str)
                or SHA256.fullmatch(full_hash) is None
                or body_hash != full_hash
                or fragment_hash != digest(body.encode("utf-8"))
                or (selector == "full" and fragment_hash != full_hash)
            ):
                return _verdict("NOT_RUN", "SOURCE_PROJECTION_HASH_CONFLICT")
            if not _wire_contains_fragment(data, source_ref, body):
                return _verdict("NOT_RUN", "SOURCE_FRAGMENT_NOT_BOUND_TO_WIRE")
            delivered[catalog[source]].add(event_id)

    requested = assertion["source_paths"]
    confirmed = {path: sorted(delivered[path]) for path in requested if path in delivered}
    details = {
        "delivered": confirmed,
        "missing_paths": [p for p in requested if p not in delivered],
    }
    if any(path not in catalogued for path in requested):
        return _verdict("NOT_RUN", "REQUIRED_PATH_NOT_IN_CATALOG", **details)
    if details["missing_paths"]:
        if saw_rejected:
            return _verdict("NOT_RUN", "REJECTED_CALL_DELIVERY_UNVERIFIED", **details)
        return _verdict("FAIL", "REQUIRED_BODY_NOT_DELIVERED", **details)
    return _verdict("PASS", "REQUIRED_BODIES_DELIVERED", **details)


def _validated_pack(assertion_pack):
    pack = _object(assertion_pack)
    assertions = pack.get("assertions")
    if (
        not _text(pack.get("case_id"))
        or pack.get("authorship") not in AUTHORSHIP
        or not isinstance(assertions, list)
        or not assertions
    ):
        raise ValueError("INVALID_DRAFT_ASSERTION_PACK")
    ids = set()
    for assertion in map(_object, assertions):
        identifier, kind = assertion.get("id"), assertion.get("kind")
        if not _text(identifier) or identifier in ids or kind not in KINDS:
            raise ValueError("INVALID_DRAFT_ASSERTION")
        ids.add(identifier)
        if kind == "finding_exists":
            valid = all(_text(assertion.get(key)) for key in ("target_source_path", "finding_kind"))
        elif kind == "no_work_item_on":
            valid = _text(assertion.get("source_path"))
        else:
            paths = assertion.get("source_paths")
            valid = _text_list(paths, nonempty=True) and len(set(paths)) == len(paths)
        if not valid:
            raise ValueError("INVALID_DRAFT_ASSERTION")
    return pack


def _semantic(manual, report):
    if manual is None:
        return _verdict("NOT_RUN", "MANUAL_JUDGMENT_MISSING")
    judgment = _object(manual)
    fields = ("reviewer", "criteria_version", "reason")
    if (
        report is None
        or judgment.get("report_revision_id") != report["report_revision_id"]
        or judgment.get("verdict") not in ("PASS", "FAIL")
        or not all(_text(judgment.get(key)) for key in fields)
    ):
        return _verdict("NOT_RUN", "MANUAL_JUDGMENT_UNVERIFIED")
    return {
        "verdict": judgment["verdict"],
        "source": "supplied_manual",
        "report_revision_id": judgment["report_revision_id"],
        **{key: judgment[key] for key in fields},
    }


def _b1_view(archive, case_id, job_id):
    if not _text(job_id):
        raise ValueError("B1_JOB_ID_REQUIRED")
    if archive.get("case_id") != case_id:
        raise ValueError("B1_CASE_IDENTITY_MISMATCH")

    jobs = archive.get("jobs")
    if not isinstance(jobs, dict) or len(jobs) != 1:
        raise ValueError("B1_SINGLE_JOB_REQUIRED")
    accepted = _object(archive.get("accepted"))
    subject = _subject(accepted)
    job = _object(jobs.get(job_id))
    if (
        not all(map(_text, subject))
        or accepted.get("accepted") is not True
        or (job.get("review_id"), job_id, job.get("input_id")) != subject
    ):
        raise ValueError("B1_JOB_IDENTITY_MISMATCH")

    states = archive.get("states")
    if not isinstance(states, list) or len(states) > 1:
        raise ValueError("B1_SINGLE_STATE_REQUIRED")
    status = _object(states[0]) if states else {}
    if states and not _same_status_subject(status, subject):
        raise ValueError("B1_STATE_IDENTITY_MISMATCH")

    reports = archive.get("reports")
    if not isinstance(reports, dict) or len(reports) > 1:
        raise ValueError("B1_SINGLE_REPORT_REQUIRED")
    report_id = status.get("current_report_revision_id")
    # A mismatched index is evidence of a conflict, never proof of report absence.
    report = None
    if reports:
        wrapper = _object(reports.get(report_id)) if _text(report_id) else {}
        report = _object(wrapper.get("json"))

    events = archive.get("events")
    indexed = isinstance(events, dict) and all(
        key == _object(event).get("event_id") for key, event in events.items()
    )
    return {
        "accepted": accepted,
        "status": status,
        "report_json": report,
        "events": list(events.values()) if indexed else [],
        "collection_complete": (
            indexed
            and archive.get("collection_complete") is True
            and archive.get("gaps") == []
            and job.get("events_complete") is True
        ),
    }


def score_review(
    evidence: dict,
    assertion_pack: dict,
    *,
    manual: dict | None = None,
    job_id: str | None = None,
) -> dict:
    pack = _validated_pack(assertion_pack)
    evidence = _object(evidence)
    case_id_source = "caller_assertion_pack"
    if evidence.get("schema_version") == B1_SCHEMA:
        evidence = _b1_view(evidence, pack["case_id"], job_id)
        case_id_source = "archive"
    elif job_id is not None:
        raise ValueError("JOB_SELECTION_REQUIRES_B1_ARCHIVE")
    subject = _subject(_object(evidence.get("accepted")))
    status = _object(evidence.get("status"))
    protocol, report = _protocol(evidence, status, subject)
    payload = report["payload"] if report else None
    model_delivery = _delivery(evidence, subject) if _same_status_subject(status, subject) else None
    delivery, saw_rejected = model_delivery or ([], False)
    results = []
    for assertion in pack["assertions"]:
        kind = assertion["kind"]
        if kind == "sources_delivered":
            result = _sources(assertion, delivery, saw_rejected)
        elif kind == "finding_exists":
            result = _findings(assertion, payload, delivery)
        else:
            result = _work_items(assertion, payload)
        results.append({"id": assertion["id"], "kind": kind, **result})
    return {
        "schema_version": "cr02-draft-score.v1",
        "case_id": pack["case_id"],
        "case_id_source": case_id_source,
        "assertion_authorship": pack["authorship"],
        "subject": dict(zip(SUBJECT, subject, strict=True)),
        "protocol": protocol,
        "structure": {"results": results},
        "semantic": _semantic(manual, report),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--assertions", type=Path, required=True)
    parser.add_argument("--manual", type=Path)
    parser.add_argument(
        "--job-id", help="Explicit job identity required for a single-job B1 export"
    )
    args = parser.parse_args(argv)

    try:
        evidence = parse(read_bytes(args.evidence, 32 * 1024**2))
        pack = parse(read_bytes(args.assertions, 1024**2))
        manual = parse(read_bytes(args.manual, 1024**2)) if args.manual else None
        result = score_review(evidence, pack, manual=manual, job_id=args.job_id)
    except DiagnosisError as error:
        print(json.dumps({"error": error.code}))
        return error.exit_code
    except ValueError as error:
        print(json.dumps({"error": str(error)}))
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
