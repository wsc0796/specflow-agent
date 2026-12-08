"""Explicit synthetic fault harness. Never use with a live or shared workspace."""

import argparse
import hashlib
import json
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical
from specflow.planning.dev_runtime import (
    PROFILE_ID,
    SYNTHETIC_KEY,
    ControlledGovernanceAdapter,
    controlled_app,
    prepare_fixture,
)

EVIDENCE_ROOT = Path(
    "C:/Users/50469/Documents/Codex/2026-11-11/astra-xhigh-sol-high-xhigh-16/work/web-execution"
).resolve()


def marker_write(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


class GatedSummaryAdapter(ControlledGovernanceAdapter):
    def __init__(self, workspace, scenario, restarted=False):
        super().__init__()
        self.workspace, self.scenario, self.restarted = workspace, scenario, restarted
        self.gated = False
        self.lock = threading.Lock()

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if self.restarted:
            marker_write(
                self.workspace / "UNEXPECTED-REDISPATCH.json",
                {
                    "pid": os.getpid(),
                    "input_id": data.get("input_id"),
                    "response_kind": data.get("model_protocol", {}).get("response_kind"),
                },
            )
        if data.get("model_protocol", {}).get("response_kind") == "summary":
            with self.lock:
                dispatch_file = self.workspace / "SUMMARY-DISPATCHES.json"
                dispatches = (
                    json.loads(dispatch_file.read_text(encoding="utf-8"))
                    if dispatch_file.exists()
                    else []
                )
                boundary = {
                    "pid": os.getpid(),
                    "scenario": self.scenario,
                    "input_id": data["input_id"],
                    "summary_id": data["summary_step_id"],
                    "observed_at_monotonic": time.monotonic(),
                }
                dispatches.append(boundary)
                marker_write(dispatch_file, dispatches)
                gate = not self.gated and not self.restarted
                self.gated = True
            if gate:
                marker_write(self.workspace / "SUMMARY-ENTERED.json", boundary)
                print("CONTROLLED_SUMMARY_ENTERED " + json.dumps(boundary), flush=True)
                deadline = time.monotonic() + 90
                wait_event = threading.Event()
                while not (self.workspace / "RELEASE-SUMMARY").exists():
                    if time.monotonic() >= deadline:
                        raise RuntimeError("CONTROLLED_SUMMARY_GATE_EXPIRED")
                    wait_event.wait(0.05)
                print("CONTROLLED_SUMMARY_RELEASE " + json.dumps(boundary), flush=True)
        return super().complete(payload)


class BudgetSummaryAdapter(ControlledGovernanceAdapter):
    """Spend the registered test grant through actual valid model responses."""

    def __init__(self, workspace):
        super().__init__()
        self.workspace, self.dispatches = workspace, []

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        kind = data.get("model_protocol", {}).get("response_kind")
        ordinal = len(self.dispatches) + 1
        self.dispatches.append(
            {
                "pid": os.getpid(),
                "ordinal": ordinal,
                "input_id": data["input_id"],
                "response_kind": kind,
            }
        )
        marker_write(self.workspace / "BUDGET-DISPATCHES.json", self.dispatches)
        result = super().complete(payload)
        if kind in ("summary", "review", "extraction", "improvement"):
            return result
        paths = {
            ref["path"]
            for observation in data["observations"]
            for ref in observation["result"].get("evidence", [])
        }
        paths.update(ref["path"] for ref in data.get("summary_context", {}).get("source_refs", []))
        if not {"docs/guide.md", "settings.ts"} <= paths:
            return result
        if ordinal in (35, 36):
            value = self.wrap(
                "read_tool",
                arguments={
                    "tool": "read_file",
                    "path": "docs/guide.md" if ordinal == 35 else "settings.ts",
                    "start_line": 2,
                    "end_line": 2,
                },
            )
        else:
            value = self.wrap(
                "record_progress",
                conclusions=[
                    {
                        "id": f"controlled-budget-progress-{ordinal}",
                        "statement": (
                            f"受控预算实验记录{ordinal}；业务判断未完成，未授权执行或扩大范围。"
                        ),
                        "evidence_refs": [data["input_id"]],
                    }
                ],
            )
        return {**result, "content": canonical(value)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument(
        "--scenario",
        choices=(
            "unknown_after_apply",
            "revoke_during_execution",
            "read_only",
            "summary_timeout",
            "summary_late_input",
            "summary_hardkill",
            "summary_cancel",
            "summary_budget",
        ),
        required=True,
    )
    parser.add_argument("--embedding-directory", type=Path, required=True)
    parser.add_argument("--web-directory", type=Path, required=True)
    parser.add_argument("--restart-existing", action="store_true")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    if workspace.parent != EVIDENCE_ROOT or not workspace.name.startswith("fault-controlled-"):
        raise RuntimeError("Refusing a workspace outside the explicitly owned fault fixture root")
    prior = workspace / "HARNESS-STARTED.json"
    if args.restart_existing:
        if args.scenario != "summary_hardkill" or not prior.exists():
            raise RuntimeError("Only an explicitly owned summary hardkill fixture may restart")
        if json.loads(prior.read_text(encoding="utf-8"))["scenario"] != args.scenario:
            raise RuntimeError("Restart scenario identity differs")
        if (workspace / "STOP-HARNESS").exists():
            raise RuntimeError("The fixture already finished; do not reset or reuse it")
    elif prior.exists():
        raise RuntimeError("Use a new fixture directory; never reset a previous UNKNOWN database")
    repository, commit = prepare_fixture(workspace)
    summary_scenario = args.scenario.startswith("summary_")
    profile_id = "controlled-summary-recovery" if summary_scenario else PROFILE_ID
    model_timeout = 45.0 if args.scenario == "summary_hardkill" else 3.0
    if args.scenario == "read_only" or summary_scenario:
        app = create_app(
            f"sqlite:///{(workspace / 'local.sqlite3').as_posix()}",
            workspace / "artifacts",
            ApiSecurity(api_key=SYNTHETIC_KEY, allowed_repository_roots=(str(workspace),)),
            include_run_api=False,
            planning_profiles={
                profile_id: {
                    "profile_id": profile_id,
                    "engine_version": "planning-engine.s3",
                    "governance_version": "planning-governance.v1",
                    **({"model_call_limit": 12} if args.scenario == "summary_budget" else {}),
                    **(
                        {
                            "model_timeout_seconds": model_timeout,
                            "governance": {"summary_trigger_fraction": 0.1},
                        }
                        if summary_scenario
                        else {}
                    ),
                }
            },
            planning_read_only=args.scenario == "read_only",
            contract_review_adapter=(
                BudgetSummaryAdapter(workspace)
                if args.scenario == "summary_budget"
                else GatedSummaryAdapter(workspace, args.scenario, args.restart_existing)
                if summary_scenario
                else ControlledGovernanceAdapter()
            ),
            planning_embedding_directory=args.embedding_directory,
            web_directory=args.web_directory,
        )
    else:
        app = controlled_app(
            workspace,
            embedding_directory=args.embedding_directory,
            web_directory=args.web_directory,
        )

    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original_lifespan(application):
            if args.scenario in ("unknown_after_apply", "revoke_during_execution"):
                changes = application.state.changes
                finish = changes.finish_operation
                injected = False

                def finish_operation(context, operation_id, result):
                    nonlocal injected
                    with changes.store.read() as connection:
                        row = changes.store.row(
                            connection,
                            "SELECT body FROM change_operations WHERE id=:id",
                            id=operation_id,
                        )
                    operation = json.loads(row["body"])
                    if operation["kind"] != "apply" or injected:
                        return finish(context, operation_id, result)
                    injected = True
                    fact = {
                        "scenario": args.scenario,
                        "pid": os.getpid(),
                        "execution_id": context["execution_id"],
                        "operation_id": operation_id,
                        "kind": operation["kind"],
                        "target": operation["target"],
                        "actual_apply_returned": result,
                        "injected_at_monotonic": time.monotonic(),
                    }
                    if args.scenario == "unknown_after_apply":
                        fact["injection_point"] = (
                            "actual apply_edit returned, "
                            "before original finish_operation persistence"
                        )
                        (workspace / "INJECTION.json").write_text(
                            json.dumps(fact), encoding="utf-8"
                        )
                        print("CONTROLLED_INJECTION " + json.dumps(fact), flush=True)
                        raise RuntimeError("CONTROLLED_PERSISTENCE_FAILURE_AFTER_ACTUAL_APPLY")
                    result_value = finish(context, operation_id, result)
                    fact["injection_point"] = (
                        "actual apply and original persistence completed, "
                        "before next authorize boundary"
                    )
                    (workspace / "INJECTION.json").write_text(json.dumps(fact), encoding="utf-8")
                    print("CONTROLLED_EXECUTION_HOLD " + json.dumps(fact), flush=True)
                    deadline = time.monotonic() + 30
                    wait_event = threading.Event()
                    while not (workspace / "RELEASE-HOLD").exists():
                        if time.monotonic() >= deadline:
                            raise RuntimeError("CONTROLLED_EXECUTION_HOLD_EXPIRED")
                        wait_event.wait(0.05)
                    print(
                        "CONTROLLED_EXECUTION_RELEASE "
                        + json.dumps({"execution_id": context["execution_id"]}),
                        flush=True,
                    )
                    return result_value

                changes.finish_operation = finish_operation
            try:
                yield
            finally:
                (workspace / "RELEASE-HOLD").touch()
                (workspace / "RELEASE-SUMMARY").touch()

    app.router.lifespan_context = lifespan
    metadata = {
        "kind": "specflow-web-fault-harness.v1",
        "scenario": args.scenario,
        "pid": os.getpid(),
        "workspace": str(workspace),
        "repository": str(repository),
        "commit": commit,
        "port": 8001,
        "product_state_and_reconcile": "unmodified",
        "provider": "synthetic controlled adapter only",
        "profile_id": profile_id,
        "model_timeout_seconds": model_timeout if summary_scenario else None,
        "restarted": args.restart_existing,
        "budget_experiment": "registered attempt cap12; real host cumulative test grant36"
        if args.scenario == "summary_budget"
        else None,
    }
    source_root = Path(__import__("specflow.app_factory", fromlist=["__file__"]).__file__).parent
    names = (
        "app_factory.py",
        "contract_review/worker.py",
        "contract_review/shared_ledger.py",
        "contract_review/dynamic_ledger.py",
        "contract_review/execution.py",
        "planning/api.py",
        "planning/summaries.py",
        "planning/acceptance.py",
        "planning/workflow.py",
        "planning/knowledge.py",
        "planning/inputs.py",
        "planning/governance.py",
        "planning/governance_protocol.py",
        "planning/protocol.py",
        "planning/service.py",
        "planning/selection.py",
    )
    metadata["product_source"] = [
        {
            "path": str(source_root / name),
            "sha256": hashlib.sha256((source_root / name).read_bytes()).hexdigest(),
        }
        for name in names
    ]
    metadata["harness_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    marker_write(workspace / "HARNESS-CURRENT.json", metadata)
    marker_write(
        workspace
        / (
            f"HARNESS-RESTART-{time.time_ns()}.json"
            if args.restart_existing
            else "HARNESS-STARTED.json"
        ),
        metadata,
    )
    print("CONTROLLED_FAULT_HARNESS " + json.dumps(metadata), flush=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8001, access_log=False))

    def stop_on_owned_marker():
        wait_event = threading.Event()
        while not (workspace / "STOP-HARNESS").exists():
            wait_event.wait(0.1)
        print("CONTROLLED_STOP_REQUESTED", flush=True)
        server.should_exit = True

    threading.Thread(target=stop_on_owned_marker, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
