"""Planning-only synthetic trial guard; no credential discovery or remote authorization."""

from __future__ import annotations

import contextvars
import json
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import text

from specflow.contract_review.common import canonical, digest
from specflow.contract_review.provider import OpenAIReviewAdapter, ProviderFailure
from specflow.contract_review.sources import strict_json


def instant(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("Planning trial window requires timezone-aware timestamps")
    return parsed


def worker_database_reference(value):
    if getattr(value, "is_mysql", False):
        return value
    if isinstance(value, dict):
        if value.get("runtime_purpose") != "specflow-mysql-p3-synthetic-runtime":
            raise ValueError("MYSQL_WORKER_REGISTRATION_REQUIRED")
        return dict(value)
    return Path(value).resolve()


def worker_database_binding(value):
    if getattr(value, "is_mysql", False):
        value = value.mysql_test_registration
    if isinstance(value, dict):
        return canonical(
            {"backend": "mysql", "server_uuid": value["server_uuid"], "database": value["database"]}
        )
    return str(value)


@dataclass(frozen=True)
class PlanningTrialPolicy:
    trial_id: str
    model: str
    base_url: str
    not_before: str
    expires: str
    authorization: str = "synthetic-offline-only"
    call_limit: int = 12
    input_token_bound: int = 200000
    output_token_limit: int = 8000
    budget_units: int = 3000000

    def __post_init__(self):
        if (
            not self.trial_id
            or not self.model
            or self.base_url != "https://planning-offline.invalid"
            or self.authorization != "synthetic-offline-only"
            or not instant(self.not_before) < instant(self.expires)
            or any(
                type(value) is not int or value < 1
                for value in (
                    self.call_limit,
                    self.input_token_bound,
                    self.output_token_limit,
                    self.budget_units,
                )
            )
            or self.call_limit > 12
            or self.output_token_limit > 8000
        ):
            raise ValueError("Invalid explicit synthetic planning policy")

    def record(self):
        return {
            **asdict(self),
            "accounting": "synthetic token units; not money or live authorization",
        }

    @property
    def binding(self):
        return digest(self.record())

    def require_window(self):
        if not instant(self.not_before) <= datetime.now(UTC) < instant(self.expires):
            raise ProviderFailure("PLANNING_TRIAL_WINDOW_CLOSED", remote_outcome="not_applicable")

    def quote(self, wire):
        output = wire.get("max_tokens")
        if type(output) is not int or not 1 <= output <= self.output_token_limit:
            raise ProviderFailure("PLANNING_OUTPUT_BOUND_INVALID", remote_outcome="not_applicable")
        return self.input_token_bound + output


class PlanningTrialLedger:
    """Committed, exclusive trial identity and per-call reservation journal."""

    def __init__(self, path, policy, worker_database):
        self.path, self.policy = Path(path).resolve(), policy
        self.worker_database = worker_database_reference(worker_database)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Existing identities are never silently reset, even after a clean exit.
        with self._connect() as conn:
            conn.executescript(
                "CREATE TABLE IF NOT EXISTS trials (id TEXT PRIMARY KEY,policy TEXT NOT NULL,"
                "halt TEXT); CREATE TABLE IF NOT EXISTS calls (id TEXT PRIMARY KEY,"
                "instance_id TEXT UNIQUE NOT NULL,identity TEXT NOT NULL,wire TEXT NOT NULL,"
                "reserved INTEGER NOT NULL,settled INTEGER,response_model TEXT,"
                "state TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY AUTOINCREMENT,"
                "kind TEXT NOT NULL,body TEXT NOT NULL,monotonic REAL NOT NULL);"
            )
            if conn.execute("SELECT count(*) FROM trials").fetchone()[0]:
                raise ValueError("PLANNING_TRIAL_IDENTITY_ALREADY_USED")
            conn.execute(
                "INSERT INTO trials VALUES (?,?,NULL)",
                (policy.trial_id, canonical(policy.record())),
            )
            self._event(conn, "trial_registered", policy.record())

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=FULL")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _event(conn, kind, body):
        conn.execute(
            "INSERT INTO events(kind,body,monotonic) VALUES (?,?,?)",
            (kind, canonical(body), time.monotonic()),
        )

    def bind_worker_database(self, database):
        if worker_database_binding(self.worker_database) != worker_database_binding(database):
            raise ValueError("WORKER_DATABASE_BINDING_MISMATCH")
        self.worker_database = database

    def _require_business_dispatch(self):
        if getattr(self.worker_database, "is_mysql", False):
            runtime = self.worker_database.mysql_runtime
            if runtime is None or not runtime.active:
                raise ProviderFailure("MYSQL_INSTANCE_LOST", remote_outcome="not_applicable")
            runtime.assert_external_io_allowed()

    def verify_worker(self, identity, wire, profile):
        statement = (
            "SELECT c.*,j.review_id,j.input_id,j.status AS job_status,j.owner_boot_id,"
            "j.attempt_token,i.body AS frozen FROM contract_review_calls c "
            "JOIN contract_review_jobs j ON j.id=c.job_id "
            "JOIN contract_review_inputs i ON i.id=j.input_id WHERE c.id=:call"
        )
        if getattr(self.worker_database, "is_mysql", False):
            with self.worker_database.read_connection() as conn:
                row = (
                    conn.execute(text(statement), {"call": identity["call_id"]}).mappings().first()
                )
                slot = (
                    conn.execute(text("SELECT * FROM contract_review_runtime WHERE id=1"))
                    .mappings()
                    .first()
                )
        else:
            if isinstance(self.worker_database, dict):
                raise ProviderFailure("WORKER_DATABASE_NOT_BOUND", remote_outcome="not_applicable")
            with closing(
                sqlite3.connect(f"{self.worker_database.as_uri()}?mode=ro", uri=True)
            ) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                row = conn.execute(
                    statement.replace(":call", "?"), (identity["call_id"],)
                ).fetchone()
                slot = conn.execute("SELECT * FROM contract_review_runtime WHERE id=1").fetchone()
        if row is None:
            raise ProviderFailure("PLANNING_CALL_IDENTITY_INVALID", remote_outcome="not_applicable")
        body, frozen = json.loads(row["body"]), json.loads(row["frozen"])
        if (
            row["job_id"] != identity["job_id"]
            or row["review_id"] != identity["planning_id"]
            or row["input_id"] != identity["input_id"]
            or row["owner_boot_id"] != identity["boot_id"]
            or row["attempt_token"] != identity["attempt_token"]
            or row["status"] != "dispatch_started"
            or row["job_status"] != "running"
            or body["local_io_state"] != "running"
            or body["execution_instance_id"] != identity["instance_id"]
            or slot["slot_call_id"] != identity["call_id"]
            or slot["slot_execution_instance_id"] != identity["instance_id"]
            or frozen["execution_profile"] != profile
            or frozen["profile_hash"] != digest(profile)
            or body["projection"]["payload"] != wire
            or body["projection"]["profile_hash"] != frozen["profile_hash"]
        ):
            raise ProviderFailure("PLANNING_CALL_IDENTITY_INVALID", remote_outcome="not_applicable")

    def reserve(self, identity, wire, profile):
        self.policy.require_window()
        self._require_business_dispatch()
        if identity.get("trial_id") != self.policy.trial_id or identity.get(
            "profile_hash"
        ) != digest(profile):
            raise ProviderFailure("PLANNING_CALL_IDENTITY_INVALID", remote_outcome="not_applicable")
        self.verify_worker(identity, wire, profile)
        quote = self.policy.quote(wire)
        self._require_business_dispatch()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM calls WHERE id=? OR instance_id=?",
                (identity["call_id"], identity["instance_id"]),
            ).fetchone():
                raise ProviderFailure("PLANNING_DUPLICATE_CALL", remote_outcome="not_applicable")
            halt = conn.execute("SELECT halt FROM trials").fetchone()[0]
            rows = conn.execute("SELECT reserved,settled FROM calls").fetchall()
            if halt or len(rows) >= self.policy.call_limit:
                raise ProviderFailure(
                    halt or "PLANNING_CALL_LIMIT", remote_outcome="not_applicable"
                )
            if (
                sum(
                    row["settled"] if row["settled"] is not None else row["reserved"]
                    for row in rows
                )
                + quote
                > self.policy.budget_units
            ):
                raise ProviderFailure("PLANNING_BUDGET_EXHAUSTED", remote_outcome="not_applicable")
            try:
                conn.execute(
                    "INSERT INTO calls VALUES (?,?,?,?,?,NULL,NULL,'reserved')",
                    (
                        identity["call_id"],
                        identity["instance_id"],
                        canonical(identity),
                        canonical(wire),
                        quote,
                    ),
                )
            except sqlite3.IntegrityError:
                raise ProviderFailure(
                    "PLANNING_DUPLICATE_CALL", remote_outcome="not_applicable"
                ) from None
            self._event(
                conn,
                "reserved_before_transport",
                {**identity, "wire_hash": digest(wire), "reserved_units": quote},
            )

    def transport_started(self, identity, wire):
        self.policy.require_window()
        self._require_business_dispatch()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM calls WHERE id=?", (identity["call_id"],)).fetchone()
            if row is None or row["state"] != "reserved" or row["wire"] != canonical(wire):
                raise ProviderFailure(
                    "PLANNING_TRANSPORT_IDENTITY_INVALID", remote_outcome="not_applicable"
                )
            conn.execute(
                "UPDATE calls SET state='transport_entered' WHERE id=?", (identity["call_id"],)
            )
            self._event(conn, "mock_transport_entered", {**identity, "wire_hash": digest(wire)})
        self.policy.require_window()
        self._require_business_dispatch()

    def response_identity(self, call_id, raw, complete):
        model = None
        if complete:
            try:
                model = strict_json(raw.decode("utf-8")).get("model")
            except (ValueError, UnicodeError, AttributeError):
                pass
        model = model if isinstance(model, str) and 0 < len(model) <= 256 else None
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE calls SET response_model=? WHERE id=?", (model, call_id))
            self._event(
                conn,
                "response_identity",
                {"call_id": call_id, "model": model, "complete": complete},
            )

    def received(self, call_id, result):
        usage = result.get("usage", {})
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
            valid = isinstance(usage, dict) and all(
                type(usage.get(key)) is int and usage[key] >= 0
                for key in ("input_tokens", "output_tokens")
            )
            code = (
                "PLANNING_RESPONSE_MODEL_INVALID"
                if row["response_model"] != self.policy.model
                else "PLANNING_USAGE_UNKNOWN"
                if not valid
                else "PLANNING_USAGE_BOUND_VIOLATION"
                if usage["input_tokens"] > self.policy.input_token_bound
                or usage["output_tokens"] > self.policy.output_token_limit
                else None
            )
            if code:
                conn.execute("UPDATE trials SET halt=?", (code,))
                conn.execute("UPDATE calls SET state='UNKNOWN' WHERE id=?", (call_id,))
                self._event(
                    conn, "reservation_retained", {"call_id": call_id, "code": code, "usage": usage}
                )
            else:
                charge = usage["input_tokens"] + usage["output_tokens"]
                conn.execute(
                    "UPDATE calls SET settled=?,state='settled' WHERE id=?", (charge, call_id)
                )
                self._event(
                    conn, "usage_settled", {"call_id": call_id, "units": charge, "usage": usage}
                )
        if code:
            raise ProviderFailure(code, usage=usage, remote_outcome="known")

    def failed(self, call_id, error):
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE trials SET halt='PLANNING_PROVIDER_UNKNOWN'")
            conn.execute("UPDATE calls SET state='UNKNOWN' WHERE id=?", (call_id,))
            self._event(
                conn,
                "reservation_retained",
                {"call_id": call_id, "code": error.code, "remote_outcome": error.remote_outcome},
            )

    def export(self):
        with self._lock, self._connect() as conn:
            calls = [dict(row) for row in conn.execute("SELECT * FROM calls ORDER BY rowid")]
            events = [dict(row) for row in conn.execute("SELECT * FROM events ORDER BY sequence")]
            halt = conn.execute("SELECT halt FROM trials").fetchone()[0]
        for row in calls:
            row["identity"], row["wire"] = json.loads(row["identity"]), json.loads(row["wire"])
        for row in events:
            row["body"] = json.loads(row["body"])
        return {
            "policy": self.policy.record(),
            "policy_binding": self.policy.binding,
            "calls": calls,
            "events": events,
            "summary": {
                "calls": len(calls),
                "settled_units": sum(row["settled"] or 0 for row in calls),
                "reserved_units": sum(row["reserved"] for row in calls if row["settled"] is None),
                "halt_reason": halt,
                "real_remote_requests": 0,
                "currency": None,
            },
        }


