"""Controlled protocol failures: rejection, actionable feedback and bounded recovery."""

import copy
import json

import pytest
from test_dynamic_workflow import (
    ScriptedAdapter,
    read_action,
    submit,
    terminal,
)
from test_dynamic_workflow import dynamic_app as dynamic_app

from specflow.contract_review.dynamic_runner import correction
from specflow.contract_review.protocol import EXTERNAL_EVIDENCE_DOMAIN, OBSERVATION_DOMAIN


class UnreadReferenceFirst(ScriptedAdapter):
    def __init__(self, fallback, *, repeat_invalid=False):
        super().__init__(fallback)
        self.repeat_invalid = repeat_invalid
        self.sent_invalid = False
        self.feedback = []
        self.unread_source_id = None

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "candidate_report" not in data and "capability_id" not in data:
            if "protocol_feedback" in data:
                self.feedback.append(data["protocol_feedback"])
            if not self.sent_invalid or self.repeat_invalid:
                self.sent_invalid = True
                self.requests.append(copy.deepcopy(payload))
                action = read_action(data, "docs/api.md")
                self.unread_source_id = action["arguments"]["source_id"]
                action["reason"]["evidence_refs"] = [
                    {
                        "kind": "source",
                        "source_ref": {
                            "source_id": self.unread_source_id,
                            "selector": {"kind": "full"},
                        },
                    }
                ]
                return {
                    "content": json.dumps(action, ensure_ascii=False),
                    "model": payload["model"],
                    "usage": {"input_tokens": 3, "output_tokens": 4},
                }
        return super().complete(payload)


@pytest.mark.parametrize("repeat_invalid", [False, True])
def test_unread_reference_feedback_and_bounded_recovery(
    dynamic_app, controlled_adapter, repeat_invalid
):
    adapter = UnreadReferenceFirst(controlled_adapter(), repeat_invalid=repeat_invalid)
    with dynamic_app(adapter) as (client, domain, body):
        accepted = submit(client, body)
        state = terminal(client, accepted["review_id"])
        with domain.store.read() as conn:
            calls = conn.exec_driver_sql(
                "SELECT status,body FROM contract_review_calls ORDER BY rowid"
            ).all()
    # propose() charges attempted tool actions before reference validation.
    # Actual tool dispatches are separate call records, not this budget counter.
    assert state["budget"]["tool_actions"] == 2
    tools = [row for row in calls if json.loads(row.body)["kind"] == "tool"]
    if repeat_invalid:
        assert state["status"] == "failed", state
        assert state["error_code"] == "ACTION_PROTOCOL_ERROR"
        assert state["budget"]["model_calls"] == 2
        assert tools == []
        assert [row.status for row in calls] == ["rejected", "rejected"]
    else:
        assert state["status"] == "completed_degraded", state
        assert state["budget"]["model_calls"] == 4
        assert len(tools) == 1
        assert calls[0].status == "rejected"
    assert len(adapter.feedback) == 1
    feedback = adapter.feedback[0]
    assert feedback["code"] == "ACTION_SCHEMA_INVALID"
    assert len(feedback["issues"]) == 1
    issue = feedback["issues"][0]
    assert issue["message"] == "Referenced body was not projected"
    assert issue["path"] == ["reason", "evidence_refs", 0, "source_ref"]
    assert issue["type"] == "protocol_violation"
    assert issue["value"] == adapter.unread_source_id
    assert "已投影" in issue["allowed"]


def test_plain_value_error_keeps_existing_feedback_shape():
    feedback = correction(ValueError("ordinary error"), "ACTION_SCHEMA_INVALID")
    assert feedback["issues"] == [{"message": "ordinary error"}]


class InvalidReportReferenceFirst(ScriptedAdapter):
    def __init__(self, fallback, field):
        super().__init__(fallback)
        self.field = field
        self.sent_invalid = False
        self.feedback = []
        self.bad_reference = None

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "protocol_feedback" in data:
            self.feedback.append(data["protocol_feedback"])
        result = super().complete(payload)
        action = json.loads(result["content"])
        if action.get("action") == "submit_report" and not self.sent_invalid:
            self.sent_invalid = True
            self.bad_reference = (
                data["observations"][0]["observation_id"]
                if self.field == "verification_evidence_refs"
                else "not-a-visible-observation"
            )
            action["report"]["findings"][0][self.field] = [self.bad_reference]
            result["content"] = json.dumps(action, ensure_ascii=False)
        return result


@pytest.mark.parametrize(
    "field,domain,message",
    [
        ("verification_evidence_refs", EXTERNAL_EVIDENCE_DOMAIN, "Unknown adopted evidence"),
        ("observation_refs", OBSERVATION_DOMAIN, "Unknown accepted observation"),
    ],
)
def test_report_reference_feedback_reaches_next_request_with_report_prefix(
    dynamic_app, controlled_adapter, field, domain, message
):
    adapter = InvalidReportReferenceFirst(controlled_adapter(), field)
    with dynamic_app(adapter) as (client, store, body):
        accepted = submit(client, body)
        state = terminal(client, accepted["review_id"])
        with store.store.read() as conn:
            rejected = conn.exec_driver_sql(
                "SELECT count(*) FROM contract_review_calls WHERE status='rejected'"
            ).scalar_one()
    assert state["status"] == "completed_degraded", state
    assert state["budget"]["model_calls"] == 4
    assert state["budget"]["tool_actions"] == 1
    assert rejected == 1
    assert len(adapter.feedback) == 1
    assert adapter.feedback[0]["issues"] == [
        {
            "path": ["report", "findings", 0, field, 0],
            "type": "protocol_violation",
            "message": message,
            "value": adapter.bad_reference,
            "allowed": domain,
        }
    ]
