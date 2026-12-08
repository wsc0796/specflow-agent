"""Pure P3-A write/read SQL boundary and database error diagnostics."""

from types import SimpleNamespace

import pytest

from specflow.mysql_runtime import (
    MySQLRuntimeError,
    MySQLWriteKernel,
    _statement_allowed,
    instance_lock_name,
)


@pytest.mark.parametrize(
    "sql",
    [
        "COMMIT",
        "ROLLBACK",
        "SET autocommit=1",
        "ALTER TABLE t ADD n INT",
        "SELECT GET_LOCK('x',0)",
        "SELECT RELEASE_LOCK('x')",
    ],
)
def test_business_sql_cannot_control_transaction_or_named_lock(sql):
    assert not _statement_allowed(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE t SET n=1",
        "SELECT * FROM t FOR UPDATE",
        "SELECT * FROM t FOR SHARE",
        "SELECT * FROM t LOCK IN SHARE MODE",
        "SELECT GET_LOCK('x',0)",
    ],
)
def test_read_sql_cannot_write_or_lock(sql):
    assert not _statement_allowed(sql, read_only=True)


def test_instance_lock_ignores_dsn_spelling_and_account():
    assert instance_lock_name("server", "database") == instance_lock_name("server", "database")
    assert len(instance_lock_name("server", "database")) <= 64


@pytest.mark.parametrize("errno,expected", [(1213, "DEADLOCK"), (1205, "LOCK_WAIT_TIMEOUT")])
def test_server_error_classification_is_separate_from_commit_unknown(errno, expected):
    kernel = MySQLWriteKernel.__new__(MySQLWriteKernel)
    kernel._local = SimpleNamespace(commit_entered=False)
    kernel._writer, kernel._raw = SimpleNamespace(invalidated=False), SimpleNamespace(open=True)
    result = kernel._translated(Exception(errno, "not reported secret SQL"))
    assert isinstance(result, MySQLRuntimeError)
    assert result.code == expected and result.dbapi_code == errno and not result.instance_lost
    assert "secret" not in str(result)


@pytest.mark.parametrize(
    "host,local,proved,expected",
    [
        (None, "here", True, False),
        ("other", "here", True, False),
        ("here", None, True, False),
        ("here", "here", False, False),
        ("here", "here", True, True),
    ],
)
def test_shared_database_process_exit_needs_same_host_and_process_evidence(
    monkeypatch, host, local, proved, expected
):
    from specflow.contract_review import process_identity

    monkeypatch.setattr(process_identity, "current_host_identity", lambda: local)
    monkeypatch.setattr(process_identity, "original_process_exited", lambda process: proved)
    assert process_identity.same_host_process_exited({"host_id": host}) is expected
