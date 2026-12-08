"""Offline Planning checkpoint measurements through the real API and Worker."""

import json
import os
import sqlite3
import subprocess
from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from time import perf_counter
from uuid import UUID

import pytest
from checkpoint_storage_probe import (
    INTEGRITY,
    INVALID_VERSION,
    MARKER,
    MISSING,
    REVOKED,
    ReferenceCodec,
)
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from test_paired_summary_recovery import (
    REQUEST,
    REQUIRED,
    CompleteSummaryAdapter,
    _backup,
    _business_check,
    _write,
)
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, get, wait
from test_s2 import app_client as app_client

from specflow.contract_review import common
from specflow.contract_review.common import canonical, digest
from specflow.planning.acceptance import ValidatedDelta, accept_result_in_tx
from specflow.planning.token_budget import (
    CONFIG_SHA,
    MODEL,
    MODEL_CONFIG_SHA,
    REVISION,
    TEMPLATE_SHA,
    TOKENIZER_SHA,
    ChatCounter,
)

FILES = ("settings.ts", "readme.md")
TERMINAL = ("delivered", "blocked_runtime", "failed")


class StorageAdapter(CompleteSummaryAdapter):
    def action(self, data):
        # Decisions depend on the actual rehydrated observations, not the arm.
        refs = {}
        for observation in data["observations"]:
            for evidence in observation["result"].get("evidence", []):
                assert digest(evidence["excerpt"].encode()) == evidence["excerpt_hash"]
                refs[evidence["path"]] = evidence
        for path in FILES:
            if path not in refs:
                return self.wrap("read_tool", arguments={"tool": "read_file", "path": path})
        return super().action({**data, "summary_context": {"source_refs": list(refs.values())}})


@pytest.fixture
def experiment_git(fixed_git):
    root, _ = fixed_git
    for path, prefix in (
        ("settings.ts", "// Admin permission review"),
        ("readme.md", "Configuration permission example"),
    ):
        with (root / path).open("a", encoding="utf-8", newline="\n") as stream:
            for index in range(1, 21):
                stream.write(f"{prefix} {index:02}: 固定来源核对与边界条件。\n")
    env = {
        **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_AUTHOR_DATE": "2026-01-02T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-01-02T00:00:00Z",
    }

    def git(*args):
        return (
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                env=env,
                capture_output=True,
                check=True,
                timeout=10,
            )
            .stdout.decode()
            .strip()
        )

    git("add", *FILES)
    git("commit", "-qm", "Add synthetic checkpoint benchmark source")
    return root, git("rev-parse", "HEAD")


