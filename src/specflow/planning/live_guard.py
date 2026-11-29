"""Fixed human-authorized DeepSeek batches; durable integer CNY, fail closed."""

from __future__ import annotations

import contextvars
import json
import sqlite3
import threading
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx

from specflow.contract_review.common import canonical, digest
from specflow.contract_review.provider import OpenAIReviewAdapter, ProviderFailure
from specflow.contract_review.sources import strict_json
from specflow.planning.live_revision import RESUME_AUTHORIZATION, add_linked_totals, authority
from specflow.planning.trial_guard import (
    GuardedPlanningAdapter,
    PlanningTrialLedger,
    instant,
    worker_database_binding,
    worker_database_reference,
)

AUTHORIZATION = "P3-user-CNY5-trials2-requests24-20261110"
AUTHORIZED_BATCH_ID = "P3-20261110-DEEPSEEK-5CNY-2T24R"
AUTHORIZED_LEDGER_PATH = Path(
    "C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-live-evaluation/batch-budget.sqlite"
)
RECOVERY_AUTHORIZATION = "P3-user-CNY5-trials1-requests12-minimal-20261110"
RECOVERY_BATCH_ID = "P3-20261110-DEEPSEEK-MINIMAL-5CNY-1T12R"
RECOVERY_TRIAL_ID = "PLX-CONFIG-01-minimal-01"
RECOVERY_LEDGER_PATH = Path(
    "C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-minimal-recovery/batch-budget.sqlite"
)
INPUT_BOUND = 1_048_576  # Conservative upper bound for the published 1M context.
OUTPUT_BOUND = 8000


def tariff(at):
    local = at.astimezone(timezone(timedelta(hours=8)))
    peak = local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18)
    # Integer micro-CNY per token. Cache-hit prices need hundredths of a micro-CNY.
    return {
        "period": "peak" if peak else "off_peak",
        "miss": 2 if peak else 1,
        "hit_hundredths": 4 if peak else 2,
        "output": 8 if peak else 4,
    }


@dataclass(frozen=True)
class LivePlanningPolicy:
    batch_id: str
    ledger_path: str
    trial_id: str
    not_before: str
    expires: str
    authorization: str = AUTHORIZATION
    model: str = "deepseek-v4-flash"
    base_url: str = "https://api.deepseek.com"
    input_token_bound: int = INPUT_BOUND
    output_token_limit: int = OUTPUT_BOUND
    max_cost_micro_cny: int = 5_000_000
    max_trials: int = 2
    max_requests: int = 24
    authorization_revision: str | None = None

    def __post_init__(self):
        authorized = {
            AUTHORIZED_BATCH_ID: (AUTHORIZATION, AUTHORIZED_LEDGER_PATH, 2, 24),
            RECOVERY_BATCH_ID: (RECOVERY_AUTHORIZATION, RECOVERY_LEDGER_PATH, 1, 12),
        }.get(self.batch_id)
        if self.authorization == RESUME_AUTHORIZATION:
            authorized = (RESUME_AUTHORIZATION, AUTHORIZED_LEDGER_PATH, 5, 24)
            if (
                self.batch_id != AUTHORIZED_BATCH_ID
                or self.trial_id not in ("PLX-CONFIG-01-attempt-03", "PLX-CONFIG-01-attempt-04")
                or not isinstance(self.authorization_revision, str)
                or len(self.authorization_revision) != 64
            ):
                raise ValueError("PLANNING_LIVE_POLICY_INVALID")
        elif self.authorization_revision is not None:
            raise ValueError("PLANNING_LIVE_POLICY_INVALID")
        if (
            authorized is None
            or not self.trial_id
            or self.authorization != authorized[0]
            or self.batch_id == RECOVERY_BATCH_ID
            and self.trial_id != RECOVERY_TRIAL_ID
            or self.model != "deepseek-v4-flash"
            or self.base_url != "https://api.deepseek.com"
            or self.input_token_bound != INPUT_BOUND
            or self.output_token_limit != OUTPUT_BOUND
            or self.max_cost_micro_cny != 5_000_000
            or self.max_trials != authorized[2]
            or self.max_requests != authorized[3]
            or not instant(self.not_before) < instant(self.expires)
            or not Path(self.ledger_path).is_absolute()
            or Path(self.ledger_path).resolve() != authorized[1].resolve()
        ):
            raise ValueError("PLANNING_LIVE_POLICY_INVALID")

    def batch_record(self):
        return {
            key: value
            for key, value in asdict(self).items()
            if key != "trial_id" and value is not None
        }

    def record(self):
        return {
            **{k: v for k, v in asdict(self).items() if v is not None},
            "accounting": "integer micro-CNY; actual usage tariff settlement",
        }

    @property
    def binding(self):
        return digest(self.record())

    def require_window(self):
        if not instant(self.not_before) <= datetime.now(UTC) < instant(self.expires):
            raise ProviderFailure("PLANNING_TRIAL_WINDOW_CLOSED", remote_outcome="not_applicable")

    def quote(self, wire):
        if wire.get("max_tokens") != OUTPUT_BOUND:
            raise ProviderFailure("PLANNING_OUTPUT_BOUND_INVALID", remote_outcome="not_applicable")
        # Always reserve peak / cache-miss over the full published context bound.
        return INPUT_BOUND * 2 + OUTPUT_BOUND * 8


