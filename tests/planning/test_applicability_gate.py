"""Activity matching is host state, never an LLM true claim or permission grant."""

import json
import shutil
import sqlite3

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from test_governance_runtime import AdoptionAdapter, seed
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait

from specflow.contract_review.common import canonical, digest
from specflow.planning.applicability import (
    activity_confirmation,
    evaluate,
    guard_confirmation,
)
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.protocol import S3_ACTION, CreatePlanning


def activities(*values):
    return {"version": "task-activities.v1", "activities": sorted(set(values))}


def guard(*required, remaining=(), scope="required"):
    return {
        "version": "activity-guard.v1",
        "scope": scope,
        "required_activities": sorted(set(required)),
        "remaining_conditions": list(remaining),
    }


def body_and_receipt(value):
    body = {
        "text": "经验",
        "applicability": "制定配置方案时使用",
        "source_refs": [],
        "applicability_guard": value,
    }
    receipt = {
        "applicability_confirmation": {
            **guard_confirmation(body),
            "universal_confirmed": value.get("scope") == "universal",
        }
    }
    return body, receipt


@pytest.mark.parametrize(
    "current,required,status",
    [
        (["investigate"], ["investigate"], "match"),
        (["investigate"], ["plan_configuration_change"], "mismatch"),
        (["investigate", "plan_configuration_change"], ["plan_configuration_change"], "match"),
        (["investigate"], ["investigate", "plan_configuration_change"], "mismatch"),
    ],
)
def test_host_subset_matching(current, required, status):
    task = activities(*current)
    body, receipt = body_and_receipt(guard(*required))
    frozen = {
        "task_activities": task,
        "task_activity_confirmation": activity_confirmation(task, "control_create"),
        "project_permissions": ["write_config"],
        "model_assessment": "true",
    }
    assert evaluate(frozen, body, receipt)["status"] == status


@pytest.mark.parametrize(
    "patch,gap",
    [
        ({"applicability_guard": None}, "guard_missing"),
        ({"applicability_guard": {"version": "unknown"}}, "guard_version_unknown"),
        ({"applicability_guard": guard()}, "required_activities_empty"),
    ],
)
def test_invalid_guard_cannot_be_repaired_by_supplement(patch, gap):
    task = activities("investigate")
    body, receipt = body_and_receipt(guard("investigate"))
    result = evaluate(
        {
            "task_activities": task,
            "task_activity_confirmation": activity_confirmation(task, "control_create"),
        },
        {**body, **patch},
        receipt,
        {"confirmation_id": "fake"},
    )
    assert result["status"] == "unknown" and gap in result["gaps"]
    assert not result["supplement_eligible"]


def test_universal_and_remaining_conditions_need_distinct_confirmation():
    task = activities("investigate")
    frozen = {
        "task_activities": task,
        "task_activity_confirmation": activity_confirmation(task, "control_create"),
    }
    body, receipt = body_and_receipt(guard(scope="universal", remaining=["业务政策仍有效"]))
    assert evaluate(frozen, body, receipt)["status"] == "unknown"
    assert evaluate(frozen, body, receipt)["supplement_eligible"]
    assert evaluate(frozen, body, receipt, {"confirmation_id": "host"})["status"] == "match"
    receipt["applicability_confirmation"]["universal_confirmed"] = False
    assert evaluate(frozen, body, receipt)["status"] == "unknown"
    frozen.pop("task_activity_confirmation")
    assert "task_activities_unconfirmed" in evaluate(frozen, body, receipt)["gaps"]


class GuardAdapter(AdoptionAdapter):
    def __init__(self, value=None):
        super().__init__()
        self.guard = value or guard("investigate")
        self.on_adoption = None

    def action(self, data):
        value = super().action(data)
        for proposal in value.get("memory_proposals", []):
            proposal["applicability_guard"] = self.guard
        if value.get("memory_uses") and self.on_adoption:
            self.on_adoption(data, value)
        return value


