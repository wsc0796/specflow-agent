"""Version-8 data upgrade and explicitly injected checkpoint/source recovery faults."""

import json
import sqlite3

import pytest
from test_s1 import wait as wait_s1
from test_s2 import Adapter, command, create, wait
from test_s2 import app_client as app_client
from test_s2 import fixed_git as fixed_git

from specflow.contract_review import store as store_module
from specflow.contract_review.common import ReviewError, canonical
from specflow.planning.demo import ControlledPlanningAdapter


@pytest.mark.parametrize("fail_first", [False, True])
def test_v8_s1_plan_survives_v9_upgrade_and_failed_migration(
    app_client, fixed_git, tmp_path, monkeypatch, fail_first
):
    target_version = store_module.MIGRATIONS[-1][0]
    with monkeypatch.context() as old:
        old.setattr(store_module, "MIGRATIONS", store_module.MIGRATIONS[:8])
        with app_client(
            ControlledPlanningAdapter(),
            engine_version="planning-engine.s1",
            protocol_version="planning.s1.v1",
        ) as (client, app):
            accepted, body = create(client, fixed_git)
            key = accepted["planning_id"]
            assert wait_s1(client, key)["status"] == "completed"
            old_plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
    path = tmp_path / "s2.sqlite"
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as conn:
        checksums = conn.execute(
            "SELECT version,checksum FROM contract_review_schema_migrations ORDER BY version"
        ).fetchall()
    if fail_first:
        with monkeypatch.context() as broken:
            broken.setattr(
                store_module,
                "MIGRATIONS",
                (*store_module.MIGRATIONS[:8], (9, (*store_module.S2_DDL, "INVALID SQL"))),
            )
            with pytest.raises(ReviewError):
                with app_client():
                    pass
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as conn:
            assert conn.execute(
                "SELECT max(version) FROM contract_review_schema_migrations"
            ).fetchone() == (8,)
            assert (
                conn.execute(
                    "SELECT name FROM sqlite_master WHERE name='planning_questions'"
                ).fetchone()
                is None
            )
            assert "phase" not in {
                row[1] for row in conn.execute("PRAGMA table_info(planning_requests)")
            }
    with app_client(Adapter()) as (client, app):
        assert client.get(f"/api/v1/planning-requests/{key}/plan").json() == old_plan
        rendered = client.get(f"/api/v1/planning-requests/{key}/plan?format=markdown")
        assert rendered.status_code == 200 and old_plan["plan_id"] in rendered.text
        result = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "new-s2"}
        )
        assert result.status_code == 202
        assert wait(client, result.json()["planning_id"])["phase"] == "waiting_user"
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT version,checksum FROM contract_review_schema_migrations "
                    "WHERE version<=8 ORDER BY version"
                ).all()
                == checksums
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT max(version) FROM contract_review_schema_migrations"
                ).scalar()
                == target_version
            )
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 2
    backups = [
        backup
        for version in {9, target_version}
        for backup in tmp_path.glob(f"s2.sqlite.before-contract-review-v{version}-*.sqlite3")
    ]
    assert backups
    for backup in backups:
        with sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True) as conn:
            assert conn.execute(
                "SELECT max(version) FROM contract_review_schema_migrations"
            ).fetchone() == (8,)
            assert conn.execute("SELECT id FROM planning_plans").fetchone() == (
                old_plan["plan_id"],
            )


@pytest.mark.parametrize("fault", ["incompatible_checkpoint", "missing_body"])
def test_resume_rejects_faults_and_explicit_restart_has_new_identity(app_client, fixed_git, fault):
    with app_client(Adapter()) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        previous = wait(client, key)
        domain = app.state.contract_reviews
        with domain.store.transaction() as conn:
            cp, state = domain.planning.checkpoint(conn, key)
            if fault == "incompatible_checkpoint":
                state["schema_version"] = "unknown-checkpoint.v99"
                domain.store.execute(
                    conn,
                    "UPDATE planning_checkpoints SET body=:body WHERE id=:id",
                    id=cp["id"],
                    body=canonical(state),
                )
            else:
                source = state["observations"][0]["result"]["evidence"][0]["source_id"]
                domain.store.execute(
                    conn, "DELETE FROM contract_review_source_blobs WHERE id=:id", id=source
                )
        control = {
            "expected_input_id": previous["input_id"],
            "expected_control_version": previous["control_version"],
            "reason": "明确恢复或重做。",
        }
        resume = command(client, key, "resume", control, "resume-fault")
        assert resume.status_code == 409
        assert resume.json()["error"]["code"] == (
            "PLANNING_CONTEXT_INVALID"
            if fault == "incompatible_checkpoint"
            else "CHECKPOINT_REFERENCE_MISSING"
        )
        restart = command(client, key, "restart", control, "explicit-restart")
        assert restart.status_code == 202 and restart.json()["restart_id"]
        assert restart.json()["restart_of_input_id"] == previous["input_id"]
        current = wait(client, key)
        assert current["input_id"] != previous["input_id"]
        assert current["budget"]["model_calls"] > previous["budget"]["model_calls"]
        with domain.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM contract_review_inputs").scalar() == 2
            old = domain.store.row(
                conn, "SELECT body FROM planning_checkpoints WHERE id=:id", id=cp["id"]
            )
            if fault == "incompatible_checkpoint":
                assert json.loads(old["body"])["schema_version"] == "unknown-checkpoint.v99"
