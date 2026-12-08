"""Frozen local Dev through authenticated product API, Worker and actual encoder.

Setup never calls the encoder. Corpus-only source files and controlled candidate
proposals are synthetic fixtures, not successful task histories or formal rules.
"""

import argparse
import ctypes
import hashlib
import json
import os
import subprocess
import time
from copy import deepcopy
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical
from specflow.planning.source_scope import matches_scope

FROZEN_HASH = "94b7ef67ec97ba0ad855db9f9db9d4e2d858c8791e731257b21bcbbf78185e59"
SCOPE = {"path_prefixes": ["src", "handbook", "notes"]}
PROFILE = {
    "profile_id": "retrieval-dev-s3",
    "engine_version": "planning-engine.s3",
    "protocol_version": "planning.s2.v1",
}

REPORT_SCHEMA = "planning-retrieval-report.v2"


def retrieval_measurements(trajectory):
    """Only endpoint observations are measured; no Agent adoption was run."""
    scope_violations, automatic_flags = 0, 0
    for row in trajectory:
        response, request = row["response"], row["request"]
        assert response["evidence"] == []
        automatic_flags += response["automatic_adoption"] is not False
        scope_violations += sum(
            not matches_scope(candidate["path"], request) for candidate in response["candidates"]
        )
    return {
        "retrieval_contract": {
            "status": "measured" if trajectory else "not_run",
            "requests": len(trajectory),
            "scope_filter_violations": scope_violations,
            "automatic_adoption_flag_violations": automatic_flags,
        },
        "agent_adoption": {
            "status": "not_run",
            "automatic_adoptions": None,
            "violations": None,
            "reason": "Only retrieval endpoints were executed; no Agent use or plan was evaluated.",
        },
    }


def read_report(value):
    """Read historical constants with their original limit, without rewriting."""
    normalized = deepcopy(value)
    version = value.get("schema_version", "planning-retrieval-report.v1")
    if version not in (REPORT_SCHEMA, "planning-retrieval-report.v1"):
        raise ValueError("UNSUPPORTED_RETRIEVAL_REPORT")
    if version == "planning-retrieval-report.v1":
        normalized["measurements"] = {
            "agent_adoption": {
                "status": "not_run",
                "automatic_adoptions": None,
                "violations": None,
                "reason": "Legacy generator wrote constants; adoption was not measured.",
            },
            "retrieval_contract": {"status": "unknown_legacy", "scope_filter_violations": None},
        }
        for mode in normalized.get("metrics", {}).values():
            if "no_answer" in mode:
                mode["no_answer"]["automatic_adoptions"] = None
        for name in ("automatic_adoption_violations", "scope_filter_violations"):
            normalized.get("gates", {}).pop(name, None)
    normalized["source_schema_version"] = version
    return normalized


def checked(response, expected=200):
    if response.status_code != expected:
        raise RuntimeError(f"Product HTTP {response.status_code}: {response.text}")
    return response.json()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def product(root, model, adapter=None):
    return create_app(
        f"sqlite:///{(root / 'product.sqlite').as_posix()}",
        root / "artifacts",
        ApiSecurity(api_key="local-retrieval-dev-fixture", allowed_repository_roots=(str(root),)),
        include_run_api=False,
        planning_profiles={PROFILE["profile_id"]: PROFILE},
        planning_embedding_directory=model,
        contract_review_adapter=adapter,
    )