class LivePlanningLedger(PlanningTrialLedger):
    """One fixed batch DB across jobs, inputs, processes, trials and windows."""

    @classmethod
    def initialize_batch(cls, policy, recovery):
        if policy.authorization_revision is not None:
            raise ValueError("PLANNING_REVISION_MUST_APPEND_TO_EXISTING_BATCH")
        path = Path(policy.ledger_path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        new_authorization = policy.batch_id == RECOVERY_BATCH_ID
        reconciled = (
            recovery.get("new_authorization_dispatch_not_started") is True
            and recovery.get("authorization") == RECOVERY_AUTHORIZATION
            and recovery.get("prior_batch")
            == {
                "id": AUTHORIZED_BATCH_ID,
                "trials": 2,
                "provider_requests": 8,
                "computed_cost_micro_cny": 163937,
                "unknown_calls": 0,
            }
            if new_authorization
            else recovery.get("assigned_p3_dispatch_not_started") is True
        )
        if not reconciled:
            raise ValueError("PLANNING_RECOVERY_RECONCILIATION_REQUIRED")
        # Fixed authorization identity + one-way marker survive accidental DB removal.
        with path.with_suffix(".initialized.once").open("x", encoding="utf-8") as marker:
            marker.write(canonical({"policy": policy.batch_record(), "recovery": recovery}))
        # Exclusive creation: never recreate or reset a previously existing batch.
        with path.open("xb"):
            pass
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.executescript(
                "CREATE TABLE batch (id TEXT PRIMARY KEY,policy TEXT NOT NULL,halt TEXT);"
                "CREATE TABLE trials (id TEXT PRIMARY KEY,policy TEXT NOT NULL,"
                "worker_database TEXT NOT NULL,state TEXT NOT NULL);"
                "CREATE TABLE calls (id TEXT PRIMARY KEY,instance_id TEXT UNIQUE NOT NULL,"
                "identity TEXT NOT NULL,wire TEXT NOT NULL,reserved INTEGER NOT NULL,"
                "settled INTEGER,response_model TEXT,state TEXT NOT NULL,tariff TEXT,"
                "response TEXT);"
                "CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT,"
                "kind TEXT NOT NULL,body TEXT NOT NULL,monotonic REAL NOT NULL);"
            )
            conn.execute(
                "INSERT INTO batch VALUES (?,?,NULL)",
                (policy.batch_id, canonical(policy.batch_record())),
            )
            cls._event(conn, "batch_initialized_after_recovery", recovery)

    def __init__(self, path, policy, worker_database):
        self.path, self.policy = Path(path).resolve(), policy
        self.worker_database = worker_database_reference(worker_database)
        self._lock = threading.RLock()
        if self.path != Path(policy.ledger_path).resolve() or not self.path.is_file():
            raise ValueError("PLANNING_BATCH_LEDGER_REQUIRED")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            batch = conn.execute("SELECT * FROM batch").fetchone()
            linked = authority(conn, policy)
            if (
                batch is None
                or batch["id"] != policy.batch_id
                or not linked
                and batch["policy"] != canonical(policy.batch_record())
            ):
                raise ValueError("PLANNING_BATCH_IDENTITY_MISMATCH")
            if (
                batch["halt"]
                or conn.execute("SELECT 1 FROM calls WHERE settled IS NULL").fetchone()
                or conn.execute("SELECT 1 FROM trials WHERE state='active'").fetchone()
            ):
                raise ValueError("PLANNING_BATCH_UNRESOLVED_OR_ACTIVE")
            if conn.execute("SELECT 1 FROM trials WHERE id=?", (policy.trial_id,)).fetchone():
                raise ValueError("PLANNING_TRIAL_IDENTITY_ALREADY_USED")
            total_trials = conn.execute("SELECT count(*) FROM trials").fetchone()[0]
            if total_trials + (linked["trial_count"] if linked else 0) >= policy.max_trials:
                raise ValueError("PLANNING_BATCH_TRIAL_LIMIT")
            if linked and (
                policy.max_requests
                - linked["requests"]
                - conn.execute("SELECT count(*) FROM calls").fetchone()[0]
                < 2
            ):
                raise ValueError("PLANNING_TASK_AND_REVIEW_SLOTS_REQUIRED")
            conn.execute(
                "INSERT INTO trials VALUES (?,?,?,'active')",
                (
                    policy.trial_id,
                    canonical(policy.record()),
                    worker_database_binding(self.worker_database),
                ),
            )
            self._event(conn, "trial_registered", policy.record())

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
            batch = conn.execute("SELECT * FROM batch").fetchone()
            try:
                linked = authority(conn, self.policy)
            except ValueError:
                raise ProviderFailure(
                    "PLANNING_AUTHORIZATION_REVISION_MISMATCH", remote_outcome="not_applicable"
                ) from None
            active = conn.execute(
                "SELECT state FROM trials WHERE id=?", (self.policy.trial_id,)
            ).fetchone()
            if batch["halt"] or not active or active[0] != "active":
                raise ProviderFailure(
                    batch["halt"] or "PLANNING_TRIAL_CLOSED", remote_outcome="not_applicable"
                )
            if conn.execute(
                "SELECT 1 FROM calls WHERE id=? OR instance_id=?",
                (identity["call_id"], identity["instance_id"]),
            ).fetchone():
                raise ProviderFailure("PLANNING_DUPLICATE_CALL", remote_outcome="not_applicable")
            rows = conn.execute("SELECT reserved,settled FROM calls").fetchall()
            if len(rows) + (linked["requests"] if linked else 0) >= self.policy.max_requests:
                raise ProviderFailure(
                    "PLANNING_BATCH_REQUEST_LIMIT", remote_outcome="not_applicable"
                )
            if (
                sum(r["settled"] if r["settled"] is not None else r["reserved"] for r in rows)
                + (linked["settled_micro_cny"] + linked["reserved_micro_cny"] if linked else 0)
                + quote
                > self.policy.max_cost_micro_cny
            ):
                raise ProviderFailure("PLANNING_BATCH_MONEY_LIMIT", remote_outcome="not_applicable")
            conn.execute(
                "INSERT INTO calls VALUES (?,?,?,?,?,NULL,NULL,'reserved',NULL,NULL)",
                (
                    identity["call_id"],
                    identity["instance_id"],
                    canonical(identity),
                    canonical(wire),
                    quote,
                ),
            )
            self._event(
                conn,
                "reserved_before_transport",
                {**identity, "wire_hash": digest(wire), "reserved_micro_cny": quote},
            )

    def transport_started(self, identity, wire):
        self.policy.require_window()
        self._require_business_dispatch()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            batch = conn.execute("SELECT * FROM batch").fetchone()
            try:
                authority(conn, self.policy)
            except ValueError:
                raise ProviderFailure(
                    "PLANNING_AUTHORIZATION_REVISION_MISMATCH", remote_outcome="not_applicable"
                ) from None
            row = conn.execute("SELECT * FROM calls WHERE id=?", (identity["call_id"],)).fetchone()
            if (
                batch["halt"]
                or row is None
                or row["state"] != "reserved"
                or (row["identity"] != canonical(identity) or row["wire"] != canonical(wire))
            ):
                raise ProviderFailure(
                    "PLANNING_TRANSPORT_IDENTITY_INVALID", remote_outcome="not_applicable"
                )
            now = datetime.now(UTC)
            rate = {**tariff(now), "dispatched_at": now.isoformat()}
            conn.execute(
                "UPDATE calls SET state='transport_entered',tariff=? WHERE id=?",
                (canonical(rate), identity["call_id"]),
            )
            self._event(
                conn,
                "real_http_transport_entered",
                {**identity, "wire_hash": digest(wire), "tariff": rate},
            )

        self._require_business_dispatch()

    def response_identity(self, call_id, raw, complete):
        response = None
        if complete:
            try:
                response = strict_json(raw.decode("utf-8"))
            except (ValueError, UnicodeError):
                pass
        model = response.get("model") if isinstance(response, dict) else None
        model = model if isinstance(model, str) and 0 < len(model) <= 256 else None
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE calls SET response_model=?,response=? WHERE id=?",
                (model, canonical(response), call_id),
            )
            self._event(
                conn,
                "response_identity",
                {"call_id": call_id, "model": model, "complete": complete},
            )

    def received(self, call_id, result):
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
            response = json.loads(row["response"] or "null")
            usage = response.get("usage") if isinstance(response, dict) else None
            fields = (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "prompt_cache_hit_tokens",
                "prompt_cache_miss_tokens",
            )
            valid = isinstance(usage, dict) and all(
                type(usage.get(k)) is int and usage[k] >= 0 for k in fields
            )
            code = "PLANNING_USAGE_UNKNOWN"
            if valid:
                valid = (
                    usage["prompt_tokens"]
                    == usage["prompt_cache_hit_tokens"] + usage["prompt_cache_miss_tokens"]
                    and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
                    and result.get("usage")
                    == {
                        "input_tokens": usage["prompt_tokens"],
                        "output_tokens": usage["completion_tokens"],
                    }
                )
            if row["response_model"] not in (self.policy.model, "deepseek-flash"):
                valid, code = False, "PLANNING_RESPONSE_MODEL_INVALID"
            if valid and (
                usage["prompt_tokens"] > INPUT_BOUND or usage["completion_tokens"] > OUTPUT_BOUND
            ):
                valid, code = False, "PLANNING_USAGE_BOUND_VIOLATION"
            if not valid:
                conn.execute("UPDATE batch SET halt=?", (code,))
                conn.execute("UPDATE calls SET state='UNKNOWN' WHERE id=?", (call_id,))
                self._event(conn, "reservation_retained", {"call_id": call_id, "code": code})
            else:
                rate = json.loads(row["tariff"])
                end_rate = tariff(datetime.now(UTC))
                if end_rate["miss"] > rate["miss"]:
                    rate = {**rate, **end_rate, "cross_period_conservative": True}
                # Round UP to one micro-CNY. Actual usage/cache split, no assumed cache hit.
                charge = (
                    usage["prompt_cache_miss_tokens"] * rate["miss"] * 100
                    + usage["prompt_cache_hit_tokens"] * rate["hit_hundredths"]
                    + usage["completion_tokens"] * rate["output"] * 100
                    + 99
                ) // 100
                rate["response_received_at"] = datetime.now(UTC).isoformat()
                conn.execute(
                    "UPDATE calls SET settled=?,state='settled',tariff=? WHERE id=?",
                    (charge, canonical(rate), call_id),
                )
                self._event(
                    conn,
                    "usage_settled",
                    {
                        "call_id": call_id,
                        "micro_cny": charge,
                        "usage": usage,
                        "tariff": rate,
                        "cost_basis": (
                            "provider usage + published tariff, rounded up; not account debit"
                        ),
                    },
                )
        if not valid:
            raise ProviderFailure(code, usage=result.get("usage"), remote_outcome="known")

    def failed(self, call_id, error):
        # A malformed/blank content can still have known, billable Provider usage.
        if error.remote_outcome == "known":
            with self._connect() as conn:
                row = conn.execute("SELECT response FROM calls WHERE id=?", (call_id,)).fetchone()
            response = json.loads(row[0] or "null") if row else None
            usage = response.get("usage") if isinstance(response, dict) else None
            if isinstance(usage, dict) and all(
                k in usage
                for k in (
                    "prompt_tokens",
                    "completion_tokens",
                    "total_tokens",
                    "prompt_cache_hit_tokens",
                    "prompt_cache_miss_tokens",
                )
            ):
                try:
                    self.received(
                        call_id,
                        {
                            "usage": {
                                "input_tokens": usage["prompt_tokens"],
                                "output_tokens": usage["completion_tokens"],
                            }
                        },
                    )
                except ProviderFailure:
                    return
                with self._connect() as conn:
                    self._event(
                        conn,
                        "failed_response_usage_settled",
                        {"call_id": call_id, "failure": error.code},
                    )
                return
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE batch SET halt='PLANNING_PROVIDER_UNKNOWN'")
            conn.execute("UPDATE calls SET state='UNKNOWN' WHERE id=?", (call_id,))
            self._event(
                conn,
                "reservation_retained",
                {"call_id": call_id, "code": error.code, "remote_outcome": error.remote_outcome},
            )

    def finish(self, *, physically_drained):
        with self._lock, self._connect() as conn:
            unresolved = conn.execute("SELECT 1 FROM calls WHERE settled IS NULL").fetchone()
            if not physically_drained or unresolved:
                conn.execute("UPDATE batch SET halt=COALESCE(halt,'PLANNING_PHYSICAL_UNKNOWN')")
            conn.execute(
                "UPDATE trials SET state=? WHERE id=?",
                (
                    "closed" if physically_drained and not unresolved else "UNKNOWN",
                    self.policy.trial_id,
                ),
            )
            self._event(
                conn,
                "trial_finished",
                {"trial_id": self.policy.trial_id, "physically_drained": physically_drained},
            )

    def export(self):
        with self._lock, self._connect() as conn:
            calls = [dict(r) for r in conn.execute("SELECT * FROM calls ORDER BY rowid")]
            events = [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY sequence")]
            trials = [dict(r) for r in conn.execute("SELECT * FROM trials ORDER BY rowid")]
            batch = dict(conn.execute("SELECT * FROM batch").fetchone())
            linked = authority(conn, self.policy)
            revisions = (
                [dict(r) for r in conn.execute("SELECT * FROM authorization_revisions")]
                if self.policy.authorization_revision
                else []
            )
        for row in calls:
            for key in ("identity", "wire", "tariff", "response"):
                row[key] = json.loads(row[key]) if row[key] else None
        for row in events:
            row["body"] = json.loads(row["body"])
        result = {
            "policy": self.policy.record(),
            "policy_binding": self.policy.binding,
            "batch": batch,
            "trials": trials,
            "calls": calls,
            "events": events,
            "summary": {
                "calls": len(calls),
                "trials": len(trials),
                "settled_micro_cny": sum(r["settled"] or 0 for r in calls),
                "reserved_micro_cny": sum(r["reserved"] for r in calls if r["settled"] is None),
                "real_remote_requests": sum(r["tariff"] is not None for r in calls),
                "halt_reason": batch["halt"],
                "currency": "CNY",
            },
        }
        if linked:
            result["primary_summary"] = result["summary"]
            result["summary"] = add_linked_totals(result["summary"], linked)
            result["linked_history"] = linked
            result["authorization_revisions"] = revisions
        return result


class LiveGuardedPlanningAdapter(GuardedPlanningAdapter):
    """Same Worker contract; every real HTTP goes through the persistent batch guard."""

    def __init__(self, config, ledger, *, transport=None):
        if (
            not isinstance(ledger, LivePlanningLedger)
            or config.base_url != ledger.policy.base_url
            or config.model != ledger.policy.model
            or transport is not None
            and not isinstance(transport, httpx.MockTransport)
        ):
            raise ValueError("PLANNING_LIVE_ADAPTER_POLICY_MISMATCH")
        OpenAIReviewAdapter.__init__(self, config, transport=transport, execution_mode="live")
        self.ledger = ledger
        self.delegate = transport if transport is not None else self._pooled_transport()
        self._identity = contextvars.ContextVar("planning_live_call_identity", default=None)
        self._call_lock = threading.Lock()

    def check_profile(self, profile):
        if (
            profile.get("engine_version") != "planning-engine.s3"
            or profile.get("policy_binding") != self.ledger.policy.binding
            or profile.get("provider_binding") != self.binding
            or profile.get("execution_mode") != "live"
            or profile.get("model") != self.ledger.policy.model
        ):
            raise ValueError("PLANNING_LIVE_PROFILE_POLICY_MISMATCH")

    def prepare(self, payload, profile):
        original = {
            key: value
            for key, value in payload.items()
            if key not in ("thinking", "reasoning_effort")
        }
        wire = OpenAIReviewAdapter.prepare(self, original, profile)
        if any(
            payload.get(key, expected) != expected
            for key, expected in (("thinking", {"type": "enabled"}), ("reasoning_effort", "high"))
        ):
            raise ValueError("PLANNING_LIVE_THINKING_MISMATCH")
        return {**wire, "thinking": {"type": "enabled"}, "reasoning_effort": "high"}
