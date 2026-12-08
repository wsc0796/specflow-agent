"""P3-A real same-session write/instance kernel on newly allocated synthetic DBs."""

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import text

from specflow.db import ProjectScan
from specflow.mysql_migrations import MigrationRefusal
from specflow.mysql_runtime import MySQLRuntimeError, MySQLWriteKernel, WriteContextViolation
from specflow.mysql_schema import migration_plan
from specflow.mysql_schema_signatures import actual_signature, expected_signature


def validate_v1(connection):
    plan = migration_plan()
    for table in plan["catalog"]["tables"] + plan["ledger_tables"]:
        if actual_signature(connection, table["name"]) != expected_signature(table):
            raise MigrationRefusal("STRUCTURE_DRIFT")
    row = connection.execute(
        text("SELECT version,plan_checksum,status FROM specflow_mysql_schema_versions")
    ).one()
    assert row == (1, plan["plan_checksum"], "applied")
    return 1


def check_gate(connection):
    assert connection.info.get("specflow_write_gate_active") is True
    connection.execute(text("SELECT count(*) FROM projects")).scalar_one()


@contextmanager
def kernel_for(case, **kwargs):
    kernel = MySQLWriteKernel(
        case.engine.url,
        case.registration,
        schema_validator=validate_v1,
        full_value_validator=check_gate,
        **kwargs,
    )
    try:
        yield kernel
    finally:
        kernel.close()


def project_fixture(case, insert):
    case.migrate()
    with case.engine.begin() as conn:
        return insert(conn, "projects", context_version=0)


def test_core_orm_one_transaction_and_write_gate_lifetime(mysql_case, insert_mysql_row):
    case = mysql_case
    project = project_fixture(case, insert_mysql_row)
    with kernel_for(case) as kernel:
        with pytest.raises(MySQLRuntimeError, match="INSTANCE_ALREADY_ACTIVE"):
            MySQLWriteKernel(
                case.engine.url,
                case.registration,
                schema_validator=validate_v1,
                full_value_validator=check_gate,
            )
        scan_id = str(uuid4())
        with kernel.transaction() as context:
            assert context.connection.info["specflow_write_gate_active"] is True
            assert context.session.get_bind() is context.connection
            context.session.add(ProjectScan(id=scan_id, project_id=project["id"]))
            context.execute(
                text("UPDATE projects SET context_version=1 WHERE id=:id"), {"id": project["id"]}
            )
            with pytest.raises(WriteContextViolation, match="EXTERNAL_IO_INSIDE_SQL_CONTEXT"):
                kernel.assert_external_io_allowed()
            with pytest.raises(WriteContextViolation, match="CONTEXT_CONTROLS_COMMIT"):
                context.session.commit()
        assert "specflow_write_gate_active" not in context.connection.info
        with kernel.read() as read:
            assert "specflow_write_gate_active" not in read.info
            assert (
                read.execute(
                    text("SELECT context_version FROM projects WHERE id=:id"), {"id": project["id"]}
                ).scalar_one()
                == 1
            )
            assert read.execute(text("SELECT id FROM project_scans")).scalar_one() == scan_id
        with pytest.raises(ValueError, match="atomic rollback"):
            with kernel.transaction() as context:
                context.session.add(ProjectScan(id=str(uuid4()), project_id=project["id"]))
                context.session.flush()
                context.execute(
                    text("UPDATE projects SET context_version=9 WHERE id=:id"),
                    {"id": project["id"]},
                )
                raise ValueError("atomic rollback")
        with kernel.read() as read:
            assert (
                read.execute(
                    text("SELECT context_version FROM projects WHERE id=:id"), {"id": project["id"]}
                ).scalar_one()
                == 1
            )
            assert read.execute(text("SELECT count(*) FROM project_scans")).scalar_one() == 1
        assert kernel.physical_connect_count == 1


@pytest.mark.parametrize("failure", ["schema", "full_keys"])
def test_startup_validation_fails_before_persisted_owner_change(mysql_case, failure):
    case = mysql_case
    case.migrate()
    if failure == "schema":
        with case.engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE projects ADD unexpected BIGINT NULL")
        validator = validate_v1
    else:

        def validator(connection):
            check_gate(connection)
            raise ValueError("full key validation failed")

    with pytest.raises((MigrationRefusal, ValueError)):
        MySQLWriteKernel(
            case.engine.url,
            case.registration,
            schema_validator=validator if failure == "schema" else validate_v1,
            full_value_validator=validator if failure == "full_keys" else check_gate,
        )
    with case.engine.connect() as conn:
        assert conn.execute(
            text("SELECT owner_boot_id,slot_call_id FROM contract_review_runtime WHERE id=1")
        ).one() == (None, None)


