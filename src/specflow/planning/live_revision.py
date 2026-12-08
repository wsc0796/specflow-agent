"""Append-only authorization for the same P3 ledger, carrying one named old liability."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from specflow.contract_review.common import canonical, digest

RESUME_AUTHORIZATION = "P3-user-CNY5-totaltrials5-requests24-resume02-20261110"
REVISION_ID = "P3-RESUME-02-20261110"
CARRIED_UNKNOWN = "call_d312685693e74c00b1e4486aa1514d45"
USER_CONFIRMATION = "按真实总账继续，保留 UNKNOWN 预占"


def linked_snapshot():
    from specflow.planning.live_guard import RECOVERY_BATCH_ID, RECOVERY_LEDGER_PATH

    path = RECOVERY_LEDGER_PATH.resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        batch = dict(conn.execute("SELECT * FROM batch").fetchone())
        calls = [
            dict(r)
            for r in conn.execute(
                "SELECT id,instance_id,state,reserved,settled,tariff FROM calls ORDER BY id"
            )
        ]
        trials = [dict(r) for r in conn.execute("SELECT id,state FROM trials ORDER BY id")]
    unknown = [r for r in calls if r["settled"] is None]
    known = sum(r["settled"] or 0 for r in calls)
    reserved = sum(r["reserved"] for r in unknown)
    if (
        batch["id"] != RECOVERY_BATCH_ID
        or len(calls) != 10
        or len(trials) != 1
        or known != 110727
        or reserved != 2161152
        or [r["id"] for r in unknown] != [CARRIED_UNKNOWN]
        or unknown[0]["state"] != "UNKNOWN"
        or trials[0]["state"] != "UNKNOWN"
        or batch["halt"] != "PLANNING_PROVIDER_UNKNOWN"
        or any(r["tariff"] is None for r in calls)
    ):
        raise ValueError("PLANNING_LINKED_HISTORY_CHANGED")
    run = path.parent / "runs/PLX-CONFIG-01-minimal-01"
    receipt = json.loads((run / "run-receipt.json").read_text(encoding="utf-8"))
    lifecycle = json.loads((run / "child-lifecycle.json").read_text(encoding="utf-8"))
    if not (
        receipt["process_exited"]
        and receipt["runtime_identity_verified"]
        and lifecycle["adapter"]["phase"] == "closed"
        and lifecycle["adapter"]["active_calls"] == 0
        and lifecycle["worker_thread_alive"] is False
    ):
        raise ValueError("PLANNING_LINKED_PHYSICAL_STATE_UNRESOLVED")
    body = {
        "source": str(path),
        "batch": batch,
        "calls": calls,
        "trials": trials,
        "requests": len(calls),
        "trial_count": len(trials),
        "settled_micro_cny": known,
        "reserved_micro_cny": reserved,
        "carried_unknown_call_ids": [CARRIED_UNKNOWN],
        "physically_closed": True,
    }
    return {**body, "snapshot_hash": digest(body)}


def append_revision(path, effective_policy):
    """No new batch, no reset, no clearing halt; retries of this exact revision are idempotent."""
    from specflow.planning.live_guard import AUTHORIZED_BATCH_ID, LivePlanningPolicy

    path = Path(path).resolve(strict=True)
    linked = linked_snapshot()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute("SELECT * FROM batch").fetchone()
        if batch["id"] != AUTHORIZED_BATCH_ID or batch["halt"]:
            raise ValueError("PLANNING_REVISION_PRIMARY_STATE_INVALID")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS authorization_revisions "
            "(id TEXT PRIMARY KEY, hash TEXT UNIQUE NOT NULL, body TEXT NOT NULL)"
        )
        previous = conn.execute("SELECT * FROM authorization_revisions").fetchone()
        if previous:
            body = json.loads(previous["body"])
            if (
                previous["id"] != REVISION_ID
                or body["effective_policy"] != effective_policy
                or body["linked"] != linked
            ):
                raise ValueError("PLANNING_AUTHORIZATION_REVISION_CONFLICT")
            return previous["hash"]
        if (
            conn.execute("SELECT count(*) FROM trials").fetchone()[0] != 2
            or conn.execute("SELECT count(*) FROM calls").fetchone()[0] != 8
            or conn.execute("SELECT 1 FROM calls WHERE settled IS NULL").fetchone()
            or conn.execute("SELECT 1 FROM trials WHERE state!='closed'").fetchone()
        ):
            raise ValueError("PLANNING_REVISION_PRIMARY_STATE_INVALID")
        body = {
            "revision_id": REVISION_ID,
            "recorded_at": datetime.now(UTC).isoformat(),
            "previous_revision_hash": None,
            "user_confirmation": USER_CONFIRMATION,
            "effective_policy": effective_policy,
            "linked": linked,
            "primary_policy": batch["policy"],
            "primary_calls": [
                dict(r)
                for r in conn.execute(
                    "SELECT id,instance_id,state,reserved,settled,tariff FROM calls ORDER BY id"
                )
            ],
            "primary_trials": [
                dict(r) for r in conn.execute("SELECT id,state FROM trials ORDER BY id")
            ],
        }
        if sum(r["settled"] or 0 for r in body["primary_calls"]) != 163937:
            raise ValueError("PLANNING_REVISION_PRIMARY_STATE_INVALID")
        hash_value = digest(body)
        policy = LivePlanningPolicy(
            **effective_policy,
            trial_id="PLX-CONFIG-01-attempt-03",
            authorization_revision=hash_value,
        )
        if Path(policy.ledger_path).resolve() != path:
            raise ValueError("PLANNING_BATCH_IDENTITY_MISMATCH")
        conn.execute(
            "INSERT INTO authorization_revisions VALUES (?,?,?)",
            (REVISION_ID, hash_value, canonical(body)),
        )
    return hash_value


def authority(conn, policy):
    """Validate the immutable linked history again before each new transport."""
    table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='authorization_revisions'"
    ).fetchone()
    revision = conn.execute("SELECT * FROM authorization_revisions").fetchone() if table else None
    if policy.authorization_revision is None:
        if revision:
            raise ValueError("PLANNING_STALE_AUTHORIZATION_REVISION")
        return None
    if revision is None or revision["hash"] != policy.authorization_revision:
        raise ValueError("PLANNING_AUTHORIZATION_REVISION_REQUIRED")
    body = json.loads(revision["body"])
    expected = {k: v for k, v in policy.batch_record().items() if k != "authorization_revision"}
    if (
        digest(body) != revision["hash"]
        or body["effective_policy"] != expected
        or body["linked"] != linked_snapshot()
    ):
        raise ValueError("PLANNING_AUTHORIZATION_REVISION_MISMATCH")
    if conn.execute("SELECT policy FROM batch").fetchone()[0] != body["primary_policy"]:
        raise ValueError("PLANNING_PRIMARY_HISTORY_CHANGED")
    for row in body["primary_calls"]:
        actual = conn.execute(
            "SELECT id,instance_id,state,reserved,settled,tariff FROM calls WHERE id=?",
            (row["id"],),
        ).fetchone()
        if actual is None or dict(actual) != row:
            raise ValueError("PLANNING_PRIMARY_HISTORY_CHANGED")
    for row in body["primary_trials"]:
        actual = conn.execute("SELECT id,state FROM trials WHERE id=?", (row["id"],)).fetchone()
        if actual is None or dict(actual) != row:
            raise ValueError("PLANNING_PRIMARY_HISTORY_CHANGED")
    return body["linked"]


def add_linked_totals(summary, linked):
    if not linked:
        return summary
    return {
        **summary,
        "calls": summary["calls"] + linked["requests"],
        "trials": summary["trials"] + linked["trial_count"],
        "real_remote_requests": summary["real_remote_requests"] + linked["requests"],
        "settled_micro_cny": summary["settled_micro_cny"] + linked["settled_micro_cny"],
        "reserved_micro_cny": summary["reserved_micro_cny"] + linked["reserved_micro_cny"],
        "carried_unknown_call_ids": linked["carried_unknown_call_ids"],
    }


def admission_snapshot(policy):
    with closing(sqlite3.connect(Path(policy.ledger_path).as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        linked = authority(conn, policy)
        rows = conn.execute("SELECT reserved,settled,tariff FROM calls").fetchall()
        trials = conn.execute("SELECT count(*) FROM trials").fetchone()[0]
    summary = add_linked_totals(
        {
            "calls": len(rows),
            "trials": trials,
            "real_remote_requests": sum(r["tariff"] is not None for r in rows),
            "settled_micro_cny": sum(r["settled"] or 0 for r in rows),
            "reserved_micro_cny": sum(r["reserved"] for r in rows if r["settled"] is None),
        },
        linked,
    )
    return {
        **summary,
        "remaining_requests": policy.max_requests - summary["calls"],
        "remaining_trials": policy.max_trials - summary["trials"],
    }


def remaining_requests(policy):
    return admission_snapshot(policy)["remaining_requests"]
