"""P2 explicit schema migration, confined to registered empty test databases.

One physical connection holds the server advisory lock across implicit DDL
commits. No connection/transaction/DDL retry is performed after connection loss.
"""

import re
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from specflow.mysql_schema import (
    STEPS,
    VERSIONS,
    checksum,
    create_table_sql,
    identifier,
    migration_plan,
)
from specflow.mysql_schema_signatures import actual_signature, expected_signature


class MigrationRefusal(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _now():
    return datetime.now(UTC).replace(tzinfo=None)


def validate_registration(registration):
    if (
        registration.get("purpose") != "specflow-mysql-p2-schema-tests"
        or registration.get("registered_empty") is not True
        or not re.fullmatch(r"specflow_p2_[0-9a-f]{12}", registration.get("database", ""))
        or not re.fullmatch(r"[0-9a-f]{32}", registration.get("registration_id", ""))
        or not re.fullmatch(r"[0-9a-f-]{36}", registration.get("server_uuid", ""))
    ):
        raise MigrationRefusal("DATABASE_NOT_REGISTERED")


def canonical_lock_name(server_uuid, database):
    return "specflow_p2_" + checksum([server_uuid, database])[:48]


def _tables(conn):
    return set(
        conn.execute(
            text("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()")
        ).scalars()
    )


def _assert_structure(conn, table):
    try:
        if actual_signature(conn, table["name"]) != expected_signature(table):
            raise MigrationRefusal("STRUCTURE_DRIFT")
    except ValueError:
        raise MigrationRefusal("STRUCTURE_DRIFT") from None


def _seed_row(conn, seed):
    if seed["table"] not in _tables(conn):
        return None
    fields = ",".join(identifier(c) for c in seed["values"])
    row = (
        conn.execute(text(f"SELECT {fields} FROM {identifier(seed['table'])} WHERE id=1"))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _mark_applied(conn, step):
    conn.execute(
        text(
            f"UPDATE {STEPS} SET status='applied',finished_at=:at,error_code=NULL "
            "WHERE version=1 AND step_id=:step AND step_checksum=:checksum AND status='started'"
        ),
        {"at": _now(), "step": step["id"], "checksum": step["checksum"]},
    )


def migrate_schema(engine, registration, *, plan=None, checkpoint=None):
    """Migrate one registered P2 DB, or refuse without repairing drift.

    checkpoint is a test-only in-process fault hook, not a retry or app extension.
    The caller owns the Engine. It must not substitute a business MySQL URL.
    """
    validate_registration(registration)
    plan = migration_plan() if plan is None else plan
    if plan != migration_plan(plan["catalog"]):
        raise MigrationRefusal("PLAN_NOT_SELF_CONSISTENT")
    from specflow.contract_review.common import digest
    from specflow.contract_review.store import MIGRATIONS

    source = [{"version": version, "checksum": digest(sql)} for version, sql in MIGRATIONS]
    if checksum(source) != plan["source_checksum"]:
        raise MigrationRefusal("SOURCE_CHECKSUM_MISMATCH")
    allowed = {t["name"] for t in plan["catalog"]["tables"] + plan["ledger_tables"]}
    active_step = None
    locked = False
    completed, recovered = [], []
    with engine.connect() as conn:
        identity = conn.execute(text("SELECT @@server_uuid,DATABASE(),CONNECTION_ID()")).one()
        if (identity[0], identity[1]) != (registration["server_uuid"], registration["database"]):
            raise MigrationRefusal("DATABASE_IDENTITY_MISMATCH")
        lock = canonical_lock_name(identity[0], identity[1])
        connection_id = identity[2]
        acquired = conn.execute(text("SELECT GET_LOCK(:name,0)"), {"name": lock}).scalar_one()
        if acquired != 1:
            raise MigrationRefusal("MIGRATION_LOCK_BUSY")
        locked = True

        def same_connection():
            if conn.closed or conn.invalidated:
                raise MigrationRefusal("DATABASE_CONNECTION_LOST")
            current = conn.execute(
                text("SELECT CONNECTION_ID(),IS_USED_LOCK(:name)"), {"name": lock}
            ).one()
            if current[0] != connection_id or current[1] != connection_id:
                raise MigrationRefusal("MIGRATION_LOCK_LOST")

        def hook(stage, step):
            if checkpoint is not None:
                checkpoint(stage, step["id"], conn)

        try:
            same_connection()
            present = _tables(conn)
            if present - allowed:
                raise MigrationRefusal("UNKNOWN_TABLE")
            ledger_names = {VERSIONS, STEPS}
            if not ledger_names <= present:
                if present - ledger_names or (STEPS in present and VERSIONS not in present):
                    raise MigrationRefusal("MISSING_MIGRATION_LEDGER")
                for table in plan["ledger_tables"]:
                    if table["name"] in present:
                        _assert_structure(conn, table)
                        if conn.execute(
                            text(f"SELECT count(*) FROM {identifier(table['name'])}")
                        ).scalar_one():
                            raise MigrationRefusal("INCOMPLETE_LEDGER_BOOTSTRAP")
                    else:
                        same_connection()
                        conn.exec_driver_sql(create_table_sql(table))
                        _assert_structure(conn, table)
                        conn.commit()
            for table in plan["ledger_tables"]:
                _assert_structure(conn, table)
            versions = (
                conn.execute(text(f"SELECT * FROM {VERSIONS} ORDER BY version")).mappings().all()
            )
            if any(v["version"] != 1 for v in versions):
                raise MigrationRefusal("UNKNOWN_SCHEMA_VERSION")
            if versions and (
                versions[0]["plan_checksum"] != plan["plan_checksum"]
                or versions[0]["source_checksum"] != plan["source_checksum"]
                or versions[0]["status"] not in {"started", "applied"}
            ):
                raise MigrationRefusal("PLAN_CHECKSUM_MISMATCH")
            rows = conn.execute(text(f"SELECT * FROM {STEPS} ORDER BY step_id")).mappings().all()
            expected = {s["id"]: s for s in plan["steps"]}
            for row in rows:
                if row["version"] != 1 or row["step_id"] not in expected:
                    raise MigrationRefusal("UNKNOWN_SCHEMA_STEP")
                if row["step_checksum"] != expected[row["step_id"]]["checksum"] or row[
                    "status"
                ] not in {"started", "applied"}:
                    raise MigrationRefusal("STEP_CHECKSUM_MISMATCH")
                if row["error_code"] not in {None, "DATABASE_REJECTED"}:
                    raise MigrationRefusal("UNKNOWN_STEP_ERROR_CLASS")
            if not versions:
                if rows or _tables(conn) - ledger_names:
                    raise MigrationRefusal("UNRECORDED_SCHEMA_STATE")
                same_connection()
                conn.execute(
                    text(
                        f"INSERT INTO {VERSIONS} "
                        "(version,plan_checksum,source_checksum,status,started_at) "
                        "VALUES (1,:plan,:source,'started',:at)"
                    ),
                    {
                        "plan": plan["plan_checksum"],
                        "source": plan["source_checksum"],
                        "at": _now(),
                    },
                )
                conn.commit()
            by_id = {row["step_id"]: row for row in rows}
            encountered_gap = False
            missing_seen = False
            started_seen = False
            for step in plan["steps"]:
                row = by_id.get(step["id"])
                if row is None:
                    missing_seen = True
                elif row["status"] == "started":
                    if missing_seen or started_seen:
                        raise MigrationRefusal("NONSEQUENTIAL_STEP_HISTORY")
                    started_seen = True
                if row is None or row["status"] != "applied":
                    encountered_gap = True
                elif encountered_gap:
                    raise MigrationRefusal("NONSEQUENTIAL_STEP_HISTORY")
                if row is not None and row["status"] == "applied":
                    if step["kind"] == "ddl":
                        _assert_structure(conn, step["postcondition"])
                    elif _seed_row(conn, step) is None:
                        raise MigrationRefusal("SEED_STATE_DRIFT")
                elif row is None:
                    if step["kind"] == "ddl" and actual_signature(conn, step["table"]) is not None:
                        raise MigrationRefusal("UNRECORDED_SCHEMA_STATE")
                    if step["kind"] == "seed" and _seed_row(conn, step) is not None:
                        raise MigrationRefusal("UNRECORDED_SEED_STATE")
            if (
                versions
                and versions[0]["status"] == "applied"
                and (len(rows) != len(plan["steps"]) or any(r["status"] != "applied" for r in rows))
            ):
                raise MigrationRefusal("INCOMPLETE_APPLIED_VERSION")
            for step in plan["steps"]:
                row = by_id.get(step["id"])
                if row is not None and row["status"] == "applied":
                    continue
                same_connection()
                active_step = step
                if row is None:
                    conn.execute(
                        text(
                            f"INSERT INTO {STEPS} "
                            "(version,step_id,step_checksum,status,started_at) "
                            "VALUES (1,:step,:checksum,'started',:at)"
                        ),
                        {"step": step["id"], "checksum": step["checksum"], "at": _now()},
                    )
                    conn.commit()
                hook("started", step)
                if step["kind"] == "ddl":
                    state = actual_signature(conn, step["table"])
                    if state is None:
                        same_connection()
                        conn.exec_driver_sql(step["sql"])
                        _assert_structure(conn, step["postcondition"])
                    elif state == expected_signature(step["postcondition"]):
                        recovered.append(step["id"])
                    else:
                        raise MigrationRefusal("STRUCTURE_DRIFT")
                    hook("ddl_done", step)
                    same_connection()
                    _mark_applied(conn, step)
                    conn.commit()
                else:
                    state = _seed_row(conn, step)
                    if state is None:
                        fields = ",".join(identifier(c) for c in step["values"])
                        params = ",".join(":" + c for c in step["values"])
                        conn.execute(
                            text(
                                f"INSERT INTO {identifier(step['table'])} ({fields}) "
                                f"VALUES ({params})"
                            ),
                            step["values"],
                        )
                    elif state != step["values"]:
                        raise MigrationRefusal("SEED_STATE_DRIFT")
                    hook("seed_written", step)
                    same_connection()
                    _mark_applied(conn, step)
                    conn.commit()
                completed.append(step["id"])
                active_step = None
            if not versions or versions[0]["status"] != "applied":
                same_connection()
                conn.execute(
                    text(f"UPDATE {VERSIONS} SET status='applied',finished_at=:at WHERE version=1"),
                    {"at": _now()},
                )
                conn.commit()
            return {
                "version": 1,
                "plan_checksum": plan["plan_checksum"],
                "completed": completed,
                "recovered_postconditions": recovered,
                "business_tables": 52,
                "ledger_tables": 2,
                "connection_id": connection_id,
                "lock_name": lock,
            }
        except ValueError:
            raise MigrationRefusal("STRUCTURE_DRIFT") from None
        except DBAPIError as error:
            if error.connection_invalidated or conn.invalidated:
                raise MigrationRefusal("DATABASE_CONNECTION_LOST") from None
            conn.rollback()
            same_connection()
            if active_step is not None:
                conn.execute(
                    text(
                        f"UPDATE {STEPS} SET error_code='DATABASE_REJECTED' "
                        "WHERE version=1 AND step_id=:step"
                    ),
                    {"step": active_step["id"]},
                )
                conn.commit()
            raise MigrationRefusal("DATABASE_REJECTED") from None
        finally:
            if locked and not conn.invalidated and not conn.closed:
                conn.rollback()
                conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": lock})
                conn.commit()