def test_two_threads_share_one_serialized_physical_writer(mysql_case, insert_mysql_row):
    case = mysql_case
    project = project_fixture(case, insert_mysql_row)
    with kernel_for(case) as kernel:
        first_inside, release_first, second_started, second_inside = [
            threading.Event() for _ in range(4)
        ]

        def first():
            with kernel.transaction() as context:
                context.execute(
                    text("UPDATE projects SET context_version=context_version+1 WHERE id=:id"),
                    {"id": project["id"]},
                )
                first_inside.set()
                assert release_first.wait(5)
            return kernel.connection_id

        def second():
            second_started.set()
            with kernel.transaction() as context:
                second_inside.set()
                value = context.execute(
                    text("SELECT context_version FROM projects WHERE id=:id"), {"id": project["id"]}
                ).scalar_one()
                context.execute(
                    text("UPDATE projects SET context_version=context_version+1 WHERE id=:id"),
                    {"id": project["id"]},
                )
            return value, kernel.connection_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(first)
            assert first_inside.wait(5)
            b = pool.submit(second)
            assert second_started.wait(5)
            assert not second_inside.wait(0.1)
            release_first.set()
            assert a.result(5) == kernel.connection_id
            assert b.result(5) == (1, kernel.connection_id)
        with kernel.read() as conn:
            assert (
                conn.execute(
                    text("SELECT context_version FROM projects WHERE id=:id"), {"id": project["id"]}
                ).scalar_one()
                == 2
            )


def test_reads_are_independent_repeatable_read_only_and_cannot_gain_locks(
    mysql_case, insert_mysql_row
):
    case = mysql_case
    project = project_fixture(case, insert_mysql_row)
    with kernel_for(case) as kernel:
        with kernel.read() as reader:
            reader_id = reader.execute(text("SELECT CONNECTION_ID()")).scalar_one()
            assert reader_id != kernel.connection_id
            first = reader.execute(
                text("SELECT context_version FROM projects WHERE id=:id"), {"id": project["id"]}
            ).scalar_one()

            def update():
                with kernel.transaction() as context:
                    context.execute(
                        text("UPDATE projects SET context_version=7 WHERE id=:id"),
                        {"id": project["id"]},
                    )

            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(update).result(5)
            assert (
                reader.execute(
                    text("SELECT context_version FROM projects WHERE id=:id"), {"id": project["id"]}
                ).scalar_one()
                == first
                == 0
            )
            with pytest.raises(WriteContextViolation, match="EXTERNAL_IO_INSIDE_SQL_CONTEXT"):
                kernel.assert_external_io_allowed()
        for sql in [
            "UPDATE projects SET context_version=9",
            "SELECT GET_LOCK('forbidden',0)",
            "SELECT * FROM contract_review_runtime FOR UPDATE",
        ]:
            with kernel.read_engine.connect() as conn:
                with pytest.raises(WriteContextViolation, match="READ_ONLY_CONTEXT"):
                    conn.exec_driver_sql(sql)
        with kernel.read() as conn:
            assert (
                conn.execute(
                    text("SELECT context_version FROM projects WHERE id=:id"), {"id": project["id"]}
                ).scalar_one()
                == 7
            )
        kernel.assert_external_io_allowed()


def test_lock_wait_timeout_rolls_back_without_retry_or_losing_same_session(mysql_case):
    case = mysql_case
    case.migrate()
    with kernel_for(case, lock_wait_seconds=1) as kernel:
        with case.engine.connect() as blocker:
            blocker.exec_driver_sql("SELECT * FROM contract_review_runtime WHERE id=1 FOR UPDATE")
            with pytest.raises(MySQLRuntimeError) as caught:
                with kernel.transaction():
                    pytest.fail("must not enter while the mutex row is externally locked")
            assert caught.value.code == "LOCK_WAIT_TIMEOUT"
            assert caught.value.dbapi_code == 1205 and not kernel.lost
            blocker.rollback()
        with kernel.transaction() as context:
            assert (
                context.execute(text("SELECT CONNECTION_ID()")).scalar_one() == kernel.connection_id
            )
        assert kernel.physical_connect_count == 1


def test_disconnect_is_permanent_and_never_revalidates_writer(mysql_case):
    case = mysql_case
    case.migrate()
    with kernel_for(case) as kernel:
        with case.engine.connect() as killer:
            killer.exec_driver_sql(f"KILL CONNECTION {int(kernel.connection_id)}")
        with pytest.raises(MySQLRuntimeError) as caught:
            with kernel.transaction():
                pytest.fail("disconnected writer must not enter")
        assert caught.value.code == "CONNECTION_LOST" and caught.value.retryable is False
        assert kernel.lost
        for _ in range(2):
            with pytest.raises(MySQLRuntimeError):
                with kernel.transaction():
                    pytest.fail("lost writer may not restart")
        assert kernel.physical_connect_count == 1