def approve_guard(client, project, entry, key="guard-review", **patch):
    return client.post(
        f"/api/v1/projects/{project}/knowledge/{entry['id']}/reviews",
        json={
            "expected_revision": entry["revision"],
            "candidate_hash": entry["candidate_hash"],
            "source_fingerprint": entry["source_fingerprint"],
            "operation": "approve",
            "reason": "控制端核对原文与条件",
            "confirmed_applicability_guard": True,
            "confirmed_original_text": True,
            "confirmed_universal": entry["applicability_guard"]["scope"] == "universal",
            **patch,
        },
        headers={"Idempotency-Key": key},
    )


def create_reuse(client, body, task, key="reuse"):
    response = client.post(
        "/api/v1/planning-requests",
        json={**body, "task_activities": task},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    return response.json()


def confirmation(client, review_id, entry_id, operation, key):
    route = (
        f"/api/v1/planning-requests/{review_id}/knowledge/{entry_id}/applicability-confirmations"
    )
    view = client.get(route)
    assert view.status_code == 200, view.text
    view = view.json()
    payload = {
        "expected_input_id": view["input_id"],
        "expected_input_hash": view["input_hash"],
        "expected_control_version": view["control_version"],
        "expected_revision": view["entry_revision"],
        "candidate_hash": view["candidate_hash"],
        "review_receipt_id": view["review_receipt_id"],
        "operation": operation,
        "reason": "本次核对剩余业务前提",
    }
    return client.post(route, json=payload, headers={"Idempotency-Key": key}), route, payload


@pytest.mark.parametrize(
    "task,status",
    [
        (activities("investigate"), "mismatch"),
        (activities("investigate", "plan_configuration_change"), "match"),
    ],
)
def test_real_worker_true_claim_does_not_override_activity_gate(
    app_client, fixed_git, task, status
):
    adapter = GuardAdapter(guard("plan_configuration_change"))
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        created = create_reuse(client, body, task)
        final = wait(client, created["planning_id"], ("delivered", "failed", "blocked_runtime"))
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            adopted = conn.exec_driver_sql(
                "SELECT payload FROM contract_review_events "
                "WHERE review_id=? AND event_type='adopted'",
                (created["planning_id"],),
            ).all()
            calls = [
                {**json.loads(row[1]), "call_id": row[0]}
                for row in conn.exec_driver_sql(
                    "SELECT c.id,c.body FROM contract_review_calls c JOIN contract_review_jobs j "
                    "ON c.job_id=j.id WHERE j.review_id=?",
                    (created["planning_id"],),
                ).all()
            ]
            claiming = [
                call
                for call in calls
                if call.get("result") and '"adopted"' in call["result"].get("content", "")
            ]
            assert len(claiming) == 1
            call = claiming[0]
            wire = json.loads(call["projection"]["payload"]["messages"][1]["content"])
            projected = next(
                item["result"]["candidate"]
                for item in wire["observations"]
                if item["result"].get("candidate")
            )
            assert projected["applicability_guard"] == entry["applicability_guard"]
            assert projected["applicability_assessment"]["status"] == status
            assert wire["task_activities"] == task
            acceptance = domain.store.row(
                conn, "SELECT * FROM planning_acceptances WHERE call_id=:id", id=call["call_id"]
            )
            if status == "match":
                assert final["phase"] == "delivered" and len(adopted) == 1 and acceptance
            else:
                assert not adopted and acceptance is None
                assert "KNOWLEDGE_APPLICABILITY_MISMATCH" in canonical(final)
                projected_sequence = wire["checkpoint_sequence"]
                assert final["checkpoint_sequence"] == projected_sequence


def test_supplement_is_scoped_revocable_idempotent_and_cannot_cover_mismatch(app_client, fixed_git):
    adapter = GuardAdapter(guard("investigate", remaining=["当前政策有效"]))
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        task = create_reuse(client, body, activities("investigate"))
        wait(client, task["planning_id"], ("delivered",))
        response, route, payload = confirmation(
            client, task["planning_id"], entry["id"], "confirm", "c1"
        )
        assert response.status_code == 201, response.text
        assert response.json()["applicability_assessment"]["status"] == "match"
        assert response.json()["actor_verified"] is False
        lookup_body = {
            "operation": "knowledge.applicability.confirm",
            "scope": {
                "parent_kind": "knowledge",
                "project_id": body["project_id"],
                "parent_id": entry["id"],
                "planning_id": task["planning_id"],
            },
            "command_id": "c1",
            "idempotency_key": "c1",
        }
        lookup = client.post("/api/v1/command-receipts/lookup", json=lookup_body)
        assert lookup.status_code == 200 and lookup.json()["receipt_state"] == "recorded"
        assert lookup.json()["receipt"]["confirmation_id"] == response.json()["confirmation_id"]
        assert "applicability_assessment" not in lookup.json()["receipt"]
        assert (
            client.post(
                "/api/v1/command-receipts/lookup",
                json={**lookup_body, "operation": "knowledge.applicability.withdraw"},
            ).status_code
            == 422
        )
        assert (
            client.post(route, json=payload, headers={"Idempotency-Key": "c1"}).json()
            == response.json()
        )
        second = create_reuse(client, body, activities("investigate"), "second-input")
        other = client.get(route.replace(task["planning_id"], second["planning_id"])).json()
        assert other["applicability_assessment"]["status"] == "unknown"
        withdrawn, _, _ = confirmation(client, task["planning_id"], entry["id"], "withdraw", "w1")
        assert withdrawn.status_code == 201
        assert withdrawn.json()["applicability_assessment"]["status"] == "unknown"
        renewed = approve_guard(client, body["project_id"], entry, "new-review")
        assert renewed.status_code == 201
        stale = client.post(route, json=payload, headers={"Idempotency-Key": "stale-review"})
        assert stale.status_code == 409


def test_create_identity_preserves_legacy_missing_fields_and_normalizes_set():
    raw = {
        "project_id": "p",
        "request": "read",
        "source": {"kind": "git_commit", "commit_sha": "a" * 40},
        "execution_profile_id": "test",
    }
    request = CreatePlanning.model_validate(raw)
    assert request.identity_payload() == raw
    first = CreatePlanning.model_validate(
        {
            **raw,
            "task_activities": {
                "version": "task-activities.v1",
                "activities": ["investigate", "investigate", "plan_configuration_change"],
            },
        }
    )
    second = CreatePlanning.model_validate(
        {**raw, "task_activities": activities("plan_configuration_change", "investigate")}
    )
    assert digest(first.identity_payload()) == digest(second.identity_payload())


@pytest.mark.parametrize(
    "field", ["task_activities", "task_activity_confirmation", "applicability_confirmation"]
)
def test_model_cannot_write_control_confirmation_state(field):
    value = {
        "schema_version": "planning.s2.v1",
        "action": "record_progress",
        field: {"status": "true", "actor_verified": True},
    }
    with pytest.raises(ValueError):
        S3_ACTION.validate_python(value)


def test_api_new_input_rebinds_activities_without_inheriting_supplement(
    app_client, fixed_git, tmp_path
):
    adapter = GuardAdapter(guard("investigate", remaining=["当前业务政策有效"]))
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        task = create_reuse(client, body, activities("investigate"))
        wait(client, task["planning_id"], ("delivered",))
        response, route, payload = confirmation(
            client, task["planning_id"], entry["id"], "confirm", "bind"
        )
        assert response.status_code == 201
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            old_body = domain.store.row(
                conn, "SELECT body FROM contract_review_inputs WHERE id=:id", id=task["input_id"]
            )["body"]
        current = get(client, task["planning_id"])
        revision = client.post(
            f"/api/v1/planning-requests/{task['planning_id']}/revisions",
            json={
                "expected_input_id": current["input_id"],
                "expected_control_version": current["control_version"],
                "request": "只调查最新输入的当前政策",
                "reason": "控制端明确本次目标",
                "task_activities": activities("investigate"),
            },
            headers={"Idempotency-Key": "activity-revision"},
        )
        assert revision.status_code == 202, revision.text
        view = client.get(route).json()
        assert view["input_id"] != task["input_id"]
        assert view["applicability_assessment"]["status"] == "unknown"
        assert view["applicability_assessment"]["supplement_receipt_id"] is None
        assert (
            client.post(route, json=payload, headers={"Idempotency-Key": "old-input"}).status_code
            == 409
        )
        with domain.store.read() as conn:
            assert (
                domain.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=task["input_id"],
                )["body"]
                == old_body
            )
            new = json.loads(
                domain.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=view["input_id"],
                )["body"]
            )
            assert new["task_activity_confirmation"]["source"] == "control_revise"
            assert new["task_activities"] == activities("investigate")
        client.headers.pop("X-API-Key")
        assert client.get(route).status_code == 401
        client.headers["X-API-Key"] = "s2-key"
        other_root = tmp_path / "other-repo"
        shutil.copytree(fixed_git[0], other_root)
        project_response = client.post(
            "/api/v1/projects", json={"name": "other", "repository_path": str(other_root)}
        )
        assert project_response.status_code == 201, project_response.text
        other_project = project_response.json()["id"]
        other = client.post(
            "/api/v1/planning-requests",
            json={**body, "project_id": other_project},
            headers={"Idempotency-Key": "foreign-task"},
        ).json()
        foreign_route = route.replace(task["planning_id"], other["planning_id"])
        assert client.get(foreign_route).status_code == 404


