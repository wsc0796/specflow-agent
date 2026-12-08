"""Governance approval and complete-condition gates on real API/worker/wire records."""

import json
import time

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait
from test_s3 import s3_create
from test_s3_faults import ProposalAdapter

from specflow.contract_review.common import canonical
from specflow.planning.governance_protocol import GOVERNANCE_VERSION


class AdoptionAdapter(ProposalAdapter):
    def __init__(self):
        super().__init__()
        self.entry = None
        self.complete_conditions = True

    def action(self, data):
        if self.entry is None:
            return super().action(data)
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        if self.complete_conditions and not any(
            item["result"].get("candidate") for item in data["observations"]
        ):
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "directory",
                    "level": "L2",
                    "path_prefix": "memory/" + self.entry,
                },
            )
        if not data["conclusions"]:
            refs = [
                ref["evidence_id"]
                for item in data["observations"]
                for ref in item["result"].get("evidence", [])
            ]
            return self.wrap(
                "record_progress",
                conclusions=[
                    {
                        "id": "adoption",
                        "statement": "已核对完整条件和当前原文。",
                        "evidence_refs": refs,
                    }
                ],
                memory_uses=[
                    {
                        "entry_id": self.entry,
                        "outcome": "adopted",
                        "reason": "当前同一固定入口，原文与适用条件匹配。",
                        "current_evidence_refs": refs,
                        "assessment": {
                            "status": "true",
                            "condition_refs": [data["input_id"], *refs],
                        },
                    }
                ],
            )
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


def seed(client, app, fixed_git):
    accepted, body = s3_create(client, fixed_git)
    wait(client, accepted["planning_id"], ("delivered",))
    project = body["project_id"]
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        items = client.get(f"/api/v1/projects/{project}/knowledge").json()["items"]
        if items:
            break
        time.sleep(0.02)
    assert items, "Governed background materialization did not finish"
    entry = items[0]
    return accepted, body, entry


def approve(client, project, entry, key="approve"):
    return client.post(
        f"/api/v1/projects/{project}/knowledge/{entry['id']}/reviews",
        json={
            "expected_revision": entry["revision"],
            "candidate_hash": entry["candidate_hash"],
            "source_fingerprint": entry["source_fingerprint"],
            "operation": "approve",
            "reason": "人工核对精确版本与来源。",
            "confirmed_applicability_guard": True,
            "confirmed_original_text": True,
        },
        headers={"Idempotency-Key": key},
    )


def test_review_is_exact_version_idempotent_and_receipt_is_body_free(app_client, fixed_git):
    with app_client(
        ProposalAdapter(),
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
    ) as (client, app):
        accepted, body, entry = seed(client, app, fixed_git)
        domain = app.state.contract_reviews.planning
        assert entry["review_status"] == "pending_review" and not entry["reusable"]
        with domain.store.read() as conn:
            frozen = json.loads(
                domain.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=accepted["input_id"],
                )["body"]
            )
            readable = domain.knowledge.available(conn, {"project_id": body["project_id"]}, frozen)
            assert len(readable) == 1
            assert readable[0]["applicability_assessment"]["status"] == "unknown"
        result = approve(client, body["project_id"], entry)
        assert result.status_code == 201, result.text
        assert result.json()["reusable"]
        assert approve(client, body["project_id"], entry).json() == result.json()
        lookup = client.post(
            "/api/v1/command-receipts/lookup",
            json={
                "operation": "knowledge.review",
                "scope": {
                    "parent_kind": "knowledge",
                    "project_id": body["project_id"],
                    "parent_id": entry["id"],
                },
                "command_id": "approve",
                "idempotency_key": "approve",
            },
        )
        assert lookup.status_code == 200 and lookup.json()["receipt_state"] == "recorded"
        assert entry["text"] not in canonical(lookup.json())
        changed = {**entry, "candidate_hash": "0" * 64}
        assert approve(client, body["project_id"], changed, "stale").status_code == 409
        with domain.store.transaction() as conn:
            row = domain.store.row(
                conn, "SELECT * FROM project_knowledge_entries WHERE id=:id", id=entry["id"]
            )
            changed_body = {**json.loads(row["body"]), "applicability": "different condition"}
            domain.store.execute(
                conn,
                "UPDATE project_knowledge_entries SET body=:body WHERE id=:id",
                body=canonical(changed_body),
                id=entry["id"],
            )
        detail = client.get(f"/api/v1/projects/{body['project_id']}/knowledge/{entry['id']}").json()
        assert not detail["approval_valid"] and not detail["reusable"]


