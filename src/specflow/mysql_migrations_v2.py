"""P3 append-only record-order migration; P2 v1 catalog/checksums stay frozen."""

from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from specflow.mysql_migrations import (
    MigrationRefusal,
    _assert_structure,
    _now,
    _seed_row,
    _tables,
    canonical_lock_name,
    migrate_schema,
    validate_registration,
)
from specflow.mysql_runtime import instance_lock_name
from specflow.mysql_schema import STEPS, VERSIONS, checksum, identifier, migration_plan
from specflow.mysql_schema_signatures import actual_signature, expected_signature

ORDER_TABLES = (
    "change_approvals",
    "contract_review_resolutions",
    "contract_review_child_tasks",
    "contract_review_calls",
    "contract_review_replay_bindings",
    "project_knowledge_reviews",
)


def runtime_migration_plan():
    predecessor = migration_plan()
    tables = {t["name"]: t for t in predecessor["catalog"]["tables"]}
    steps = []
    for name in ORDER_TABLES:
        before = tables[name]
        after = deepcopy(before)
        after["columns"].append(
            {
                "name": "record_order",
                "type": "BIGINT",
                "nullable": False,
                "server_default": None,
                "client_default": None,
                "client_onupdate": None,
                "server_onupdate": None,
                "charset": None,
                "collation": None,
                "generated": None,
                "auto_increment": True,
                "source": None,
                "difference_reason": (
                    "P3 online insertion order; P4 imports original SQLite rowid explicitly"
                ),
            }
        )
        after["indexes"].append(
            {
                "name": "uq_record_order",
                "columns": ["record_order"],
                "unique": True,
                "prefix_lengths": [None],
                "directions": ["A"],
                "type": "BTREE",
            }
        )
        step = {
            "id": "record-order:" + name,
            "table": name,
            "sql": f"ALTER TABLE {identifier(name)} "
            "ADD COLUMN record_order BIGINT NOT NULL AUTO_INCREMENT, "
            "ADD UNIQUE KEY uq_record_order(record_order)",
            "pre": expected_signature(before),
            "post": expected_signature(after),
            "postcondition": after,
            "requires_empty_predecessor": True,
        }
        step["checksum"] = checksum(step)
        steps.append(step)
    return {
        "version": 2,
        "source_checksum": predecessor["source_checksum"],
        "plan_checksum": checksum(
            {"version": 2, "predecessor": predecessor["plan_checksum"], "steps": steps}
        ),
        "steps": steps,
        "predecessor": predecessor,
    }


def _source_unchanged(plan):
    from specflow.contract_review.common import digest
    from specflow.contract_review.store import MIGRATIONS

    if (
        checksum([{"version": v, "checksum": digest(sql)} for v, sql in MIGRATIONS])
        != plan["source_checksum"]
    ):
        raise MigrationRefusal("SOURCE_CHECKSUM_MISMATCH")


