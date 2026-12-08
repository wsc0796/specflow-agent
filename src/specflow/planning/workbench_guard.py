"""One explicit DeepSeek workbench authorization; persistent USD accounting."""

from __future__ import annotations

import contextvars
import json
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

from specflow.contract_review.common import canonical, digest
from specflow.contract_review.provider import OpenAIReviewAdapter, ProviderFailure
from specflow.contract_review.sources import strict_json
from specflow.planning.trial_guard import (
    GuardedPlanningAdapter,
    PlanningTrialLedger,
    instant,
    worker_database_binding,
    worker_database_reference,
)

PRICE_SOURCE = "https://api-docs.deepseek.com/quick_start/pricing/"
PRICE_VERSION = "deepseek-flash-2026-11-12-peak-usd"


@dataclass(frozen=True)
class WorkbenchPolicy:
    authorization: str
    not_before: str
    expires: str
    max_cost_micro_usd: int
    call_limit: int
    dispatch_enabled: bool = False
    model: str = "deepseek-flash"
    base_url: str = "https://api.deepseek.com"
    input_token_bound: int = 131072
    output_token_limit: int = 8000
    price_version: str = PRICE_VERSION

    def __post_init__(self):
        if (
            not self.authorization
            or type(self.dispatch_enabled) is not bool
            or self.model != "deepseek-flash"
            or self.base_url != "https://api.deepseek.com"
            or self.price_version != PRICE_VERSION
            or self.input_token_bound != 131072
            or self.output_token_limit != 8000
            or type(self.max_cost_micro_usd) is not int
            or self.max_cost_micro_usd < 0
            or type(self.call_limit) is not int
            or not 0 <= self.call_limit <= 100
            or not instant(self.not_before) < instant(self.expires)
            or self.dispatch_enabled
            and (not self.call_limit or not self.max_cost_micro_usd)
        ):
            raise ValueError("WORKBENCH_POLICY_INVALID")

    @property
    def trial_id(self):
        return self.authorization

    def record(self):
        return asdict(self)

    @property
    def binding(self):
        return digest(self.record())

    def require_window(self):
        if not self.dispatch_enabled:
            raise ProviderFailure(
                "WORKBENCH_AUTHORIZATION_REQUIRED", remote_outcome="not_applicable"
            )
        if not instant(self.not_before) <= datetime.now(UTC) < instant(self.expires):
            raise ProviderFailure(
                "WORKBENCH_AUTHORIZATION_EXPIRED", remote_outcome="not_applicable"
            )

    def quote(self, wire):
        # UTF-8 byte count dominates text BPE tokens; reserve framing margin too.
        # Reject oversized wire before transport; never rely on chars/4 estimates.
        if (
            wire.get("max_tokens") != self.output_token_limit
            or len(canonical(wire).encode("utf-8")) + 4096 > self.input_token_bound
        ):
            raise ProviderFailure("WORKBENCH_CONTEXT_BOUND", remote_outcome="not_applicable")
        return (self.input_token_bound * 30 + self.output_token_limit * 120 + 99) // 100