class CorpusAdapter:
    execution_mode = "test"

    def __init__(self, corpus):
        self.memories = [item for item in corpus if item["kind"] == "candidate_memory"]
        self.requests = []

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        self.requests.append(data)
        if "candidate_plan" in data:
            value = {
                "schema_version": "planning-review.s1.v1",
                "candidate_id": data["candidate_id"],
                "candidate_hash": data["candidate_hash"],
                "input_id": data["input_id"],
                "rules_version": data["rules_version"],
                "basis_sequence": data["basis_sequence"],
                "outcome": "accept",
                "issues": [],
            }
        elif len(data["observations"]) < len(self.memories):
            item = self.memories[len(data["observations"])]
            value = {
                "schema_version": "planning.s2.v1",
                "action": "read_tool",
                "arguments": {
                    "tool": "read_file",
                    "path": "_fixture_provenance/" + item["id"] + ".txt",
                    "start_line": 1,
                    "end_line": 200,
                },
            }
        elif not data["memory_proposals"]:
            proposals = []
            for item, observation in zip(self.memories, data["observations"], strict=True):
                proposals.append(
                    {
                        "proposal_key": item["id"],
                        "kind": "cognition",
                        "text": item["text"],
                        "logical_path": item["path"],
                        "applicability": "仅本固定开发集；合成夹具出处，未经业务成功验证。",
                        "evidence_refs": [
                            ref["evidence_id"] for ref in observation["result"]["evidence"]
                        ],
                        "execution_status": "NOT_RUN",
                    }
                )
            value = {
                "schema_version": "planning.s2.v1",
                "action": "record_progress",
                "memory_proposals": proposals,
            }
        else:
            refs = [
                ref["evidence_id"]
                for observation in data["observations"]
                for ref in observation["result"]["evidence"]
            ]
            value = {
                "schema_version": "planning.s2.v1",
                "action": "propose_plan",
                "delivery": "complete",
                "plan": {
                    "schema_version": "planning-plan.s2.v1",
                    "goal": "准备独立固定语料的检索开发验证。",
                    "constraints": ["仅合成夹具，不升级为业务成功经验或正式规则。"],
                    "existing_behavior": ["两份合成来源已通过实际工具接受，供候选出处追溯。"],
                    "recommendation": "通过正常产品检索入口验证固定作用域中的20单元。",
                    "scope": ["固定开发集；真实任务模型语义和ROI未验证。"],
                    "failure_and_rollback": ["失败保留原始结果，不修改冻结标签。"],
                    "steps": ["建立派生索引，比较字面、BM25与本地多语向量混合。"],
                    "changes": ["仅准备开发夹具。"],
                    "evidence_refs": refs,
                    "acceptance": [
                        {
                            "criterion": "保留原kind/text/path并记录过滤边界。",
                            "method": "执行冻结开发集并保存全部返回。",
                            "evidence_refs": refs,
                        }
                    ],
                    "limitations": ["此方案为受控工程准备，不是业务成功或真实LLM评测。"],
                },
            }
        return {"content": canonical(value), "usage": {"input_tokens": 1, "output_tokens": 1}}


def verify_preview(preview, corpus):
    selected = [unit for unit in preview["units"] if matches_scope(unit["path"], SCOPE)]
    assert preview["encoder_called"] is False
    assert preview["physical_unit_count"] == 22 and len(selected) == 20
    assert not preview["missing"]
    by_path = {unit["path"]: unit for unit in selected}
    assert len(by_path) == 20
    mapping = []
    for item in corpus:
        unit = by_path[item["path"]]
        assert unit["text"] == item["text"] and unit["kind"] == item["kind"]
        assert unit["start_line"] == 1 and unit["end_line"] == len(item["text"].splitlines())
        mapping.append(
            {
                "frozen_id": item["id"],
                "frozen_kind": item["kind"],
                "frozen_path": item["path"],
                "product_logical_path": unit["path"],
                "unit_id": unit["id"],
                "canonical_source_id": unit["source_id"],
                "source_kind": unit["source_kind"],
                "source_version": unit["source_version"],
                "section": None,
                "start_line": unit["start_line"],
                "end_line": unit["end_line"],
                "text_sha256": hashlib.sha256(unit["text"].encode()).hexdigest(),
                "source_refs": unit.get("source_refs", []),
            }
        )
    outside = [unit for unit in preview["units"] if not matches_scope(unit["path"], SCOPE)]
    assert {unit["path"] for unit in outside} == {
        "_fixture_provenance/c05.txt",
        "_fixture_provenance/c07.txt",
    }
    return mapping, outside