def test_real_deadlock_1213_is_not_retried_and_keeps_same_physical_writer(
    mysql_case, insert_mysql_row
):
    case = mysql_case
    case.migrate()
    with case.engine.begin() as conn:
        projects = [insert_mysql_row(conn, "projects", context_version=0) for _ in range(24)]
    with kernel_for(case, lock_wait_seconds=5) as kernel:
        entered = threading.Event()

        def victim():
            try:
                with kernel.transaction() as context:
                    entered.set()  # The kernel already holds runtime FOR UPDATE.
                    context.execute(
                        text("UPDATE projects SET context_version=context_version+1 WHERE id=:id"),
                        {"id": projects[0]["id"]},
                    )
            except MySQLRuntimeError as error:
                return error
            return None

        with ThreadPoolExecutor(max_workers=1) as pool:
            with case.engine.connect() as blocker:
                # Make the external transaction heavier: InnoDB selects the
                # unmodified kernel transaction as the deadlock victim.
                blocker.execute(text("UPDATE projects SET context_version=1"))
                future = pool.submit(victim)
                assert entered.wait(5)
                blocker.execute(
                    text(
                        "UPDATE contract_review_runtime SET owner_boot_id=owner_boot_id WHERE id=1"
                    )
                )
                blocker.commit()
            error = future.result(5)
        assert isinstance(error, MySQLRuntimeError)
        assert error.code == "DEADLOCK" and error.dbapi_code == 1213
        assert kernel.active and not kernel.lost and kernel.physical_connect_count == 1
        with kernel.transaction() as context:
            assert (
                context.execute(text("SELECT CONNECTION_ID()")).scalar_one() == kernel.connection_id
            )


def test_commit_response_loss_preserves_inflight_slot_and_old_grant(mysql_case, insert_mysql_row):
    case = mysql_case
    case.migrate()
    with case.engine.begin() as conn:
        call = insert_mysql_row(conn, "contract_review_calls", status="UNKNOWN")
    with kernel_for(case) as kernel:
        with kernel.transaction() as context:
            context.execute(
                text(
                    "UPDATE contract_review_runtime SET slot_call_id=:id,"
                    "slot_execution_instance_id='io-prior' WHERE id=1"
                ),
                {"id": call["id"]},
            )
        grant = kernel.issue_dispatch_grant(call["id"], "io-prior")
        original_commit = kernel._writer_engine.dialect.do_commit

        def commit_then_lose_response(connection):
            original_commit(connection)
            raise kernel._writer_engine.dialect.loaded_dbapi.OperationalError(
                2013, "simulated lost COMMIT response"
            )

        with patch.object(kernel._writer_engine.dialect, "do_commit", commit_then_lose_response):
            with pytest.raises(MySQLRuntimeError) as caught:
                with kernel.transaction() as context:
                    context.execute(
                        text("UPDATE contract_review_capacity SET record_bytes=41 WHERE id=1")
                    )
        assert caught.value.code == "COMMIT_UNKNOWN" and caught.value.retryable is False
        assert kernel.lost and kernel.physical_connect_count == 1
        with pytest.raises(MySQLRuntimeError):
            kernel.issue_dispatch_grant(call["id"], "io-prior")
        calls = []
        with kernel.external_io(grant):
            assert not kernel._mutex.locked()
            calls.append("previously authorized fake transport")
        assert len(calls) == 1
        with pytest.raises(MySQLRuntimeError, match="CONSUMED"):
            with kernel.external_io(grant):
                pytest.fail("a dispatch grant cannot be reused")
        old_boot = kernel.boot_id
        with kernel_for(case, previous_boot_id=old_boot) as replacement:
            with replacement.read() as conn:
                assert conn.execute(
                    text(
                        "SELECT slot_call_id,slot_execution_instance_id "
                        "FROM contract_review_runtime WHERE id=1"
                    )
                ).one() == (call["id"], "io-prior")
                assert (
                    conn.execute(
                        text("SELECT record_bytes FROM contract_review_capacity WHERE id=1")
                    ).scalar_one()
                    == 41
                )
                assert (
                    conn.execute(
                        text("SELECT status FROM contract_review_calls WHERE id=:id"),
                        {"id": call["id"]},
                    ).scalar_one()
                    == "UNKNOWN"
                )
            with pytest.raises(MySQLRuntimeError, match="INHERITED_SLOT"):
                replacement.issue_dispatch_grant(call["id"], "io-prior")