def _history(conn, plan, *, require_complete):
    predecessor = plan["predecessor"]
    allowed = {t["name"] for t in predecessor["catalog"]["tables"] + predecessor["ledger_tables"]}
    if _tables(conn) - allowed:
        raise MigrationRefusal("UNKNOWN_TABLE")
    for table in predecessor["ledger_tables"]:
        _assert_structure(conn, table)
    versions = {r["version"]: r for r in conn.execute(text(f"SELECT * FROM {VERSIONS}")).mappings()}
    if set(versions) - {1, 2}:
        raise MigrationRefusal("UNKNOWN_SCHEMA_VERSION")
    first = versions.get(1)
    if (
        not first
        or first["status"] != "applied"
        or first["plan_checksum"] != predecessor["plan_checksum"]
        or first["source_checksum"] != predecessor["source_checksum"]
    ):
        raise MigrationRefusal("PREDECESSOR_HISTORY_INVALID")
    second = versions.get(2)
    if second and (
        second["plan_checksum"] != plan["plan_checksum"]
        or second["source_checksum"] != plan["source_checksum"]
        or second["status"] not in {"started", "applied"}
    ):
        raise MigrationRefusal("PLAN_CHECKSUM_MISMATCH")
    expected = {(1, s["id"]): s for s in predecessor["steps"]}
    expected.update({(2, s["id"]): s for s in plan["steps"]})
    rows = {}
    for row in conn.execute(text(f"SELECT * FROM {STEPS}")).mappings():
        key = (row["version"], row["step_id"])
        if key not in expected:
            raise MigrationRefusal("UNKNOWN_SCHEMA_STEP")
        if row["step_checksum"] != expected[key]["checksum"] or row["status"] not in {
            "started",
            "applied",
        }:
            raise MigrationRefusal("STEP_CHECKSUM_MISMATCH")
        if row["error_code"] not in {None, "DATABASE_REJECTED"}:
            raise MigrationRefusal("UNKNOWN_STEP_ERROR_CLASS")
        if key[0] == 1 and row["status"] != "applied":
            raise MigrationRefusal("PREDECESSOR_HISTORY_INVALID")
        rows[key] = row
    if sum(key[0] == 1 for key in rows) != len(predecessor["steps"]):
        raise MigrationRefusal("PREDECESSOR_HISTORY_INVALID")
    if not second and any(key[0] == 2 for key in rows):
        raise MigrationRefusal("UNRECORDED_SCHEMA_STATE")
    if require_complete and (not second or second["status"] != "applied"):
        raise MigrationRefusal("SCHEMA_UPGRADE_REQUIRED")
    gap, missing, started = False, False, False
    for step in plan["steps"]:
        row = rows.get((2, step["id"]))
        if row is None:
            missing, gap = True, True
        elif row["status"] == "started":
            if missing or started:
                raise MigrationRefusal("NONSEQUENTIAL_STEP_HISTORY")
            started, gap = True, True
        elif gap:
            raise MigrationRefusal("NONSEQUENTIAL_STEP_HISTORY")
    if (
        second
        and second["status"] == "applied"
        and (
            sum(k[0] == 2 for k in rows) != len(plan["steps"])
            or any(r["status"] != "applied" for k, r in rows.items() if k[0] == 2)
        )
    ):
        raise MigrationRefusal("INCOMPLETE_APPLIED_VERSION")
    return versions, rows


def _validate_structure(conn, plan, rows, *, upgrading):
    changes = {s["table"]: s for s in plan["steps"]}
    for table in plan["predecessor"]["catalog"]["tables"]:
        if table["name"] not in changes:
            _assert_structure(conn, table)
            continue
        step = changes[table["name"]]
        row = rows.get((2, step["id"]))
        try:
            actual = actual_signature(conn, table["name"])
        except ValueError:
            raise MigrationRefusal("STRUCTURE_DRIFT") from None
        if row and row["status"] == "applied":
            if actual != step["post"]:
                raise MigrationRefusal("STRUCTURE_DRIFT")
        elif row and actual == step["post"]:
            pass  # DDL committed, receipt missing: exact successor may be recorded.
        elif actual == step["pre"]:
            if (
                upgrading
                and conn.execute(
                    text(f"SELECT count(*) FROM {identifier(table['name'])}")
                ).scalar_one()
            ):
                raise MigrationRefusal("ORDER_HISTORY_UNAVAILABLE")
        else:
            raise MigrationRefusal("STRUCTURE_DRIFT")
    for seed in plan["predecessor"]["catalog"]["seeds"]:
        if _seed_row(conn, seed) is None:
            raise MigrationRefusal("SEED_STATE_DRIFT")


def verify_runtime_schema(connection):
    """Read-only latest-version validation, safe before any owner mutation."""
    plan = runtime_migration_plan()
    _source_unchanged(plan)
    _, rows = _history(connection, plan, require_complete=True)
    _validate_structure(connection, plan, rows, upgrading=False)
    return 2


