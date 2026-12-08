"""Real P2 schema/migration tests, explicitly provisioned on independent databases."""

import hashlib
import json
import struct
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from specflow.contract_review.common import canonical
from specflow.contract_review.store import ReviewStore
from specflow.database_connections import UnsupportedBusinessBackend, create_probe_capable_engine
from specflow.db import Database
from specflow.mysql_migrations import MigrationRefusal, canonical_lock_name, migrate_schema
from specflow.mysql_schema import STEPS, VERSIONS, identifier, migration_plan
from specflow.mysql_schema_signatures import actual_signature, expected_signature


class SimulatedInterruption(RuntimeError):
    pass


def save(case, name, value):
    with (case.directory / name).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, default=str)


def _state_digest(case):
    state = {}
    with case.engine.connect() as conn:
        names = (
            conn.execute(
                text(
                    "SELECT TABLE_NAME FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME"
                )
            )
            .scalars()
            .all()
        )
        for name in names:
            ddl = conn.exec_driver_sql(f"SHOW CREATE TABLE {identifier(name)}").one()[1]
            rows = [list(row) for row in conn.exec_driver_sql(f"SELECT * FROM {identifier(name)}")]

            def encode(value):
                return value.hex() if isinstance(value, bytes) else value.isoformat()

            rows = sorted(json.dumps(row, sort_keys=True, default=encode) for row in rows)
            state[name] = {"ddl": ddl, "rows": rows}
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def test_all_52_business_tables_two_ledgers_and_idempotent_seed_state(mysql_case, insert_mysql_row):
    case = mysql_case
    seen_connections = []

    def observe(stage, step, conn):
        lock = canonical_lock_name(case.registration["server_uuid"], case.registration["database"])
        current, owner = conn.execute(
            text("SELECT CONNECTION_ID(),IS_USED_LOCK(:lock)"), {"lock": lock}
        ).one()
        assert current == owner
        seen_connections.append(current)

    result = case.migrate(checkpoint=observe)
    assert len(result["completed"]) == 55
    assert set(seen_connections) == {result["connection_id"]}
    plan = migration_plan()
    signatures = {}
    with case.engine.begin() as conn:
        tables = set(
            conn.execute(
                text(
                    "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()"
                )
            ).scalars()
        )
        assert len(tables) == 54 and "contract_review_schema_migrations" not in tables
        for table in plan["catalog"]["tables"] + plan["ledger_tables"]:
            observed = actual_signature(conn, table["name"])
            assert observed == expected_signature(table), table["name"]
            signatures[table["name"]] = observed
        assert (
            conn.execute(text(f"SELECT count(*) FROM {STEPS} WHERE status='applied'")).scalar_one()
            == 55
        )
        assert conn.execute(text(f"SELECT status FROM {VERSIONS}")).scalar_one() == "applied"
        project = insert_mysql_row(conn, "projects")
        conn.execute(
            text("UPDATE contract_review_capacity SET record_bytes=:n WHERE id=1"), {"n": 2**40}
        )
        conn.execute(
            text("UPDATE contract_review_runtime SET owner_boot_id='P2-preserved-owner' WHERE id=1")
        )
        conn.execute(
            text("UPDATE change_storage_capacity SET reserved_bytes=:n,used_bytes=17 WHERE id=1"),
            {"n": 2**39},
        )
    before = _state_digest(case)
    repeated = case.migrate()
    assert repeated["completed"] == []
    assert _state_digest(case) == before
    with case.engine.connect() as conn:
        assert conn.execute(text("SELECT id FROM projects")).scalar_one() == project["id"]
    with pytest.raises(UnsupportedBusinessBackend):
        Database(case.engine.url)
    with pytest.raises(UnsupportedBusinessBackend):
        ReviewStore(SimpleNamespace(engine=case.engine))
    save(
        case,
        "full-signatures.json",
        {
            "tables": signatures,
            "same_connection": result["connection_id"],
            "repeat_preserved_state_digest": before,
        },
    )