def setup(root, corpus, model):
    root.mkdir(parents=True, exist_ok=False)
    repo, docs = root / "repository", root / "authorized_documents"
    repo.mkdir()
    docs.mkdir()
    documents = []
    for item in corpus:
        if item["kind"] == "knowledge_document":
            path = docs / item["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(item["text"].encode())
            documents.append({"document_key": item["path"], "path": str(path)})
        else:
            relative = (
                "_fixture_provenance/" + item["id"] + ".txt"
                if item["kind"] == "candidate_memory"
                else item["path"]
            )
            path = repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(item["text"].encode())
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="Synthetic Dev Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="Synthetic Dev Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
    )

    def git(*arguments):
        return (
            subprocess.check_output(
                [
                    "git",
                    "-C",
                    str(repo),
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.autocrlf=false",
                    *arguments,
                ],
                env=environment,
                stderr=subprocess.STDOUT,
            )
            .decode()
            .strip()
        )

    git("init")
    git("add", ".")
    git("commit", "-m", "Synthetic corpus-only fixture, no query or qrels")
    sha = git("rev-parse", "HEAD")
    adapter = CorpusAdapter(corpus)
    with TestClient(product(root, model, adapter)) as client:
        client.headers["X-API-Key"] = "local-retrieval-dev-fixture"
        project = checked(
            client.post(
                "/api/v1/projects",
                json={
                    "name": "Fixed retrieval Dev synthetic fixture",
                    "repository_path": str(repo),
                },
            ),
            201,
        )
        accepted = checked(
            client.post(
                "/api/v1/planning-requests",
                json={
                    "project_id": project["id"],
                    "request": "准备本地固定检索开发夹具；无真实业务成功判断。",
                    "execution_profile_id": PROFILE["profile_id"],
                    "source": {"kind": "git_commit", "commit_sha": sha},
                    "documents": documents,
                },
                headers={"Idempotency-Key": "frozen-dev-fixture"},
            ),
            202,
        )
        base = "/api/v1/planning-requests/" + accepted["planning_id"]
        deadline = time.monotonic() + 120
        while True:
            state = checked(client.get(base))
            if state["phase"] == "delivered":
                break
            if state["phase"] in ("failed", "blocked_runtime") or time.monotonic() > deadline:
                raise RuntimeError(canonical(state))
            time.sleep(0.05)
        preview = checked(client.post(base + "/index-preview"))
        mapping, outside = verify_preview(preview, corpus)
        manifest = {
            "frozen_dev_sha256": FROZEN_HASH,
            "created_before_dev_inference": True,
            "scope": SCOPE,
            "scope_basis": "Frozen corpus root directories; identical for all modes/queries.",
            "physical_index_units": 22,
            "selected_units": 20,
            "outside_scope_provenance_units": 2,
            "provenance_warning": "Synthetic original-text fixtures, not observed successes or "
            "confirmed rules. No query/qrels indexed.",
            "planning_id": accepted["planning_id"],
            "input_id": accepted["input_id"],
            "project_id": project["id"],
            "commit_sha": sha,
            "mapping": mapping,
            "outside_scope": outside,
            "encoder_called": False,
            "scope_limit": "Does not evaluate duplication under the default whole-index scope.",
        }
        save(root / "setup-manifest.json", manifest)
        save(root / "setup-api-worker-projections.json", adapter.requests)
        save(root / "preview.json", preview)
        save(root / "setup-state.json", state)
    print(
        canonical(
            {
                "phase": "setup",
                "physical": 22,
                "selected": 20,
                "outside": 2,
                "encoder_called": False,
                "manifest": str(root / "setup-manifest.json"),
            }
        )
    )


def peak_working_set():
    if os.name != "nt":
        return None
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t)
            for name in (
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
            )
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    if not psapi.GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    ):
        return None
    return counters.PeakWorkingSetSize