class WorkbenchLedger(PlanningTrialLedger):
    """Reuse Worker identity verification; never touch historical live ledgers."""

    def __init__(self, path, policy, worker_database, *, repository_roots=None):
        self.path, self.policy = Path(path).resolve(), policy
        self.worker_database = worker_database_reference(worker_database)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        marker = self.path.with_suffix(".initialized.once")
        if not self.path.exists():
            with marker.open("x", encoding="utf-8") as stream:
                stream.write(canonical({"kind": "workbench-budget.v1"}))
            with self.path.open("xb"):
                pass
        elif not marker.is_file():
            raise ValueError("WORKBENCH_LEDGER_MARKER_MISSING")
        with self._connect() as conn:
            conn.executescript(
                "CREATE TABLE IF NOT EXISTS trials(id TEXT PRIMARY KEY,"
                "policy TEXT NOT NULL,halt TEXT);"
                "CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,"
                "instance_id TEXT UNIQUE NOT NULL,identity TEXT NOT NULL,wire TEXT NOT NULL,"
                "reserved INTEGER NOT NULL,settled INTEGER,"
                "response_model TEXT,state TEXT NOT NULL,response TEXT);"
                "CREATE TABLE IF NOT EXISTS runtime_binding(body TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,"
                "kind TEXT NOT NULL,body TEXT NOT NULL,monotonic REAL NOT NULL);"
            )
            conn.execute("BEGIN IMMEDIATE")
            if repository_roots is not None:
                binding = canonical(
                    {
                        "worker_database": worker_database_binding(self.worker_database),
                        "repository_roots": sorted(
                            str(Path(p).resolve()) for p in repository_roots
                        ),
                    }
                )
                previous_binding = conn.execute("SELECT body FROM runtime_binding").fetchone()
                if previous_binding and previous_binding[0] != binding:
                    raise ValueError("WORKBENCH_RUNTIME_BINDING_MISMATCH")
                if not previous_binding:
                    conn.execute("INSERT INTO runtime_binding VALUES(?)", (binding,))
            row = conn.execute("SELECT * FROM trials").fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO trials VALUES(?,?,NULL)",
                    (policy.trial_id, canonical(policy.record())),
                )
            elif row["policy"] != canonical(policy.record()):
                # A disabled staging policy may be activated once, only before any dispatch.
                previous = json.loads(row["policy"])
                if previous["dispatch_enabled"] or conn.execute("SELECT 1 FROM calls").fetchone():
                    raise ValueError("WORKBENCH_AUTHORIZATION_BINDING_MISMATCH")
                conn.execute(
                    "UPDATE trials SET id=?,policy=?", (policy.trial_id, canonical(policy.record()))
                )

    def recover_pending(self):
        # Run only after the application owns its OS instance lock.
        with self._lock, self._connect() as conn:
            unresolved = conn.execute("SELECT 1 FROM calls WHERE settled IS NULL").fetchone()
            if unresolved:
                conn.execute("UPDATE calls SET state='UNKNOWN' WHERE settled IS NULL")
                conn.execute("UPDATE trials SET halt=COALESCE(halt,'WORKBENCH_RECOVERY_UNKNOWN')")

    def require_dispatch(self, conn=None):
        self.policy.require_window()
        snapshot = self.summary() if conn is None else self._summary(conn)
        if snapshot["halt_reason"]:
            raise ProviderFailure(snapshot["halt_reason"], remote_outcome="not_applicable")
        if snapshot["calls"] >= self.policy.call_limit:
            raise ProviderFailure("WORKBENCH_CALL_LIMIT", remote_outcome="not_applicable")
        quote = self.policy.quote({"max_tokens": self.policy.output_token_limit})
        if (
            snapshot["settled_micro_usd"] + snapshot["reserved_micro_usd"] + quote
            > self.policy.max_cost_micro_usd
        ):
            raise ProviderFailure("WORKBENCH_MONEY_LIMIT", remote_outcome="not_applicable")

    def reserve(self, identity, wire, profile):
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
            self.require_dispatch(conn)
            if conn.execute(
                "SELECT 1 FROM calls WHERE id=? OR instance_id=?",
                (identity["call_id"], identity["instance_id"]),
            ).fetchone():
                raise ProviderFailure("PLANNING_DUPLICATE_CALL", remote_outcome="not_applicable")
            conn.execute(
                "INSERT INTO calls VALUES(?,?,?,?,?,NULL,NULL,'reserved',NULL)",
                (
                    identity["call_id"],
                    identity["instance_id"],
                    canonical(identity),
                    canonical(wire),
                    quote,
                ),
            )
            self._event(
                conn, "reserved_before_transport", {**identity, "reserved_micro_usd": quote}
            )

    def transport_started(self, identity, wire):
        self.policy.require_window()
        self._require_business_dispatch()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            halt = conn.execute("SELECT halt FROM trials").fetchone()[0]
            row = conn.execute("SELECT * FROM calls WHERE id=?", (identity["call_id"],)).fetchone()
            if (
                halt
                or row is None
                or row["state"] != "reserved"
                or row["wire"] != canonical(wire)
                or row["identity"] != canonical(identity)
            ):
                raise ProviderFailure("WORKBENCH_TRANSPORT_DENIED", remote_outcome="not_applicable")
            conn.execute(
                "UPDATE calls SET state='transport_entered' WHERE id=?", (identity["call_id"],)
            )
            self._event(conn, "http_transport_entered", identity)

        self._require_business_dispatch()

    def response_identity(self, call_id, raw, complete):
        response = None
        if complete:
            try:
                response = strict_json(raw.decode("utf-8"))
            except (ValueError, UnicodeError):
                pass
        model = response.get("model") if isinstance(response, dict) else None
        model = model if isinstance(model, str) and len(model) <= 256 else None
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE calls SET response_model=?,response=? WHERE id=?",
                (model, canonical(response), call_id),
            )

    def received(self, call_id, result):
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
            response = json.loads(row["response"] or "null")
            usage = response.get("usage") if isinstance(response, dict) else None
            keys = (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "prompt_cache_hit_tokens",
                "prompt_cache_miss_tokens",
            )
            valid = isinstance(usage, dict) and all(
                type(usage.get(k)) is int and usage[k] >= 0 for k in keys
            )
            valid = valid and (
                usage["prompt_tokens"]
                == usage["prompt_cache_hit_tokens"] + usage["prompt_cache_miss_tokens"]
                and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
                and usage["prompt_tokens"] <= self.policy.input_token_bound
                and usage["completion_tokens"] <= self.policy.output_token_limit
                and result.get("usage")
                == {
                    "input_tokens": usage["prompt_tokens"],
                    "output_tokens": usage["completion_tokens"],
                }
                and row["response_model"] in (self.policy.model, "DeepSeek-V4.1-Flash-1017")
            )
            if not valid:
                conn.execute("UPDATE trials SET halt='WORKBENCH_USAGE_UNKNOWN'")
                conn.execute("UPDATE calls SET state='UNKNOWN' WHERE id=?", (call_id,))
            else:
                # Conservative peak rates in hundredths of micro-USD per token.
                charge = (
                    usage["prompt_cache_miss_tokens"] * 300
                    + usage["prompt_cache_hit_tokens"] * 6
                    + usage["completion_tokens"] * 1200
                    + 999
                ) // 1000
                conn.execute(
                    "UPDATE calls SET settled=?,state='settled' WHERE id=?", (charge, call_id)
                )
                self._event(
                    conn,
                    "usage_settled",
                    {
                        "call_id": call_id,
                        "micro_usd": charge,
                        "usage": usage,
                        "price_source": PRICE_SOURCE,
                        "basis": "peak tariff upper estimate, not account debit",
                    },
                )
        if not valid:
            raise ProviderFailure(
                "WORKBENCH_USAGE_UNKNOWN", usage=result.get("usage"), remote_outcome="known"
            )

    def failed(self, call_id, error):
        # Preserve even unconfirmed reservations; recovery never silently releases them.
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE trials SET halt='WORKBENCH_PROVIDER_UNKNOWN'")
            conn.execute(
                "UPDATE calls SET state='UNKNOWN' WHERE id=? AND settled IS NULL", (call_id,)
            )
            self._event(conn, "reservation_retained", {"call_id": call_id, "code": error.code})

    def _summary(self, conn):
        rows = conn.execute("SELECT reserved,settled,state FROM calls").fetchall()
        return {
            "currency": "USD",
            "calls": len(rows),
            "max_calls": self.policy.call_limit,
            "max_cost_micro_usd": self.policy.max_cost_micro_usd,
            "settled_micro_usd": sum(r["settled"] or 0 for r in rows),
            "reserved_micro_usd": sum(r["reserved"] for r in rows if r["settled"] is None),
            "unknown_calls": sum(r["state"] == "UNKNOWN" for r in rows),
            "halt_reason": conn.execute("SELECT halt FROM trials").fetchone()[0],
        }

    def summary(self):
        with self._lock, self._connect() as conn:
            return self._summary(conn)


