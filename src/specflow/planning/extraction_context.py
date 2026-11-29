"""Freeze source-bound extraction input without duplicating optional originals."""

from copy import deepcopy

from specflow.contract_review.common import ReviewError, digest
from specflow.planning.selection import projection_size, referenced_ids

VERSION = "planning-extraction-context.v2"
TOO_LARGE = "CONTEXT_REQUIRED_SET_TOO_LARGE"


def _metadata(reference):
    """References retain exact lookup identity; they do not pretend to be bodies."""
    return {key: deepcopy(value) for key, value in reference.items() if key != "excerpt"}


def _condition_references(value):
    """Include object references as well as the protocol's string reference lists."""
    if isinstance(value, dict):
        if isinstance(value.get("evidence_id"), str):
            yield value["evidence_id"]
        for item in value.values():
            yield from _condition_references(item)
    elif isinstance(value, list):
        for item in value:
            yield from _condition_references(item)


def _matching_evidence(reference, available):
    matches = []
    for evidence_id, (_, accepted) in available.items():
        keys = ("path", "excerpt_hash", "start_line", "end_line", "blob_oid", "source_version")
        same_metadata = all(reference[key] == accepted.get(key) for key in keys if key in reference)
        identified = (
            reference.get("evidence_id") == evidence_id
            or (
                isinstance(reference.get("source_id"), str)
                and reference["source_id"] == accepted.get("source_id")
            )
            or (
                "path" in reference
                and "excerpt_hash" in reference
                and ("blob_oid" in reference or "source_version" in reference)
            )
        )
        if same_metadata and identified:
            matches.append(evidence_id)
    return matches


def _project_source(source, available):
    value = deepcopy(source)
    payload = value["payload"]
    original = payload["event"] if source["kind"] == "user_correction" else payload
    if digest(original) != source["fingerprint"]:
        raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "提炼来源完整指纹不符。", 422)
    # Only these host-defined duplicate evidence containers are projected.
    # Business plan/conditions/corrections remain verbatim.
    if source["kind"] in ("plan_review", "investigation"):
        for reference in payload.get("evidence", []):
            accepted = available.get(reference["evidence_id"])
            if accepted is not None and accepted[1] != reference:
                raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "来源正文与已接受原文矛盾。", 422)
        payload["evidence"] = [_metadata(ref) for ref in payload.get("evidence", [])]
    value["projection"] = {
        "version": VERSION,
        "original_fingerprint": source["fingerprint"],
        "payload_fingerprint": digest(payload),
        "original_lookup": "accepted_source_receipt",
        "duplicate_evidence_bodies": "see_selected_observations_or_exact_lookup",
    }
    return value