def test_accepted_evidence_http_is_scoped_immutable_and_never_dispatches(app_client, fixed_git):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        wait(client, accepted["planning_id"], ("delivered",))
        prefix = f"/api/v1/planning-requests/{accepted['planning_id']}/evidence"
        listing = client.get(prefix)
        assert listing.status_code == 200, listing.text
        item = listing.json()["items"][0]
        (fixed_git[0] / "settings.ts").write_text("changed outside frozen commit", encoding="utf-8")
        assert client.get(prefix + "/" + item["evidence_id"]).json() == item
        assert item["input_id"] == accepted["input_id"] and item["applicability"] == "current"
        assert client.get(prefix + "/other-project-evidence").status_code == 404
        client.headers.pop("X-API-Key")
        assert client.get(prefix).status_code == 401


@pytest.mark.parametrize("execution_status", ["queued", "running", "unknown"])
def test_input_revision_is_busy_while_change_execution_is_unsettled(
    app_client, fixed_git, execution_status
):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        state = wait(client, accepted["planning_id"], ("delivered",))
        store = app.state.contract_reviews.store
        with store.transaction() as conn:
            conn.exec_driver_sql(
                "INSERT INTO change_proposals VALUES "
                "('cp',?,?, 'planning_plan','plan','hash','{}','now')",
                (accepted["planning_id"], accepted["input_id"]),
            )
            conn.exec_driver_sql(
                "INSERT INTO change_approvals VALUES ('ca','cp','approve','{}','now')"
            )
            conn.exec_driver_sql(
                "INSERT INTO change_executions VALUES ('ce',?,'cp','ca',?,NULL,NULL,'{}','now')",
                (accepted["planning_id"], execution_status),
            )
            before = conn.exec_driver_sql(
                "SELECT count(*) FROM contract_review_inputs"
            ).scalar_one()
        result = client.post(
            f"/api/v1/planning-requests/{accepted['planning_id']}/revisions",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "request": "仅查看，不修改。",
                "reason": "新需求。",
            },
            headers={"Idempotency-Key": "busy-revision"},
        )
        assert result.status_code == 409, result.text
        assert result.json()["error"]["code"] == "REVIEW_BUSY"
        with store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_inputs").scalar_one()
                == before
            )


@pytest.mark.parametrize("complete_conditions", [False, True])
def test_actual_worker_adoption_requires_full_l2_on_its_own_wire(
    app_client, fixed_git, complete_conditions
):
    adapter = AdoptionAdapter()
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert approve(client, body["project_id"], entry).status_code == 201
        adapter.entry, adapter.complete_conditions = entry["id"], complete_conditions
        body["task_activities"] = {"version": "task-activities.v1", "activities": ["investigate"]}
        created = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "adopt-task"}
        )
        assert created.status_code == 202, created.text
        planning_id = created.json()["planning_id"]
        state = wait(client, planning_id, ("delivered", "failed", "blocked_runtime"))
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            adopted = conn.exec_driver_sql(
                "SELECT payload FROM contract_review_events "
                "WHERE review_id=? AND event_type='adopted'",
                (planning_id,),
            ).fetchall()
            calls = [
                json.loads(row[0])
                for row in conn.exec_driver_sql(
                    "SELECT c.body FROM contract_review_calls c "
                    "JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=?",
                    (planning_id,),
                ).fetchall()
            ]
        if complete_conditions:
            assert state["phase"] == "delivered", canonical(state)
            assert len(adopted) == 1
            assert any(
                entry["applicability"] in canonical(call.get("projection", {})) for call in calls
            )
        else:
            assert state["phase"] in ("failed", "blocked_runtime")
            assert not adopted
            assert "KNOWLEDGE_COMPLETE_CONDITIONS_REQUIRED" in canonical(state)
