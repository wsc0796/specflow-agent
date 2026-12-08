"""Real app routing/authentication plus precise version/profile/expiry fences."""

import json

import pytest
from fastapi.testclient import TestClient
from test_proposals import approved, proposal_request

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.changes.protocol import ApprovalRequest, ExecutionRequest, PlanProposalRequest
from specflow.contract_review.common import ReviewError, canonical, digest


def test_actual_app_http_auth_strict_input_receipts_and_cross_origin(changes, tmp_path):
    service, repository = changes
    app = create_app(
        str(service.store.database.engine.url),
        tmp_path / "artifacts",
        ApiSecurity(api_key="write-test-key", allowed_repository_roots=(str(tmp_path),)),
        contract_review_profiles={},
        change_configuration=service.configuration,
    )
    route = "/api/v1/contract-reviews/review/change-proposals"
    with TestClient(app) as client:
        assert client.get(route).status_code == 401
        client.headers["X-API-Key"] = "write-test-key"
        directory = client.get(route)
        assert directory.status_code == 200, directory.text
        assert directory.json()["version"] == 1
        assert directory.json()["allowed_actions"]["write.propose"]["enabled"]
        original = client.get("/api/v1/contract-reviews/review/change-sources/source-doc")
        assert original.status_code == 200 and original.json()["current_text"] == "# Before\n"
        assert (
            client.get("/api/v1/contract-reviews/review/change-sources/source-code").status_code
            == 403
        )
        assert client.get(route + "?unknown=1").status_code == 422
        body = proposal_request().model_dump()
        malformed = {**body, "snapshot_id": "model-forged"}
        assert (
            client.post(route, json=malformed, headers={"Idempotency-Key": "bad"}).status_code
            == 422
        )
        response = client.post(route, json=body, headers={"Idempotency-Key": "http-propose"})
        assert response.status_code == 201, response.text
        receipt = response.json()
        assert (
            client.post(route, json=body, headers={"Idempotency-Key": "http-propose"}).json()
            == receipt
        )
        view = client.get(route + "/" + receipt["proposal_id"])
        assert view.status_code == 200 and view.json()["proposal_hash"] == receipt["proposal_hash"]
        approval = {
            "expected_version": receipt["version"],
            "operation": "approve",
            "proposal_hash": receipt["proposal_hash"],
            "reason": "Exact canonical approval",
            "actor_label": "local reviewer",
            "execute_validation": True,
        }
        approvals_route = route + "/" + receipt["proposal_id"] + "/approvals"
        accepted = client.post(
            approvals_route, json=approval, headers={"Idempotency-Key": "canonical-approval"}
        )
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["status"] == "approved"
        duplicate_fields = {**approval, "decision": "approve"}
        assert (
            client.post(
                approvals_route,
                json=duplicate_fields,
                headers={"Idempotency-Key": "duplicate-fields"},
            ).status_code
            == 422
        )
        legacy = {**approval, "decision": approval["operation"]}
        legacy.pop("operation")
        assert (
            client.post(
                approvals_route, json=legacy, headers={"Idempotency-Key": "canonical-approval"}
            ).json()
            == accepted.json()
        )
        approval_schema = app.openapi()["components"]["schemas"]["ApprovalRequest"]["properties"]
        assert "operation" in approval_schema and "decision" not in approval_schema
        other = client.get(
            "/api/v1/planning-requests/review/change-proposals/" + receipt["proposal_id"]
        )
        assert other.status_code == 404
        lookup = app.state.changes.lookup_receipt(
            "write.propose", {"parent_kind": "review", "parent_id": "review"}, "http-propose"
        )
        assert lookup["status"] == "recorded" and "new_text" not in canonical(lookup)
        assert lookup["receipt"]["proposal_id"] == receipt["proposal_id"]
    assert (repository / "docs/guide.md").read_bytes() == b"# Before\n"