@pytest.mark.parametrize("withdraw", [False, True])
def test_inflight_supplement_rechecked_before_acceptance(app_client, fixed_git, withdraw):
    adapter = GuardAdapter(guard("investigate", remaining=["当前业务政策有效"]))
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        receipts = []

        def on_adoption(data, value):
            if receipts:
                return
            domain = app.state.contract_reviews.planning
            with domain.store.read() as conn:
                review_id = domain.store.row(
                    conn,
                    "SELECT review_id FROM contract_review_inputs WHERE id=:id",
                    id=data["input_id"],
                )["review_id"]
            response, _, _ = confirmation(client, review_id, entry["id"], "confirm", "inflight-c")
            assert response.status_code == 201, response.text
            receipts.append(response.json())
            if withdraw:
                response, _, _ = confirmation(
                    client, review_id, entry["id"], "withdraw", "inflight-w"
                )
                assert response.status_code == 201, response.text

        adapter.on_adoption = on_adoption
        task = create_reuse(client, body, activities("investigate"))
        final = wait(client, task["planning_id"], ("delivered", "failed", "blocked_runtime"))
        assert len(receipts) == 1
        with app.state.contract_reviews.store.read() as conn:
            count = conn.exec_driver_sql(
                "SELECT count(*) FROM contract_review_events WHERE "
                "review_id=? AND event_type='adopted'",
                (task["planning_id"],),
            ).scalar_one()
        assert count == (0 if withdraw else 1)
        if withdraw:
            assert "KNOWLEDGE_APPLICABILITY_UNKNOWN" in canonical(final)
        else:
            assert final["phase"] == "delivered"


