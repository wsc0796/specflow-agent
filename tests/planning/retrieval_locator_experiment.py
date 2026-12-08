"""Offline comparator for locator projections. The Worker uses it only when patched by a test."""

from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.selection import select_context as stock_selection

LOCATOR_PROJECTION = "retrieval_locators.v1"
SOURCE_FIELDS = (
    "id",
    "source_kind",
    "source_id",
    "source_version",
    "path",
    "start_line",
    "end_line",
)
ORIGIN_FIELDS = (
    "source_kind",
    "source_id",
    "source_version",
    "path",
    "start_line",
    "end_line",
    "excerpt_hash",
    "blob_oid",
)


def _candidates(result):
    for item in result["candidates"]:
        kind = item.get("source_kind")
        if kind not in ("git_file", "local_document", "candidate_memory") or any(
            key not in item for key in SOURCE_FIELDS
        ):
            continue
        locator = {key: item[key] for key in SOURCE_FIELDS}
        if kind == "git_file":
            if not item.get("blob_oid"):
                continue
            locator["blob_oid"] = item["blob_oid"]
        if kind == "candidate_memory":
            locator["source_refs"] = [
                {k: ref[k] for k in ORIGIN_FIELDS if k in ref}
                for ref in item.get("source_refs", [])
            ]
        yield locator


def _current_retrieve(observation, input_id, catalog_hash, covered):
    result = observation["result"]
    index = result.get("index", {})
    return (
        observation["call_id"] not in covered
        and result.get("tool") == "retrieve"
        and result.get("candidates")
        and not result.get("evidence")
        and index.get("input_id") == input_id
        and index.get("catalog_hash") == catalog_hash
    )


def select_with_locators(data, role, frozen):
    """Try a bounded ranked prefix only when stock selection omitted the current retrieval."""
    baseline = stock_selection(data, role, frozen)
    profile = frozen["execution_profile"]
    if (
        role != "analysis"
        or profile["engine_version"] != "planning-engine.s3"
        or profile.get("governance_version") != GOVERNANCE_VERSION
        or not frozen.get("catalog_hash")
    ):
        return baseline

    observations = data.get("observations", [])
    covered = set(data.get("summary_context", {}).get("covered_call_ids", []))
    latest = next(
        (
            item
            for item in reversed(observations)
            if _current_retrieve(item, data["input_id"], frozen["catalog_hash"], covered)
        ),
        None,
    )
    omitted = baseline["context_selection"]["omitted_call_ids"]
    if latest is None or latest["call_id"] not in omitted:
        return baseline

    result = latest["result"]
    candidates = list(_candidates(result))
    for size in range(len(candidates), 0, -1):
        body = {
            "tool": "retrieve",
            "projection": LOCATOR_PROJECTION,
            "returned_candidates": len(result["candidates"]),
            "candidates": candidates[:size],
            "evidence": [],
            "answer_status": "not_determined",
            "automatic_adoption": False,
            "usage": "定位后读取当前原文，候选记忆须先通过完整当前L2核验。",
        }
        proposal = [{**item, "result": body} if item is latest else item for item in observations]
        projected = stock_selection({**data, "observations": proposal}, role, frozen)
        if latest["call_id"] in projected["context_selection"]["selected_call_ids"]:
            return projected
    return baseline