@pytest.mark.parametrize(
    "kind,code",
    [
        ("plan", "PLAN_CHECKSUM_MISMATCH"),
        ("step", "STEP_CHECKSUM_MISMATCH"),
        ("version", "UNKNOWN_SCHEMA_VERSION"),
        ("unknown_step", "UNKNOWN_SCHEMA_STEP"),
    ],
)
def test_checksum_and_unknown_history_refuse_without_any_data_or_schema_repair(
    mysql_case, kind, code
):
    case = mysql_case
    case.migrate()
    plan = migration_plan()
    if kind == "plan":
        catalog = deepcopy(plan["catalog"])
        catalog["tables"][0]["columns"][1]["type"] = "VARCHAR(199)"
        plan = migration_plan(catalog)
    else:
        with case.engine.begin() as conn:
            if kind == "step":
                conn.execute(
                    text(f"UPDATE {STEPS} SET step_checksum=:bad WHERE step_id=:step"),
                    {"bad": "0" * 64, "step": plan["steps"][0]["id"]},
                )
            elif kind == "version":
                conn.execute(
                    text(
                        f"INSERT INTO {VERSIONS} "
                        "(version,plan_checksum,source_checksum,status,started_at) "
                        "VALUES (2,:p,:s,'started',:at)"
                    ),
                    {"p": "0" * 64, "s": "0" * 64, "at": datetime(2026, 11, 24)},
                )
            else:
                conn.execute(
                    text(
                        f"INSERT INTO {STEPS} "
                        "(version,step_id,step_checksum,status,started_at) "
                        "VALUES (1,'unknown-step',:s,'started',:at)"
                    ),
                    {"s": "0" * 64, "at": datetime(2026, 11, 24)},
                )
    before = _state_digest(case)
    for _ in range(2):
        with pytest.raises(MigrationRefusal) as caught:
            case.migrate(plan=plan)
        assert caught.value.code == code
        assert _state_digest(case) == before
    save(case, "refusal.json", {"code": code, "state_unchanged": before})


@pytest.mark.parametrize("stage", ["started", "ddl_done", "seed_written"])
def test_both_ddl_interruption_windows_and_atomic_seed_resume(mysql_case, stage):
    case = mysql_case
    interrupted = []

    def interrupt(current, step_id, conn):
        if current == stage and not interrupted:
            interrupted.append(step_id)
            raise SimulatedInterruption(stage)

    with pytest.raises(SimulatedInterruption):
        case.migrate(checkpoint=interrupt)
    with case.engine.connect() as conn:
        assert (
            conn.execute(
                text(f"SELECT status FROM {STEPS} WHERE step_id=:step"), {"step": interrupted[0]}
            ).scalar_one()
            == "started"
        )
        if stage == "seed_written":
            assert (
                conn.execute(text("SELECT count(*) FROM contract_review_capacity")).scalar_one()
                == 0
            )
    result = case.migrate()
    assert (interrupted[0] in result["recovered_postconditions"]) is (stage == "ddl_done")
    assert case.migrate()["completed"] == []
    save(case, "interruption.json", {"stage": stage, "step": interrupted[0], "recovered": result})


@pytest.mark.parametrize(
    "kind", ["column", "check", "unknown_table", "ledger", "index_prefix", "fk_action"]
)
def test_structure_drift_repeatedly_refuses_and_never_repairs_or_deletes(mysql_case, kind):
    case = mysql_case
    case.migrate()
    sql = {
        "column": "ALTER TABLE projects ADD COLUMN unexpected BIGINT NULL",
        "check": (
            "ALTER TABLE change_storage_capacity "
            "ALTER CHECK change_storage_capacity_ck_1 NOT ENFORCED"
        ),
        "unknown_table": "CREATE TABLE p2_unknown (id BIGINT)",
        "ledger": f"ALTER TABLE {STEPS} ADD COLUMN unexpected BIGINT NULL",
        "index_prefix": (
            "ALTER TABLE projects DROP INDEX ix_full_value_locator, "
            "ADD INDEX ix_full_value_locator(repository_path(10))"
        ),
        "fk_action": None,
    }[kind]
    with case.engine.begin() as conn:
        if kind == "fk_action":
            conn.exec_driver_sql("ALTER TABLE project_scans DROP FOREIGN KEY project_scans_fk_0")
            conn.exec_driver_sql(
                "ALTER TABLE project_scans ADD CONSTRAINT project_scans_fk_0 "
                "FOREIGN KEY(project_id) REFERENCES projects(id) "
                "ON DELETE CASCADE ON UPDATE RESTRICT"
            )
        else:
            conn.exec_driver_sql(sql)
    before = _state_digest(case)
    for _ in range(2):
        with pytest.raises(MigrationRefusal) as caught:
            case.migrate()
        assert caught.value.code == (
            "UNKNOWN_TABLE" if kind == "unknown_table" else "STRUCTURE_DRIFT"
        )
        assert _state_digest(case) == before
    save(case, "drift.json", {"drift": kind, "state_preserved": before})


