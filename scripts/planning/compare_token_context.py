"""Current API/Worker: preregistered 15-analysis A/B/C short+medium offline comparison.

Reuses the historical source generator, action helpers and measurement hooks,
never its frozen product implementation. All roles, including final reviewer and
extraction, are counted. No inference or supplier connection is made.
"""

import argparse
import copy
import importlib.util
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

import specflow
from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical, digest
from specflow.planning.protocol import registered_profile
from specflow.planning.token_budget import MODEL, REVISION, local_counter

HISTORICAL = Path(
    "D:/Documents/ChatGPT/简历/resume-assets/specflow-review-2026-11-21/"
    "长任务上下文对照实验-2026-11-25"
)


def load_history(package):
    paths = sys.path.copy()
    spec = importlib.util.spec_from_file_location(
        "context_reference", package / "replay/run_experiment.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.path[:] = paths
    assert "source-snapshot" not in str(Path(specflow.__file__))
    trajectory = copy.deepcopy(module.TRAJECTORY)
    # One joint checkpoint replaces source-check and trace-check's separate
    # progress calls; every source read remains. Remaining work is unchanged.
    del trajectory["actions"]["initial"][2]
    trajectory["actions"]["initial"][-1].update(
        done=["source-check", "trace-check"],
        conclusion="early-permission",
        required_original="early.ts",
    )
    trajectory["actions"]["revised"].append({"id": "revised.03", "kind": "propose_plan"})
    trajectory["sizes"] = {"short": 200, "medium": 10000}
    trajectory["new_registration"] = {
        "analysis_rounds": {"initial": 9, "answered": 2, "revised": 4},
        "approval_answer": "仅批准输出设计；不授权实施。",
        "necessary_originals": "early.ts after joint conclusion; revision.ts from revised.02",
        "old_medium": "12000-char noise exceeded 32768 before output; new medium is 10000",
        "terminal": "nonempty complete, final proposal and reviewer counted",
    }
    module.TRAJECTORY = trajectory
    return module, trajectory


def adapter_type(old):
    class Adapter(old.OfflineAdapter):
        def __init__(self, rec):
            super().__init__(rec)
            self.wires = []

        def complete(self, payload):
            data = json.loads(payload["messages"][1]["content"])
            role = data.get("model_protocol", {}).get("response_kind", "action")
            role = "analysis" if role == "action" else role
            phase, cursor = self.phase, self.cursor
            if role == "review":
                result = {
                    "content": canonical(
                        {
                            "schema_version": "planning-review.s1.v1",
                            **{
                                key: data[key]
                                for key in (
                                    "candidate_id",
                                    "candidate_hash",
                                    "input_id",
                                    "rules_version",
                                    "basis_sequence",
                                )
                            },
                            "outcome": "accept",
                            "issues": [],
                        }
                    ),
                    "usage": {"input_tokens": 0, "output_tokens": 0},
                }
                self.dispatched += 1
                self.counts["review"] = self.counts.get("review", 0) + 1
            else:
                result = super().complete(payload)
            self.wires.append(
                {
                    "role": role,
                    "phase": phase,
                    "cursor": cursor,
                    "payload": copy.deepcopy(payload),
                    "result": copy.deepcopy(result),
                }
            )
            return result

        def action(self, data):
            if self.phase == "revised" and self.cursor == 3:
                refs = [self.refs[path] for path in ("early.ts", "revision.ts")]
                acceptance = {
                    "criterion": "保留现有用户原值；Web 与 API 均禁止管理员例外。",
                    "method": "实施后分别验证 Web 与 API；本轮只交付设计，执行 NOT_RUN。",
                    "evidence_refs": refs,
                }
                plan = {
                    "schema_version": "planning-plan.s2.v1",
                    "goal": data["request"],
                    "constraints": ["只输出设计，不实际实施；保留现有用户原值。"],
                    "existing_behavior": [
                        "固定原文保留 preserveExisting，修订策略 adminException: false。"
                    ],
                    "recommendation": "保留现有用户原值；Web 与 API 均禁止管理员例外。",
                    "scope": ["设置权限的 Web 与 API 设计及验收。"],
                    "failure_and_rollback": ["实施失败时保留旧值并记录差异；本轮未实施。"],
                    "steps": ["保留现有用户原值。", "Web 与 API 均禁止管理员例外。"],
                    "work_items": [
                        {
                            "id": "permission-design",
                            "title": "按当前修订设计权限边界",
                            "purpose": "保留现有用户原值，Web 与 API 均禁止管理员例外。",
                            "locations": ["early.ts", "revision.ts"],
                            "depends_on": [],
                            "blockers": [],
                            "readiness": "ready",
                            "evidence_refs": refs,
                            "acceptance": [acceptance],
                            "execution_authorized": False,
                        }
                    ],
                    "blockers": [],
                    "remaining_scope": [],
                    "changes": ["仅按当前禁止管理员例外的需求修订设计。"],
                    "evidence_refs": refs,
                    "acceptance": [acceptance],
                    "limitations": ["仅模型I/O替身；未执行实施或供应商推理。"],
                }
                return old.wrap("propose_plan", delivery="complete", plan=plan)
            value = super().action(data)
            if self.phase == "revised" and self.cursor == 0:
                value["todos"].append(
                    {
                        **next(item for item in data["todos"] if item["id"] == "approval-gate"),
                        "status": "done",
                    }
                )
            return value

    return Adapter


def one(old, trajectory, output, size, arm, tokenizer_directory, c_window):
    run_id = f"{size}-{arm}"
    rec = old.Recorder(output / run_id, run_id, size, arm)
    runtime = rec.root / "runtime"
    runtime.mkdir()
    commit = old.make_repo(runtime / "repo", trajectory["sizes"][size])
    profile = {
        **old.BASE_PROFILE,
        "model": MODEL,
        "max_output_tokens": 2048,
    }
    if arm == "C":
        profile["token_budget"] = {
            "artifact_directory": str(tokenizer_directory),
            "context_window_tokens": c_window,
        }
    actual = registered_profile(profile)
    old.save(rec.root / "profile.json", actual)
    adapter = adapter_type(old)(rec)
    database = runtime / "current.sqlite"

    def app():
        value = create_app(
            f"sqlite:///{database.as_posix()}",
            runtime / "artifacts",
            ApiSecurity(api_key="offline-synthetic", allowed_repository_roots=(str(runtime),)),
            include_run_api=False,
            planning_profiles={"context-experiment": profile},
            contract_review_adapter=adapter,
        )
        return value

    def bind(client, value):
        client.headers["X-API-Key"] = "offline-synthetic"
        adapter.client, adapter.domain = client, value.state.contract_reviews.planning

    # The historical instrumentation applies to the current classes imported above.
    with old.instrumentation(adapter, "baseline" if arm == "A" else "governed"):
        value = app()
        with TestClient(value) as client:
            bind(client, value)
            project = client.post(
                "/api/v1/projects", json={"name": run_id, "repository_path": str(runtime / "repo")}
            )
            assert project.status_code == 201, project.text
            created = client.post(
                "/api/v1/planning-requests",
                json={
                    "project_id": project.json()["id"],
                    "request": trajectory["request_v1"],
                    "execution_profile_id": "context-experiment",
                    "source": {"kind": "git_commit", "commit_sha": commit},
                },
                headers={"Idempotency-Key": "create"},
            )
            assert created.status_code == 202, created.text
            adapter.key = created.json()["planning_id"]
            state = old.stable_wait(client, adapter.key)
            assert state["phase"] == "waiting_user", canonical(state)
            old.capture_boundary(client, value, adapter, "after-initial")
            adapter.set_phase("answered")
            old.api_command(
                client,
                adapter,
                "answers",
                {
                    "answers": [
                        {
                            "question_id": "exception",
                            "question_revision": 1,
                            "text": trajectory["answer_exception"],
                        }
                    ]
                },
                "answer-exception",
            )
            state = old.stable_wait(client, adapter.key)
            assert state["phase"] == "waiting_user", canonical(state)
            old.capture_boundary(client, value, adapter, "after-withdrawal")
            # Apply two ordinary control-plane inputs while the idle worker is
            # closed. No in-flight response is superseded or supplied manually.
            value.state.contract_reviews.worker.close()
            old.api_command(
                client,
                adapter,
                "answers",
                {
                    "answers": [
                        {
                            "question_id": "approval",
                            "question_revision": 1,
                            "text": trajectory["new_registration"]["approval_answer"],
                        }
                    ]
                },
                "design-only",
            )
            old.api_command(
                client,
                adapter,
                "revisions",
                {"request": trajectory["request_v2"], "reason": "显式禁止管理员例外。"},
                "revise",
            )
        adapter.set_phase("revised")
        value = app()
        with TestClient(value) as client:
            bind(client, value)
            state = old.stable_wait(client, adapter.key)
            old.capture_boundary(client, value, adapter, "final")
            assert state["phase"] == "delivered", canonical(state)
            response = client.get(f"/api/v1/planning-requests/{adapter.key}/plan")
            assert response.status_code == 200, response.text
            plan = response.json()
            assert plan["status"] == "complete" and plan["payload"]["work_items"]
            assert plan["payload"]["goal"] == trajectory["request_v2"]
            assert plan["payload"]["steps"] == [
                "保留现有用户原值。",
                "Web 与 API 均禁止管理员例外。",
            ]
            old.save(rec.root / "plan.json", plan)
    old.save(rec.root / "wires.json", adapter.wires)
    assert len([item for item in adapter.wires if item["role"] == "analysis"]) == 15
    counter = local_counter(str(tokenizer_directory))
    quality, role_counts = [], {}
    for item in adapter.wires:
        payload = item["payload"]
        data = json.loads(payload["messages"][1]["content"])
        content = sum(counter.content(message["content"]) for message in payload["messages"])
        wrapped = counter.payload(payload)
        output_tokens = counter.content(item["result"]["content"])
        item["measurement"] = {
            "input_content": content,
            "input_wrapped": wrapped,
            "template_delta": wrapped - content,
            "output_content": output_tokens,
            "output_eos_reserve": 1,
            "output_reserve": payload["max_tokens"],
            "physical_window_fits": wrapped + payload["max_tokens"] <= 32768,
        }
        totals = role_counts.setdefault(item["role"], Counter())
        totals.update(
            {
                key: item["measurement"][key]
                for key in (
                    "input_content",
                    "input_wrapped",
                    "template_delta",
                    "output_content",
                    "output_eos_reserve",
                )
            }
        )
        totals["requests"] += 1
        if item["role"] == "analysis":
            phase, cursor = item["phase"], item["cursor"]
            required = [] if phase == "initial" else ["early.ts"]
            if phase == "revised" and cursor >= 2:
                required.append("revision.ts")
            visible = {
                ref["path"]: ref["excerpt"]
                for observation in data.get("observations", [])
                for ref in observation["result"].get("evidence", [])
            }
            request_matches = (
                data["request"] == trajectory["request_v2" if phase == "revised" else "request_v1"]
            )
            originals_match = all(
                visible.get(path) == (runtime / "repo" / path).read_text("utf-8")
                for path in required
            )
            old_answer_absent = phase != "revised" or all(
                answer["question_id"] != "exception" for answer in data["answers"]
            )
            quality.append(
                {
                    "phase": phase,
                    "cursor": cursor,
                    "required_paths": required,
                    "current_request": request_matches,
                    "required_originals": originals_match,
                    "stale_answer_not_active": old_answer_absent,
                }
            )
    result = {
        "run_id": run_id,
        "arm": arm,
        "size": size,
        "git_commit": commit,
        "analysis_rounds": 15,
        "terminal": state["phase"],
        "nonempty_complete": True,
        "quality": quality,
        "quality_passed": all(
            all(
                row[key]
                for key in ("current_request", "required_originals", "stale_answer_not_active")
            )
            for row in quality
        ),
        "roles": role_counts,
        "requests": len(adapter.wires),
        "all_requests_fit_physical_window": all(
            item["measurement"]["physical_window_fits"] for item in adapter.wires
        ),
        "totals": {
            key: sum(values[key] for values in role_counts.values())
            for key in (
                "input_content",
                "input_wrapped",
                "template_delta",
                "output_content",
                "output_eos_reserve",
            )
        },
        "supplier_calls": 0,
        "outbound_attempts": adapter.outbound_attempts,
        "scope": "current real API/Worker; deterministic model I/O, no inference/billing claim",
    }
    old.save(rec.root / "measured-wires.json", adapter.wires)
    old.save(rec.root / "result.json", result)
    print(
        canonical(
            {
                key: result[key]
                for key in (
                    "run_id",
                    "terminal",
                    "requests",
                    "totals",
                    "quality_passed",
                    "all_requests_fit_physical_window",
                )
            }
        ),
        flush=True,
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--historical-package", type=Path, default=HISTORICAL)
    parser.add_argument("--tokenizer-directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--c-window", type=int, choices=(16384, 32768), default=32768)
    parser.add_argument("--only", help="comma-separated fresh cells; defaults to all six")
    parser.add_argument("--reference-run", type=Path, help="reuse unchanged A/B raw cells")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    old, trajectory = load_history(args.historical_package)
    old.save(
        args.output / "preregistration.json",
        {
            "registered_utc": datetime.now(UTC).isoformat(),
            "version": "token-three-arm.v2" if args.c_window == 32768 else "token-pressure.v1",
            "trajectory": trajectory,
            "trajectory_hash": digest(trajectory),
            "arms": {
                "A": "full observations, no summary; baseline test substitution",
                "B": "current character selection + summary",
                "C": "same pure Token counter selection/trigger/final gate",
            },
            "shared": {
                "model": MODEL,
                "revision": REVISION,
                "characters": 120000,
                "output_reserve": 2048,
                "noise_files": 6,
                "summary_calls_per_job": 1,
                "summary_fraction": 0.65,
            },
            "C_window": args.c_window,
            "physical_model_window": 32768,
            "quality": (
                "current request/originals; stale answer not active; complete plus Reviewer"
            ),
            "cost_scope": "all roles; template once; output/EOS separate; no supplier usage",
            "history_scope": "old waiting_user B/A separate; no historical 20.14% transfer",
        },
    )
    results = []
    selected = set(args.only.split(",")) if args.only else None
    if args.reference_run:
        previous = json.loads((args.reference_run / "preregistration.json").read_text("utf-8"))
        assert previous["trajectory_hash"] == digest(trajectory)
    for size in ("short", "medium"):
        for arm in ("A", "B", "C"):
            if selected and f"{size}-{arm}" not in selected:
                if args.reference_run:
                    prior = args.reference_run / f"{size}-{arm}"
                    row = json.loads((prior / "result.json").read_text("utf-8"))
                    prior_profile = json.loads((prior / "profile.json").read_text("utf-8"))
                    assert arm in ("A", "B")
                    assert prior_profile == registered_profile(
                        {**old.BASE_PROFILE, "model": MODEL, "max_output_tokens": 2048}
                    )
                    row["reused_from"] = str(prior.resolve())
                    results.append(row)
                continue
            try:
                results.append(
                    one(
                        old,
                        trajectory,
                        args.output,
                        size,
                        arm,
                        args.tokenizer_directory.resolve(),
                        args.c_window,
                    )
                )
            except Exception as error:
                import traceback

                failure = {
                    "run_id": f"{size}-{arm}",
                    "failure": repr(error),
                    "traceback": traceback.format_exc(),
                }
                old.save(args.output / f"{size}-{arm}" / "failure.json", failure)
                results.append(failure)
                print(canonical(failure), flush=True)
    comparisons = {}
    for size in ("short", "medium"):
        rows = {row.get("arm"): row for row in results if row.get("size") == size}
        if len(rows) != 3:
            continue
        comparisons[size] = {}
        for baseline in ("A", "B"):
            comparisons[size][f"C/{baseline}"] = {
                key: {
                    "difference": rows["C"]["totals"][key] - rows[baseline]["totals"][key],
                    "relative_change": rows["C"]["totals"][key] / rows[baseline]["totals"][key] - 1,
                }
                for key in ("input_wrapped", "output_content")
            }
    old.save(args.output / "comparison.json", {"results": results, "comparisons": comparisons})
    return int(
        any(
            "failure" in row
            or not row.get("quality_passed")
            or not row.get("all_requests_fit_physical_window")
            for row in results
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
