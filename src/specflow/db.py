"""SQLite persistence for T-002."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    inspect,
    text,
)
from sqlalchemy.engine import make_url
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)

from specflow.database_connections import (
    create_probe_capable_engine,
    create_read_only_mysql_engine,
    require_sqlite_business_backend,
)


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(200))
    repository_path: Mapped[str] = mapped_column(String(1024), unique=True)
    latest_scan_id: Mapped[str | None] = mapped_column(String(36))
    context_version: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="registered")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    scans: Mapped[list["ProjectScan"]] = relationship(back_populates="project")
    runs: Mapped[list["WorkflowRun"]] = relationship(back_populates="project")


class ProjectScan(Base):
    __tablename__ = "project_scans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    source_hash: Mapped[str | None] = mapped_column(String(128))
    tech_stack: Mapped[dict | None] = mapped_column(JSON)
    directory_summary: Mapped[dict | None] = mapped_column(JSON)
    symbol_index: Mapped[dict | None] = mapped_column(JSON)
    scan_result: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    project: Mapped[Project] = relationship(back_populates="scans")


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    requirement_id: Mapped[str | None] = mapped_column(String(36))
    workflow_type: Mapped[str] = mapped_column(String(64))
    current_state: Mapped[str] = mapped_column(String(64), default="created")
    state_payload: Mapped[dict | None] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    result_status: Mapped[str | None] = mapped_column(String(32))
    requirement_hash: Mapped[str | None] = mapped_column(String(64))
    repository_alias: Mapped[str | None] = mapped_column(String(200))
    policy_hash: Mapped[str | None] = mapped_column(String(64))
    artifact_directory: Mapped[str | None] = mapped_column(String(512))
    error_code: Mapped[str | None] = mapped_column(String(128))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    project: Mapped[Project] = relationship(back_populates="runs")
    review_decisions: Mapped[list["ReviewDecision"]] = relationship(back_populates="run")


class ReviewDecision(Base):
    """Append-only, unverified human feedback attached to a reviewable Run."""

    __tablename__ = "review_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("workflow_runs.id"))
    decision: Mapped[str] = mapped_column(String(32))
    reviewer_label: Mapped[str] = mapped_column(String(100))
    rationale: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    run: Mapped[WorkflowRun] = relationship(back_populates="review_decisions")


class Database:
    def __init__(self, url: str, *, mysql_test_registration=None) -> None:
        self.is_mysql = make_url(url).get_backend_name() == "mysql"
        self.mysql_runtime = None
        self.mysql_test_registration = mysql_test_registration
        if self.is_mysql and mysql_test_registration is not None:
            from specflow.mysql_migrations import validate_registration

            validate_registration(mysql_test_registration)
            if (
                mysql_test_registration.get("runtime_purpose")
                != "specflow-mysql-p3-synthetic-runtime"
                or mysql_test_registration.get("schema_version") != 2
                or make_url(url).database != mysql_test_registration["database"]
            ):
                raise ValueError("Explicit P3 synthetic runtime registration is required")
            self.engine = create_read_only_mysql_engine(url)
        else:
            require_sqlite_business_backend(url)
            self.engine = create_probe_capable_engine(url)
        self.factory = sessionmaker(
            self.engine, expire_on_commit=False, info={"specflow_database": self}
        )

    def start_mysql_runtime(self):
        if not self.is_mysql:
            return None
        from specflow.business_sql import validate_mysql_full_value_keys
        from specflow.mysql_migrations_v2 import verify_runtime_schema
        from specflow.mysql_runtime import AUTO_PREVIOUS_BOOT, MySQLWriteKernel

        if self.mysql_runtime is not None:
            self.mysql_runtime._alive()
            return self.mysql_runtime
        reader = self.engine
        self.mysql_runtime = MySQLWriteKernel(
            self.engine.url,
            self.mysql_test_registration,
            schema_validator=verify_runtime_schema,
            full_value_validator=validate_mysql_full_value_keys,
            previous_boot_id=AUTO_PREVIOUS_BOOT,
        )
        self.engine = self.mysql_runtime.read_engine
        self.factory.configure(bind=self.engine)
        reader.dispose()
        return self.mysql_runtime

    def _require_runtime(self):
        from specflow.mysql_runtime import MySQLRuntimeError

        if self.mysql_runtime is None:
            raise MySQLRuntimeError("INSTANCE_NOT_ADMITTED", instance_lost=True)
        self.mysql_runtime._alive()

    @contextmanager
    def write_connection(self):
        if not self.is_mysql:
            with self.engine.begin() as connection:
                yield connection
            return
        from specflow.mysql_runtime import MySQLRuntimeError

        try:
            self._require_runtime()
            with self.mysql_runtime.transaction() as context:
                yield context.connection
        except MySQLRuntimeError as error:
            self._raise_runtime_error(error)

    @contextmanager
    def write_session(self):
        if not self.is_mysql:
            with self.factory.begin() as session:
                yield session
            return
        from specflow.mysql_runtime import MySQLRuntimeError

        try:
            self._require_runtime()
            with self.mysql_runtime.transaction() as context:
                context.session.info["specflow_database"] = self
                yield context.session
        except MySQLRuntimeError as error:
            self._raise_runtime_error(error)

    @staticmethod
    def _raise_runtime_error(error):
        from specflow.contract_review.common import ReviewError

        raise ReviewError(
            error.code,
            "数据库写实例暂时不可用。",
            503,
            retryable=error.retryable,
            instance_lost=error.instance_lost,
            dbapi_code=error.dbapi_code,
            phase=error.phase,
        ) from None

    @contextmanager
    def read_connection(self):
        if self.is_mysql:
            if self.mysql_runtime is None:
                self._require_runtime()
            with self.mysql_runtime.read() as connection:
                yield connection
        else:
            with self.engine.connect() as connection:
                connection.exec_driver_sql("BEGIN")
                try:
                    yield connection
                finally:
                    connection.rollback()

    def close(self):
        if self.mysql_runtime is not None:
            self.mysql_runtime.close()
        self.engine.dispose()

    def create_schema(self) -> None:
        if self.is_mysql:
            # Independently migrated/latest schema was verified under the same
            # instance lock before owner admission. Application startup runs no DDL.
            self._require_runtime()
            return
        Base.metadata.create_all(self.engine)
        self._add_workflow_run_metadata_columns()

    def _add_workflow_run_metadata_columns(self) -> None:
        """Reconcile additive T-056 fields for pre-existing SQLite databases.

        `create_all` deliberately does not alter existing tables.  This small,
        idempotent compatibility bridge adds only nullable metadata columns and
        avoids introducing a migration framework for the portfolio's SQLite
        single-process deployment scope.
        """
        if self.engine.dialect.name != "sqlite":
            return

        existing = {column["name"] for column in inspect(self.engine).get_columns("workflow_runs")}
        missing_columns = {
            "requirement_hash": "VARCHAR(64)",
            "repository_alias": "VARCHAR(200)",
            "policy_hash": "VARCHAR(64)",
            "artifact_directory": "VARCHAR(512)",
            "error_code": "VARCHAR(128)",
        }
        with self.engine.begin() as connection:
            for name, definition in missing_columns.items():
                if name not in existing:
                    connection.execute(
                        text(f"ALTER TABLE workflow_runs ADD COLUMN {name} {definition}")
                    )

    def sessions(self) -> Generator[Session, None, None]:
        if self.is_mysql and self.mysql_runtime is None:
            self._require_runtime()
        session = self.factory()
        try:
            yield session
        finally:
            session.close()


def default_url() -> str:
    path = Path("data/specflow.db")
    path.parent.mkdir(exist_ok=True)
    return f"sqlite:///{path.as_posix()}"