class WorkbenchAdapter(GuardedPlanningAdapter):
    """Existing shared Worker/call identity/transport wrapper, explicit live binding."""

    def __init__(self, config, ledger, *, transport=None):
        if (
            config.base_url != ledger.policy.base_url
            or config.model != ledger.policy.model
            or transport is not None
            and not isinstance(transport, httpx.MockTransport)
        ):
            raise ValueError("WORKBENCH_PROVIDER_BINDING_MISMATCH")
        OpenAIReviewAdapter.__init__(self, config, transport=transport, execution_mode="live")
        self.ledger = ledger
        self.delegate = transport if transport is not None else self._pooled_transport()
        self._identity = contextvars.ContextVar("workbench_call_identity", default=None)
        self._call_lock = threading.Lock()
        self.dispatch_armed = False

    def complete(self, payload, *, profile):
        if not self.dispatch_armed:
            raise ProviderFailure(
                "WORKBENCH_STARTUP_DISPATCH_DISABLED", remote_outcome="not_applicable"
            )
        return super().complete(payload, profile=profile)

    def check_profile(self, profile):
        if (
            profile.get("engine_version") != "planning-engine.s3"
            or profile.get("policy_binding") != self.ledger.policy.binding
            or profile.get("provider_binding") != self.binding
            or profile.get("execution_mode") != "live"
            or profile.get("model") != self.ledger.policy.model
        ):
            raise ValueError("WORKBENCH_PROFILE_BINDING_MISMATCH")

    def prepare(self, payload, profile):
        original = {k: v for k, v in payload.items() if k != "thinking"}
        wire = OpenAIReviewAdapter.prepare(self, original, profile)
        # Bounded first-run JSON planning: thinking is explicitly disabled.
        return {**wire, "thinking": {"type": "disabled"}}