def test_started_neither_precondition_nor_postcondition_is_not_repaired(mysql_case):
    case = mysql_case

    def damage(stage, step_id, conn):
        if stage == "ddl_done":
            table = step_id.removeprefix("table:")
            conn.exec_driver_sql(
                f"ALTER TABLE {identifier(table)} ADD COLUMN unexpected BIGINT NULL"
            )
            raise SimulatedInterruption("externally drifted started step")

    with pytest.raises(SimulatedInterruption):
        case.migrate(checkpoint=damage)
    before = _state_digest(case)
    for _ in range(2):
        with pytest.raises(MigrationRefusal, match="STRUCTURE_DRIFT"):
            case.migrate()
        assert _state_digest(case) == before


def test_same_database_alias_lock_and_connection_loss_stop_current_attempt(mysql_case):
    case = mysql_case
    alias = create_probe_capable_engine(case.engine.url.set(host="localhost"))
    lock = canonical_lock_name(case.registration["server_uuid"], case.registration["database"])
    try:
        with case.engine.connect() as held:
            assert held.execute(text("SELECT GET_LOCK(:lock,0)"), {"lock": lock}).scalar_one() == 1
            with pytest.raises(MigrationRefusal, match="MIGRATION_LOCK_BUSY"):
                migrate_schema(alias, case.registration)
            assert (
                held.execute(
                    text(
                        "SELECT count(*) FROM information_schema.TABLES "
                        "WHERE TABLE_SCHEMA=DATABASE()"
                    )
                ).scalar_one()
                == 0
            )
            held.execute(text("SELECT RELEASE_LOCK(:lock)"), {"lock": lock})
            held.commit()
        disconnected = []

        def kill(stage, step_id, conn):
            if stage == "started" and not disconnected:
                connection_id = conn.execute(text("SELECT CONNECTION_ID()")).scalar_one()
                disconnected.append(connection_id)
                with alias.connect() as killer:
                    killer.exec_driver_sql(f"KILL CONNECTION {int(connection_id)}")

        with patch.object(case.engine, "connect", wraps=case.engine.connect) as connect:
            with pytest.raises(MigrationRefusal, match="DATABASE_CONNECTION_LOST"):
                case.migrate(checkpoint=kill)
            assert connect.call_count == 1
        result = case.migrate()
        assert result["connection_id"] != disconnected[0]
        save(
            case,
            "locking-and-disconnect.json",
            {"old_connection": disconnected[0], "resumed": result},
        )
    finally:
        alias.dispose()


def test_fk_null_checks_and_three_conditional_unique_indexes(mysql_case, insert_mysql_row):
    case = mysql_case
    case.migrate()
    with case.engine.begin() as conn:
        review = insert_mysql_row(conn, "contract_reviews")
        job = insert_mysql_row(
            conn, "contract_review_jobs", review_id=review["id"], status="queued", attempt_no=1
        )
        with pytest.raises(DBAPIError):
            insert_mysql_row(
                conn, "contract_review_jobs", review_id=review["id"], status="running", attempt_no=2
            )
        conn.execute(
            text("UPDATE contract_review_jobs SET status='completed' WHERE id=:id"),
            {"id": job["id"]},
        )
        insert_mysql_row(
            conn, "contract_review_jobs", review_id=review["id"], status="completed", attempt_no=3
        )
        insert_mysql_row(
            conn, "contract_review_jobs", review_id=review["id"], status="failed", attempt_no=4
        )
        insert_mysql_row(
            conn, "contract_review_jobs", review_id=review["id"], status="running", attempt_no=5
        )
        child = insert_mysql_row(
            conn, "contract_review_child_tasks", job_id=job["id"], status="running"
        )
        with pytest.raises(DBAPIError):
            insert_mysql_row(
                conn, "contract_review_child_tasks", job_id=job["id"], status="running"
            )
        conn.execute(
            text("UPDATE contract_review_child_tasks SET status='completed' WHERE id=:id"),
            {"id": child["id"]},
        )
        insert_mysql_row(conn, "contract_review_child_tasks", job_id=job["id"], status="completed")
        insert_mysql_row(conn, "contract_review_child_tasks", job_id=job["id"], status="failed")
        insert_mysql_row(conn, "contract_review_child_tasks", job_id=job["id"], status="running")
        execution = insert_mysql_row(
            conn, "change_executions", review_id=review["id"], status="unknown"
        )
        with pytest.raises(DBAPIError):
            insert_mysql_row(conn, "change_executions", review_id=review["id"], status="running")
        conn.execute(
            text("UPDATE change_executions SET status='completed' WHERE id=:id"),
            {"id": execution["id"]},
        )
        insert_mysql_row(conn, "change_executions", review_id=review["id"], status="failed")
        insert_mysql_row(conn, "change_executions", review_id=review["id"], status="queued")
        with pytest.raises(DBAPIError):
            insert_mysql_row(conn, "contract_reviews", project_id="no-such-project")
        with pytest.raises(DBAPIError):
            insert_mysql_row(conn, "projects", id=None)
        with pytest.raises(DBAPIError):
            insert_mysql_row(conn, "contract_review_jobs", status="illegal")
        with pytest.raises(DBAPIError):
            conn.execute(text("INSERT INTO change_storage_capacity VALUES (2,0,0)"))
        with pytest.raises(DBAPIError):
            conn.execute(text("UPDATE change_storage_capacity SET reserved_bytes=-1 WHERE id=1"))
    save(
        case,
        "constraints.json",
        {
            "fk_null_checks": True,
            "job_child_change_conditional_uniques": True,
            "unknown_keeps_change_slot": True,
            "terminal_history_allowed": True,
        },
    )


