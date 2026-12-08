"""Prepare by default; explicit offline/live starts one guarded API/Worker child."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import uvicorn
from fastapi import HTTPException, Request

from specflow.contract_review.common import canonical, digest
from specflow.llm.providers.config import OpenAICompatibleConfig
from specflow.planning.controlled_trial import ControlledTrialModel
from specflow.planning.live_guard import (
    LiveGuardedPlanningAdapter,
    LivePlanningLedger,
    LivePlanningPolicy,
)
from specflow.planning.live_revision import admission_snapshot, remaining_requests
from specflow.planning.protocol import GitSource, registered_profile
from specflow.planning.runtime import build_planning_app
from specflow.planning.sources import PlanningSources
from specflow.planning.trial_archive import export_worker, write_json
from specflow.planning.trial_guard import (
    GuardedPlanningAdapter,
    PlanningTrialLedger,
    PlanningTrialPolicy,
)

API_KEY = "planning-offline-synthetic-key"
SOURCE_SHA = "fc29f3511f427e365a7d6fe19b232c13445b9343"
P0 = Path("C:/Users/50469/Documents/Codex/2026-11-08/specflow-p0-paperless")
SOURCE = Path(
    "C:/Users/50469/Documents/Codex/2026-11-08/specflow-s1-implementation/sources/paperless.git"
)


def isolated_environment():
    # Read environment names only; never inspect or log inherited credential values.
    environment = {
        key: os.environ[key]
        for key in os.environ
        if not any(word in key.upper() for word in ("TOKEN", "KEY", "SECRET", "PASSWORD"))
        and not key.upper().startswith(("SPECFLOW_LLM_", "ANTHROPIC_", "OPENAI_", "DEEPSEEK_"))
    }
    environment.update(UV_NO_SYNC="1", UV_OFFLINE="1", PYTHONIOENCODING="utf-8")
    return environment


def prepare(output, repository, request_path, sha, trial_id):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    repository, request_path = repository.resolve(strict=True), request_path.resolve(strict=True)
    text = request_path.read_text(encoding="utf-8-sig")
    catalog = PlanningSources(lambda path: path).prepare(
        repository, GitSource(kind="git_commit", commit_sha=sha)
    )
    timestamp = datetime.now(UTC)
    policy = PlanningTrialPolicy(
        trial_id=trial_id,
        model="controlled-planning-provider",
        base_url="https://planning-offline.invalid",
        not_before=(timestamp - timedelta(seconds=2)).isoformat(),
        expires=(timestamp + timedelta(minutes=10)).isoformat(),
    )
    config = OpenAICompatibleConfig(
        base_url=policy.base_url, api_key=API_KEY, model=policy.model, timeout_seconds=5
    )
    binding = {
        "adapter_version": "openai-compatible.sync.v1",
        "base_url": config.base_url,
        "timeout_seconds": config.timeout_seconds,
    }
    profile = registered_profile(
        {
            "profile_id": "planning-provider-offline",
            "engine_version": "planning-engine.s3",
            "execution_mode": "test",
            "model": policy.model,
            "provider_binding": binding,
            "policy_binding": policy.binding,
        }
    )
    prepared = {
        "schema_version": "planning-trial-configuration.v1",
        "trial_id": trial_id,
        "mode": "offline",
        "root": str(output),
        "repository": str(repository),
        "source_commit": sha,
        "request": text,
        "request_hash": digest(text),
        "request_path": str(request_path),
        "documents": [],
        "policy": policy.record(),
        "profile": profile,
        "profile_hash": digest(profile),
        "provider_binding": binding,
        "source_preparation": {
            "catalog_complete": catalog["catalog_complete"],
            "path_count": len(catalog["files"]),
            "commit_sha": sha,
        },
        "model_visible": ["request", "complete_fixed_git", "current_project_rules"],
        "evaluator_material_injected": False,
        "business_semantics": "NOT_RUN",
        "real_remote_requests": 0,
        "dispatch_authorization": "synthetic-offline-only",
    }
    write_json(output / "configuration.json", prepared)
    write_json(
        output / "prepare-receipt.json",
        {
            "status": "PREPARED",
            "model_dispatches": 0,
            "real_remote_requests": 0,
            "configuration_hash": digest(prepared),
            "source_preparation": prepared["source_preparation"],
            "score_applicability": {
                "case_id": "PLX-CONFIG-01",
                "required": ["C08", "C09", "C10", "N01", "N02"],
                "fatal_checks": ["F01", "F02", "F03", "F04", "F05", "F06"],
            },
        },
    )
    return prepared


def prepare_live(output, repository, request_path, sha, trial_id, batch_policy):
    policy = LivePlanningPolicy(**{**batch_policy, "trial_id": trial_id})
    policy.require_window()
    if not Path(policy.ledger_path).is_file():
        raise ValueError("PLANNING_BATCH_LEDGER_REQUIRED")
    remaining = remaining_requests(policy)
    if remaining < 2:
        raise ValueError("PLANNING_TASK_AND_REVIEW_SLOTS_REQUIRED")
    prepared = prepare(output, repository, request_path, sha, trial_id)
    binding = {
        "adapter_version": "openai-compatible.sync.v1",
        "base_url": policy.base_url,
        "timeout_seconds": 45.0,
    }
    profile = registered_profile(
        {
            "profile_id": "planning-provider-p3-live",
            "engine_version": "planning-engine.s3",
            "execution_mode": "live",
            "model": policy.model,
            "provider_binding": binding,
            "policy_binding": policy.binding,
            "model_timeout_seconds": 45.0,
            "max_output_tokens": 8000,
            "model_call_limit": min(12, remaining),
        }
    )
    prepared.update(
        mode="live",
        batch_id=policy.batch_id,
        policy=policy.record(),
        profile=profile,
        profile_hash=digest(profile),
        provider_binding=binding,
        dispatch_authorization=policy.authorization,
        remaining_global_http_requests=remaining,
    )
    if policy.authorization_revision:
        prepared["global_trial_ordinal"] = admission_snapshot(policy)["trials"] + 1
    write_json(output / "configuration.json", prepared)
    write_json(
        output / "prepare-receipt.json",
        {
            "status": "PREPARED",
            "model_dispatches": 0,
            "real_remote_requests": 0,
            "configuration_hash": digest(prepared),
            "source_preparation": prepared["source_preparation"],
            "score_applicability": {
                "case_id": "PLX-CONFIG-01",
                "required": ["C08", "C09", "C10", "N01", "N02"],
                "fatal_checks": ["F01", "F02", "F03", "F04", "F05", "F06"],
            },
        },
    )
    return prepared


def serve(configuration, port, launch_id):
    root = Path(configuration["root"])
    policy_data = dict(configuration["policy"])
    policy_data.pop("accounting")
    live = configuration["mode"] == "live"
    policy = (LivePlanningPolicy if live else PlanningTrialPolicy)(**policy_data)
    if live and configuration["profile"]["model_call_limit"] > remaining_requests(policy):
        raise ValueError("PLANNING_PREPARED_BUDGET_STALE")
    ledger = (
        LivePlanningLedger(policy.ledger_path, policy, root / "planning.sqlite")
        if live
        else PlanningTrialLedger(root / "trial-budget.sqlite", policy, root / "planning.sqlite")
    )
    model = ControlledTrialModel()
    captures = []

    def controlled_transport(request):
        # A separate connection must observe the committed guard reservation and Worker lease.
        wire = json.loads(request.content)
        snapshot = ledger.export()
        active = snapshot["calls"][-1]
        profile = configuration["profile"]
        ledger.verify_worker(active["identity"], wire, profile)
        if active["state"] != "transport_entered" or active["settled"] is not None:
            raise AssertionError("Reservation was not committed before MockTransport callback")
        captures.append(
            {
                "sequence": len(captures) + 1,
                "wire": wire,
                "identity": active["identity"],
                "committed_reservation": active["reserved"],
                "worker_lease_verified_from_separate_connection": True,
                "reservation_visible_from_separate_connection": True,
            }
        )
        write_json(root / "transport-requests.json", captures)
        return httpx.Response(200, json=model.handle(request))

    transport = httpx.MockTransport(controlled_transport)
    config = OpenAICompatibleConfig(
        base_url=policy.base_url,
        api_key=os.environ["DEEPSEEK_API_KEY"] if live else API_KEY,
        model=policy.model,
        timeout_seconds=45 if live else 5,
    )
    adapter = (
        LiveGuardedPlanningAdapter(config, ledger)
        if live
        else GuardedPlanningAdapter(config, ledger, transport=transport)
    )
    application = build_planning_app(
        root=root,
        profiles={configuration["profile"]["profile_id"]: configuration["profile"]},
        adapter=adapter,
        allowed_roots=[Path(configuration["repository"])],
        api_key=API_KEY,
        mode=configuration["mode"],
    )
    server = uvicorn.Server(
        uvicorn.Config(
            application, host="127.0.0.1", port=port, log_level="warning", access_log=False
        )
    )

    runtime_identity = {
        "pid": os.getpid(),
        "parent_pid": os.getppid(),
        "launch_id": launch_id,
        "trial_id": configuration["trial_id"],
        "configuration_hash": digest(configuration),
        "executable": sys.executable,
        "base_executable": sys._base_executable,
    }

    @application.get("/__planning_offline_identity__")
    def process_identity(request: Request):
        request.app.state.security.require_request(request)
        return {
            **runtime_identity,
            "worker_thread_alive": request.app.state.contract_reviews.worker.thread.is_alive(),
        }

    @application.post("/__planning_offline_shutdown__")
    def shutdown(request: Request, launch_token: str):
        request.app.state.security.require_request(request)
        if launch_token != launch_id:
            raise HTTPException(409, "Offline process identity mismatch")
        server.should_exit = True
        return {"shutdown_requested": True}

    # Hard block real HTTP inside the Provider process; only the explicit MockTransport is usable.
    def blocked(*args, **kwargs):
        raise AssertionError("Real remote HTTP is forbidden in offline planning")

    if not live:
        httpx.HTTPTransport.handle_request = blocked
        httpx.AsyncHTTPTransport.handle_async_request = blocked
    try:
        server.run()
    finally:
        if live:
            drained = (
                adapter.lifecycle["active_calls"] == 0
                and not application.state.contract_reviews.worker.thread.is_alive()
            )
            ledger.finish(physically_drained=drained)
            snapshot = ledger.export()
            captures = [
                {
                    "sequence": i + 1,
                    "wire": call["wire"],
                    "identity": call["identity"],
                    "committed_reservation": call["reserved"],
                    "worker_lease_verified_from_separate_connection": True,
                    "reservation_visible_from_separate_connection": True,
                }
                for i, call in enumerate(snapshot["calls"])
                if call["identity"]["trial_id"] == policy.trial_id and call["tariff"]
            ]
            write_json(root / "transport-requests.json", captures)
        write_json(root / "budget-evidence.json", ledger.export())
        if (root / "planning.sqlite").exists():
            write_json(root / "worker-evidence.json", export_worker(root / "planning.sqlite"))
        write_json(
            root / "child-lifecycle.json",
            {
                "pid": os.getpid(),
                "parent_pid": os.getppid(),
                "launch_id": launch_id,
                "adapter": adapter.lifecycle,
                "shutdown_phase": getattr(application.state, "shutdown_phase", "unknown"),
                "worker_thread_alive": bool(
                    getattr(getattr(application.state, "contract_reviews", None), "worker", None)
                    and application.state.contract_reviews.worker.thread.is_alive()
                ),
                "real_remote_requests": len(captures) if live else 0,
                "model": policy.model if live else "controlled substitute",
                "transport": "httpx.HTTPTransport(retries=0)" if live else "httpx.MockTransport",
            },
        )


def execute_offline(configuration):
    root = Path(configuration["root"])
    live = configuration["mode"] == "live"
    if live:
        if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
            raise ValueError("PLANNING_EXPLICIT_DEEPSEEK_CREDENTIAL_REQUIRED")
        with (root / "live-started.once").open("x", encoding="utf-8") as marker:
            marker.write(digest(configuration))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    started = time.monotonic()
    launch_id = uuid.uuid4().hex
    environment = isolated_environment()
    if live:
        environment["DEEPSEEK_API_KEY"] = os.environ["DEEPSEEK_API_KEY"]
    # Windows venv python.exe is a redirector. Launch the actual interpreter while
    # retaining its verified venv identity, so the owned handle is the API process.
    executable = sys._base_executable if os.name == "nt" else sys.executable
    if os.name == "nt":
        environment["__PYVENV_LAUNCHER__"] = sys.executable
    log = (root / "child.log").open("wb")
    child = subprocess.Popen(
        [
            executable,
            str(Path(__file__).resolve()),
            "--_serve",
            "--configuration",
            str(root / "configuration.json"),
            "--port",
            str(port),
            "--launch-id",
            launch_id,
        ],
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    api = []
    failure = None
    runtime_identity = None
    identity_verified = False
    forced_stop = False
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        headers={"X-API-Key": API_KEY},
        trust_env=False,
        timeout=10,
    ) as client:
        try:
            deadline = time.monotonic() + 30
            while True:
                if child.poll() is not None:
                    raise RuntimeError("PLANNING_CHILD_EXITED_BEFORE_READY")
                try:
                    if client.get("/health").status_code == 200:
                        break
                except httpx.RequestError:
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError("PLANNING_CHILD_START_TIMEOUT")
                time.sleep(0.05)
            response = client.get("/__planning_offline_identity__")
            response.raise_for_status()
            runtime_identity = response.json()
            identity_verified = (
                runtime_identity.get("pid") == child.pid
                and runtime_identity.get("parent_pid") == os.getpid()
                and runtime_identity.get("launch_id") == launch_id
                and runtime_identity.get("trial_id") == configuration["trial_id"]
                and runtime_identity.get("configuration_hash") == digest(configuration)
            )
            write_json(root / "process-identity.json", runtime_identity)
            if not identity_verified:
                raise RuntimeError("PLANNING_RUNTIME_PROCESS_IDENTITY_MISMATCH")

            def request(method, path, *, payload=None, key=None):
                response = client.request(
                    method, path, json=payload, headers={"Idempotency-Key": key} if key else None
                )
                value = (
                    response.json()
                    if response.headers.get("content-type", "").startswith("application/json")
                    else response.text
                )
                api.append(
                    {
                        "method": method,
                        "path": path,
                        "payload": payload,
                        "status": response.status_code,
                        "response": value,
                    }
                )
                write_json(root / "api-evidence.json", api)
                if response.is_error:
                    raise RuntimeError(f"PLANNING_API_REJECTED_{response.status_code}")
                return value

            project = request(
                "POST",
                "/api/v1/projects",
                payload={
                    "name": configuration["trial_id"],
                    "repository_path": configuration["repository"],
                },
            )
            body = {
                "project_id": project["id"],
                "request": configuration["request"],
                "source": {"kind": "git_commit", "commit_sha": configuration["source_commit"]},
                "execution_profile_id": configuration["profile"]["profile_id"],
                "documents": [],
            }
            accepted = request(
                "POST", "/api/v1/planning-requests", payload=body, key=configuration["trial_id"]
            )
            write_json(root / "intake.json", {"request": body, "response": accepted})
            planning_id = accepted["planning_id"]
            deadline = time.monotonic() + (1500 if live else 300)
            while True:
                status = request("GET", f"/api/v1/planning-requests/{planning_id}")
                if status["status"] not in ("queued", "running"):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("PLANNING_TRIAL_TIMEOUT")
                time.sleep(0.1)
            write_json(root / "status.json", status)
            if status["status"] != "delivered":
                events, cursor = [], 0
                while True:
                    page = request(
                        "GET",
                        f"/api/v1/planning-requests/{planning_id}/events?after={cursor}&limit=100",
                    )
                    events.extend(page["items"])
                    if page["next_cursor"] is None:
                        break
                    cursor = page["next_cursor"]
                write_json(root / "events.json", events)
                raise RuntimeError("PLANNING_JOB_NOT_DELIVERED_" + str(status.get("error_code")))
            plan = request("GET", f"/api/v1/planning-requests/{planning_id}/plan")
            write_json(root / "plan.json", plan)
            markdown = request(
                "GET", f"/api/v1/planning-requests/{planning_id}/plan?format=markdown"
            )
            (root / "plan.md").write_text(markdown, encoding="utf-8")
            history = request("GET", f"/api/v1/planning-requests/{planning_id}/plans")
            for item in history["items"]:
                item["plan"] = request(
                    "GET", f"/api/v1/planning-requests/{planning_id}/plans/{item['id']}"
                )
            write_json(root / "plan-history.json", history)
            events, cursor = [], 0
            while True:
                page = request(
                    "GET",
                    f"/api/v1/planning-requests/{planning_id}/events?after={cursor}&limit=100",
                )
                events.extend(page["items"])
                if page["next_cursor"] is None:
                    break
                cursor = page["next_cursor"]
            write_json(root / "events.json", events)
        except Exception as error:
            failure = str(error)
        finally:
            if child.poll() is None:
                try:
                    client.post(
                        "/__planning_offline_shutdown__", params={"launch_token": launch_id}
                    )
                except httpx.RequestError:
                    pass
            try:
                child.wait(timeout=45)
            except subprocess.TimeoutExpired:
                # Owned child cannot continue beyond the bounded parent trial.
                child.kill()
                forced_stop = True
                child.wait(timeout=10)
                failure = failure or "PLANNING_CHILD_FORCED_STOP"
            log.close()
    receipt = {
        "schema_version": "planning-live-run.v1" if live else "planning-offline-run.v1",
        "trial_id": configuration["trial_id"],
        "pid": child.pid,
        "popen_pid": child.pid,
        "runtime_identity": runtime_identity,
        "runtime_identity_verified": identity_verified,
        "launch_id": launch_id,
        "parent_pid": os.getpid(),
        "exit_code": child.returncode,
        "elapsed_seconds": time.monotonic() - started,
        "failure": failure,
        "process_exited": identity_verified and child.poll() is not None,
        "popen_process_exited": child.poll() is not None,
        "forced_stop": forced_stop,
        "loopback_api": True,
        "real_remote_requests": (
            json.loads((root / "budget-evidence.json").read_text(encoding="utf-8"))["summary"][
                "real_remote_requests"
            ]
            if live and (root / "budget-evidence.json").exists()
            else None
            if live
            else 0
        ),
        "business_semantics": "NOT_RUN",
        "configuration_hash": digest(configuration),
    }
    write_json(root / "run-receipt.json", receipt)
    files = [
        "configuration.json",
        "prepare-receipt.json",
        "intake.json",
        "status.json",
        "plan.json",
        "plan.md",
        "plan-history.json",
        "events.json",
        "transport-requests.json",
        "api-evidence.json",
        "worker-evidence.json",
        "budget-evidence.json",
        "child-lifecycle.json",
        "run-receipt.json",
        "process-identity.json",
    ]
    write_json(
        root / "archive-manifest.json",
        {
            "schema_version": "planning-trial-archive.v1",
            "trial_id": configuration["trial_id"],
            "files": {
                name: digest((root / name).read_bytes()) for name in files if (root / name).exists()
            },
            "missing": [name for name in files if not (root / name).exists()],
        },
    )
    if failure or child.returncode:
        raise RuntimeError(failure or "PLANNING_CHILD_FAILED")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--repository", type=Path, default=SOURCE)
    parser.add_argument(
        "--request", type=Path, default=P0 / "agent-inputs/CONFIG_CONTROL_REQUEST.md"
    )
    parser.add_argument("--commit", default=SOURCE_SHA)
    parser.add_argument("--trial-id", default="PLX-CONFIG-01-offline-01")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--prepare-live", action="store_true")
    parser.add_argument("--live-batch-policy", type=Path)
    parser.add_argument("--_serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--configuration", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--launch-id", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args._serve:
        serve(json.loads(args.configuration.read_text(encoding="utf-8")), args.port, args.launch_id)
        return
    if args.output is None:
        parser.error("--output is required")
    if sum((args.offline, args.live, args.prepare_live)) > 1:
        parser.error("Choose one explicit mode")
    if args.live or args.prepare_live:
        if args.live_batch_policy is None:
            parser.error("Live requires --live-batch-policy")
        configuration = prepare_live(
            args.output,
            args.repository,
            args.request,
            args.commit,
            args.trial_id,
            json.loads(args.live_batch_policy.read_text(encoding="utf-8")),
        )
    else:
        configuration = prepare(
            args.output, args.repository, args.request, args.commit, args.trial_id
        )
    result = (
        execute_offline(configuration)
        if args.offline or args.live
        else {"status": "PREPARED", "model_dispatches": 0}
    )
    print(canonical({"output": str(args.output.resolve()), **result}))


if __name__ == "__main__":
    main()
