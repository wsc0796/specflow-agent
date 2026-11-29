"""Host context and immutable generation acceptance counterexamples; no model calls."""

from copy import deepcopy

import pytest
from test_improvements import (
    app_asset,
    command,
    create_proposal,
    generation_command,
    generation_context,
)
from test_improvements import (
    domain as domain,
)

from specflow.contract_review.common import ReviewError, digest


def prepared_intent(domain):
    context = generation_context()
    with domain.store.read() as conn:
        prepared = domain.prepare_generation_in_tx(conn, context, generation_command())
    return context, {
        "id": "host-generation",
        "project_id": "project",
        "review_id": "review",
        "input_id": "input",
        "status": "running",
        "body": {"prepared": prepared},
    }


def result():
    return {
        "new_text": "保留来源的受控应用策略。",
        "rationale": "采用已接受纠正。",
        "feedback_refs": ["feedback"],
    }


@pytest.mark.parametrize("mutation", ["input", "control", "profile", "source", "asset"])
def test_changed_binding_cannot_create_proposal(domain, mutation):
    context, intent = prepared_intent(domain)
    if mutation == "input":
        context["input_id"] = "new-input"
    elif mutation == "control":
        context["control_version"] += 1
    elif mutation == "profile":
        context["frozen"]["profile_hash"] = "changed"
    elif mutation == "source":
        source = context["allowed_feedback"]["feedback"]
        source["payload"] = {"correction": "different"}
        source["fingerprint"] = digest(source["payload"])
    else:
        with domain.store.transaction() as conn:
            domain.register_asset_in_tx(conn, "project", app_asset("v2", "new"))
            domain.store.execute(
                conn, "UPDATE project_governance_policies SET active_version_id='v2',version=2"
            )
    with domain.store.transaction() as conn, pytest.raises(ReviewError):
        domain.accept_generation_in_tx(conn, context, intent, "host-call", result())
    assert domain.list("project")["items"] == []


@pytest.mark.parametrize("status", ["unknown", "UNKNOWN", "failed", "completed", "cancelled"])
def test_unknown_failed_or_already_completed_generation_cannot_be_forged(domain, status):
    context, intent = prepared_intent(domain)
    intent["status"] = status
    with domain.store.transaction() as conn, pytest.raises(ReviewError):
        domain.accept_generation_in_tx(conn, context, intent, "host-call", result())
    assert domain.list("project")["items"] == []


@pytest.mark.parametrize("feedback", [[], ["foreign"], ["feedback", "feedback"]])
def test_model_cannot_invent_or_repeat_source_authority(domain, feedback):
    context, intent = prepared_intent(domain)
    with domain.store.transaction() as conn, pytest.raises(ReviewError):
        domain.accept_generation_in_tx(
            conn, context, intent, "host-call", {**result(), "feedback_refs": feedback}
        )
    assert domain.list("project")["items"] == []


def test_model_cannot_change_config_permissions_or_choose_asset_identity(domain):
    context, intent = prepared_intent(domain)
    with domain.store.transaction() as conn, pytest.raises(ReviewError):
        domain.accept_generation_in_tx(
            conn, context, intent, "host-call", {**result(), "config": {"tools": "all"}}
        )


def test_same_input_resume_can_keep_original_control_binding(domain):
    context, intent = prepared_intent(domain)
    context["current_control_version"] = 3
    with domain.store.transaction() as conn:
        accepted = domain.accept_generation_in_tx(conn, context, intent, "host-call", result())
    assert len(accepted["proposal_ids"]) == 1


def test_acceptance_error_rolls_back_entire_proposal_and_asset(domain, monkeypatch):
    context, intent = prepared_intent(domain)

    def failed_registration(*args):
        raise ReviewError("STORAGE_CAPACITY_EXCEEDED", "受控事务故障。", 503)

    monkeypatch.setattr(domain, "register_asset_in_tx", failed_registration)
    with pytest.raises(ReviewError), domain.store.transaction() as conn:
        domain.accept_generation_in_tx(conn, context, intent, "host-call", result())
    assert domain.list("project")["items"] == []
    with domain.store.read() as conn:
        assert domain.freeze_active_in_tx(conn, "project") == [app_asset()]


def test_generation_acceptance_cannot_materialize_twice(domain):
    proposal = create_proposal(domain)
    context, intent = prepared_intent(domain)
    with domain.store.transaction() as conn, pytest.raises(ReviewError):
        domain.accept_generation_in_tx(conn, context, intent, "host-call", result())
    assert len(domain.list("project")["items"]) == 1
    assert command(domain, proposal)["expected_active_version"] == "v1"


def test_model_data_contains_only_explicit_selected_feedback_and_asset(domain):
    context = generation_context()
    context["hidden_expected"] = "never send"
    context["allowed_feedback"]["not-selected"] = deepcopy(context["allowed_feedback"]["feedback"])
    with domain.store.read() as conn:
        prepared = domain.prepare_generation_in_tx(conn, context, generation_command())
    assert set(prepared["model_data"]) == {
        "asset",
        "objective",
        "allowed_feedback_refs",
        "feedback",
    }
    assert set(prepared["model_data"]["feedback"]) == {"feedback"}
