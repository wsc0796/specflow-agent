"""Real append-only v2 order migration and startup successor verification."""

import pytest
from sqlalchemy import text

from specflow.mysql_migrations import MigrationRefusal
from specflow.mysql_migrations_v2 import (
    ORDER_TABLES,
    migrate_runtime_schema,
    runtime_migration_plan,
    verify_runtime_schema,
)
from specflow.mysql_runtime import MySQLWriteKernel
from specflow.mysql_schema import migration_plan
from specflow.mysql_schema_signatures import actual_signature


class Interrupted(RuntimeError):
    pass


def test_new_database_v1_to_v2_preserves_old_plan_and_accepts_successor(
    mysql_case, insert_mysql_row
):
    case = mysql_case
    original_plan = migration_plan()
    result = migrate_runtime_schema(case.engine, case.registration)
    assert len(result["completed"]) == 6
    assert result["runtime_registration"]["schema_version"] == 2
    assert migration_plan() == original_plan
    with case.engine.connect() as conn:
        assert verify_runtime_schema(conn) == 2
        assert (
            conn.execute(
                text("SELECT plan_checksum FROM specflow_mysql_schema_versions WHERE version=1")
            ).scalar_one()
            == original_plan["plan_checksum"]
        )
        for step in runtime_migration_plan()["steps"]:
            assert actual_signature(conn, step["table"]) == step["post"]
        assert (
            conn.execute(text("SELECT owner_boot_id FROM contract_review_runtime")).scalar_one()
            is None
        )
    with case.engine.begin() as conn:
        a = insert_mysql_row(conn, "contract_review_calls")
        b = insert_mysql_row(conn, "contract_review_calls")
        assert conn.execute(
            text("SELECT id FROM contract_review_calls ORDER BY record_order")
        ).scalars().all() == [a["id"], b["id"]]
    assert migrate_runtime_schema(case.engine, case.registration)["completed"] == []
    with MySQLKernelContext(case) as kernel:
        assert kernel.schema_version == 2


class MySQLKernelContext:
    def __init__(self, case):
        self.case = case

    def __enter__(self):
        self.kernel = MySQLWriteKernel(
            self.case.engine.url,
            self.case.registration,
            schema_validator=verify_runtime_schema,
            full_value_validator=lambda conn: conn.execute(text("SELECT 1")),
        )
        return self.kernel

    def __exit__(self, *args):
        self.kernel.close()


def test_nonempty_last_predecessor_refuses_before_first_v2_ddl_or_ledger(
    mysql_case, insert_mysql_row
):
    case = mysql_case
    case.migrate()
    with case.engine.begin() as conn:
        insert_mysql_row(conn, ORDER_TABLES[-1])
    for _ in range(2):
        with pytest.raises(MigrationRefusal, match="ORDER_HISTORY_UNAVAILABLE"):
            migrate_runtime_schema(case.engine, case.registration)
        with case.engine.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT count(*) FROM specflow_mysql_schema_versions WHERE version=2")
                ).scalar_one()
                == 0
            )
            for name in ORDER_TABLES:
                assert not any(
                    c["name"] == "record_order" for c in actual_signature(conn, name)["columns"]
                )


@pytest.mark.parametrize("stage", ["started", "ddl_done"])
def test_v2_interruption_recovers_exact_pre_or_successor(mysql_case, stage):
    case = mysql_case
    stopped = []

    def interrupt(phase, step_id, conn):
        if phase == stage and not stopped:
            stopped.append(step_id)
            raise Interrupted(stage)

    with pytest.raises(Interrupted):
        migrate_runtime_schema(case.engine, case.registration, checkpoint=interrupt)
    result = migrate_runtime_schema(case.engine, case.registration)
    assert (stopped[0] in result["recovered_postconditions"]) is (stage == "ddl_done")
    with case.engine.connect() as conn:
        assert verify_runtime_schema(conn) == 2