def migrate_runtime_schema(engine, registration, *, checkpoint=None):
    """Acquire instance then migration lock, upgrade fresh/empty v1 targets only."""
    validate_registration(registration)
    plan = runtime_migration_plan()
    _source_unchanged(plan)
    completed, recovered = [], []
    with engine.connect() as conn:
        actual = conn.execute(text("SELECT @@server_uuid,DATABASE(),CONNECTION_ID()")).one()
        if actual[:2] != (registration["server_uuid"], registration["database"]):
            raise MigrationRefusal("DATABASE_IDENTITY_MISMATCH")
        instance = instance_lock_name(actual[0], actual[1])
        migration = canonical_lock_name(actual[0], actual[1])
        locks = []
        try:
            for name in [instance, migration]:
                if conn.execute(text("SELECT GET_LOCK(:name,0)"), {"name": name}).scalar_one() != 1:
                    raise MigrationRefusal(
                        "INSTANCE_ALREADY_ACTIVE" if name == instance else "MIGRATION_LOCK_BUSY"
                    )
                locks.append(name)

            def same():
                if conn.invalidated or conn.closed:
                    raise MigrationRefusal("DATABASE_CONNECTION_LOST")
                held = conn.execute(
                    text("SELECT CONNECTION_ID(),IS_USED_LOCK(:i),IS_USED_LOCK(:m)"),
                    {"i": instance, "m": migration},
                ).one()
                if tuple(held) != (actual[2], actual[2], actual[2]):
                    raise MigrationRefusal("MIGRATION_LOCK_LOST")

            present = _tables(conn)
            second = None
            if VERSIONS in present:
                second = conn.execute(
                    text(f"SELECT version FROM {VERSIONS} WHERE version=2")
                ).first()
            if second is None:
                # Keep P2 code and plan untouched; its nested acquisition is
                # reentrant on this SAME physical session. nullcontext does not
                # return/replace/close it across either migration protocol.
                same()
                migrate_schema(SimpleNamespace(connect=lambda: nullcontext(conn)), registration)
            versions, rows = _history(conn, plan, require_complete=False)
            _validate_structure(conn, plan, rows, upgrading=True)
            if 2 not in versions:
                # Every pending predecessor table has been proved empty before
                # this first v2 ledger write and before ANY v2 DDL.
                same()
                conn.execute(
                    text(
                        f"INSERT INTO {VERSIONS} "
                        "(version,plan_checksum,source_checksum,status,started_at) "
                        "VALUES (2,:plan,:source,'started',:at)"
                    ),
                    {
                        "plan": plan["plan_checksum"],
                        "source": plan["source_checksum"],
                        "at": _now(),
                    },
                )
                conn.commit()
            for step in plan["steps"]:
                row = rows.get((2, step["id"]))
                if row and row["status"] == "applied":
                    continue
                same()
                if row is None:
                    conn.execute(
                        text(
                            f"INSERT INTO {STEPS} "
                            "(version,step_id,step_checksum,status,started_at) "
                            "VALUES (2,:id,:checksum,'started',:at)"
                        ),
                        {"id": step["id"], "checksum": step["checksum"], "at": _now()},
                    )
                    conn.commit()
                if checkpoint:
                    checkpoint("started", step["id"], conn)
                current = actual_signature(conn, step["table"])
                if current == step["pre"]:
                    if conn.execute(
                        text(f"SELECT count(*) FROM {identifier(step['table'])}")
                    ).scalar_one():
                        raise MigrationRefusal("ORDER_HISTORY_UNAVAILABLE")
                    same()
                    conn.exec_driver_sql(step["sql"])
                    if actual_signature(conn, step["table"]) != step["post"]:
                        raise MigrationRefusal("STRUCTURE_DRIFT")
                elif current == step["post"]:
                    recovered.append(step["id"])
                else:
                    raise MigrationRefusal("STRUCTURE_DRIFT")
                if checkpoint:
                    checkpoint("ddl_done", step["id"], conn)
                same()
                conn.execute(
                    text(
                        f"UPDATE {STEPS} SET status='applied',finished_at=:at,error_code=NULL "
                        "WHERE version=2 AND step_id=:id AND step_checksum=:checksum"
                    ),
                    {"id": step["id"], "checksum": step["checksum"], "at": _now()},
                )
                conn.commit()
                completed.append(step["id"])
            if 2 not in versions or versions[2]["status"] != "applied":
                same()
                conn.execute(
                    text(f"UPDATE {VERSIONS} SET status='applied',finished_at=:at WHERE version=2"),
                    {"at": _now()},
                )
                conn.commit()
            verify_runtime_schema(conn)
            runtime_registration = {
                **registration,
                "runtime_purpose": "specflow-mysql-p3-synthetic-runtime",
                "schema_version": 2,
            }
            return {
                "version": 2,
                "plan_checksum": plan["plan_checksum"],
                "completed": completed,
                "recovered_postconditions": recovered,
                "runtime_registration": runtime_registration,
            }
        except DBAPIError as error:
            raise MigrationRefusal(
                "DATABASE_CONNECTION_LOST" if error.connection_invalidated else "DATABASE_REJECTED"
            ) from None
        except ValueError:
            raise MigrationRefusal("STRUCTURE_DRIFT") from None
        finally:
            if not conn.invalidated and not conn.closed:
                conn.rollback()
                for name in reversed(locks):
                    conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
                conn.commit()
