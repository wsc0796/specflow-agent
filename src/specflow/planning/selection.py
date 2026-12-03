"""Deterministic bounded context selection, preserving all formal obligations."""

from copy import deepcopy

from specflow.contract_review.common import ReviewError, canonical
from specflow.planning.model_protocol import model_protocol
from specflow.planning.token_budget import input_capacity, projection_tokens


def referenced_ids(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.endswith("_refs") and isinstance(item, list):
                yield from (ref for ref in item if isinstance(ref, str))
            else:
                yield from referenced_ids(item)
    elif isinstance(value, list):
        for item in value:
            yield from referenced_ids(item)


def projection_size(data, role, frozen):
    profile = frozen["execution_profile"]
    return len(profile[role + "_prompt"]) + len(
        canonical({**data, "model_protocol": model_protocol(data, role, frozen=frozen)})
    )


def projection_fits(data, role, frozen):
    profile = frozen["execution_profile"]
    if projection_size(data, role, frozen) > profile["context_characters"]:
        return False
    if profile.get("token_budget"):
        if len(canonical(data).encode("utf-8")) > 4 * profile["context_characters"]:
            return False
        return projection_tokens(data, role, frozen) <= input_capacity(profile)
    return True


def projection_pressure(data, role, frozen):
    profile = frozen["execution_profile"]
    if profile.get("token_budget"):
        return projection_tokens(data, role, frozen) / input_capacity(profile)
    return projection_size(data, role, frozen) / profile["context_characters"]


def select_context(data, role, frozen):
    """Return a copy plus explicit selected/omitted manifest, or stop before I/O.

    Input, current rules, questions/answers, obligations and candidate remain
    verbatim. Referenced originals and complete L2 conditions are mandatory.
    Optional observations compete for the remaining room; no permission or
    execution claim comes from their ranking.
    """
    value = deepcopy(data)
    observations = value.pop("observations", [])
    # Summary lineage points back to originals for lookup, not a request to
    # retain every covered original verbatim again.
    references = set(
        referenced_ids({key: item for key, item in value.items() if key != "summary_context"})
    )
    mandatory, optional = [], []
    for index, observation in enumerate(observations):
        result = observation["result"]
        ids = {item["evidence_id"] for item in result.get("evidence", [])}
        required = bool(ids & references) or bool(result.get("candidate"))
        (mandatory if required else optional).append((index, observation))

    def assembled(selected):
        chosen = sorted(selected)
        selected_ids = [item["call_id"] for _, item in chosen]
        return {
            **value,
            "observations": [item for _, item in chosen],
            "context_selection": {
                "version": "planning-context-selection.v1",
                "selected_call_ids": selected_ids,
                "mandatory_call_ids": [item["call_id"] for _, item in mandatory],
                "omitted_call_ids": [
                    item["call_id"] for item in observations if item["call_id"] not in selected_ids
                ],
                "original_lookup": "accepted_evidence_api",
                "formal_state_rebuilt": True,
            },
        }

    selected = list(mandatory)
    if not projection_fits(assembled(selected), role, frozen):
        raise ReviewError(
            "CONTEXT_REQUIRED_SET_TOO_LARGE",
            "当前需求、规则、义务或必要原文超出上下文，未截断。",
            503,
        )
    # Recent observations are preferred after all required originals. Covered
    # observations are represented by the summary unless independently required.
    covered = set(value.get("summary_context", {}).get("covered_call_ids", []))
    optional.sort(key=lambda item: (item[1]["call_id"] not in covered, item[0]), reverse=True)
    for candidate in optional:
        if candidate[1]["call_id"] in covered:
            continue
        proposal = [*selected, candidate]
        if projection_fits(assembled(proposal), role, frozen):
            selected = proposal
    return assembled(selected)
