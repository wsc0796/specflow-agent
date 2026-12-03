"""Owned child process crashes followed by real application startup recovery."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient
from test_s1 import fixed_git as fixed_git
from test_s2 import PROFILE as BASE_PROFILE
from test_s2 import app_client as app_client
from test_s2 import wait
from test_s3 import s3_create
from test_semantic_summary import SummaryAdapter
from test_summary_recovery import PROFILE as SUMMARY_PROFILE
from test_worker_materialization_recovery import (
    MaterializationSetupAdapter,
    NoModel,
    wait_setup_idle,
)

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.knowledge import Knowledge


def application(path, adapter, profile):
    return create_app(
        f"sqlite:///{Path(path).as_posix()}",
        Path(path).parent / "artifacts",
        ApiSecurity(api_key="s2-key", allowed_repository_roots=(str(Path(path).parent),)),
        include_run_api=False,
        planning_profiles={"s2-test": {**BASE_PROFILE, **profile}},
        contract_review_adapter=adapter,
    )


def marker_write(path, value):
    temporary = Path(str(path) + ".tmp")
    temporary.write_text(canonical(value), encoding="utf-8")
    temporary.replace(path)


def child(config_path):
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    if config["mode"] == "materialization":

        def barrier(self, conn, row):
            assert row["id"] == config["expected_postprocessing_id"]
            marker_write(config["marker"], {"pid": os.getpid(), "postprocessing_id": row["id"]})
            threading.Event().wait(60)
            raise AssertionError("Owned crash child was not terminated")

        Knowledge.materialize_in_tx = barrier
        adapter = NoModel()
    else:

        class BlockSummary(SummaryAdapter):
            def complete(self, payload):
                data = json.loads(payload["messages"][1]["content"])
                if data.get("model_protocol", {}).get("response_kind") == "summary":
                    marker_write(
                        config["marker"],
                        {
                            "pid": os.getpid(),
                            "summary_id": data["summary_step_id"],
                            "input_id": data["input_id"],
                        },
                    )
                    threading.Event().wait(60)
                    raise AssertionError("Owned crash child was not terminated")
                return super().complete(payload)

        adapter = BlockSummary()
    app = application(config["database"], adapter, config["profile"])
    with TestClient(app) as client:
        client.headers["X-API-Key"] = "s2-key"
        if config["mode"] == "summary":
            project = client.post(
                "/api/v1/projects", json={"name": "crash", "repository_path": config["repository"]}
            ).json()
            result = client.post(
                "/api/v1/planning-requests",
                json={
                    "project_id": project["id"],
                    "request": "调查并保留政策问题。",
                    "execution_profile_id": "s2-test",
                    "source": {"kind": "git_commit", "commit_sha": config["commit"]},
                },
                headers={"Idempotency-Key": "crash"},
            )
            assert result.status_code == 202, result.text
        threading.Event().wait(60)


def crash_owned_application(tmp_path, config):
    config_path, marker = tmp_path / "child-config.json", tmp_path / "barrier.json"
    config["marker"] = str(marker)
    config_path.write_text(canonical(config), encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(str(Path(value).resolve()) for value in sys.path if value)
    with (
        (tmp_path / "child.stdout").open("wb") as stdout,
        (tmp_path / "child.stderr").open("wb") as stderr,
    ):
        process = subprocess.Popen(
            [
                sys._base_executable if os.name == "nt" else sys.executable,
                str(Path(__file__).resolve()),
                "--child",
                str(config_path),
            ],
            stdout=stdout,
            stderr=stderr,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            # The summary boundary follows two real tool calls and three
            # analysis calls. This harness window uses their registered caps;
            # it never changes the product's per-call or attempt deadlines.
            watch_seconds = 15
            if config["mode"] == "summary":
                watch_seconds += 2 * config["profile"].get("tool_timeout_seconds", 30)
                watch_seconds += 3 * config["profile"].get("model_timeout_seconds", 5)
            deadline = time.monotonic() + watch_seconds
            while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert marker.exists(), (tmp_path / "child.stderr").read_text(
                encoding="utf-8", errors="replace"
            )
            boundary = json.loads(marker.read_text(encoding="utf-8"))
            assert boundary["pid"] == process.pid
            process.kill()
            boundary["exit_code"] = process.wait(timeout=10)
            assert boundary["exit_code"] != 0
            marker_write(tmp_path / "crash-observation.json", boundary)
            return boundary
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


def test_hardkilled_real_worker_materializes_once_on_application_restart(
    app_client, fixed_git, tmp_path
):
    profile = {"engine_version": "planning-engine.s3", "governance_version": GOVERNANCE_VERSION}
    with app_client(MaterializationSetupAdapter(), **profile) as (client, app):
        accepted, body = s3_create(client, fixed_git)
        plan = wait(client, accepted["planning_id"], ("delivered",))["current_plan_id"]
        base = app.state.contract_reviews
        wait_setup_idle(client, base, accepted["planning_id"])
        base.worker.close()
        with base.store.transaction() as conn:
            targets = conn.exec_driver_sql("SELECT id,status FROM planning_postprocessing").all()
            assert len(targets) == 1 and targets[0][1] == "completed"
            target_id = targets[0][0]
            conn.exec_driver_sql("DELETE FROM project_knowledge_entries")
            conn.exec_driver_sql(
                "UPDATE planning_postprocessing SET status='processing' WHERE id=?", (target_id,)
            )
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM project_knowledge_entries").scalar_one()
                == 0
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT status FROM planning_postprocessing WHERE id=?", (target_id,)
                ).scalar_one()
                == "processing"
            )
            assert all(
                value is None
                for value in conn.exec_driver_sql(
                    "SELECT slot_call_id,slot_execution_instance_id,slot_discovery_call_id "
                    "FROM contract_review_runtime WHERE id=1"
                ).one()
            )
            calls_before = conn.exec_driver_sql(
                "SELECT count(*) FROM contract_review_calls"
            ).scalar_one()
    path = tmp_path / "s2.sqlite"
    boundary = crash_owned_application(
        tmp_path,
        {
            "mode": "materialization",
            "database": str(path),
            "profile": profile,
            "expected_postprocessing_id": target_id,
        },
    )
    assert boundary["postprocessing_id"] == target_id
    adapter = NoModel()
    with TestClient(application(path, adapter, profile)) as client:
        client.headers["X-API-Key"] = "s2-key"
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            result = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"]
            if result:
                break
            time.sleep(0.02)
        assert len(result) == 1
        assert (
            client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()[
                "plan_id"
            ]
            == plan
        )
        with client.app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT status FROM planning_postprocessing").scalar_one()
                == "completed"
            )
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_calls").scalar_one()
                == calls_before
            )
        assert adapter.calls == 0


def test_hardkilled_summary_projects_parent_step_call_and_preserves_remote_unknown(
    fixed_git, tmp_path
):
    profile = {**SUMMARY_PROFILE, "model_timeout_seconds": 5.0}
    path = tmp_path / "summary-crash.sqlite"
    boundary = crash_owned_application(
        tmp_path,
        {
            "mode": "summary",
            "database": str(path),
            "profile": profile,
            "repository": str(fixed_git[0]),
            "commit": fixed_git[1],
        },
    )
    adapter = NoModel()
    app = application(path, adapter, profile)
    with TestClient(app) as client:
        client.headers["X-API-Key"] = "s2-key"
        with app.state.contract_reviews.store.read() as conn:
            review_id = conn.exec_driver_sql(
                "SELECT review_id FROM planning_governance_records WHERE id=?",
                (boundary["summary_id"],),
            ).scalar_one()
            model_calls = json.loads(
                conn.exec_driver_sql(
                    "SELECT body FROM contract_review_budget_accounts WHERE review_id=?",
                    (review_id,),
                ).scalar_one()
            )["model_calls"]
        summary = client.get(
            f"/api/v1/planning-requests/{review_id}/summaries/{boundary['summary_id']}"
        ).json()
        assert summary["status"] == "interrupted", summary
        assert summary["local_execution_status"] == "interrupted"
        assert summary["parent_job_status"] == "interrupted"
        assert summary["call_id"] and summary["step_id"]
        assert summary["call_status"] == "UNKNOWN" and summary["call_remote_outcome"] == "unknown"
        task = client.get(f"/api/v1/planning-requests/{review_id}").json()
        assert task["budget"]["model_calls"] == model_calls == 3
        assert task["budget"]["token_ledger"]["output_tokens"]["unknown_calls"] == 1
        assert adapter.calls == 0
        marker_write(
            tmp_path / "restarted-summary.json", {"summary": summary, "budget": task["budget"]}
        )


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--child":
    child(sys.argv[2])