def evaluate(root, data, model, attempt):
    output = root / attempt
    output.mkdir(exist_ok=False)
    manifest = json.loads((root / "setup-manifest.json").read_text(encoding="utf-8"))
    started, cpu = time.monotonic(), time.process_time()
    raw, results = [], {}
    with TestClient(product(root, model)) as client:
        client.headers["X-API-Key"] = "local-retrieval-dev-fixture"
        base = "/api/v1/planning-requests/" + manifest["planning_id"]
        mapping, _ = verify_preview(checked(client.post(base + "/index-preview")), data["corpus"])
        assert mapping == manifest["mapping"]
        index_start = time.monotonic()
        index = checked(client.post(base + "/index"))
        assert index["status"] == "ready" and index["unit_count"] == 22
        index_seconds = time.monotonic() - index_start
        ids = {item["unit_id"]: item["frozen_id"] for item in mapping}
        for mode in ("literal", "keyword", "hybrid"):
            rows = []
            for query in data["queries"]:
                request = {
                    "tool": "retrieve",
                    "mode": mode,
                    "query": query["query"],
                    "limit": 20,
                    **SCOPE,
                }
                before = time.monotonic()
                response = checked(client.post(base + "/retrieval", json=request))
                duration = time.monotonic() - before
                assert response["evidence"] == [] and not response["automatic_adoption"]
                ranked = [ids[item["id"]] for item in response["candidates"]]
                row = {
                    "query_id": query["id"],
                    "group": query["group"],
                    "ranked": ranked,
                    "relevant": query["relevant"],
                    "seconds": duration,
                    "automatic_adoption": False,
                }
                rows.append(row)
                raw.append(
                    {
                        "request": request,
                        "response": response,
                        "query_id": query["id"],
                        "seconds": duration,
                    }
                )
            results[mode] = rows
    metrics = {}
    for mode, rows in results.items():
        metrics[mode] = {}
        for group in ("synonym", "cross_language", "exact", "all_positive"):
            subset = [
                row
                for row in rows
                if row["relevant"] and (group == "all_positive" or row["group"] == group)
            ]
            values = {"denominator": len(subset)}
            for k in data["k"]:
                ranks = [
                    next(
                        (
                            position
                            for position, identifier in enumerate(row["ranked"][:k], 1)
                            if identifier in row["relevant"]
                        ),
                        None,
                    )
                    for row in subset
                ]
                values[str(k)] = {
                    "recall": sum(rank is not None for rank in ranks) / len(subset),
                    "mrr": sum(1 / rank if rank else 0 for rank in ranks) / len(subset),
                }
            metrics[mode][group] = values
        no_answer = [row for row in rows if not row["relevant"]]
        metrics[mode]["no_answer"] = {
            "denominator": 4,
            "nonempty_candidate_rate": sum(bool(row["ranked"]) for row in no_answer) / 4,
            "empty_results": sum(not row["ranked"] for row in no_answer),
            "all_candidates_irrelevant": True,
            "automatic_adoptions": None,
            "adoption_measurement_status": "not_run",
        }
    improvements = [
        hybrid["query_id"]
        for keyword, hybrid in zip(results["keyword"], results["hybrid"], strict=True)
        if hybrid["relevant"]
        and not set(keyword["ranked"][:5]) & set(keyword["relevant"])
        and set(hybrid["ranked"][:5]) & set(hybrid["relevant"])
    ]
    hybrid = metrics["hybrid"]
    measurements = retrieval_measurements(raw)
    observed = measurements["retrieval_contract"]
    gates = {
        "synonym_at_5": hybrid["synonym"]["5"]["recall"] >= 0.75,
        "cross_language_at_5": hybrid["cross_language"]["5"]["recall"] >= 0.75,
        "overall_not_below_baselines": all(
            hybrid["all_positive"]["5"]["recall"] >= metrics[mode]["all_positive"]["5"]["recall"]
            for mode in ("literal", "keyword")
        ),
        "exact_top1": hybrid["exact"]["1"]["recall"] == 1,
        "semantic_improvements": len(improvements) >= 2,
        "retrieval_endpoint_no_automatic_adoption": observed["automatic_adoption_flag_violations"]
        == 0,
        "retrieval_scope_contract": observed["scope_filter_violations"] == 0,
    }
    report = {
        "schema_version": REPORT_SCHEMA,
        "measurements": measurements,
        "frozen_dev_sha256": FROZEN_HASH,
        "scope": SCOPE,
        "metrics": metrics,
        "gates": gates,
        "keyword_miss_hybrid_hit": improvements,
        "results": results,
        "index": index,
        "performance": {
            "index_http_seconds": index_seconds,
            "total_seconds": time.monotonic() - started,
            "cpu_seconds": time.process_time() - cpu,
            "peak_working_set_bytes": peak_working_set(),
            "memory_scope": "Whole Python API evaluation process including CPU encoder; "
            "not model-only.",
        },
        "limits": [
            "Fixed Dev scoped retrieval only, not business semantic "
            "quality, default duplication behavior, generalization, live "
            "LLM or ROI.",
            "No-answer candidates remain irrelevant candidates, not answers or adopted knowledge.",
        ],
    }
    save(output / "api-trajectory.json", raw)
    save(output / "report.json", report)
    print(
        canonical(
            {
                "attempt": attempt,
                "metrics": metrics,
                "gates": gates,
                "improvements": improvements,
                "report": str(output / "report.json"),
            }
        )
    )
    return all(value is True for value in gates.values())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("setup", "evaluate"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument(
        "--dev", type=Path, default=Path("benchmarks/planning/retrieval-dev-v1.json")
    )
    parser.add_argument("--attempt", default="attempt-01")
    args = parser.parse_args()
    raw = args.dev.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == FROZEN_HASH
    data = json.loads(raw)

    def blocked(*args, **kwargs):
        raise AssertionError("Real remote HTTP forbidden in local retrieval Dev")

    httpx.HTTPTransport.handle_request = blocked
    httpx.AsyncHTTPTransport.handle_async_request = blocked
    if args.phase == "setup":
        setup(args.root.resolve(), data["corpus"], args.model)
    else:
        raise SystemExit(0 if evaluate(args.root.resolve(), data, args.model, args.attempt) else 1)


if __name__ == "__main__":
    main()
