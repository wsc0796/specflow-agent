"""P3 single-instance MySQL write kernel; no automatic reconnect or retry.

This module does not enable an application backend. Admission requires an
explicit server/database identity; application/business fences are additional.
"""

import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from specflow.database_connections import create_probe_capable_engine
from specflow.mysql_schema import checksum

AUTO_PREVIOUS_BOOT = object()


class MySQLRuntimeError(RuntimeError):
    def __init__(self, code, *, dbapi_code=None, phase=None, instance_lost=False):
        self.code, self.dbapi_code = code, dbapi_code
        self.phase, self.instance_lost = phase, instance_lost
        self.retryable = not instance_lost and code in {"DEADLOCK", "LOCK_WAIT_TIMEOUT"}
        super().__init__(code)


class WriteContextViolation(MySQLRuntimeError):
    def __init__(self, code="WRITE_CONTEXT_REQUIRED"):
        super().__init__(code)


def instance_lock_name(server_uuid, database):
    return "specflow_instance_" + checksum([server_uuid, database])[:44]


def _statement_allowed(statement, *, read_only=False):
    # Trusted application SQL, not an SQL security sandbox. Transaction/session
    # control must still not escape the kernel's commit/admission boundary.
    leading = re.match(r"\s*([A-Za-z]+)", statement)
    allowed = {"SELECT"} if read_only else {"SELECT", "INSERT", "UPDATE", "DELETE"}
    return bool(
        leading
        and leading[1].upper() in allowed
        and not re.search(r"\b(?:GET_LOCK|RELEASE_LOCK|RELEASE_ALL_LOCKS)\s*\(", statement, re.I)
        and not (
            read_only
            and re.search(
                r"\bFOR\s+(?:UPDATE|SHARE)\b|\bLOCK\s+IN\s+SHARE\s+MODE\b", statement, re.I
            )
        )
    )


class _BoundSession(Session):
    def commit(self):
        raise WriteContextViolation("CONTEXT_CONTROLS_COMMIT")

    def rollback(self):
        raise WriteContextViolation("CONTEXT_CONTROLS_ROLLBACK")


@dataclass
class WriteContext:
    connection: object
    session: Session
    runtime_row: dict

    def execute(self, *args, **kwargs):
        return self.connection.execute(*args, **kwargs)

    def exec_driver_sql(self, *args, **kwargs):
        return self.connection.exec_driver_sql(*args, **kwargs)


@dataclass
class DispatchGrant:
    boot_id: str
    call_id: str
    execution_instance_id: str
    discovery: bool
    _nonce: object = field(repr=False)
    _consumed: bool = field(default=False, repr=False)