def freeze_extraction_context(data, frozen):
    """Return frozen model data and an optional pre-dispatch blocking reason.

    A required-set overflow is represented as a blocked intent by the caller,
    never raised through the publication/correction transaction. Old intents
    are not passed through this function when resumed.
    """
    value = deepcopy(data)
    observations = value.pop("observations")
    sources = value["source_payloads"]
    available = {
        ref["evidence_id"]: (observation, ref)
        for observation in observations
        for ref in observation["result"].get("evidence", [])
    }
    formal = {
        key: item
        for key, item in value.items()
        if key not in ("source_payloads", "source_receipts")
    }
    object_ids = set(_condition_references(formal))
    required = set(referenced_ids(formal)) | object_ids
    origin_evidence_bindings = []
    for source in sources:
        if source["kind"] == "investigation":
            matches = [o for o in observations if o["call_id"] == source["receipt_id"]]
            if len(matches) != 1 or matches[0]["result"] != source["payload"]:
                raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "调查来源未匹配已接受原文。", 422)
            required.update(ref["evidence_id"] for ref in matches[0]["result"]["evidence"])
        elif source["kind"] == "plan_review":
            plan_refs = set(referenced_ids(source["payload"]["payload"]))
            required.update(plan_refs)
            for reference in source["payload"].get("evidence", []):
                if reference["evidence_id"] not in plan_refs:
                    continue
                matches = _matching_evidence(reference, available)
                if matches:
                    required.discard(reference["evidence_id"])
                    required.update(matches)
                origin_evidence_bindings.append(
                    {
                        "receipt_id": source["receipt_id"],
                        "original_reference": _metadata(reference),
                        "current_evidence_ids": matches,
                    }
                )
        elif source["kind"] == "user_correction":
            required.update(referenced_ids(source["payload"]))
            required.update(_condition_references(source["payload"]))
        else:
            raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "不支持的提炼来源种类。", 422)

    # Older knowledge conditions may identify an original by its exact stable
    # source tuple rather than its input-scoped evidence ID.
    condition_bindings = []
    missing_conditions = []
    for reference in value.get("corrects_entry", {}).get("source_refs", []):
        matches = _matching_evidence(reference, available)
        original_id = reference.get("evidence_id")
        if matches:
            if original_id and original_id not in available:
                required.discard(original_id)
                object_ids.discard(original_id)
            required.update(matches)
        else:
            missing_conditions.append(_metadata(reference))
        condition_bindings.append(
            {
                "original_reference": _metadata(reference),
                "current_evidence_ids": matches,
            }
        )
    missing_ids = sorted(
        ref
        for ref in required
        if (ref.startswith("pe_") or ref in object_ids) and ref not in available
    )
    required.intersection_update(available)
    value["source_payloads"] = [_project_source(source, available) for source in sources]
    if "corrects_entry" in value:
        value["corrects_entry"]["source_refs"] = [
            _metadata(ref) for ref in value["corrects_entry"].get("source_refs", [])
        ]
    mandatory = {
        index
        for index, observation in enumerate(observations)
        if required.intersection(
            ref["evidence_id"] for ref in observation["result"].get("evidence", [])
        )
    }

    def assembled(selected, *, blocked_reason=None):
        selected_ids = [o["call_id"] for i, o in enumerate(observations) if i in selected]
        entries = []
        for index, observation in enumerate(observations):
            for ref in observation["result"].get("evidence", []):
                included = index in selected
                entries.append(
                    {
                        **_metadata(ref),
                        "call_id": observation["call_id"],
                        "required": index in mandatory,
                        "included": included,
                        "reason": "required_reference"
                        if index in mandatory
                        else "within_budget"
                        if included
                        else "optional_exceeds_budget",
                        "lookup": {
                            "api": "accepted_evidence_api",
                            "input_id": value["input_id"],
                            "call_id": observation["call_id"],
                            "evidence_id": ref["evidence_id"],
                        },
                    }
                )
        return {
            **value,
            "observations": [o for i, o in enumerate(observations) if i in selected],
            "extraction_context": {
                "version": VERSION,
                "source_commit_sha": frozen["commit_sha"],
                "selected_call_ids": selected_ids,
                "required_call_ids": [
                    o["call_id"] for i, o in enumerate(observations) if i in mandatory
                ],
                "omitted_call_ids": [
                    o["call_id"] for i, o in enumerate(observations) if i not in selected
                ],
                "source_receipts": deepcopy(value["source_receipts"]),
                "evidence": entries,
                "condition_source_bindings": condition_bindings,
                "origin_evidence_bindings": origin_evidence_bindings,
                "missing_required_evidence_ids": missing_ids,
                "missing_condition_sources": missing_conditions,
                "formal_state_complete": True,
                "blocked_reason": blocked_reason,
                "coverage": "blocked_required"
                if blocked_reason
                else "complete"
                if len(selected) == len(observations)
                else "partial_optional",
            },
        }

    limit = frozen["execution_profile"]["context_characters"]
    selected = set(mandatory)
    if missing_ids or missing_conditions:
        code = "CONTEXT_REQUIRED_SOURCE_MISSING"
        return assembled(selected, blocked_reason=code), code
    if projection_size(assembled(selected), "extraction", frozen) > limit:
        return assembled(selected, blocked_reason=TOO_LARGE), TOO_LARGE
    for index in reversed(range(len(observations))):
        if index in selected:
            continue
        proposed = selected | {index}
        if projection_size(assembled(proposed), "extraction", frozen) <= limit:
            selected = proposed
    return assembled(selected), None