@pytest.mark.parametrize(
    "legacy",
    [
        "input",
        "profile_match",
        "profile_mismatch",
        "profile_missing_input",
        "candidate",
        "approval",
    ],
)
def test_legacy_cannot_bypass_new_adoption_gate(app_client, fixed_git, legacy):
    adapter = GuardAdapter(
        guard("plan_configuration_change") if legacy == "profile_mismatch" else None
    )
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        approved = approve_guard(client, body["project_id"], entry)
        assert approved.status_code == 201
        domain = app.state.contract_reviews.planning
        if legacy in ("candidate", "approval"):
            with domain.store.transaction() as conn:
                if legacy == "candidate":
                    candidate = dict(entry)
                    row = domain.store.row(
                        conn,
                        "SELECT body FROM project_knowledge_entries WHERE id=:id",
                        id=entry["id"],
                    )
                    candidate = json.loads(row["body"])
                    candidate.pop("applicability_guard")
                    domain.store.execute(
                        conn,
                        "UPDATE project_knowledge_entries SET body=:body WHERE id=:id",
                        id=entry["id"],
                        body=canonical(candidate),
                    )
                else:
                    receipt = approved.json()["review_receipt"]
                    receipt.pop("applicability_confirmation")
                    domain.store.execute(
                        conn,
                        "UPDATE project_knowledge_reviews SET body=:body WHERE id=:id",
                        id=receipt["review_receipt_id"],
                        body=canonical(receipt),
                    )
        if legacy.startswith("profile_"):
            from specflow.planning.protocol import registered_profile

            domain.profiles["s2-test"] = registered_profile(
                {"profile_id": "s2-test", "engine_version": "planning-engine.s3"}
            )
            original_action = adapter.action

            def old_action(data):
                value = original_action(data)
                for use in value.get("memory_uses", []):
                    use.pop("assessment", None)
                return value

            adapter.action = old_action
        adapter.entry = entry["id"]
        payload = {**body, "task_activities": activities("investigate")}
        if legacy in ("input", "profile_missing_input"):
            payload.pop("task_activities")
        created = client.post(
            "/api/v1/planning-requests", json=payload, headers={"Idempotency-Key": "legacy-use"}
        )
        assert created.status_code == 202
        final = wait(
            client, created.json()["planning_id"], ("delivered", "failed", "blocked_runtime")
        )
        if legacy == "profile_match":
            # A legacy schema can use a newly confirmed candidate, but cannot skip the gate.
            assert final["phase"] == "delivered", canonical(final)
        elif legacy == "profile_mismatch":
            assert "KNOWLEDGE_APPLICABILITY_MISMATCH" in canonical(final)
        else:
            assert "KNOWLEDGE_APPLICABILITY_UNKNOWN" in canonical(final)
        assert (
            client.get(f"/api/v1/projects/{body['project_id']}/knowledge/{entry['id']}").status_code
            == 200
        )


