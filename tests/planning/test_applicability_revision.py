"""A legacy candidate becomes adoptable only through real revision and new approval."""

import json
import os
from pathlib import Path

from test_applicability_gate import activities, approve_guard, create_reuse
from test_automatic_experience import ExperienceAdapter, await_entries
from test_governance_runtime import AdoptionAdapter
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait
from test_s3 import s3_create

from specflow.contract_review.common import canonical, identity, now
from specflow.planning.governance_protocol import GOVERNANCE_VERSION


class LegacyRevisionAdapter(ExperienceAdapter):
    def __init__(self):
        super().__init__()
        self.entry = None
        self.complete_conditions = True

    def complete(self, payload):
        result = super().complete(payload)
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") == "extraction" and not data.get(
            "corrects_entry_id"
        ):
            value = json.loads(result["content"])
            for proposal in value["memory_proposals"]:
                proposal.pop("applicability_guard", None)
            return {**result, "content": canonical(value)}
        return result

    def action(self, data):
        if self.entry is not None:
            return AdoptionAdapter.action(self, data)
        return super().action(data)


def test_legacy_candidate_real_revision_new_guard_new_review_then_adoption(
    app_client, fixed_git, tmp_path
):
    adapter = LegacyRevisionAdapter()
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False},
    ) as (client, app):
        created, body = s3_create(client, fixed_git)
        wait(client, created["planning_id"], ("delivered",))
        old = await_entries(client, body["project_id"], 1)[0]
        assert old["applicability_guard"] is None
        domain = app.state.contract_reviews.planning
        old_receipt_id = identity("legacyreview")
        # Seed only a historical approval row, exactly the pre-gate shape. The
        # candidate itself came through real extraction/materialization above.
        with domain.store.transaction() as conn:
            receipt = {
                "review_receipt_id": old_receipt_id,
                "entry_id": old["id"],
                "entry_revision": old["revision"],
                "candidate_hash": old["candidate_hash"],
                "source_fingerprint": old["source_fingerprint"],
                "operation": "approve",
                "reason": "隔离历史批准fixture",
                "actor_verified": False,
                "created_at": now(),
            }
            conn.exec_driver_sql(
                "INSERT INTO project_knowledge_reviews VALUES (?,?,?,?,?,?,?,?)",
                (
                    old_receipt_id,
                    old["id"],
                    old["revision"],
                    old["candidate_hash"],
                    old["source_fingerprint"],
                    "approve",
                    canonical(receipt),
                    receipt["created_at"],
                ),
            )
        old_detail = client.get(
            f"/api/v1/projects/{body['project_id']}/knowledge/{old['id']}"
        ).json()
        assert old_detail["review_status"] == "approved" and not old_detail["reusable"]
        current = get(client, created["planning_id"])
        route = f"/api/v1/projects/{body['project_id']}/knowledge/{old['id']}/revisions"
        correction = client.post(
            route,
            json={
                "expected_revision": old["revision"],
                "candidate_hash": old["candidate_hash"],
                "context_input_id": current["input_id"],
                "control_version": current["control_version"],
                "correction_text": "补齐适用活动：仅适用于调查现状，仍须核对当前原文。",
                "source_receipts": current["source_receipts"],
            },
            headers={"Idempotency-Key": "legacy-real-revision"},
        )
        assert correction.status_code == 202, correction.text
        entries = await_entries(client, body["project_id"], 2)
        new = next(entry for entry in entries if entry["id"] != old["id"])
        assert new["corrects_entry_id"] == old["id"]
        assert new["revision"] == old["revision"] + 1
        assert new["applicability_guard"]["required_activities"] == ["investigate"]
        assert new["review_status"] == "pending_review" and new["review_receipt"] is None
        adapter.entry = new["id"]
        unreviewed = create_reuse(client, body, activities("investigate"), "before-new-review")
        blocked = wait(client, unreviewed["planning_id"], ("blocked_runtime", "failed"))
        assert blocked["error_code"] == "KNOWLEDGE_APPLICABILITY_UNKNOWN"
        approved = approve_guard(client, body["project_id"], new, "approve-new-revision")
        assert approved.status_code == 201, approved.text
        assert approved.json()["review_receipt_id"] != old_receipt_id
        accepted = create_reuse(client, body, activities("investigate"), "after-new-review")
        final = wait(client, accepted["planning_id"], ("delivered",))
        with domain.store.read() as conn:
            events = [
                dict(row)
                for row in conn.exec_driver_sql(
                    "SELECT * FROM contract_review_events WHERE review_id IN (?,?) ORDER BY rowid",
                    (unreviewed["planning_id"], accepted["planning_id"]),
                ).mappings()
            ]
            adopted = [row for row in events if row["event_type"] == "adopted"]
            assert len(adopted) == 1 and adopted[0]["review_id"] == accepted["planning_id"]
            calls = [
                dict(row)
                for row in conn.exec_driver_sql(
                    "SELECT c.* FROM contract_review_calls c JOIN contract_review_jobs j "
                    "ON c.job_id=j.id "
                    "WHERE j.review_id IN (?,?) ORDER BY c.rowid",
                    (unreviewed["planning_id"], accepted["planning_id"]),
                ).mappings()
            ]
        evidence = {
            "old_candidate": old,
            "legacy_approval_fixture": receipt,
            "old_view": old_detail,
            "revision": correction.json(),
            "new_candidate": new,
            "new_approval": approved.json(),
            "blocked_before_review": blocked,
            "accepted_after_review": final,
            "calls": calls,
            "events": events,
            "database": str(domain.store.database.engine.url.database),
        }
        path = tmp_path / "legacy-revision-chain.json"
        if os.environ.get("SPECFLOW_ACTIVITY_EVIDENCE_DIR"):
            path = Path(os.environ["SPECFLOW_ACTIVITY_EVIDENCE_DIR"]) / "legacy-revision-chain.json"
            assert not path.exists(), path
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