def test_plan_origin_uses_plan_identity_and_never_impersonates_report(changes):
    service, _ = changes
    with service.store.transaction() as conn:
        row = service.store.row(conn, "SELECT body FROM contract_review_inputs WHERE id='input'")
        frozen = json.loads(row["body"])
        frozen["work_kind"] = "planning"
        service.store.execute(
            conn,
            "UPDATE contract_review_inputs SET body=:body WHERE id='input'",
            body=canonical(frozen),
        )
        plan = {
            "plan_id": "plan",
            "input_id": "input",
            "candidate_id": "plan-candidate",
            "payload": {
                "work_items": [
                    {
                        "id": "work",
                        "title": "Document planning",
                        "readiness": "ready",
                        "blockers": [],
                    }
                ]
            },
        }
        service.store.execute(
            conn,
            "INSERT INTO planning_requests"
            "(review_id,protocol_version,current_checkpoint_id,current_plan_id) "
            "VALUES ('review','planning.s2.v1','checkpoint','plan')",
        )
        service.store.execute(
            conn,
            "INSERT INTO planning_plans "
            "VALUES ('plan','review','input',1,'publication',:hash,:body)",
            hash=digest(plan),
            body=canonical(plan),
        )
    body = proposal_request().model_dump()
    body["plan_id"] = "plan"
    body.pop("report_revision_id")
    body["candidate"]["candidate_ref"] = "plan-candidate"
    _, receipt = service.propose(
        "review", "planning_plan", PlanProposalRequest.model_validate(body), "plan-proposal"
    )
    view = service.get_proposal("review", "planning_plan", receipt["proposal_id"])
    assert view["origin_kind"] == "planning_plan" and view["origin_id"] == "plan"
    assert view["candidate_ref"] == "plan-candidate"
    with pytest.raises(ReviewError) as caught:
        service.get_proposal("review", "contract_report", receipt["proposal_id"])
    assert caught.value.status == 404


@pytest.mark.parametrize(
    "change,code",
    [
        ("policy", "CHANGE_POLICY_CHANGED"),
        ("profile", "VALIDATION_PROFILE_CHANGED"),
        ("expiry", "CHANGE_APPROVAL_EXPIRED"),
        ("hash", "CHANGE_PROPOSAL_CHANGED"),
    ],
)
def test_each_binding_change_refuses_dispatch_with_no_execution(changes, change, code):
    service, _ = changes
    proposal, approval = approved(changes)
    if change == "policy":
        service.configuration.policy.max_files = 9
    elif change == "profile":
        service.configuration.validation_profiles["documents"].timeout_seconds = 12.0
    else:
        table = "change_approvals" if change == "expiry" else "change_proposals"
        target = approval["approval_id"] if change == "expiry" else proposal["proposal_id"]
        with service.store.transaction() as conn:
            value = json.loads(
                service.store.row(conn, f"SELECT body FROM {table} WHERE id=:id", id=target)["body"]
            )
            if change == "expiry":
                value["expires_at"] = "2000-01-01T00:00:00Z"
            else:
                value["edits"][0]["new_text"] = "Changed after exact approval"
            service.store.execute(
                conn,
                f"UPDATE {table} SET body=:body WHERE id=:id",
                id=target,
                body=canonical(value),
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
    assert caught.value.code == code
    with service.store.read() as conn:
        assert service.store.row(conn, "SELECT count(*) AS n FROM change_executions")["n"] == 0
        assert service.store.row(conn, "SELECT count(*) AS n FROM change_operations")["n"] == 0


def test_approval_key_is_bound_to_path_target_not_just_json(changes):
    service, _ = changes
    _, first = service.propose("review", "contract_report", proposal_request(), "one")
    _, second = service.propose("review", "contract_report", proposal_request(2), "two")
    # The same JSON except target path must never replay the first target's receipt.
    body = ApprovalRequest(
        expected_version=3,
        decision="approve",
        proposal_hash=first["proposal_hash"],
        reason="Exact",
        actor_label="fixture",
        execute_validation=True,
    )
    service.approve("review", "contract_report", first["proposal_id"], body, "approval")
    with pytest.raises(ReviewError) as caught:
        service.approve("review", "contract_report", second["proposal_id"], body, "approval")
    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"


def test_queue_expired_approval_fails_before_copy(changes):
    service, _ = changes
    proposal, approval = approved(changes)
    _, queued = service.execute(
        "review",
        "contract_report",
        ExecutionRequest(
            expected_version=3,
            proposal_id=proposal["proposal_id"],
            approval_id=approval["approval_id"],
        ),
        "execute",
    )
    with service.store.transaction() as conn:
        value = json.loads(
            service.store.row(
                conn, "SELECT body FROM change_approvals WHERE id=:id", id=approval["approval_id"]
            )["body"]
        )
        value["expires_at"] = "2000-01-01T00:00:00Z"
        service.store.execute(
            conn,
            "UPDATE change_approvals SET body=:body WHERE id=:id",
            body=canonical(value),
            id=approval["approval_id"],
        )
        assert service.claim_in_tx(conn, "boot") is None
    view = service.get_execution("review", "contract_report", queued["execution_id"])
    assert view["status"] == "failed" and view["error_code"] == "CHANGE_APPROVAL_EXPIRED"
    assert not (
        service.configuration.execution_root
        and __import__("pathlib").Path(service.configuration.execution_root).exists()
    )