def test_capture_resume_revalidates_withdrawn_approval_without_duplicate_adoption(
    app_client, fixed_git
):
    adapter = GuardAdapter()
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        approved = approve_guard(client, body["project_id"], entry)
        assert approved.status_code == 201
        domain = app.state.contract_reviews.planning
        triggered = []

        def fail_adoption_commit(conn):
            if triggered:
                return
            adopted = conn.exec_driver_sql(
                "SELECT json_extract(payload,'$.entry_id') FROM "
                "contract_review_events WHERE event_type='adopted' ORDER BY rowid DESC LIMIT 1"
            ).first()
            if adopted:
                call = conn.exec_driver_sql(
                    "SELECT id,body FROM contract_review_calls WHERE "
                    "status='accepted' AND json_extract(body,'$.result.content') LIKE '%adopted%' "
                    "ORDER BY rowid DESC LIMIT 1"
                ).first()
                triggered.append((call[0], json.loads(call[1])))
                raise OperationalError("COMMIT", {}, sqlite3.OperationalError("database is locked"))

        event.listen(domain.store.database.engine, "commit", fail_adoption_commit)
        adapter.entry = entry["id"]
        try:
            task = create_reuse(client, body, activities("investigate"))
            blocked = wait(client, task["planning_id"], ("blocked_runtime",))
            assert blocked["error_code"] == "DATABASE_BUSY", canonical(blocked)
            assert len(triggered) == 1
            original_call = triggered[0][0]
            with domain.store.read() as conn:
                captured = domain.store.row(
                    conn, "SELECT * FROM contract_review_calls WHERE id=:id", id=original_call
                )
                assert captured["status"] == "response_recorded"
                saved_result = json.loads(captured["body"])["result"]
            withdrawn = approve_guard(
                client, body["project_id"], entry, "withdraw-approval", operation="withdraw"
            )
            assert withdrawn.status_code == 201
            response = client.post(
                f"/api/v1/planning-requests/{task['planning_id']}/resume",
                json={
                    "expected_input_id": blocked["input_id"],
                    "expected_control_version": blocked["control_version"],
                    "reason": "恢复已保存响应并重新核对最新审批",
                },
                headers={"Idempotency-Key": "resume-capture"},
            )
            assert response.status_code == 202, response.text
            final = wait(client, task["planning_id"], ("blocked_runtime", "failed"))
            assert "KNOWLEDGE_APPLICABILITY_UNKNOWN" in canonical(final), canonical(final)
            with domain.store.read() as conn:
                original = domain.store.row(
                    conn, "SELECT * FROM contract_review_calls WHERE id=:id", id=original_call
                )
                assert json.loads(original["body"])["result"] == saved_result
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_acceptances WHERE call_id=?",
                        (original_call,),
                    ).scalar_one()
                    == 0
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM contract_review_events WHERE review_id=? "
                        "AND event_type='adopted'",
                        (task["planning_id"],),
                    ).scalar_one()
                    == 0
                )
                assert final["checkpoint_sequence"] == blocked["checkpoint_sequence"]
        finally:
            event.remove(domain.store.database.engine, "commit", fail_adoption_commit)


