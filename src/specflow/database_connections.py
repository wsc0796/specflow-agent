"""Connection foundations; MySQL business persistence is deliberately gated off."""

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, Engine, make_url


class UnsupportedBusinessBackend(ValueError):
    """The requested backend has no accepted business migration yet."""


def require_sqlite_business_backend(url: str | URL) -> None:
    if make_url(url).get_backend_name() != "sqlite":
        raise UnsupportedBusinessBackend(
            "业务存储目前只支持 SQLite；MySQL 仅开放独立连接探针，尚未完成业务迁移验收。"
        )


def create_probe_capable_engine(url: str | URL) -> Engine:
    """Create SQLite or experimental MySQL connections, without creating business tables.

    No transaction or external call is retried here. pre_ping checks pool checkout
    only; callers must handle transaction failure and unknown COMMIT separately.
    """
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        engine = create_engine(parsed, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def configure_sqlite(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")

        return engine
    if parsed.drivername != "mysql+pymysql":
        raise ValueError("连接基础仅支持 SQLite 或 mysql+pymysql。")
    engine = create_engine(
        parsed,
        isolation_level="READ COMMITTED",
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "charset": "utf8mb4",
            "collation": "utf8mb4_0900_bin",
            "init_command": "SET time_zone = '+00:00'",
            "binary_prefix": True,
            "connect_timeout": 5,
            "read_timeout": 15,
            "write_timeout": 15,
        },
    )

    def configure_mysql(connection, _):
        # SQLAlchemy's MySQL dialect runs SET NAMES during its own connect
        # callback, overriding PyMySQL's collation argument. Apply the explicit
        # probe convention after dialect initialization on each new connection.
        cursor = connection.cursor()
        try:
            cursor.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_bin")
        finally:
            cursor.close()

    event.listen(engine, "connect", configure_mysql)
    return engine


def safe_database_failure(error: Exception) -> dict[str, str | int | bool | None]:
    """Expose bounded DBAPI diagnostics without SQL, parameters or credentials."""
    original = getattr(error, "orig", None)
    args = getattr(original, "args", ())
    code = args[0] if args and isinstance(args[0], int) else None
    return {
        "exception_type": type(error).__name__,
        "dbapi_code": code,
        "connection_invalidated": bool(getattr(error, "connection_invalidated", False)),
    }


def create_read_only_mysql_engine(url):
    """Pre-admission reader only; no ORM/Core write or named-lock escape."""
    from specflow.mysql_runtime import WriteContextViolation, _statement_allowed

    engine = create_probe_capable_engine(url)

    @event.listens_for(engine, "begin")
    def read_snapshot(connection):
        cursor = connection.connection.driver_connection.cursor()
        try:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        finally:
            cursor.close()

    @event.listens_for(engine, "before_cursor_execute")
    def read_only(conn, cursor, statement, parameters, context, executemany):
        if not _statement_allowed(statement, read_only=True):
            raise WriteContextViolation("READ_ONLY_CONTEXT")

    return engine
