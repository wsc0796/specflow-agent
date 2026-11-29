"""Real registered MySQL, actual HTTP/lifespan and explicitly synthetic worker I/O."""

import ast
import copy
import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.business_sql import full_value_locator
from specflow.contract_review.common import ReviewError, canonical, digest
from specflow.contract_review.provider import ProviderFailure
from specflow.db import Database
from specflow.mysql_migrations_v2 import migrate_runtime_schema
from specflow.mysql_runtime import MySQLRuntimeError
from specflow.planning.trial_guard import PlanningTrialLedger, PlanningTrialPolicy
from specflow.policy import RunStatus

REPOSITORY = Path(__file__).resolve().parents[2]
KEY = "synthetic-mysql-runtime-key"


def controlled_fixture():
    # Reuse only the existing deterministic fixture class/data, without
    # importing conftest's unrelated application/environment setup.
    path = REPOSITORY / "tests/contract_review/conftest.py"
    tree = ast.parse(path.read_text("utf-8"))
    body = [
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "ControlledAdapter"
        or isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "TEST_PROFILE" for t in node.targets)
    ]
    namespace = {"copy": copy, "json": json, "threading": threading, "__name__": "mysql_fixture"}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), namespace)
    return namespace["ControlledAdapter"], copy.deepcopy(namespace["TEST_PROFILE"])


def source_repository(tmp_path):
    product = REPOSITORY
    materials = product / "benchmarks/contract_review"
    case = next(
        c
        for c in json.loads((materials / "cases.json").read_text("utf-8"))
        if c["case_id"] == "CR02-F01"
    )
    root = tmp_path / "source"
    root.mkdir()
    for source in case["sources"]:
        path = root / source["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((materials / "materials" / source["fixture"]).read_bytes())
    env = {
        key: os.environ[key] for key in ["PATH", "SYSTEMROOT", "TEMP", "TMP"] if key in os.environ
    }
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
    )

    def git(*args):
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.autocrlf=false",
                "-c",
                "commit.gpgsign=false",
                "-C",
                str(root),
                *args,
            ],
            env=env,
            capture_output=True,
            check=True,
            timeout=10,
        )
        return result.stdout.decode().strip()

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "Synthetic frozen materials")
    body = copy.deepcopy(case["request"])
    body["source"] = {
        "kind": "git_commit",
        "commit_sha": git("rev-parse", "HEAD"),
        "groups": [{"role": s["role"], "paths": [s["path"]]} for s in case["sources"]],
    }
    return root, body


def runtime_registration(case):
    return migrate_runtime_schema(case.engine, case.registration)["runtime_registration"]


def app_for(case, registration, tmp_path, *, adapter=None, profile=None, runs=False):
    return create_app(
        case.engine.url,
        artifact_root=tmp_path / "artifacts",
        security=ApiSecurity(api_key=KEY, allowed_repository_roots=(str(tmp_path),)),
        contract_review_profiles={profile["profile_id"]: profile} if profile else None,
        contract_review_adapter=adapter,
        include_run_api=runs,
        mysql_test_registration=registration,
    )