class _ResponseStream(httpx.SyncByteStream):
    def __init__(self, stream, ledger, call):
        self.stream, self.ledger, self.call = stream, ledger, call
        self.raw, self.complete, self.closed = bytearray(), False, False

    def __iter__(self):
        for block in self.stream:
            if len(self.raw) + len(block) <= 128 * 1024:
                self.raw.extend(block)
            else:
                yield block
                return
            yield block
        self.complete = True

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.stream.close()
            finally:
                self.ledger.response_identity(self.call, bytes(self.raw), self.complete)


class _GuardTransport(httpx.BaseTransport):
    def __init__(self, delegate, ledger, identity, wire):
        self.delegate, self.ledger, self.identity, self.wire = delegate, ledger, identity, wire

    def handle_request(self, request):
        if (
            request.method != "POST"
            or str(request.url) != self.ledger.policy.base_url + "/chat/completions"
            or strict_json(request.content.decode()) != self.wire
        ):
            raise ProviderFailure("PLANNING_WIRE_MISMATCH", remote_outcome="not_applicable")
        self.ledger.transport_started(self.identity, self.wire)
        response = self.delegate.handle_request(request)
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            stream=_ResponseStream(response.stream, self.ledger, self.identity["call_id"]),
            extensions=response.extensions,
        )


