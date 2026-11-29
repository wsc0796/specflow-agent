"""Host completion/correction intents produce pending-review experience on the shared worker."""

import json
import time

from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait
from test_s3 import s3_create
from test_s3_faults import ProposalAdapter

from specflow.contract_review.common import canonical
from specflow.planning.governance_protocol import GOVERNANCE_VERSION


class ExperienceAdapter(ProposalAdapter):
    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") != "extraction":
            return super().complete(payload)
        self.requests.append(data)
        refs = [
            ref["evidence_id"]
            for item in data["observations"]
            for ref in item["result"].get("evidence", [])
        ]
        return {
            "content": canonical(
                {
                    "memory_proposals": [
                        {
                            "proposal_key": "investigation-method",
                            "kind": "procedure",
                            "text": "先核对固定原文，再确认当前政策。"
                            if not data.get("corrects_entry_id")
                            else "先确认当前政策，再按纠正范围核对固定原文。",
                            "applicability": "同项目、同来源版本，当前需求与条件均已核对。",
                            "applicability_guard": {
                                "version": "activity-guard.v1",
                                "scope": "required",
                                "required_activities": ["investigate"],
                                "remaining_conditions": [],
                            },
                            "evidence_refs": refs,
                            "origin_refs": data["source_receipts"],
                            "counterexamples": ["当前需求已取消时不能继续执行旧义务。"],
                            **(
                                {"corrects_entry_id": data["corrects_entry_id"]}
                                if data.get("corrects_entry_id")
                                else {}
                            ),
                            "execution_status": "NOT_RUN",
                        }
                    ]
                }
            ),
            "usage": {"input_tokens": 4, "output_tokens": 6},
        }

    def action(self, data):
        pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
        if pending:
            return self.wrap(
                "record_progress",
                dispositions=[
                    {
                        "item_id": item["item_id"],
                        "outcome": "kept",
                        "reason": "按当前纠正复核，未自动继承批准。",
                    }
                    for item in pending
                ],
            )
        value = super().action(data)
        value.pop("memory_proposals", None)
        return value


def await_entries(client, project_id, count):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/projects/{project_id}/knowledge")
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        if len(items) == count:
            return items
        time.sleep(0.02)
    with client.app.state.contract_reviews.store.read() as conn:
        diagnostics = {
            "entries": items,
            "jobs": [
                tuple(row)
                for row in conn.exec_driver_sql(
                    "SELECT status,error_code FROM contract_review_jobs"
                ).all()
            ],
            "intents": [
                tuple(row)
                for row in conn.exec_driver_sql(
                    "SELECT kind,status,json_extract(body,'$.blocked_reason') FROM "
                    "planning_governance_records"
                ).all()
            ],
            "postprocessing": [
                tuple(row)
                for row in conn.exec_driver_sql(
                    "SELECT status,json_extract(body,'$.error_code') FROM planning_postprocessing"
                ).all()
            ],
        }
    raise AssertionError(canonical(diagnostics))


def human_approve(client, project, entry, key):
    return client.post(
        f"/api/v1/projects/{project}/knowledge/{entry['id']}/reviews",
        json={
            "expected_revision": entry["revision"],
            "candidate_hash": entry["candidate_hash"],
            "source_fingerprint": entry["source_fingerprint"],
            "operation": "approve",
            "reason": "人工核对当前完整内容与来源。",
            "confirmed_applicability_guard": True,
            "confirmed_original_text": True,
        },
        headers={"Idempotency-Key": key},
    )


def test_task_completion_automatically_queues_accounted_extraction_and_pending_review(
    app_client, fixed_git
):
    adapter = ExperienceAdapter()
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        accepted, body = s3_create(client, fixed_git)
        first = wait(client, accepted["planning_id"], ("delivered",))
        entries = await_entries(client, body["project_id"], 1)
        entry = entries[0]
        assert entry["review_status"] == "pending_review" and not entry["reusable"]
        assert entry["kind"] == "procedure" and entry["execution_status"] == "NOT_RUN"
        assert entry["origin_refs"] and entry["source_refs"]
        task = get(client, accepted["planning_id"])
        assert task["phase"] == "delivered" and task["current_plan_id"] == first["current_plan_id"]
        background = client.get(
            f"/api/v1/planning-requests/{accepted['planning_id']}/background-jobs"
        ).json()["items"]
        extraction = next(item for item in background if item["purpose"] == "memory_extraction")
        assert (
            extraction["status"] == "completed" and extraction["call_id"] and extraction["step_id"]
        )
        assert any(
            item.get("model_protocol", {}).get("response_kind") == "extraction"
            for item in adapter.requests
        )
        with app.state.contract_reviews.store.read() as conn:
            jobs = [
                json.loads(row[0])
                for row in conn.exec_driver_sql("SELECT body FROM contract_review_jobs").fetchall()
            ]
            assert sum(item.get("purpose") == "memory_extraction" for item in jobs) == 1
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_budget_accounts"
                ).scalar_one()
                == 1
            )
        assert human_approve(client, body["project_id"], entry, "approve-auto").json()["reusable"]