class MySQLWriteKernel:
    def __init__(
        self,
        url,
        identity,
        *,
        schema_validator,
        full_value_validator,
        previous_boot_id=None,
        lock_wait_seconds=5,
    ):
        parsed = make_url(url)
        if parsed.drivername != "mysql+pymysql":
            raise ValueError("MySQL kernel requires mysql+pymysql")
        if not 1 <= lock_wait_seconds <= 30:
            raise ValueError("Invalid database lock wait timeout")
        self.boot_id = "boot_" + uuid4().hex
        self.identity = {"server_uuid": identity["server_uuid"], "database": identity["database"]}
        self.lock_name = instance_lock_name(**self.identity)
        self._mutex, self._state_mutex = threading.Lock(), threading.Lock()
        self._local = threading.local()
        self._state, self._lost_reason = "initializing", None
        self._nonce, self._granted, self._inherited = object(), set(), set()
        self._read_owners = {}
        self._raw = self._writer = None
        self._write_info = {}
        self.physical_connect_count = 0
        self.read_engine = create_probe_capable_engine(parsed)
        event.listen(self.read_engine, "begin", self._start_read_transaction)
        event.listen(self.read_engine, "commit", self._finish_read_transaction)
        event.listen(self.read_engine, "rollback", self._finish_read_transaction)
        event.listen(self.read_engine, "before_cursor_execute", self._read_statement)
        args, options = self.read_engine.dialect.create_connect_args(parsed)
        options.update(
            charset="utf8mb4",
            collation="utf8mb4_0900_bin",
            binary_prefix=True,
            connect_timeout=5,
            read_timeout=15,
            write_timeout=15,
            init_command="SET time_zone = '+00:00'",
        )

        def connect_once():
            if self.physical_connect_count:
                self._lose("CONNECTION_LOST")
                raise MySQLRuntimeError("RECONNECT_FORBIDDEN", instance_lost=True)
            self.physical_connect_count += 1
            return self.read_engine.dialect.loaded_dbapi.connect(*args, **options)

        self._writer_engine = create_engine(
            parsed,
            creator=connect_once,
            poolclass=NullPool,
            pool_pre_ping=False,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
        )

        @event.listens_for(self._writer_engine, "connect")
        def configure(connection, _):
            cursor = connection.cursor()
            try:
                cursor.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_bin")
                cursor.execute(f"SET SESSION innodb_lock_wait_timeout={int(lock_wait_seconds)}")
            finally:
                cursor.close()

        try:
            self._writer = self._writer_engine.connect()
            self._raw = self._writer.connection.driver_connection
            self._write_info = self._writer.info
            event.listen(self._writer_engine, "before_cursor_execute", self._before_statement)
            event.listen(self._writer_engine, "begin", self._before_begin)
            event.listen(self._writer_engine, "commit", self._before_commit)
            event.listen(self._writer_engine, "rollback", self._before_rollback)
            self._admit(previous_boot_id, schema_validator, full_value_validator)
            self._state = "alive"
        except BaseException as error:
            translated = self._translated(error) if self._raw is not None else error
            self._lose("ADMISSION_FAILED")
            self._write_info.pop("specflow_write_gate_active", None)
            if self._writer is not None:
                self._writer.invalidate()
                self._local.control = "rollback"
                self._writer.close()
            self._writer_engine.dispose()
            self.read_engine.dispose()
            if translated is error:
                raise
            raise translated from None

    @property
    def lost(self):
        return self._lost_reason is not None

    @property
    def active(self):
        return self._state == "alive"

    def _lose(self, code):
        with self._state_mutex:
            if self._state != "closed":
                self._state = "lost"
                self._lost_reason = self._lost_reason or code

    def _alive(self):
        if not self.active:
            raise MySQLRuntimeError(self._lost_reason or "INSTANCE_CLOSED", instance_lost=True)

    def _query(self, sql, params=()):
        cursor = self._raw.cursor()
        try:
            cursor.execute(sql, params)
            return cursor.fetchall()
        finally:
            cursor.close()

    def _runtime(self, *, lock=False):
        rows = self._query(
            "SELECT owner_boot_id,slot_call_id,slot_execution_instance_id,slot_discovery_call_id "
            "FROM contract_review_runtime WHERE id=1" + (" FOR UPDATE" if lock else "")
        )
        if len(rows) != 1:
            raise MySQLRuntimeError("RUNTIME_ROW_MISSING")
        return dict(
            zip(
                [
                    "owner_boot_id",
                    "slot_call_id",
                    "slot_execution_instance_id",
                    "slot_discovery_call_id",
                ],
                rows[0],
                strict=True,
            )
        )

    def _admit(self, previous_boot_id, schema_validator, full_value_validator):
        actual = self._query("SELECT @@server_uuid,DATABASE(),CONNECTION_ID()")[0]
        if tuple(actual[:2]) != (self.identity["server_uuid"], self.identity["database"]):
            raise MySQLRuntimeError("DATABASE_IDENTITY_MISMATCH")
        self.connection_id = actual[2]
        if self._query("SELECT GET_LOCK(%s,0)", (self.lock_name,))[0][0] != 1:
            raise MySQLRuntimeError("INSTANCE_ALREADY_ACTIVE")
        # Validate latest schema before any persisted owner mutation. This same
        # physical session retains the instance lock across the read rollback.
        self._raw.rollback()
        self._local.control, self._local.admission = "admission_read", "schema"
        self._writer.begin()
        try:
            self._query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            self._query("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            self.schema_version = schema_validator(self._writer)
        finally:
            self._rollback()
            self._local.admission = None
        self._local.control, self._local.admission = "begin", "keys"
        transaction = self._writer.begin()
        try:
            runtime = self._runtime(lock=True)
            if previous_boot_id is AUTO_PREVIOUS_BOOT:
                previous_boot_id = runtime["owner_boot_id"]
            if runtime["owner_boot_id"] != previous_boot_id:
                raise MySQLRuntimeError("PREVIOUS_BOOT_MISMATCH")
            self._local.previous_boot = previous_boot_id
            self._physical_fence()
            if previous_boot_id is None and (
                runtime["slot_call_id"] or runtime["slot_discovery_call_id"]
            ):
                raise MySQLRuntimeError("OWNER_STATE_INCONSISTENT")
            self._write_info["specflow_write_gate_active"] = True
            full_value_validator(self._writer)
            for discovery, field_name in [
                (False, "slot_call_id"),
                (True, "slot_discovery_call_id"),
            ]:
                if runtime[field_name]:
                    self._inherited.add(
                        (discovery, runtime[field_name], runtime["slot_execution_instance_id"])
                    )
            self._fence(expected_boot=previous_boot_id, initializing=True)
            self._query(
                "UPDATE contract_review_runtime SET owner_boot_id=%s WHERE id=1", (self.boot_id,)
            )
            self._local.admission, self._local.control = "owner_commit", "commit"
            transaction.commit()
        except BaseException as error:
            translated = self._translated(error)
            self._rollback()
            if translated is error:
                raise
            raise translated from None
        finally:
            self._write_info.pop("specflow_write_gate_active", None)
            self._local.control, self._local.admission = None, None
            self._local.commit_entered = False

    def _physical_fence(self):
        if self._writer.invalidated or not self._raw.open:
            self._lose("CONNECTION_LOST")
            raise MySQLRuntimeError("CONNECTION_LOST", instance_lost=True)
        current, owner = self._query("SELECT CONNECTION_ID(),IS_USED_LOCK(%s)", (self.lock_name,))[
            0
        ]
        if current != self.connection_id or owner != self.connection_id:
            self._lose("INSTANCE_FENCE_LOST")
            raise MySQLRuntimeError("INSTANCE_FENCE_LOST", instance_lost=True)

    def _fence(self, *, expected_boot=None, initializing=False):
        if not initializing:
            self._alive()
        self._physical_fence()
        runtime = self._runtime()
        expected = expected_boot if initializing else self.boot_id
        if runtime["owner_boot_id"] != expected:
            self._lose("INSTANCE_FENCE_LOST")
            raise MySQLRuntimeError("INSTANCE_FENCE_LOST", instance_lost=True)
        return runtime

    def _before_begin(self, connection):
        if getattr(self._local, "control", None) not in {"begin", "admission_read"}:
            raise WriteContextViolation()

    def _before_commit(self, connection):
        if getattr(self._local, "control", None) != "commit":
            raise WriteContextViolation("CONTEXT_CONTROLS_COMMIT")
        if getattr(self._local, "admission", None) == "owner_commit":
            self._fence(expected_boot=self.boot_id, initializing=True)
        else:
            self._fence()
        self._local.commit_entered = True

    def _before_rollback(self, connection):
        if getattr(self._local, "control", None) != "rollback":
            raise WriteContextViolation("CONTEXT_CONTROLS_ROLLBACK")

    def _before_statement(self, connection, cursor, statement, parameters, context, executemany):
        admission = getattr(self._local, "admission", None)
        if admission in {"schema", "keys"}:
            if not _statement_allowed(statement, read_only=True):
                raise WriteContextViolation("READ_ONLY_STARTUP_VALIDATION")
            if admission == "schema":
                self._physical_fence()
            else:
                self._fence(expected_boot=self._local.previous_boot, initializing=True)
            return
        if not getattr(self._local, "writing", False) or not connection.info.get(
            "specflow_write_gate_active"
        ):
            raise WriteContextViolation()
        if not _statement_allowed(statement):
            raise WriteContextViolation("TRANSACTION_OR_SESSION_CONTROL_FORBIDDEN")
        self._fence()

    def _translated(self, error):
        if isinstance(error, MySQLRuntimeError) and error.instance_lost:
            return error
        original = getattr(error, "orig", error)
        args = getattr(original, "args", ())
        code = args[0] if args and isinstance(args[0], int) else None
        if code in {1213, 1205}:
            return MySQLRuntimeError(
                "DEADLOCK" if code == 1213 else "LOCK_WAIT_TIMEOUT",
                dbapi_code=code,
                phase="transaction",
            )
        disconnected = (
            getattr(error, "connection_invalidated", False)
            or self._writer.invalidated
            or not self._raw.open
            or code in {0, 2002, 2003, 2006, 2013, 2055}
        )
        if disconnected or getattr(self._local, "commit_entered", False):
            label = (
                "COMMIT_UNKNOWN"
                if getattr(self._local, "commit_entered", False)
                else "CONNECTION_LOST"
            )
            self._lose(label)
            return MySQLRuntimeError(
                label,
                dbapi_code=code,
                phase="commit" if label == "COMMIT_UNKNOWN" else "transaction",
                instance_lost=True,
            )
        return error

    def _rollback(self):
        self._local.control = "rollback"
        if not self._writer.closed:
            self._writer.rollback()
        # An intercepted manual commit may have already ended SQLAlchemy's
        # logical transaction. Always clear the physical transaction as well.
        if self._raw.open:
            self._raw.rollback()

    def _start_read_transaction(self, connection):
        if getattr(self._local, "writing", False):
            raise WriteContextViolation("READ_MUST_JOIN_WRITE_CONTEXT")
        cursor = connection.connection.driver_connection.cursor()
        try:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        finally:
            cursor.close()
        active = getattr(self._local, "read_connections", None)
        if active is None:
            active = self._local.read_connections = set()
        active.add(id(connection))
        with self._state_mutex:
            self._read_owners[id(connection)] = active

    def _finish_read_transaction(self, connection):
        with self._state_mutex:
            active = self._read_owners.pop(id(connection), None)
            if active is not None:
                active.discard(id(connection))

    def _read_statement(self, connection, cursor, statement, parameters, context, executemany):
        if not _statement_allowed(statement, read_only=True):
            raise WriteContextViolation("READ_ONLY_CONTEXT")

    @contextmanager
    def transaction(self):
        if getattr(self._local, "sql_depth", 0):
            raise WriteContextViolation("NESTED_WRITE_OR_IO_CONTEXT")
        self._alive()
        with self._mutex:
            self._alive()
            session = None
            self._local.sql_depth = 1
            self._local.writing = True
            self._local.commit_entered = False
            try:
                self._local.control = "begin"
                transaction = self._writer.begin()
                runtime = self._runtime(lock=True)  # First business read is the fixed mutex row.
                self._fence()
                self._write_info["specflow_write_gate_active"] = True
                self._local.control = None
                session = _BoundSession(
                    bind=self._writer, expire_on_commit=False, join_transaction_mode="rollback_only"
                )
                context = WriteContext(self._writer, session, runtime)
                session.info["specflow_write_context"] = context
                yield context
                session.flush()
                self._fence()
                self._local.control = "commit"
                transaction.commit()
            except BaseException as error:
                translated = self._translated(error)
                try:
                    self._rollback()
                except BaseException:
                    self._lose("CONNECTION_LOST")
                    if (
                        not isinstance(translated, MySQLRuntimeError)
                        or not translated.instance_lost
                    ):
                        translated = MySQLRuntimeError("CONNECTION_LOST", instance_lost=True)
                if translated is error:
                    raise
                raise translated from None
            finally:
                self._local.control = "rollback"
                if session is not None:
                    session.close()
                # Accessing Connection.info on an invalidated connection can
                # attempt revalidation. The one-shot creator refuses it; avoid it.
                self._write_info.pop("specflow_write_gate_active", None)
                self._local.writing = False
                self._local.sql_depth = 0
                self._local.control = None
                if self.lost:
                    self._local.control = "rollback"
                    self._writer.invalidate()
                    self._writer.close()
                    self._local.control = None

    @contextmanager
    def read(self):
        if getattr(self._local, "sql_depth", 0):
            raise WriteContextViolation("NESTED_READ_CONTEXT")
        self._local.sql_depth = 1
        try:
            with self.read_engine.connect() as connection:
                transaction = connection.begin()
                try:
                    yield connection
                finally:
                    transaction.rollback()
        finally:
            self._local.sql_depth = 0

    def assert_external_io_allowed(self):
        if getattr(self._local, "sql_depth", 0) or getattr(self._local, "read_connections", None):
            raise WriteContextViolation("EXTERNAL_IO_INSIDE_SQL_CONTEXT")
        self._alive()

    def issue_dispatch_grant(self, call_id, execution_instance_id, *, discovery=False):
        self.assert_external_io_allowed()
        key = (discovery, call_id, execution_instance_id)
        if key in self._inherited:
            raise MySQLRuntimeError("INHERITED_SLOT_NOT_DISPATCHABLE")
        with self.transaction() as context:
            slot = "slot_discovery_call_id" if discovery else "slot_call_id"
            if (
                context.runtime_row[slot] != call_id
                or context.runtime_row["slot_execution_instance_id"] != execution_instance_id
            ):
                raise MySQLRuntimeError("DISPATCH_SLOT_MISMATCH")
        with self._state_mutex:
            self._alive()
            if key in self._granted:
                raise MySQLRuntimeError("DISPATCH_GRANT_ALREADY_ISSUED")
            self._granted.add(key)
            return DispatchGrant(
                self.boot_id, call_id, execution_instance_id, discovery, self._nonce
            )

    @contextmanager
    def external_io(self, grant):
        if getattr(self._local, "sql_depth", 0) or getattr(self._local, "read_connections", None):
            raise WriteContextViolation("EXTERNAL_IO_INSIDE_SQL_CONTEXT")
        with self._state_mutex:
            if grant._nonce is not self._nonce or grant._consumed:
                raise MySQLRuntimeError("INVALID_OR_CONSUMED_DISPATCH_GRANT")
            grant._consumed = True
        # Previously granted I/O may be in flight when loss occurs. It is not
        # revoked here; domain recovery retains UNKNOWN and occupied slots.
        yield grant

    def open_start_gate(self, grant, gate):
        """Last local admission is linearized with detected instance loss."""
        if getattr(self._local, "sql_depth", 0) or getattr(self._local, "read_connections", None):
            raise WriteContextViolation("EXTERNAL_IO_INSIDE_SQL_CONTEXT")
        with self._state_mutex:
            self._alive()
            if grant._nonce is not self._nonce or grant._consumed:
                raise MySQLRuntimeError("INVALID_OR_CONSUMED_DISPATCH_GRANT")
            gate.set()

    def close(self):
        if getattr(self._local, "sql_depth", 0):
            raise WriteContextViolation("CLOSE_INSIDE_SQL_CONTEXT")
        with self._state_mutex:
            self._state = "closed"
        with self._mutex:
            self._local.control = "rollback"
            if self._writer is not None and not self._writer.closed:
                self._writer.close()  # Physical close releases the advisory lock.
            self._local.control = None
            self._writer_engine.dispose()
            self.read_engine.dispose()