class GuardedPlanningAdapter(OpenAIReviewAdapter):
    """Only MockTransport is authorized in this package; pooled Client lifecycle is inherited."""

    def __init__(self, config, ledger, *, transport):
        if (
            not isinstance(transport, httpx.MockTransport)
            or config.base_url != ledger.policy.base_url
            or config.model != ledger.policy.model
        ):
            raise ValueError(
                "Planning offline execution requires explicit matching MockTransport/policy"
            )
        super().__init__(config, transport=transport, execution_mode="test")
        self.ledger, self.delegate = ledger, transport
        self._identity = contextvars.ContextVar("planning_call_identity", default=None)
        self._call_lock = threading.Lock()

    def check_profile(self, profile):
        if (
            profile.get("engine_version") != "planning-engine.s3"
            or profile.get("policy_binding") != self.ledger.policy.binding
            or profile.get("provider_binding") != self.binding
            or profile.get("execution_mode") != "test"
            or profile.get("model") != self.ledger.policy.model
        ):
            raise ValueError(
                "Planning mode/model/provider/policy binding mismatch; remote authorization absent"
            )

    @contextmanager
    def call_identity(self, context, call_id, instance_id):
        identity = {
            "trial_id": self.ledger.policy.trial_id,
            "planning_id": context["review_id"],
            "input_id": context["input_id"],
            "job_id": context["job_id"],
            "call_id": call_id,
            "instance_id": instance_id,
            "boot_id": context["runtime"].boot_id,
            "attempt_token": context["attempt_token"],
            "profile_hash": context["frozen"]["profile_hash"],
        }
        token = self._identity.set(identity)
        try:
            yield
        finally:
            self._identity.reset(token)

    def complete(self, payload, *, profile):
        if not self._call_lock.acquire(blocking=False):
            raise ProviderFailure("PLANNING_IO_BUSY", remote_outcome="not_applicable")
        try:
            self.check_profile(profile)
            identity = self._identity.get()
            if identity is None:
                raise ProviderFailure(
                    "PLANNING_CALL_IDENTITY_REQUIRED", remote_outcome="not_applicable"
                )
            wire = self.prepare(payload, profile)
            self.ledger.reserve(identity, wire, profile)
            self._transport = _GuardTransport(self.delegate, self.ledger, identity, wire)
            try:
                result = super().complete(wire, profile=profile)
            except ProviderFailure as error:
                self.ledger.failed(identity["call_id"], error)
                raise
            self.ledger.received(identity["call_id"], result)
            return result
        finally:
            self._call_lock.release()
