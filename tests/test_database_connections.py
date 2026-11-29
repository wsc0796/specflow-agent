"""P1 connection foundations and business fail-closed boundaries."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

from specflow.contract_review.store import ReviewStore
from specflow.database_connections import (
    UnsupportedBusinessBackend,
    create_probe_capable_engine,
    safe_database_failure,
)
from specflow.db import Database


def test_sqlite_pragmas_and_rollback(tmp_path):
    engine = create_probe_capable_engine(f"sqlite:///{tmp_path / 'probe.sqlite'}")
    with engine.begin() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
        conn.exec_driver_sql("CREATE TABLE probe (id INTEGER PRIMARY KEY)")
    with engine.connect() as conn:
        conn.execute(text("INSERT INTO probe VALUES (1)"))
        conn.rollback()
        assert conn.exec_driver_sql("SELECT count(*) FROM probe").scalar_one() == 0
    engine.dispose()


def test_mysql_factory_configuration_is_connection_only():
    with (
        patch("specflow.database_connections.create_engine") as create,
        patch("specflow.database_connections.event.listen") as listen,
    ):
        create_probe_capable_engine("mysql+pymysql://probe:secret@127.0.0.1/probe")
    options = create.call_args.kwargs
    assert options["isolation_level"] == "READ COMMITTED"
    assert options["pool_pre_ping"] is True
    assert options["hide_parameters"] is True
    assert "check_same_thread" not in options["connect_args"]
    assert options["connect_args"]["charset"] == "utf8mb4"
    assert options["connect_args"]["collation"] == "utf8mb4_0900_bin"
    assert options["connect_args"]["init_command"] == "SET time_zone = '+00:00'"
    assert listen.call_args.args[:2] == (create.return_value, "connect")


@pytest.mark.parametrize("backend", ["mysql+pymysql", "mysql", "postgresql"])
def test_business_entry_points_refuse_before_engine_creation(backend):
    url = URL.create(backend, username="u", password="do-not-print", host="127.0.0.1")
    with patch("specflow.db.create_probe_capable_engine") as create:
        with pytest.raises(UnsupportedBusinessBackend) as caught:
            Database(url)
        create.assert_not_called()
    assert "do-not-print" not in str(caught.value)
    database = SimpleNamespace(engine=SimpleNamespace(url=url))
    with pytest.raises(UnsupportedBusinessBackend):
        ReviewStore(database)


def test_safe_database_failure_never_reports_sql_or_parameters():
    original = Exception(2013, "credentials=secret and SQL body")
    error = OperationalError("sensitive statement", {"password": "secret"}, original)
    assert safe_database_failure(error) == {
        "exception_type": "OperationalError",
        "dbapi_code": 2013,
        "connection_invalidated": False,
    }


def test_other_probe_backends_are_explicitly_rejected():
    with pytest.raises(ValueError, match="仅支持"):
        create_probe_capable_engine("postgresql://u:secret@127.0.0.1/probe")
