"""W01 negative contracts and exact approvals against actual persisted origin."""

import copy
import json

import pytest
from pydantic import ValidationError

from specflow.changes.protocol import ApprovalRequest, ExecutionRequest, ReportProposalRequest
from specflow.contract_review.common import ReviewError, canonical


def proposal_request(version=1, **candidate):
    body = {
        "expected_version": version,
        "input_revision_id": "input",
        "report_revision_id": "report",
        "candidate": {
            "candidate_ref": "report",
            "work_item_refs": ["work"],
            "rationale": "Explain the public contract",
            "validation_profile_id": "documents",
            "edits": [{"action": "replace", "source_id": "source-doc", "new_text": "# After\n"}],
        },
    }
    body["candidate"].update(candidate)
    return ReportProposalRequest.model_validate(body)


def approved(changes):
    service, _ = changes
    _, proposal = service.propose("review", "contract_report", proposal_request(), "proposal")
    _, approval = service.approve(
        "review",
        "contract_report",
        proposal["proposal_id"],
        ApprovalRequest(
            expected_version=proposal["version"],
            decision="approve",
            proposal_hash=proposal["proposal_hash"],
            execute_validation=True,
            actor_label="local reviewer",
            reason="Exact diff reviewed",
        ),
        "approval",
    )
    return proposal, approval


def test_proposal_binds_real_hashes_diff_and_does_not_modify_original(changes):
    service, repository = changes
    request = proposal_request()
    receipt = service.propose("review", "contract_report", request, "proposal")
    assert receipt[0] == 201
    assert service.propose("review", "contract_report", request, "proposal") == receipt
    view = service.get_proposal("review", "contract_report", receipt[1]["proposal_id"])
    assert view["origin_kind"] == "contract_report" and view["origin_id"] == "report"
    assert "-# Before" in view["edits"][0]["diff"] and "+# After" in view["edits"][0]["diff"]
    assert view["edits"][0]["before_hash"] != view["edits"][0]["after_hash"]
    assert (repository / "docs/guide.md").read_bytes() == b"# Before\n"
    readmodel = service.list_proposable("review", "contract_report")
    assert [item["id"] for item in readmodel["ready_work_items"]] == ["work"]
    assert {item["source_id"] for item in readmodel["sources"]} == {"source-doc", "source-doc2"}


@pytest.mark.parametrize("source", ["source-code", "source-test"])
def test_implementation_or_test_source_cannot_be_relabelled(changes, source):
    service, _ = changes
    with pytest.raises(ReviewError, match="文档|示例") as caught:
        service.propose(
            "review",
            "contract_report",
            proposal_request(
                edits=[
                    {
                        "action": "replace",
                        "source_id": source,
                        "new_text": "safe-looking prose",
                    }
                ]
            ),
            "forbidden",
        )
    assert caught.value.status == 403


@pytest.mark.parametrize(
    "path",
    [
        "src/x.md",
        ".git/config",
        "docs/../src/x.md",
        "docs/AGENTS.md",
        "docs/PRN.md",
        "docs/guide.md",
        "examples/permissions.json",
    ],
)
def test_create_scope_existing_and_windows_aliases_fail(changes, path):
    service, _ = changes
    try:
        request = proposal_request(
            edits=[
                {
                    "action": "create",
                    "path": path,
                    "role": "documentation" if path.startswith("docs/") else "example",
                    "new_text": "text",
                }
            ]
        )
    except ValidationError:
        return
    with pytest.raises(ReviewError):
        service.propose("review", "contract_report", request, "forbidden")


def test_new_profile_explicit_capability_and_ready_gate(changes):
    service, _ = changes
    with pytest.raises(ReviewError) as caught:
        service.propose(
            "review", "contract_report", proposal_request(work_item_refs=["blocked"]), "blocked"
        )
    assert caught.value.code == "CHANGE_WORK_NOT_READY"
    service.configuration.enabled = False
    with pytest.raises(ReviewError) as caught:
        service.propose("review", "contract_report", proposal_request(), "off")
    assert caught.value.code == "WRITE_CAPABILITY_DISABLED"


def test_approval_schema_requires_actual_boolean_validation_permission():
    base = dict(
        expected_version=1,
        decision="approve",
        proposal_hash="a" * 64,
        reason="reviewed",
        actor_label="a",
    )
    for value in (False, "true", 1):
        with pytest.raises(ValidationError):
            ApprovalRequest(**base, execute_validation=value)


def test_revoke_and_policy_changes_invalidate_approval(changes):
    service, _ = changes
    proposal, approval = approved(changes)
    service.approve(
        "review",
        "contract_report",
        proposal["proposal_id"],
        ApprovalRequest(
            expected_version=approval["version"],
            decision="revoke",
            proposal_hash=proposal["proposal_hash"],
            actor_label="same key domain",
            reason="Stop before dispatch",
        ),
        "revoke",
    )
    with pytest.raises(ReviewError) as caught:
        service.execute(
            "review",
            "contract_report",
            ExecutionRequest(
                expected_version=4,
                proposal_id=proposal["proposal_id"],
                approval_id=approval["approval_id"],
            ),
            "execute",
        )
    assert caught.value.code == "CHANGE_APPROVAL_REVOKED"
    assert (
        service.get_proposal("review", "contract_report", proposal["proposal_id"])["status"]
        == "revoked"
    )


def test_cross_origin_and_stale_revision_are_rejected(changes):
    service, _ = changes
    proposal, approval = approved(changes)
    with pytest.raises(ReviewError) as caught:
        service.get_proposal("review", "planning_plan", proposal["proposal_id"])
    assert caught.value.status == 404
    with service.store.transaction() as conn:
        original = service.store.row(conn, "SELECT * FROM contract_review_inputs WHERE id='input'")
        frozen = copy.deepcopy(json.loads(original["body"]))
        service.store.execute(
            conn,
            "INSERT INTO contract_review_inputs "
            "VALUES ('input2','review',2,'snapshot',:body,'hash',:at)",
            body=canonical(frozen),
            at=original["created_at"],
        )
        service.store.execute(
            conn, "UPDATE contract_reviews SET current_input_id='input2' WHERE id='review'"
        )
    with pytest.raises(ReviewError) as caught:
        service.execute(
            "review",
            "contract_report",
            ExecutionRequest(
                expected_version=3,
                proposal_id=proposal["proposal_id"],
                approval_id=approval["approval_id"],
            ),
            "execute",
        )
    assert caught.value.code == "CHANGE_BASELINE_CHANGED"