def register_project(client, root):
    response = client.post(
        "/api/v1/projects", json={"name": "MySQL synthetic", "repository_path": str(root)}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def wait_status(client, review_id, expected, timeout=10):
    deadline = time.monotonic() + timeout
    value = None
    while time.monotonic() < deadline:
        response = client.get("/api/v1/contract-reviews/" + review_id)
        assert response.status_code == 200, response.text
        value = response.json()
        if value["status"] in expected:
            return value
        time.sleep(0.02)
    pytest.fail(f"Did not reach {expected}: {value}")


def test_actual_worker_happy_path_shared_boot_and_all_application_admission(
    mysql_case, tmp_path, monkeypatch
):
    from specflow.contract_review.worker import ReviewWorker

    errors = []
    original_job = ReviewWorker._run_job

    def capture_job(worker, context):
        try:
            return original_job(worker, context)
        except BaseException:
            import traceback

            errors.append(traceback.format_exc())
            raise

    monkeypatch.setattr(ReviewWorker, "_run_job", capture_job)
    case = mysql_case
    registration = runtime_registration(case)
    root, body = source_repository(tmp_path)
    adapter_type, profile = controlled_fixture()
    adapter = adapter_type()
    app = app_for(case, registration, tmp_path, adapter=adapter, profile=profile, runs=True)
    with TestClient(app, headers={"X-API-Key": KEY}) as client:
        database = app.state.database
        assert app.state.contract_reviews.worker.ledger.boot_id == database.mysql_runtime.boot_id
        duplicate = app_for(case, registration, tmp_path / "duplicate", runs=True)
        with pytest.raises(MySQLRuntimeError, match="INSTANCE_ALREADY_ACTIVE"):
            with TestClient(duplicate):
                pytest.fail("reviews-disabled legacy application cannot bypass admission")
        body.update(
            project_id=register_project(client, root), execution_profile_id=profile["profile_id"]
        )

        def before_io(count):
            database.mysql_runtime.assert_external_io_allowed()
            assert not getattr(database.mysql_runtime._local, "writing", False)

        adapter.before_response = before_io
        response = client.post(
            "/api/v1/contract-reviews", json=body, headers={"Idempotency-Key": "happy"}
        )
        assert response.status_code == 202, response.text
        state = wait_status(client, response.json()["review_id"], {"completed_degraded", "failed"})
        assert state["status"] == "completed_degraded", (state, errors)
        assert len(adapter.requests) == 2
        replay = client.post(
            "/api/v1/contract-reviews", json=body, headers={"Idempotency-Key": "happy"}
        )
        assert replay.status_code == response.status_code and replay.json() == response.json()
        assert "record_order" not in json.dumps(state)
        with app.state.contract_reviews.store.read() as conn:
            calls = app.state.contract_reviews.store.rows(
                conn, "SELECT * FROM contract_review_calls"
            )
            assert len(calls) == 2 and all("record_order" not in c for c in calls)
            review = app.state.contract_reviews.store.row(conn, "SELECT * FROM contract_reviews")
            assert "active_job_id" in review  # Normal same-named business field must survive.
        assert database.mysql_runtime.physical_connect_count == 1


def test_legacy_mock_run_and_review_writes_use_same_admitted_instance(mysql_case, tmp_path):
    case = mysql_case
    registration = runtime_registration(case)
    root, _ = source_repository(tmp_path)
    app = app_for(case, registration, tmp_path, runs=True)
    with TestClient(app, headers={"X-API-Key": KEY}) as client:
        project_id = register_project(client, root)
        response = client.post(
            "/api/v1/runs",
            json={
                "project_id": project_id,
                "requirement": "Describe export API and its state flow",
            },
        )
        assert response.status_code == 201, response.text
        value = response.json()
        assert value["status"] in {RunStatus.COMPLETED, RunStatus.COMPLETED_DEGRADED}, value
        decision = client.post(
            f"/api/v1/runs/{value['id']}/review-decisions",
            json={
                "decision": "accepted",
                "reviewer_label": "synthetic",
                "rationale": "Reviewed synthetic mock artifacts",
            },
        )
        assert decision.status_code == 201, decision.text
        assert app.state.database.mysql_runtime.physical_connect_count == 1
        with app.state.database.read_connection() as conn:
            assert conn.execute(text("SELECT count(*) FROM review_decisions")).scalar_one() == 1


def test_lost_worker_cannot_write_late_result_or_clear_shared_unknown_slot(mysql_case, tmp_path):
    case = mysql_case
    registration = runtime_registration(case)
    root, body = source_repository(tmp_path)
    adapter_type, profile = controlled_fixture()
    release = threading.Event()
    adapter = adapter_type(pauses={1: release})
    profile["model_timeout_seconds"] = 5
    app = app_for(case, registration, tmp_path, adapter=adapter, profile=profile)
    try:
        with TestClient(app, headers={"X-API-Key": KEY}) as client:
            body.update(
                project_id=register_project(client, root),
                execution_profile_id=profile["profile_id"],
            )
            response = client.post(
                "/api/v1/contract-reviews", json=body, headers={"Idempotency-Key": "lost-worker"}
            )
            assert response.status_code == 202, response.text
            assert adapter.entered[1].wait(8)
            other = tmp_path / "independent-http-project"
            other.mkdir()
            assert app.state.contract_reviews.worker.pending[0].is_alive()
            short_write = client.post(
                "/api/v1/projects", json={"name": "while-io-blocked", "repository_path": str(other)}
            )
            assert short_write.status_code == 201, short_write.text
            assert not release.is_set()
            assert app.state.contract_reviews.worker.pending[0].is_alive()
            old = app.state.database
            with case.engine.connect() as killer:
                killer.exec_driver_sql(f"KILL CONNECTION {int(old.mysql_runtime.connection_id)}")
            with pytest.raises(ReviewError) as lost:
                with old.write_connection():
                    pytest.fail("lost physical writer cannot be replaced")
            assert lost.value.retryable is False
            next_adapter = adapter_type()
            replacement = app_for(
                case, registration, tmp_path / "replacement", adapter=next_adapter, profile=profile
            )
            with TestClient(replacement, headers={"X-API-Key": KEY}) as next_client:
                with replacement.state.contract_reviews.store.read() as conn:
                    slot = replacement.state.contract_reviews.store.row(
                        conn, "SELECT * FROM contract_review_runtime"
                    )
                    call = replacement.state.contract_reviews.store.row(
                        conn, "SELECT * FROM contract_review_calls"
                    )
                    assert slot["slot_call_id"] == call["id"] and call["status"] == "UNKNOWN"
                release.set()
                deadline = time.monotonic() + 5
                while app.state.contract_reviews.worker.pending and time.monotonic() < deadline:
                    thread = app.state.contract_reviews.worker.pending[0]
                    thread.join(0.02)
                    if not thread.is_alive():
                        break
                state = wait_status(next_client, response.json()["review_id"], {"failed"})
                assert state["status"] == "failed"
                assert len(adapter.requests) == 1 and next_adapter.requests == []
                with replacement.state.contract_reviews.store.read() as conn:
                    assert (
                        replacement.state.contract_reviews.store.row(
                            conn, "SELECT status FROM contract_review_calls"
                        )["status"]
                        == "UNKNOWN"
                    )
                    assert (
                        replacement.state.contract_reviews.store.row(
                            conn, "SELECT slot_call_id FROM contract_review_runtime"
                        )["slot_call_id"]
                        == call["id"]
                    )
                assert old.mysql_runtime.lost and old.mysql_runtime.physical_connect_count == 1
    finally:
        release.set()


def test_actual_independent_budget_records_late_known_usage_after_business_instance_loss(
    mysql_case, insert_mysql_row
):
    case = mysql_case
    registration = runtime_registration(case)
    old = Database(case.engine.url, mysql_test_registration=registration)
    old.start_mysql_runtime()
    profile = {
        "model": "synthetic-budget-model",
        "execution_mode": "test",
        "max_output_tokens": 128,
    }
    wire = {
        "model": profile["model"],
        "max_tokens": 128,
        "messages": [{"role": "user", "content": "synthetic"}],
    }
    now = datetime.now(UTC)
    policy = PlanningTrialPolicy(
        trial_id="P3-new-synthetic-late-budget",
        model=profile["model"],
        base_url="https://planning-offline.invalid",
        not_before=(now - timedelta(minutes=1)).isoformat(),
        expires=(now + timedelta(hours=1)).isoformat(),
        input_token_bound=4096,
    )
    ledger = PlanningTrialLedger(case.directory / "new-synthetic-budget.sqlite", policy, old)
    with old.write_connection() as conn:
        call = insert_mysql_row(conn, "contract_review_calls", status="dispatch_started")
        job = (
            conn.execute(
                text("SELECT review_id,input_id FROM contract_review_jobs WHERE id=:id"),
                {"id": call["job_id"]},
            )
            .mappings()
            .one()
        )
        frozen = {"execution_profile": profile, "profile_hash": digest(profile)}
        body = {
            "local_io_state": "running",
            "execution_instance_id": "io-budget",
            "projection": {"payload": wire, "profile_hash": digest(profile)},
        }
        conn.execute(
            text("UPDATE contract_review_inputs SET body=:body WHERE id=:id"),
            {"body": canonical(frozen), "id": job["input_id"]},
        )
        conn.execute(
            text(
                "UPDATE contract_review_jobs SET status='running',owner_boot_id=:boot,"
                "attempt_token='attempt-budget' WHERE id=:id"
            ),
            {"boot": old.mysql_runtime.boot_id, "id": call["job_id"]},
        )
        conn.execute(
            text("UPDATE contract_review_calls SET body=:body WHERE id=:id"),
            {"body": canonical(body), "id": call["id"]},
        )
        conn.execute(
            text(
                "UPDATE contract_review_runtime SET slot_call_id=:call,"
                "slot_execution_instance_id='io-budget' WHERE id=1"
            ),
            {"call": call["id"]},
        )
        for project in conn.execute(text("SELECT id,repository_path FROM projects")).mappings():
            conn.execute(
                text("UPDATE projects SET repository_path_locator=:loc WHERE id=:id"),
                {"loc": full_value_locator(project["repository_path"]), "id": project["id"]},
            )
    identity = {
        "trial_id": policy.trial_id,
        "call_id": call["id"],
        "instance_id": "io-budget",
        "job_id": call["job_id"],
        "planning_id": job["review_id"],
        "input_id": job["input_id"],
        "boot_id": old.mysql_runtime.boot_id,
        "attempt_token": "attempt-budget",
        "profile_hash": digest(profile),
    }
    grant = old.mysql_runtime.issue_dispatch_grant(call["id"], "io-budget")
    entered, release = threading.Event(), threading.Event()

    def synthetic_transport():
        with old.mysql_runtime.external_io(grant):
            ledger.reserve(identity, wire, profile)
            ledger.transport_started(identity, wire)
            entered.set()
            assert release.wait(8)
            ledger.response_identity(
                call["id"], json.dumps({"model": profile["model"]}).encode(), True
            )
            ledger.received(
                call["id"],
                {"model": profile["model"], "usage": {"input_tokens": 3, "output_tokens": 4}},
            )

    replacement = None
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(synthetic_transport)
            try:
                assert entered.wait(5)
                with old.write_connection() as conn:
                    conn.execute(
                        text("UPDATE contract_review_calls SET status='UNKNOWN' WHERE id=:id"),
                        {"id": call["id"]},
                    )
                with case.engine.connect() as killer:
                    killer.exec_driver_sql(
                        f"KILL CONNECTION {int(old.mysql_runtime.connection_id)}"
                    )
                with pytest.raises(ReviewError):
                    with old.write_connection():
                        pytest.fail("lost business writer cannot settle late usage")
                for attempt in [
                    lambda: ledger.reserve(identity, wire, profile),
                    lambda: ledger.transport_started(identity, wire),
                ]:
                    with pytest.raises(ProviderFailure) as refused:
                        attempt()
                    assert refused.value.code == "MYSQL_INSTANCE_LOST"
                replacement = Database(case.engine.url, mysql_test_registration=registration)
                replacement.start_mysql_runtime()
                release.set()
                future.result(5)
            finally:
                release.set()
        exported = ledger.export()
        assert exported["calls"][0]["settled"] == 7
        assert exported["summary"]["reserved_units"] == 0
        with replacement.read_connection() as conn:
            assert (
                conn.execute(
                    text("SELECT status FROM contract_review_calls WHERE id=:id"),
                    {"id": call["id"]},
                ).scalar_one()
                == "UNKNOWN"
            )
            assert (
                conn.execute(text("SELECT slot_call_id FROM contract_review_runtime")).scalar_one()
                == call["id"]
            )
    finally:
        release.set()
        old.close()
        if replacement is not None:
            replacement.close()


def test_real_committed_idempotent_receipt_replays_after_lost_commit_reply_new_instance(
    mysql_case, tmp_path
):
    case = mysql_case
    registration = runtime_registration(case)
    root = tmp_path / "project"
    root.mkdir()
    payload = {"name": "committed-before-reply-lost", "repository_path": str(root)}

    def application(label):
        return create_app(
            case.engine.url,
            artifact_root=tmp_path / label,
            security=ApiSecurity(api_key=KEY, allowed_repository_roots=(str(tmp_path),)),
            contract_review_profiles={},
            include_run_api=False,
            mysql_test_registration=registration,
        )

    app = application("first-artifacts")
    with TestClient(app, headers={"X-API-Key": KEY}) as client:
        kernel = app.state.database.mysql_runtime
        original = kernel._writer_engine.dialect.do_commit
        commits = []

        def committed_reply_lost(connection):
            original(connection)  # Actual MySQL COMMIT succeeds first.
            commits.append("real-commit-succeeded")
            raise kernel._writer_engine.dialect.loaded_dbapi.OperationalError(
                2013, "synthetic dropped commit reply"
            )

        from unittest.mock import patch

        with patch.object(kernel._writer_engine.dialect, "do_commit", committed_reply_lost):
            response = client.post(
                "/api/v1/projects", json=payload, headers={"Idempotency-Key": "commit-reply-lost"}
            )
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "COMMIT_UNKNOWN"
        assert response.json()["error"]["retryable"] is False
        assert commits == ["real-commit-succeeded"]
        assert kernel.lost and kernel.physical_connect_count == 1
        with case.engine.connect() as conn:
            receipt = conn.execute(
                text(
                    "SELECT status_code,response FROM contract_review_idempotency "
                    "WHERE scope='ui:project:create'"
                )
            ).one()
            stored_body = receipt.response
            assert receipt.status_code == 201
            assert conn.execute(text("SELECT count(*) FROM projects")).scalar_one() == 1
            assert (
                conn.execute(text("SELECT count(*) FROM contract_review_idempotency")).scalar_one()
                == 1
            )
    replacement = application("second-artifacts")
    with TestClient(replacement, headers={"X-API-Key": KEY}) as client:
        replay = client.post(
            "/api/v1/projects", json=payload, headers={"Idempotency-Key": "commit-reply-lost"}
        )
        assert replay.status_code == 201, replay.text
        assert replay.json() == json.loads(stored_body)
        with case.engine.connect() as conn:
            assert (
                conn.execute(
                    text(
                        "SELECT response FROM contract_review_idempotency "
                        "WHERE scope='ui:project:create'"
                    )
                ).scalar_one()
                == stored_body
            )
            assert conn.execute(text("SELECT count(*) FROM projects")).scalar_one() == 1
            assert (
                conn.execute(text("SELECT count(*) FROM contract_review_idempotency")).scalar_one()
                == 1
            )