def _seed(client, root, sha, scenario):
    project = client.post("/api/v1/projects", json={"name": scenario, "repository_path": str(root)})
    assert project.status_code == 201, project.text
    response = client.post(
        "/api/v1/planning-requests",
        json={
            "project_id": project.json()["id"],
            "request": REQUEST,
            "source": {"kind": "git_commit", "commit_sha": sha},
            "execution_profile_id": "s2-test",
        },
        headers={"Idempotency-Key": scenario + "-seed"},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _rows(conn, sql, *ids):
    return [dict(row) for row in conn.exec_driver_sql(sql, ids).mappings()]


def _inspect(domain, key):
    with domain.store.read() as conn:
        checkpoints = _rows(
            conn,
            "SELECT c.id,c.input_id,c.sequence,c.body,length(CAST(c.body AS BLOB)) AS body_bytes,"
            "c.id=p.current_checkpoint_id AS is_current FROM planning_checkpoints c "
            "JOIN planning_requests p ON p.review_id=c.review_id WHERE c.review_id=? "
            "ORDER BY c.rowid",
            key,
        )
        calls = _rows(
            conn,
            "SELECT c.id,c.job_id,c.step_id,s.step_seq,s.role,c.status,c.body,"
            "length(CAST(c.body AS BLOB)) AS call_body_bytes,"
            "length(CAST(s.body AS BLOB)) AS step_body_bytes "
            "FROM contract_review_calls c JOIN contract_review_steps s ON s.id=c.step_id "
            "JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=? ORDER BY c.rowid",
            key,
        )
        receipts = _rows(
            conn,
            "SELECT call_id,input_id,result_hash,receipt FROM planning_acceptances "
            "WHERE review_id=? ORDER BY rowid",
            key,
        )
        jobs = _rows(
            conn,
            "SELECT id,input_id,attempt_no,status,error_code,record_bytes,body "
            "FROM contract_review_jobs WHERE review_id=? ORDER BY attempt_no",
            key,
        )
        events = _rows(
            conn,
            "SELECT event_type,body,payload FROM contract_review_events WHERE review_id=? "
            "ORDER BY event_seq",
            key,
        )
        frozen = json.loads(
            conn.exec_driver_sql(
                "SELECT body FROM contract_review_inputs WHERE review_id=?", (key,)
            ).scalar_one()
        )
        originals = _rows(
            conn,
            "SELECT id,path,body_hash,length(raw_bytes) AS original_bytes "
            "FROM contract_review_source_blobs WHERE snapshot_id=? ORDER BY path",
            frozen["snapshot_id"],
        )
        entries = _rows(
            conn,
            "SELECT id,call_id,job_id,body FROM contract_review_budget_entries "
            "WHERE review_id=? ORDER BY rowid",
            key,
        )
        budget = json.loads(
            conn.exec_driver_sql(
                "SELECT body FROM contract_review_budget_accounts WHERE review_id=?", (key,)
            ).scalar_one()
        )
    for row in checkpoints:
        body = row["body"]
        row["body"] = json.loads(body)
        assert row["body_bytes"] == len(body.encode()) == len(canonical(row["body"]).encode())
    for group in (calls, jobs, events, entries):
        for row in group:
            row["body"] = json.loads(row["body"])
    for row in receipts:
        row["receipt"] = json.loads(row["receipt"])
    return {
        "checkpoints": checkpoints,
        "calls": calls,
        "jobs": jobs,
        "events": events,
        "receipts": receipts,
        "frozen": frozen,
        "originals": originals,
        "entries": entries,
        "budget": budget,
    }


def _current(records):
    return next(row for row in records["checkpoints"] if row["is_current"])


def _dispatches(records):
    return {
        row["body"]["call_id"]
        for row in records["events"]
        if row["event_type"] == "dispatch_started"
    }


def _wires(records, adapter_wires, tokenizer):
    dispatches = _dispatches(records)
    by_id = {}
    calls = [
        row
        for row in records["calls"]
        if row["body"]["kind"] == "model" and row["id"] in dispatches
    ]
    assert len(calls) == len(adapter_wires)
    reserved = {
        row["call_id"]: row["body"]["usage_reserved"]
        for row in records["entries"]
        if row["id"].endswith(":reserve")
    }
    for call, wire in zip(calls, adapter_wires, strict=True):
        body = call["body"]
        payload = wire["payload"]
        projection = body["projection"]
        assert payload == projection["payload"] and digest(payload) == projection["projection_hash"]
        assert body["result"] == wire["result"]
        data = json.loads(payload["messages"][1]["content"])
        assert data["input_id"] == body["input_id"]
        wire_bytes = len(canonical(payload).encode())
        assert reserved[call["id"]]["input_tokens"] == wire_bytes
        by_id[call["id"]] = {
            "planning_id": body["review_id"],
            "input_id": body["input_id"],
            "job_id": call["job_id"],
            "step_id": call["step_id"],
            "step_sequence": call["step_seq"],
            "checkpoint_sequence": data["checkpoint_sequence"],
            "role": call["role"],
            "projection_id": projection["projection_id"],
            "projection_hash": projection["projection_hash"],
            "payload": payload,
            "output": wire["result"]["content"],
            "wire_bytes": wire_bytes,
            "local_input_tokens": tokenizer.payload(payload),
            "local_output_content_tokens": tokenizer.content(wire["result"]["content"]),
            "mock_usage": body["usage"],
            "provider_usage": None,
            "input_reservation_payload_bytes": reserved[call["id"]]["input_tokens"],
        }
    return by_id


def _measurement(records, adapter_wires, tokenizer, old_wires=(), old_dispatches=()):
    wires = _wires(records, adapter_wires, tokenizer)
    dispatched = _dispatches(records)
    kinds = Counter(row["body"]["kind"] for row in records["calls"] if row["id"] in dispatched)
    assert kinds["model"] == len(wires) == records["budget"]["model_calls"]
    assert kinds["tool"] == records["budget"]["tool_actions"]
    checkpoints = records["checkpoints"]
    addendum = [wire for key, wire in wires.items() if key not in old_wires]
    return {
        "snapshot_rows": len(checkpoints),
        "historical_snapshot_bytes_including_current": sum(
            row["body_bytes"] for row in checkpoints
        ),
        "current_checkpoint_body_bytes": _current(records)["body_bytes"],
        "current_checkpoint_id": _current(records)["id"],
        "per_snapshot": [
            {k: row[k] for k in ("id", "input_id", "sequence", "body_bytes", "is_current")}
            for row in checkpoints
        ],
        "physical_dispatches": dict(kinds),
        "post_fault_dispatches": dict(
            Counter(
                row["body"]["kind"]
                for row in records["calls"]
                if row["id"] in dispatched and row["id"] not in old_dispatches
            )
        )
        if old_dispatches
        else None,
        "local_input_tokens": sum(wire["local_input_tokens"] for wire in wires.values()),
        "local_output_content_tokens": sum(
            wire["local_output_content_tokens"] for wire in wires.values()
        ),
        "post_fault_local_input_tokens": sum(wire["local_input_tokens"] for wire in addendum)
        if old_dispatches
        else None,
        "post_fault_local_output_content_tokens": sum(
            wire["local_output_content_tokens"] for wire in addendum
        )
        if old_dispatches
        else None,
        "provider_usage": None,
        "call_body_bytes": sum(row["call_body_bytes"] for row in records["calls"]),
        "step_body_bytes": sum(row["step_body_bytes"] for row in records["calls"]),
        "source_blob_rows": records["originals"],
        "unique_original_blob_bytes": sum(
            dict((row["body_hash"], row["original_bytes"]) for row in records["originals"]).values()
        ),
        "wires_by_call_id": wires,
    }


def _fault_second_read(key, triggered):
    def fail_commit(conn):
        if triggered:
            return
        row = conn.exec_driver_sql(
            "SELECT c.id,c.step_id,a.receipt FROM planning_acceptances a "
            "JOIN contract_review_calls c ON c.id=a.call_id WHERE a.review_id=? "
            "AND c.status='accepted' AND json_extract(c.body,'$.kind')='tool' "
            "AND json_extract(c.body,'$.projection.payload.arguments.tool')='read_file' "
            "AND json_extract(c.body,'$.projection.payload.arguments.path')='readme.md'",
            (key,),
        ).first()
        if row:
            triggered.update(call_id=row[0], step_id=row[1], rolled_back_receipt=json.loads(row[2]))
            raise OperationalError("COMMIT", {}, sqlite3.OperationalError("database is locked"))

    return fail_commit


def _resume(client, key, state):
    first = _resume_request(client, key, state)
    dup = _resume_request(client, key, state)
    assert first.status_code == dup.status_code == 202, first.text
    assert first.json() == dup.json()
    return first.json()


def _resume_request(client, key, state, *, idempotency="storage-probe-resume"):
    payload = {
        "expected_input_id": state["input_id"],
        "expected_control_version": state["control_version"],
        "reason": "第二次读取的业务接受回滚，复用原捕获结果。",
    }
    headers = {"Idempotency-Key": idempotency}
    return client.post(f"/api/v1/planning-requests/{key}/resume", json=payload, headers=headers)


def _run_arm(
    app_client,
    origin,
    database,
    accepted,
    git,
    profile,
    tokenizer,
    *,
    interrupt,
    codec=None,
    activate_on_reopen=None,
    keep_interrupted=None,
):
    _backup(origin, database)
    adapter, prefix_wires, prefix, triggered, elapsed = StorageAdapter(), [], None, {}, None
    key, input_id = accepted["planning_id"], accepted["input_id"]
    if interrupt:
        with app_client(adapter, **profile) as (client, app):
            domain = app.state.contract_reviews.planning
            fail = _fault_second_read(key, triggered)
            event.listen(domain.store.database.engine, "commit", fail)
            try:
                adapter.ready.set()
                blocked = wait(client, key, ("blocked_runtime", "failed"))
                assert blocked["error_code"] == "DATABASE_BUSY" and triggered, canonical(blocked)
                prefix = _inspect(domain, key)
                captured = next(row for row in prefix["calls"] if row["id"] == triggered["call_id"])
                assert (
                    captured["status"] == "response_recorded"
                    and captured["body"]["acceptance"] is None
                )
                assert all(row["call_id"] != captured["id"] for row in prefix["receipts"])
                current = _current(prefix)["body"]
                assert len(current["observations"]) == 1 and current["pending_tool"]
                assert current["pending_tool"] == captured["body"]["projection"]["payload"]
                assert captured["body"]["result"]["evidence"][0]["path"] == "readme.md"
                prefix_wires = adapter.wires.copy()
            finally:
                event.remove(domain.store.database.engine, "commit", fail)
        prefix["sqlite_file_bytes_closed"] = database.stat().st_size
        if keep_interrupted:
            _backup(database, keep_interrupted)
        if activate_on_reopen:
            activate_on_reopen()
        adapter = StorageAdapter()
    with app_client(adapter, **profile) as (client, app):
        domain = app.state.contract_reviews.planning
        adapter.ready.set()
        if interrupt:
            assert get(client, key)["checkpoint_id"] == _current(prefix)["id"]
            start = perf_counter()
            resumed = _resume(client, key, blocked)
            assert resumed["input_id"] == input_id
        final = wait(client, key, TERMINAL)
        if interrupt:
            elapsed = perf_counter() - start
        assert final["phase"] == "delivered" and final["input_id"] == input_id, canonical(final)
        plan, business = _business_check(client, key, input_id, *git)
        records = _inspect(domain, key)
        for item in plan["evidence"]:
            fetched = client.get(f"/api/v1/planning-requests/{key}/evidence/{item['evidence_id']}")
            assert fetched.status_code == 200, fetched.text
            assert fetched.json()["excerpt"] == item["excerpt"]
        assert records["budget"]["model_calls"] <= records["budget"]["grant"]["model_calls"]
        assert records["budget"]["tool_actions"] <= records["budget"]["grant"]["tool_actions"]
        assert (
            records["budget"]["execution_seconds_charged"]
            <= records["budget"]["grant"]["execution_seconds"]
        )
        assert [row["body"]["model_calls"] for row in records["jobs"]] == (
            [2, 2] if interrupt else [4]
        )
        if interrupt:
            recovered = next(row for row in records["calls"] if row["id"] == captured["id"])
            assert recovered["step_id"] == triggered["step_id"]
            assert recovered["job_id"] == captured["job_id"] and recovered["status"] == "accepted"
            for field in ("projection", "result"):
                assert recovered["body"][field] == captured["body"][field]
            receipts = [row for row in records["receipts"] if row["call_id"] == captured["id"]]
            assert len(receipts) == 1 and receipts[0]["input_id"] == input_id
            result = captured["body"]["result"]
            delta = ValidatedDelta("tool", canonical(result))
            assert recovered["body"]["acceptance"]["result_hash"] == digest(result)
            assert receipts[0]["result_hash"] == digest(
                {"result": result, "kind": "tool", "value": canonical(result)}
            )
            with domain.store.transaction() as conn:
                replay = accept_result_in_tx(
                    conn,
                    domain,
                    app.state.contract_reviews.worker.ledger,
                    {"review_id": key, "input_id": input_id, "job_id": captured["job_id"]},
                    {"call_id": captured["id"], "result": result},
                    _current(prefix)["sequence"],
                    delta,
                )
            assert replay == {**receipts[0]["receipt"], "duplicate": True}
            assert _inspect(domain, key) == records
            triggered["idempotent_acceptance"] = replay
            assert records["frozen"] == prefix["frozen"]
            assert records["budget"]["grant"] == prefix["budget"]["grant"]
            assert len(records["jobs"]) == 2 and records["jobs"][0]["id"] == captured["job_id"]
            assert _dispatches(records) - _dispatches(prefix) == {
                row["id"] for row in records["calls"] if row["job_id"] == records["jobs"][1]["id"]
            }
            assert all(
                row["body"]["kind"] == "model"
                for row in records["calls"]
                if row["job_id"] == records["jobs"][1]["id"]
            )
        before_sample = codec.lookups.copy() if codec else Counter()
        with domain.store.read() as conn:
            row, logical_state = domain.checkpoint(conn, key)
            assert row["id"] == _current(records)["id"]
        sample_lookups = dict(codec.lookups - before_sample) if codec else {}
    before = _measurement(prefix, prefix_wires, tokenizer) if interrupt else None
    metrics = _measurement(
        records,
        prefix_wires + adapter.wires,
        tokenizer,
        old_dispatches=_dispatches(prefix) if interrupt else (),
        old_wires=before["wires_by_call_id"] if interrupt else (),
    )
    assert metrics["physical_dispatches"] == {"model": 4, "tool": 2}
    if interrupt:
        assert metrics["post_fault_dispatches"] == {"model": 2}
    return {
        "state": final,
        "metrics": metrics,
        "records": records,
        "publication": plan,
        "business": business,
        "before_reopen": before,
        "interrupted_records": prefix,
        "interrupted_state": blocked if interrupt else None,
        "fault": triggered or None,
        "resume_to_terminal_seconds": elapsed,
        "sqlite_file_bytes_closed": database.stat().st_size,
        "logical_current_state": logical_state,
        "logical_current_state_utf8_bytes": len(canonical(logical_state).encode()),
        "codec_lookups_on_one_terminal_read": sample_lookups,
        "codec_lookups_full_run_including_http_polling": dict(codec.lookups) if codec else {},
    }


def test_checkpoint_storage_probe(app_client, tmp_path, experiment_git, monkeypatch):
    directory = os.environ.get("SPECFLOW_TOKENIZER_DIR")
    if not directory:
        pytest.skip("Probe requires explicitly supplied frozen Qwen tokenizer artifacts")
    output = Path(os.environ.get("SPECFLOW_STORAGE_PROBE_DIR", tmp_path / "measurements"))
    output.mkdir(parents=True, exist_ok=True)
    phase = os.environ.get("SPECFLOW_STORAGE_PROBE_PHASE", "baseline")
    assert phase in ("baseline", "reference")
    tokenizer = ChatCounter(directory)
    profile = {"model": MODEL, "max_output_tokens": 1024, "model_timeout_seconds": 5.0}
    database = tmp_path / "s2.sqlite"
    empty = tmp_path / "empty.sqlite"
    with app_client(StorageAdapter(), **profile) as (_, app):
        app.state.contract_reviews.worker.close()
    _backup(database, empty)
    report = {}
    for index, (scenario, interrupt) in enumerate((("normal", False), ("recovery", True)), start=1):
        _backup(empty, database)
        seed_ids = count(index * 100)
        monkeypatch.setattr(common, "uuid4", lambda: UUID(int=next(seed_ids)))
        with app_client(StorageAdapter(), **profile) as (client, app):
            app.state.contract_reviews.worker.close()
            accepted = _seed(client, *experiment_git, scenario)
            seed = _inspect(app.state.contract_reviews.planning, accepted["planning_id"])
            assert len(seed["checkpoints"]) == 1 and not seed["calls"] and not seed["receipts"]
        origin = tmp_path / f"{scenario}.sqlite"
        _backup(database, origin)
        _write(
            output / f"preregister-{phase}-{scenario}.json",
            {
                "registered_at_utc": datetime.now(UTC).isoformat(),
                "branch_mode": phase,
                "scenario": scenario,
                "git_commit": experiment_git[1],
                "accepted_seed": accepted,
                "frozen_input": seed["frozen"],
                "grant": seed["budget"]["grant"],
                "expected_final": {
                    "phase": "delivered",
                    "required_steps": REQUIRED,
                    "files": FILES,
                    "model_dispatches": 4,
                    "tool_dispatches": 2,
                },
                "recovery_expected": {
                    "post_fault_model": 2,
                    "post_fault_tool": 0,
                    "original_tool_receipts": 1,
                }
                if interrupt
                else None,
                "measurement": "Canonical UTF-8 bytes of stored checkpoint and frozen Qwen ChatML",
            },
        )
        arms = {}
        interrupted_seed = tmp_path / "negative-seed.sqlite"
        delivered_seed = tmp_path / "delivered-reference.sqlite"
        for arm in ("inline",) if phase == "baseline" else ("inline", "reference", "legacy"):
            if arm == "legacy" and not interrupt:
                continue
            runtime_ids = count(index * 10000)
            with monkeypatch.context() as arm_patch:
                arm_patch.setattr(common, "uuid4", lambda: UUID(int=next(runtime_ids)))
                codec = ReferenceCodec() if arm != "inline" else None
                if arm == "reference":
                    codec.install(arm_patch)

                def activate_on_reopen():
                    codec.install(arm_patch)

                arms[arm] = _run_arm(
                    app_client,
                    origin,
                    database,
                    accepted,
                    experiment_git,
                    profile,
                    tokenizer,
                    interrupt=interrupt,
                    codec=codec,
                    activate_on_reopen=activate_on_reopen if arm == "legacy" else None,
                    keep_interrupted=interrupted_seed if arm == "reference" and interrupt else None,
                )
                if arm == "reference" and interrupt:
                    _backup(database, delivered_seed)
        if phase == "reference":
            _compare(arms, interrupt)
            if interrupt:
                reference = arms["reference"]
                negative = _verify_rejected_reference(
                    app_client,
                    database,
                    (interrupted_seed, reference["interrupted_state"]),
                    (delivered_seed, reference["state"]),
                    profile,
                    monkeypatch,
                )
                _backup(interrupted_seed, database)
                negative["captured_blob_missing_before_accept"] = _verify_missing_before_accept(
                    app_client,
                    reference["interrupted_state"],
                    profile,
                    monkeypatch,
                )
                _write(output / "reference-negative.json", negative)
        report[scenario] = arms["inline"] if phase == "baseline" else arms
    _write(
        output / f"{phase}.json",
        {
            "format": "planning-storage-probe.v1",
            "sqlite": sqlite3.sqlite_version,
            "external_model_calls": 0,
            "tokenizer": {
                "model": MODEL,
                "revision": REVISION,
                "tokenizer_sha256": TOKENIZER_SHA,
                "tokenizer_config_sha256": CONFIG_SHA,
                "model_config_sha256": MODEL_CONFIG_SHA,
                "chat_template_sha256": TEMPLATE_SHA,
            },
            "scenarios": report,
        },
    )


def _compare(arms, interrupt):
    baseline = arms["inline"]
    inline = baseline["metrics"]
    assert baseline["logical_current_state_utf8_bytes"] == inline["current_checkpoint_body_bytes"]
    assert MARKER not in _current(baseline["records"])["body"]
    for arm in ("reference", "legacy") if interrupt else ("reference",):
        candidate = arms[arm]
        measured = candidate["metrics"]
        assert candidate["records"]["frozen"] == baseline["records"]["frozen"]
        assert candidate["state"]["input_id"] == baseline["state"]["input_id"]
        assert candidate["state"]["planning_id"] == baseline["state"]["planning_id"]
        assert candidate["logical_current_state"] == baseline["logical_current_state"]
        assert candidate["business"] == baseline["business"]
        assert candidate["publication"]["payload"] == baseline["publication"]["payload"]
        assert candidate["publication"]["evidence"] == baseline["publication"]["evidence"]
        for metric in (
            "wires_by_call_id",
            "source_blob_rows",
            "unique_original_blob_bytes",
            "call_body_bytes",
            "step_body_bytes",
            "physical_dispatches",
            "post_fault_dispatches",
            "snapshot_rows",
        ):
            assert measured[metric] == inline[metric], metric
        assert measured["current_checkpoint_body_bytes"] < inline["current_checkpoint_body_bytes"]
        assert (
            measured["historical_snapshot_bytes_including_current"]
            < inline["historical_snapshot_bytes_including_current"]
        )
        assert MARKER in _current(candidate["records"])["body"]
        assert all(
            "excerpt" not in item
            for observation in _current(candidate["records"])["body"]["observations"]
            for item in observation["result"]["evidence"]
        )
        if interrupt:
            before = _current(candidate["interrupted_records"])["body"]
            assert (MARKER in before) == (arm == "reference")
            assert candidate["fault"]["idempotent_acceptance"]["duplicate"]


def _damage_reference(domain, key, case):
    with domain.store.transaction() as conn:
        _, state = domain.checkpoint(conn, key)
        cp = domain.require(conn, key)["current_checkpoint_id"]
        cp_body = json.loads(
            conn.exec_driver_sql(
                "SELECT body FROM planning_checkpoints WHERE id=?", (cp,)
            ).scalar_one()
        )
        first = cp_body["observations"][0]
        ref = first["result"]["evidence"][0]
        assert MARKER in cp_body and "excerpt" not in ref
        if case == "missing_blob":
            conn.exec_driver_sql(
                "DELETE FROM contract_review_source_blobs WHERE id=?", (ref["source_id"],)
            )
        elif case == "corrupt_blob":
            conn.exec_driver_sql(
                "UPDATE contract_review_source_blobs SET body_hash=? WHERE id=?",
                ("0" * 64, ref["source_id"]),
            )
        elif case == "reference_hash":
            ref["excerpt_hash"] = "0" * 64
        elif case in ("mixed_missing_hash", "missing_marker"):
            assert len(cp_body["observations"]) == 2
            second = cp_body["observations"][1]
            second_ref = second["result"]["evidence"][0]
            assert second_ref["path"] == "readme.md" and "excerpt" not in second_ref
            accepted = _rows(
                conn,
                "SELECT call_id FROM planning_acceptances WHERE review_id=?",
                key,
            )
            assert {first["call_id"], second["call_id"]} <= {row["call_id"] for row in accepted}
            if case == "mixed_missing_hash":
                del second_ref["excerpt_hash"]
            else:
                del cp_body[MARKER]
        elif case == "unknown_version":
            cp_body[MARKER] = "unknown.v99"
        elif case == "frozen_git_changed":
            frozen = json.loads(
                conn.exec_driver_sql(
                    "SELECT body FROM contract_review_inputs WHERE review_id=?", (key,)
                ).scalar_one()
            )
            frozen["commit_sha"] = "0" * 40
            conn.exec_driver_sql(
                "UPDATE contract_review_inputs SET body=? WHERE review_id=?",
                (canonical(frozen), key),
            )
        elif case == "revoked_repository":
            unauthorized = str(
                Path(
                    domain.sources.validate_path(
                        conn.exec_driver_sql(
                            "SELECT repository_path FROM projects WHERE id="
                            "(SELECT project_id FROM contract_reviews WHERE id=?)",
                            (key,),
                        ).scalar_one()
                    )
                ).parent.parent
            )
            conn.exec_driver_sql(
                "UPDATE projects SET repository_path=? WHERE id="
                "(SELECT project_id FROM contract_reviews WHERE id=?)",
                (unauthorized, key),
            )
        else:
            assert case == "unaccepted_original"
            captured = (
                conn.exec_driver_sql(
                    "SELECT c.id,c.body FROM contract_review_calls c JOIN contract_review_jobs j "
                    "ON j.id=c.job_id WHERE j.review_id=? AND c.status='response_recorded'",
                    (key,),
                )
                .mappings()
                .one()
            )
            body = json.loads(captured["body"])
            first["call_id"], first["result"] = captured["id"], body["result"]
            first["intent_call_id"] = state["pending_tool"]["intent_call_id"]
            first["result"]["evidence"][0].pop("excerpt")
        conn.exec_driver_sql(
            "UPDATE planning_checkpoints SET body=? WHERE id=?", (canonical(cp_body), cp)
        )


def _verify_rejected_reference(app_client, database, interrupted, delivered, profile, monkeypatch):
    expected = {
        "missing_blob": (409, MISSING),
        "corrupt_blob": (409, INTEGRITY),
        "reference_hash": (409, INTEGRITY),
        "mixed_missing_hash": (409, INTEGRITY),
        "missing_marker": (409, INTEGRITY),
        "unknown_version": (409, INVALID_VERSION),
        "frozen_git_changed": (409, INTEGRITY),
        "revoked_repository": (403, REVOKED),
        "unaccepted_original": (409, MISSING),
        "claim_after_api_resume": (None, MISSING),
    }
    results = {}
    for index, (case, (status, code)) in enumerate(expected.items(), start=1):
        origin, initial = (
            delivered if case in ("mixed_missing_hash", "missing_marker") else interrupted
        )
        key = initial["planning_id"]
        _backup(origin, database)
        adapter = StorageAdapter()
        with monkeypatch.context() as patch:
            runtime_ids = count(index * 100000)
            patch.setattr(common, "uuid4", lambda: UUID(int=next(runtime_ids)))
            codec = ReferenceCodec()
            codec.install(patch)
            with app_client(adapter, **profile) as (client, app):
                worker = app.state.contract_reviews.worker
                worker.close()
                domain = app.state.contract_reviews.planning
                if case == "claim_after_api_resume":
                    resumed = _resume(client, key, initial)
                    _damage_reference(domain, key, "missing_blob")
                    before = _inspect(domain, key)
                    queued = [job for job in before["jobs"] if job["status"] == "queued"]
                    assert len(queued) == 1 and queued[0]["id"] == resumed["job_id"]
                    assert worker.ledger.claim() is None
                else:
                    _damage_reference(domain, key, case)
                    before = _inspect(domain, key)
                    lookups_before_resume = codec.lookups.copy()
                    response = _resume_request(
                        client, key, initial, idempotency=f"storage-probe-negative-{case}"
                    )
                    assert response.status_code == status, response.text
                    assert response.json()["error"]["code"] == code
                    if case in ("mixed_missing_hash", "missing_marker"):
                        assert codec.lookups == lookups_before_resume
                after = _inspect(domain, key)
                assert not adapter.wires
                if case == "claim_after_api_resume":
                    last = after["jobs"][-1]
                    assert (last["status"], last["error_code"]) == ("failed", code)
                    for field in ("budget", "calls", "receipts", "checkpoints"):
                        assert before[field] == after[field]
                    assert not any(
                        row["event_type"] == "job_claimed"
                        for row in after["events"]
                        if row["body"]["job_id"] == last["id"]
                    )
                else:
                    assert before == after
                results[case] = {
                    "http_status": status,
                    "error_code": code,
                    "planning_id": key,
                    "input_id": initial["input_id"],
                    "new_dispatches": len(_dispatches(after) - _dispatches(before)),
                    "new_acceptances": len(after["receipts"]) - len(before["receipts"]),
                    "new_checkpoints": len(after["checkpoints"]) - len(before["checkpoints"]),
                    "new_jobs": len(after["jobs"]) - len(before["jobs"]),
                }
    return results


def _verify_missing_before_accept(app_client, initial, profile, monkeypatch):
    key = initial["planning_id"]
    adapter = StorageAdapter()
    with monkeypatch.context() as patch:
        codec = ReferenceCodec()
        codec.install(patch)
        with app_client(adapter, **profile) as (client, app):
            domain = app.state.contract_reviews.planning
            before = _inspect(domain, key)
            captured = next(row for row in before["calls"] if row["status"] == "response_recorded")
            result = captured["body"]["result"]
            missing_source = result["evidence"][0]
            accepted_source = _current(before)["body"]["observations"][0]["result"]["evidence"][0]
            assert (
                missing_source["path"] == "readme.md" and accepted_source["path"] == "settings.ts"
            )
            with domain.store.transaction() as conn:
                affected = conn.exec_driver_sql(
                    "DELETE FROM contract_review_source_blobs "
                    "WHERE snapshot_id=? AND id=? AND path=?",
                    (
                        before["frozen"]["snapshot_id"],
                        missing_source["source_id"],
                        missing_source["path"],
                    ),
                )
                assert affected.rowcount == 1
            current = get(client, key)
            assert current["checkpoint_id"] == initial["checkpoint_id"]
            assert current["observation_count"] == 1
            lookups_before_resume = codec.lookups.copy()
            adapter.ready.set()
            _resume(client, key, initial)
            failed = wait(client, key, ("blocked_runtime", "failed"))
            assert failed["error_code"] == MISSING, canonical(failed)
            after = _inspect(domain, key)
            assert after["calls"] == before["calls"] and not adapter.wires
            assert after["checkpoints"] == before["checkpoints"]
            assert after["receipts"] == before["receipts"]
            assert _dispatches(after) == _dispatches(before)
            assert len(after["jobs"]) == len(before["jobs"]) + 1
            write_lookups = (
                codec.lookups["write_source_blob"] - lookups_before_resume["write_source_blob"]
            )
            assert write_lookups == 2
    return {
        "http_status": 202,
        "phase": failed["phase"],
        "error_code": failed["error_code"],
        "planning_id": key,
        "input_id": initial["input_id"],
        "retained_call_id": captured["id"],
        "retained_step_id": captured["step_id"],
        "retained_response_hash": digest(result),
        "write_source_lookups": write_lookups,
        "new_dispatches": 0,
        "new_acceptances": 0,
        "new_checkpoints": 0,
        "new_jobs": 1,
    }


def test_reference_codec_keeps_unhandled_checkpoint_payload_inline():
    external = {
        "call_id": "external",
        "result": {
            "tool": "read_document",
            "status": "readable",
            "evidence": [
                {"source_kind": "local_document", "excerpt": "外部文档原文。"},
            ],
        },
    }
    unknown = {
        "call_id": "unknown",
        "result": {"tool": "another_tool", "evidence": [{"excerpt": "未知格式原文。"}]},
    }
    value = {"schema_version": "planning-checkpoint.s2.v1", "observations": [external, unknown]}
    baseline = deepcopy(value)
    codec = ReferenceCodec()
    # No I/O context exists here. Unsupported payloads must bypass the lookup.
    encoded = codec.encode(None, None, {}, value)
    assert encoded == value == baseline
    assert codec.decode(None, None, None, None, encoded) == baseline
    assert not codec.lookups and MARKER not in encoded


class WaitingAdapter(StorageAdapter):
    def action(self, data):
        return Adapter.action(self, data)


class InvalidEvidenceAdapter(StorageAdapter):
    def action(self, data):
        action = super().action(data)
        if action["action"] == "propose_plan":
            action["plan"]["evidence_refs"] = ["pe_unaccepted"]
        return action


@pytest.mark.parametrize(
    ("scenario", "adapter_class", "profile_override", "expected_phase", "expected_error"),
    [
        ("waiting", WaitingAdapter, {}, "waiting_user", None),
        ("budget", StorageAdapter, {"model_call_limit": 2}, "blocked_runtime", "BUDGET_EXHAUSTED"),
        (
            "invalid_evidence",
            InvalidEvidenceAdapter,
            {},
            "blocked_runtime",
            "PLAN_EVIDENCE_INVALID",
        ),
    ],
)
def test_probe_classifies_task_endings(
    app_client,
    experiment_git,
    scenario,
    adapter_class,
    profile_override,
    expected_phase,
    expected_error,
):
    adapter = adapter_class()
    with app_client(adapter, model=MODEL, **profile_override) as (client, app):
        accepted = _seed(client, *experiment_git, scenario)
        adapter.ready.set()
        key = accepted["planning_id"]
        terminal = wait(client, key, (*TERMINAL, "waiting_user"))
        assert (terminal["phase"], terminal["error_code"]) == (
            expected_phase,
            expected_error,
        ), canonical(terminal)
        ledger = _inspect(app.state.contract_reviews.planning, key)
        assert not terminal["current_plan_id"] or terminal["phase"] == "waiting_user"
        assert not any(call["role"] == "review" for call in ledger["calls"])
        kinds = Counter(
            row["body"]["kind"] for row in ledger["calls"] if row["id"] in _dispatches(ledger)
        )
        assert len(adapter.wires) == kinds["model"] == terminal["budget"]["model_calls"]
        assert kinds["tool"] == terminal["budget"]["tool_actions"]
        if scenario == "budget":
            assert kinds["model"] == 2 < terminal["budget"]["grant"]["model_calls"]
        if scenario == "invalid_evidence":
            assert kinds["model"] == 4 and kinds["tool"] == 2
    output = os.environ.get("SPECFLOW_STORAGE_PROBE_DIR")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        _write(
            Path(output) / f"ending-{scenario}.json",
            {
                "scenario": scenario,
                "state": terminal,
                "physical_dispatches": dict(kinds),
                "grant": ledger["budget"]["grant"],
                "mock_usage": ledger["budget"]["token_ledger"],
                "provider_usage": None,
            },
        )
