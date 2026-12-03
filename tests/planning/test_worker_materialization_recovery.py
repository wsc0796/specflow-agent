"""Application startup must drain durable postprocessing without another model accept."""

import json
import time

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait
from test_s3 import s3_create
from test_s3_faults import ProposalAdapter

from specflow.contract_review.common import ReviewError, canonical
from specflow.planning.governance_protocol import GOVERNANCE_VERSION


class NoModel:
    execution_mode = "test"

    def __init__(self):
        self.calls = 0

    def complete(self, payload):
        self.calls += 1
        raise AssertionError("Restart materialization must not call a model")


class MaterializationSetupAdapter(ProposalAdapter):
    """Finish unrelated automatic extraction before preparing a recovery fault."""

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") == "extraction":
            self.requests.append(data)
            return {
                "content": canonical({"memory_proposals": []}),
                "usage": {"input_tokens": 3, "output_tokens": 4},
            }
        return super().complete(payload)


def wait_setup_idle(client, base, planning_id):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        jobs = client.get(f"/api/v1/planning-requests/{planning_id}/background-jobs").json()[
            "items"
        ]
        with base.store.read() as conn:
            slot = conn.exec_driver_sql(
                "SELECT slot_call_id,slot_execution_instance_id,slot_discovery_call_id "
                "FROM contract_review_runtime WHERE id=1"
            ).one()
        if all(job["status"] == "completed" for job in jobs) and all(
            value is None for value in slot
        ):
            return
        time.sleep(0.02)
    pytest.fail(canonical({"background_jobs": jobs, "physical_slot": list(slot)}))


@pytest.mark.parametrize("pending_status", ["pending", "processing"])
def test_real_application_restart_drains_without_new_model_accept(
    app_client, fixed_git, pending_status
):
    profile = {"engine_version": "planning-engine.s3", "governance_version": GOVERNANCE_VERSION}
    with app_client(MaterializationSetupAdapter(), **profile) as (client, app):
        accepted, body = s3_create(client, fixed_git)
        state = wait(client, accepted["planning_id"], ("delivered",))
        base = app.state.contract_reviews
        wait_setup_idle(client, base, accepted["planning_id"])
        base.worker.close()
        with base.store.transaction() as conn:
            targets = conn.exec_driver_sql("SELECT id,status FROM planning_postprocessing").all()
            assert len(targets) == 1 and targets[0][1] == "completed"
            target_id = targets[0][0]
            conn.exec_driver_sql("DELETE FROM project_knowledge_entries")
            conn.exec_driver_sql(
                "UPDATE planning_postprocessing SET status=? WHERE id=?",
                (pending_status, target_id),
            )
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM project_knowledge_entries").scalar_one()
                == 0
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT status FROM planning_postprocessing WHERE id=?", (target_id,)
                ).scalar_one()
                == pending_status
            )
            assert all(
                value is None
                for value in conn.exec_driver_sql(
                    "SELECT slot_call_id,slot_execution_instance_id,slot_discovery_call_id "
                    "FROM contract_review_runtime WHERE id=1"
                ).one()
            )
            call_count = conn.exec_driver_sql(
                "SELECT count(*) FROM contract_review_calls"
            ).scalar_one()
    adapter = NoModel()
    with app_client(adapter, **profile) as (client, app):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            entries = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"]
            if entries:
                break
            time.sleep(0.02)
        assert len(entries) == 1
        assert (
            client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()[
                "plan_id"
            ]
            == state["current_plan_id"]
        )
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT status FROM planning_postprocessing").scalar_one()
                == "completed"
            )
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_calls").scalar_one()
                == call_count
            )
        assert adapter.calls == 0


@pytest.mark.parametrize("boundary", ["slot_call_id", "slot_execution_instance_id", "stale_owner"])
def test_owned_idle_consumer_never_writes_under_busy_slot_or_stale_owner(
    app_client, fixed_git, boundary
):
    profile = {"engine_version": "planning-engine.s3", "governance_version": GOVERNANCE_VERSION}
    with app_client(ProposalAdapter(), **profile) as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        wait(client, accepted["planning_id"], ("delivered",))
        base = app.state.contract_reviews
        base.worker.close()
        with base.store.transaction() as conn:
            conn.exec_driver_sql("DELETE FROM project_knowledge_entries")
            conn.exec_driver_sql("UPDATE planning_postprocessing SET status='pending'")
            baseline = conn.exec_driver_sql(
                "SELECT record_bytes FROM contract_review_capacity"
            ).scalar_one()
            if boundary == "stale_owner":
                conn.exec_driver_sql("UPDATE contract_review_runtime SET owner_boot_id='new-owner'")
            elif boundary == "slot_call_id":
                call_id = conn.exec_driver_sql(
                    "SELECT id FROM contract_review_calls LIMIT 1"
                ).scalar_one()
                conn.exec_driver_sql(
                    "UPDATE contract_review_runtime SET slot_call_id=?", (call_id,)
                )
            else:
                conn.exec_driver_sql(
                    "UPDATE contract_review_runtime SET slot_execution_instance_id='owned-instance'"
                )
        if boundary == "stale_owner":
            with pytest.raises(ReviewError) as caught:
                base.planning.knowledge.process(ledger=base.worker.ledger)
            assert caught.value.code == "STALE_EXECUTION"
        else:
            base.planning.knowledge.process(ledger=base.worker.ledger)
        with base.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM project_knowledge_entries").scalar_one()
                == 0
            )
            assert (
                conn.exec_driver_sql("SELECT status FROM planning_postprocessing").scalar_one()
                == "pending"
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT record_bytes FROM contract_review_capacity"
                ).scalar_one()
                == baseline
            )