def test_identity_lengths_long_locator_collisions_large_bytes_json_and_precision(
    mysql_case, insert_mysql_row
):
    case = mysql_case
    case.migrate()
    canonical_body = canonical({"原文": "中文🙂  " * 20000, "order": [3, 1, 2]})
    binary_body = bytes(range(256)) * 400
    locator = b"\x00" * 32  # Deliberate locator collision, no cryptographic assumption.
    stamp = datetime(2026, 11, 24, 1, 2, 3, 123456)
    with case.engine.begin() as conn:
        paths = ["路" * 1021 + "A  ", "路" * 1021 + "a  ", "路" * 1021 + "A "]
        projects = [
            insert_mysql_row(
                conn,
                "projects",
                repository_path=p,
                repository_path_locator=locator,
                created_at=stamp,
                updated_at=stamp,
            )
            for p in paths
        ]
        insert_mysql_row(
            conn, "projects", repository_path=paths[0], repository_path_locator=locator
        )
        actual_paths = (
            conn.execute(
                text("SELECT repository_path FROM projects WHERE repository_path_locator=:locator"),
                {"locator": locator},
            )
            .scalars()
            .all()
        )
        assert sorted(actual_paths) == sorted(paths + [paths[0]])
        assert (
            conn.execute(
                text("SELECT count(*) FROM projects WHERE repository_path=:path"),
                {"path": paths[0]},
            ).scalar_one()
            == 2
        )
        with pytest.raises(DBAPIError):
            insert_mysql_row(
                conn, "projects", repository_path="路" * 1025, repository_path_locator=locator
            )
        question = insert_mysql_row(conn, "planning_questions", question_id="问题" * 32)
        answer = insert_mysql_row(
            conn,
            "planning_answers",
            review_id=question["review_id"],
            question_id=question["question_id"],
            question_revision=question["revision"],
        )
        assert answer["question_id"] == "问题" * 32
        with pytest.raises(DBAPIError):
            insert_mysql_row(conn, "planning_questions", question_id="问" * 65)
        entry = insert_mysql_row(
            conn, "project_knowledge_entries", id="pk_" + "a" * 64, proposal_key="提" * 64
        )
        insert_mysql_row(conn, "project_knowledge_reviews", entry_id=entry["id"])
        for table, prefix in [
            ("planning_postprocessing", "pp_"),
            ("planning_retrieval_units", "pu_"),
        ]:
            inserted = insert_mysql_row(conn, table, id=prefix + "b" * 64)
            assert len(inserted["id"]) == 67
        policy = insert_mysql_row(
            conn, "project_governance_policies", asset_id="a" * 128, active_version_id="v" * 128
        )
        assert len(policy["asset_id"]) == 128
        with pytest.raises(DBAPIError):
            insert_mysql_row(conn, "project_governance_policies", asset_id="a" * 129)
        scope = "scope:" + "全" * 70000
        for suffix in ["A", "B"]:
            insert_mysql_row(
                conn,
                "contract_review_idempotency",
                scope=scope + suffix,
                key_digest="c" * 64,
                scope_locator=locator,
                response=canonical_body,
            )
        scopes = conn.execute(
            text("SELECT scope,response FROM contract_review_idempotency WHERE scope_locator=:loc"),
            {"loc": locator},
        ).all()
        assert {r.scope for r in scopes} == {scope + "A", scope + "B"}
        assert all(r.response == canonical_body for r in scopes)
        snapshot = insert_mysql_row(conn, "contract_review_snapshots", manifest=canonical_body)
        for suffix in ["A", "B"]:
            insert_mysql_row(
                conn,
                "contract_review_source_blobs",
                snapshot_id=snapshot["id"],
                path="folder/" * 10000 + suffix,
                path_locator=locator,
                raw_bytes=binary_body,
            )
        blobs = conn.execute(
            text("SELECT path,raw_bytes FROM contract_review_source_blobs WHERE snapshot_id=:id"),
            {"id": snapshot["id"]},
        ).all()
        assert len(blobs) == 2 and all(row.raw_bytes == binary_body for row in blobs)
        document = insert_mysql_row(
            conn, "planning_document_snapshots", raw_bytes=binary_body, body=canonical_body
        )
        doc_row = conn.execute(
            text("SELECT raw_bytes,body FROM planning_document_snapshots WHERE id=:id"),
            {"id": document["id"]},
        ).one()
        assert doc_row == (binary_body, canonical_body)
        acceptance = insert_mysql_row(conn, "planning_acceptances", receipt=canonical_body)
        assert (
            conn.execute(
                text("SELECT receipt FROM planning_acceptances WHERE id=:id"),
                {"id": acceptance["id"]},
            ).scalar_one()
            == canonical_body
        )
        input_row = insert_mysql_row(conn, "contract_review_inputs", body=canonical_body)
        event = insert_mysql_row(
            conn, "contract_review_events", body=canonical_body, payload=canonical_body
        )
        assert (
            conn.execute(
                text("SELECT body FROM contract_review_inputs WHERE id=:id"),
                {"id": input_row["id"]},
            ).scalar_one()
            == canonical_body
        )
        assert (
            conn.execute(
                text("SELECT payload FROM contract_review_events WHERE id=:id"), {"id": event["id"]}
            ).scalar_one()
            == canonical_body
        )
        scan = insert_mysql_row(
            conn,
            "project_scans",
            tech_stack="null",
            directory_summary="1234567890123456789",
            symbol_index='{"x":1.2345678901234567}',
            scan_result=None,
        )
        result = conn.execute(
            text(
                "SELECT JSON_TYPE(tech_stack),tech_stack IS NULL,scan_result IS NULL,"
                "directory_summary,symbol_index FROM project_scans WHERE id=:id"
            ),
            {"id": scan["id"]},
        ).one()
        assert result[:3] == ("NULL", 0, 1)
        assert json.loads(result[3]) == 1234567890123456789
        assert json.loads(result[4])["x"] == 1.2345678901234567
        observed_stamp = conn.execute(
            text("SELECT created_at FROM projects WHERE id=:id"), {"id": projects[0]["id"]}
        ).scalar_one()
        assert observed_stamp == stamp and observed_stamp.tzinfo is None
        assert conn.execute(text("SELECT @@session.time_zone")).scalar_one() == "+00:00"
        for record_id in ["z", "a", "m"]:
            insert_mysql_row(
                conn, "planning_governance_records", id=record_id, created_at="2026-11-24T01:02:03Z"
            )
        ordered = (
            conn.execute(text("SELECT id FROM planning_governance_records ORDER BY record_order"))
            .scalars()
            .all()
        )
        assert ordered == ["z", "a", "m"]
        conn.execute(text("UPDATE contract_reviews SET version=:v,event_seq=:v"), {"v": 2**40})
        assert conn.execute(text("SELECT MIN(version) FROM contract_reviews")).scalar_one() == 2**40
        value = 0.12345678901234568
        observed = conn.execute(text("SELECT CAST(:v AS DOUBLE)"), {"v": value}).scalar_one()
        assert observed == value and observed != struct.unpack("f", struct.pack("f", value))[0]
    save(
        case,
        "values.json",
        {
            "unicode_question_characters": 64,
            "internal_id_characters": 67,
            "asset_characters": 128,
            "path_characters": 1024,
            "locator_collision_rows_coexist": True,
            "p3_logical_unique_not_implemented": True,
            "canonical_bytes": len(canonical_body.encode()),
            "canonical_sha256": hashlib.sha256(canonical_body.encode()).hexdigest(),
            "blob_bytes": len(binary_body),
            "double_expression_only_no_source_REAL_columns": True,
        },
    )
