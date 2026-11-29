"""A failed postprocessor never partially retires a parent or consumes capacity."""

import json

from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait
from test_s3 import s3_create
from test_s3_faults import ProposalAdapter

from specflow.contract_review.common import ReviewError, canonical


def test_parent_entry_capacity_and_completed_rollback_together(app_client, fixed_git, monkeypatch):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        state = wait(client, accepted["planning_id"], ("delivered",))
        app.state.contract_reviews.worker.close()
        domain = app.state.contract_reviews.planning
        store = domain.store
        with store.transaction() as conn:
            parent = store.row(conn, "SELECT * FROM project_knowledge_entries")
            original = store.row(conn, "SELECT * FROM planning_postprocessing")
            proposal = json.loads(original["body"])["proposal"]
            proposal.update(proposal_key="revision-fault", supersedes_id=parent["id"])
            store.execute(
                conn,
                "INSERT INTO planning_postprocessing VALUES "
                "('fault',:review,:input,'pending',:body)",
                review=accepted["planning_id"],
                input=accepted["input_id"],
                body=canonical({"proposal": proposal}),
            )
            baseline = dict(store.row(conn, "SELECT * FROM contract_review_capacity"))
        materialize = domain.knowledge.materialize_in_tx

        def fail_after_all_db_writes(conn, row):
            materialize(conn, row)
            raise ReviewError("INJECTED_BEFORE_COMMIT", "强制物化提交失败。")

        monkeypatch.setattr(domain.knowledge, "materialize_in_tx", fail_after_all_db_writes)
        domain.knowledge.process(accepted["planning_id"])
        with store.read() as conn:
            assert dict(store.row(conn, "SELECT * FROM contract_review_capacity")) == baseline
            assert store.row(conn, "SELECT count(*) AS n FROM project_knowledge_entries")["n"] == 1
            assert (
                store.row(
                    conn,
                    "SELECT status FROM project_knowledge_entries WHERE id=:id",
                    id=parent["id"],
                )["status"]
                == "candidate"
            )
            assert (
                store.row(conn, "SELECT status FROM planning_postprocessing WHERE id='fault'")[
                    "status"
                ]
                == "failed"
            )
        assert domain.get(accepted["planning_id"])["current_plan_id"] == state["current_plan_id"]


def test_legacy_processing_with_existing_deterministic_entry_is_idempotent(app_client, fixed_git):
    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        wait(client, accepted["planning_id"], ("delivered",))
        domain = app.state.contract_reviews.planning
        with domain.store.transaction() as conn:
            baseline = dict(domain.store.row(conn, "SELECT * FROM contract_review_capacity"))
            domain.store.execute(conn, "UPDATE planning_postprocessing SET status='processing'")
        domain.knowledge.process(accepted["planning_id"])
        domain.knowledge.process(accepted["planning_id"])
        with domain.store.read() as conn:
            assert (
                domain.store.row(conn, "SELECT count(*) AS n FROM project_knowledge_entries")["n"]
                == 1
            )
            assert (
                domain.store.row(conn, "SELECT status FROM planning_postprocessing")["status"]
                == "completed"
            )
            assert (
                dict(domain.store.row(conn, "SELECT * FROM contract_review_capacity")) == baseline
            )