def test_success_receipt_replays_after_approval_withdrawal_without_new_writes(
    app_client, fixed_git
):
    from specflow.planning.acceptance import ValidatedDelta, accept_result_in_tx

    adapter = GuardAdapter()
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        adapter.entry = entry["id"]
        task = create_reuse(client, body, activities("investigate"))
        wait(client, task["planning_id"], ("delivered",))
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            call = (
                conn.exec_driver_sql(
                    "SELECT c.id,c.body,a.body AS action FROM contract_review_calls c "
                    "JOIN contract_review_jobs j ON c.job_id=j.id "
                    "JOIN contract_review_actions a ON a.call_id=c.id WHERE j.review_id=? "
                    "AND json_extract(c.body,'$.result.content') LIKE '%adopted%'",
                    (task["planning_id"],),
                )
                .mappings()
                .one()
            )
            call = dict(call)
        assert (
            approve_guard(
                client, body["project_id"], entry, "withdraw-after-success", operation="withdraw"
            ).status_code
            == 201
        )
        before = get(client, task["planning_id"])
        with domain.store.transaction() as conn:
            counts = [
                conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one()
                for table in (
                    "planning_acceptances",
                    "contract_review_events",
                    "planning_checkpoints",
                )
            ]
            result = accept_result_in_tx(
                conn,
                domain,
                None,
                {"review_id": task["planning_id"]},
                {"call_id": call["id"], "result": json.loads(call["body"])["result"]},
                0,
                ValidatedDelta("action", call["action"]),
            )
            assert result["duplicate"] is True
            assert counts == [
                conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one()
                for table in (
                    "planning_acceptances",
                    "contract_review_events",
                    "planning_checkpoints",
                )
            ]
        assert (
            get(client, task["planning_id"])["checkpoint_sequence"] == before["checkpoint_sequence"]
        )


@pytest.mark.parametrize("omitted", ["applicability_guard", "applicability_assessment"])
def test_complete_wire_must_include_guard_and_host_assessment(
    app_client, fixed_git, monkeypatch, omitted
):
    adapter = GuardAdapter()
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve_guard(client, body["project_id"], entry).status_code == 201
        domain = app.state.contract_reviews.planning
        original = domain.knowledge.refresh_assessments

        def omit_from_wire(conn, context, projection):
            original(conn, context, projection)
            for observation in projection["observations"]:
                if observation["result"].get("candidate"):
                    observation["result"]["candidate"].pop(omitted)

        monkeypatch.setattr(domain.knowledge, "refresh_assessments", omit_from_wire)
        adapter.entry = entry["id"]
        task = create_reuse(client, body, activities("investigate"))
        final = wait(client, task["planning_id"], ("blocked_runtime", "failed"))
        assert "KNOWLEDGE_COMPLETE_CONDITIONS_REQUIRED" in canonical(final)
        with domain.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_events WHERE "
                    "review_id=? AND event_type='adopted'",
                    (task["planning_id"],),
                ).scalar_one()
                == 0
            )