def test_human_correction_produces_new_pending_object_without_inheriting_approval(
    app_client, fixed_git
):
    adapter = ExperienceAdapter()
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        accepted, body = s3_create(client, fixed_git)
        wait(client, accepted["planning_id"], ("delivered",))
        old = await_entries(client, body["project_id"], 1)[0]
        approval = human_approve(client, body["project_id"], old, "approve-original")
        assert approval.status_code == 201 and approval.json()["reusable"]
        current = get(client, accepted["planning_id"])
        request = {
            "expected_revision": old["revision"],
            "candidate_hash": old["candidate_hash"],
            "context_input_id": current["input_id"],
            "control_version": current["control_version"],
            "correction_text": "当前业务政策应先确认，不能机械沿用上次顺序。",
            "source_receipts": current["source_receipts"],
        }
        route = f"/api/v1/projects/{body['project_id']}/knowledge/{old['id']}/revisions"
        headers = {"Idempotency-Key": "correct-original"}
        result = client.post(route, json=request, headers=headers)
        assert result.status_code == 202, result.text
        assert client.post(route, json=request, headers=headers).json() == result.json()
        entries = await_entries(client, body["project_id"], 2)
        new = next(item for item in entries if item["id"] != old["id"])
        assert new["revision"] == old["revision"] + 1
        assert new["corrects_entry_id"] == old["id"]
        assert new["review_status"] == "pending_review" and not new["approval_valid"]
        assert new["execution_status"] == "NOT_RUN"
        detail = client.get(f"/api/v1/projects/{body['project_id']}/knowledge/{old['id']}").json()
        assert detail["review_receipt"]["review_receipt_id"] == approval.json()["review_receipt_id"]
        assert not detail["approval_valid"] and not detail["reusable"]
        assert detail["review_receipt"] == approval.json()["review_receipt"]
        assert (
            detail["applicability_change"]["revision_request_id"]
            == result.json()["revision_request_id"]
        )
        assert detail["applicability_change"]["source_event_id"]
        revised = client.get(route + "/" + result.json()["revision_request_id"])
        assert revised.status_code == 200 and revised.json()["new_entry_id"] == new["id"]
        assert (
            client.post(
                route, json=request, headers={"Idempotency-Key": "competing-correction"}
            ).status_code
            == 409
        )
        assert human_approve(client, body["project_id"], new, "approve-corrected").json()[
            "reusable"
        ]


def test_real_user_revision_automatically_registers_correction_source_and_extraction(
    app_client, fixed_git
):
    adapter = ExperienceAdapter()
    with app_client(
        adapter, engine_version="planning-engine.s3", governance_version=GOVERNANCE_VERSION
    ) as (client, app):
        accepted, body = s3_create(client, fixed_git)
        wait(client, accepted["planning_id"], ("delivered",))
        await_entries(client, body["project_id"], 1)
        current = get(client, accepted["planning_id"])
        changed = client.post(
            f"/api/v1/planning-requests/{accepted['planning_id']}/revisions",
            json={
                "expected_input_id": current["input_id"],
                "expected_control_version": current["control_version"],
                "request": "更正调查方法：先明确当前政策，再核对现有源码。",
                "reason": "实际用户纠正。",
            },
            headers={"Idempotency-Key": "user-correction"},
        )
        assert changed.status_code == 202, changed.text
        final = wait(client, accepted["planning_id"], ("delivered",))
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            with app.state.contract_reviews.store.read() as conn:
                intents = [
                    json.loads(row[0])
                    for row in conn.exec_driver_sql(
                        "SELECT body FROM planning_governance_records WHERE input_id=? AND "
                        "kind='memory_extraction'",
                        (final["input_id"],),
                    ).fetchall()
                ]
            correction = [
                item
                for item in intents
                if any(source["kind"] == "user_correction" for source in item["source_receipts"])
            ]
            if correction and correction[0].get("entry_ids"):
                break
            time.sleep(0.02)
        assert len(correction) == 1 and correction[0]["entry_ids"]
        assert final["input_id"] == changed.json()["input_id"]
        extraction_wire = [
            item
            for item in adapter.requests
            if item.get("model_protocol", {}).get("response_kind") == "extraction"
        ]
        assert any(
            any(source["kind"] == "user_correction" for source in item["source_receipts"])
            for item in extraction_wire
        )
