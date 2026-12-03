"""Extraction context contracts through real API/Git/Worker and mocked provider I/O."""

import json
import os
import subprocess
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_s2 import Adapter

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical, digest
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.protocol import registered_profile
from specflow.planning.workbench_guard import WorkbenchAdapter, WorkbenchLedger, WorkbenchPolicy
from specflow.planning.workbench_runtime import provider_config

FILES = ("settings.ts", "optional-1.txt", "optional-2.txt", "optional-3.txt")
PROFILE_ID = "cb03-explicit-governed-mock-provider"
KEY = "cb03-isolated-synthetic-api-key"


class ContextResponder(Adapter):
    def __init__(self, *, forged_ref=False):
        super().__init__()
        self.analysis_index = 0
        self.short_ref = None
        self.forged_ref = forged_ref
        self.omitted_ref = None

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        kind = data["model_protocol"]["response_kind"]
        if kind == "summary":
            value = {
                "summary": "已读取受控材料；否定、例外与条件仍需核对原文，未实施修改。",
                "covered_call_ids": [item["call_id"] for item in data["observations"]],
                "evidence_refs": [
                    ref["evidence_id"]
                    for item in data["observations"]
                    for ref in item["result"].get("evidence", [])
                ],
            }
        elif kind == "extraction":
            refs = [
                ref["evidence_id"]
                for item in data["observations"]
                for ref in item["result"].get("evidence", [])
                if ref["path"] == "settings.ts"
            ]
            assert refs
            value = {
                "memory_proposals": [
                    {
                        "proposal_key": "cb03-source-recheck",
                        "kind": "procedure",
                        "text": "先核对同一固定原文，再保存待人工复核的方法；不得自行启用。",
                        "applicability": "仅适用同项目同版本且确认条件的受控场景。",
                        "evidence_refs": [self.omitted_ref] if self.forged_ref else refs,
                        "origin_refs": data["source_receipts"],
                        "counterexamples": ["版本或政策变化时不得沿用。"],
                        "execution_status": "NOT_RUN",
                    }
                ]
            }
        else:
            return super().complete(payload)
        self.requests.append(data)
        return {"content": canonical(value), "usage": {"input_tokens": 17, "output_tokens": 23}}

    def action(self, data):
        for item in data["observations"]:
            for ref in item["result"].get("evidence", []):
                if ref["path"] == "settings.ts":
                    self.short_ref = ref["evidence_id"]
        index = self.analysis_index
        self.analysis_index += 1
        if index < len(FILES):
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "read_file",
                    "path": FILES[index],
                    "start_line": 1,
                    "end_line": 2,
                },
            )
        if index == len(FILES):
            assert self.short_ref
            return self.wrap(
                "record_progress",
                conclusions=[
                    {
                        "id": "short-original-checked",
                        "statement": "已核对短必要原文；其他读取是可选背景，不替代必要条件。",
                        "evidence_refs": [self.short_ref],
                    }
                ],
            )
        assert index == len(FILES) + 1, "No automatic corrective retry is expected"
        plan = self.plan(data, set())
        plan.update(
            existing_behavior=["四份原文均经正式工具接受；未执行业务修改。"],
            recommendation="保留固定来源回查流程；不得自动采用，例外仍须用户决定。",
            constraints=["不得自行启用；除明确批准外不执行；仅在同版本适用。"],
            work_items=[],
            scope=["仅用于受控上下文与提炼工程合同。"],
        )
        return self.wrap("propose_plan", delivery="complete", plan=plan)


def source_repository(root, optional_bytes):
    repository = root / "repository"
    repository.mkdir()
    (repository / FILES[0]).write_text(
        "// Synthetic diagnostic fixture, not product source.\nexport const guarded = true;\n",
        encoding="utf-8",
    )
    for index, name in enumerate(FILES[1:], start=1):
        prefix = f"Synthetic optional investigation background {index}: "
        (repository / name).write_text(
            prefix + "x" * (optional_bytes - len(prefix) - 1) + "\n", encoding="utf-8", newline=""
        )
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    command = [
        "git",
        "-C",
        str(repository),
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.hooksPath=",
        "-c",
        "user.name=SpecFlow Controlled Diagnostic",
        "-c",
        "user.email=fixture@invalid",
    ]
    for arguments in (["init"], ["add", "."], ["commit", "-m", "CB03 isolated source fixture"]):
        subprocess.run(command + arguments, env=environment, capture_output=True, check=True)
    commit = subprocess.check_output(
        command + ["rev-parse", "HEAD"], env=environment, text=True
    ).strip()
    return repository, commit


def extraction_view(client, identifier):
    response = client.get(f"/api/v1/planning-requests/{identifier}/memory-extractions")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def wait_extraction(client, identifier, extraction_id=None):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        rows = extraction_view(client, identifier)
        if extraction_id:
            rows = [item for item in rows if item["extraction_id"] == extraction_id]
        if rows and rows[-1]["status"] in ("completed", "failed", "blocked", "interrupted"):
            return rows[-1]
        time.sleep(0.02)
    raise AssertionError(canonical(rows))


def capture_flow(client, app, identifier, wires):
    domain = app.state.contract_reviews.planning
    with domain.store.read() as conn:
        checkpoint, state = domain.checkpoint(conn, identifier)
        tables = {}
        for name in (
            "contract_review_inputs",
            "contract_review_jobs",
            "contract_review_calls",
            "contract_review_steps",
            "contract_review_budget_accounts",
            "planning_governance_records",
            "planning_plans",
            "planning_candidates",
            "planning_reviews",
            "planning_acceptances",
            "project_knowledge_entries",
        ):
            tables[name] = [
                dict(row) for row in conn.exec_driver_sql(f"SELECT * FROM {name}").mappings()
            ]
    base = f"/api/v1/planning-requests/{identifier}"
    plan = client.get(base + "/plan")
    return {
        "api": client.get(base).json(),
        "plan_status": plan.status_code,
        "plan": plan.json(),
        "checkpoint": dict(checkpoint),
        "checkpoint_state": state,
        "tables": tables,
        "extractions": extraction_view(client, identifier),
        "wires": wires,
        "shared_budget": app.state.context_ledger.summary(),
    }


def save_evidence(name, snapshot):
    directory = os.environ.get("SPECFLOW_EXTRACTION_EVIDENCE")
    if directory:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        (target / (name + ".json")).write_text(canonical(snapshot), encoding="utf-8")


@pytest.fixture
def context_flow(tmp_path):
    @contextmanager
    def start(optional_bytes=1000, *, automatic=True, forged_ref=False):
        root = tmp_path / "flow"
        root.mkdir()
        repository, commit = source_repository(root, optional_bytes)
        now = datetime.now(UTC)
        policy = WorkbenchPolicy(
            authorization="cb03-isolated-synthetic",
            not_before=(now - timedelta(minutes=1)).isoformat(),
            expires=(now + timedelta(hours=1)).isoformat(),
            max_cost_micro_usd=500000,
            call_limit=24,
            dispatch_enabled=True,
        )
        ledger = WorkbenchLedger(
            root / "budget.sqlite", policy, root / "planning.sqlite", repository_roots=[repository]
        )
        responder, wires = ContextResponder(forged_ref=forged_ref), []

        def handler(request):
            wire = json.loads(request.content)
            with ledger._connect() as conn:
                row = conn.execute("SELECT * FROM calls ORDER BY rowid DESC LIMIT 1").fetchone()
                assert row["state"] == "transport_entered" and json.loads(row["wire"]) == wire
                identity = json.loads(row["identity"])
            data = json.loads(wire["messages"][1]["content"])
            if data["model_protocol"]["response_kind"] == "extraction" and forged_ref:
                domain = app.state.contract_reviews.planning
                with domain.store.read() as conn:
                    _, state = domain.checkpoint(conn, identity["planning_id"])
                    responder.omitted_ref = next(
                        ref["evidence_id"]
                        for item in state["observations"]
                        for ref in item["result"].get("evidence", [])
                        if ref["path"] == "optional-1.txt"
                    )
            wires.append({"identity": identity, "wire": wire})
            result = responder.complete(wire)
            return httpx.Response(
                200,
                json={
                    "model": policy.model,
                    "choices": [{"message": {"content": result["content"]}}],
                    "usage": {
                        "prompt_tokens": 17,
                        "completion_tokens": 23,
                        "total_tokens": 40,
                        "prompt_cache_hit_tokens": 0,
                        "prompt_cache_miss_tokens": 17,
                    },
                },
            )

        config = provider_config(
            {
                "SPECFLOW_LLM_BASE_URL": "https://api.deepseek.com",
                "SPECFLOW_LLM_API_KEY": "isolated-synthetic-not-a-real-key",
                "SPECFLOW_LLM_MODEL": "deepseek-flash",
            }
        )
        adapter = WorkbenchAdapter(config, ledger, transport=httpx.MockTransport(handler))
        adapter.dispatch_armed = True
        profile = registered_profile(
            {
                "profile_id": PROFILE_ID,
                "engine_version": "planning-engine.s3",
                "governance_version": GOVERNANCE_VERSION,
                "execution_mode": "live",
                "model": policy.model,
                "provider_binding": adapter.binding,
                "policy_binding": policy.binding,
                "model_timeout_seconds": config.timeout_seconds,
                "context_characters": 40000,
                "attempt_seconds": 300.0,
                "governance": {"automatic_experience": automatic},
            }
        )
        app = create_app(
            database_url=f"sqlite:///{(root / 'planning.sqlite').as_posix()}",
            artifact_root=root / "artifacts",
            security=ApiSecurity(api_key=KEY, allowed_repository_roots=(str(repository),)),
            planning_profiles={PROFILE_ID: profile},
            contract_review_adapter=adapter,
            contract_review_adapter_owned=True,
            include_run_api=False,
        )
        app.state.context_ledger = ledger
        with TestClient(app, headers={"X-API-Key": KEY}) as client:
            project = client.post(
                "/api/v1/projects", json={"name": "cb03", "repository_path": str(repository)}
            )
            assert project.status_code == 201, project.text
            response = client.post(
                "/api/v1/planning-requests",
                headers={"Idempotency-Key": "cb03"},
                json={
                    "project_id": project.json()["id"],
                    "request": (
                        "读取短入口及三份可选背景，形成仅限受控工程诊断的调查方案；不执行修改。"
                    ),
                    "source": {"kind": "git_commit", "commit_sha": commit},
                    "execution_profile_id": PROFILE_ID,
                },
            )
            assert response.status_code == 202, response.text
            identifier = response.json()["planning_id"]
            yield client, app, identifier, wires, repository

    return start


@pytest.mark.parametrize("optional_bytes", [1000, 50000], ids=["short", "long"])
def test_short_and_long_extraction_complete_with_frozen_bounded_wire(context_flow, optional_bytes):
    with context_flow(optional_bytes) as (client, app, identifier, wires, repository):
        extraction = wait_extraction(client, identifier)
        snapshot = capture_flow(client, app, identifier, wires)
        save_evidence("bounded-" + str(optional_bytes), snapshot)
        assert snapshot["api"]["phase"] == "delivered" and snapshot["plan_status"] == 200
        assert extraction["status"] == "completed", extraction
        assert len(snapshot["checkpoint_state"]["observations"]) == 4
        assert len(snapshot["tables"]["planning_plans"]) == 1
        assert len(snapshot["tables"]["planning_reviews"]) == 1
        assert snapshot["api"]["budget"]["grant"]["model_calls"] == 12
        assert snapshot["api"]["budget"]["model_calls"] == len(wires) == 9
        assert snapshot["shared_budget"]["reserved_micro_usd"] == 0
        assert snapshot["shared_budget"]["unknown_calls"] == 0
        intent = json.loads(
            next(
                row["body"]
                for row in snapshot["tables"]["planning_governance_records"]
                if row["kind"] == "memory_extraction"
            )
        )
        wire = next(
            item["wire"]
            for item in wires
            if json.loads(item["wire"]["messages"][1]["content"])["model_protocol"]["response_kind"]
            == "extraction"
        )
        data = json.loads(wire["messages"][1]["content"])
        assert {key: value for key, value in data.items() if key != "model_protocol"} == intent[
            "model_data"
        ]
        manifest = data["extraction_context"]
        assert manifest["version"] == "planning-extraction-context.v2"
        assert data["source_checkpoint_id"] == intent["source_checkpoint_id"]
        frozen = json.loads(snapshot["tables"]["contract_review_inputs"][0]["body"])
        assert data["source_commit_sha"] == frozen["commit_sha"]
        for field in (
            "request",
            "answers",
            "rules_basis",
            "questions",
            "todos",
            "conclusions",
            "inheritance",
        ):
            assert field in data
        assert sum(len(message["content"]) for message in wire["messages"]) <= 40000
        assert "不得自动采用" in canonical(data) and "例外" in canonical(data)
        accepted = snapshot["checkpoint_state"]["observations"]
        for observation in accepted:
            ref = observation["result"]["evidence"][0]
            assert ref["excerpt"] == (repository / ref["path"]).read_bytes().decode("utf-8")
        if optional_bytes == 50000:
            assert len(data["observations"]) == 1
            assert len(manifest["required_call_ids"]) == 1
            assert len(manifest["omitted_call_ids"]) == 3
            assert len(manifest["selected_call_ids"]) == 1
            assert all(len(canonical(source)) < 20000 for source in data["source_payloads"])
            assert len(manifest["evidence"]) == 4
            assert sum(item["required"] for item in manifest["evidence"]) == 1
            assert sum(item["included"] for item in manifest["evidence"]) == 1
            assert all(item["lookup"] and item["reason"] for item in manifest["evidence"])
        source = next(item for item in data["source_payloads"] if item["kind"] == "plan_review")
        assert source["fingerprint"] == digest(snapshot["plan"])
        assert source["projection"]["original_fingerprint"] == source["fingerprint"]
        assert source["projection"]["payload_fingerprint"] == digest(source["payload"])
        entries = snapshot["tables"]["project_knowledge_entries"]
        deadline = time.monotonic() + 3
        while not entries and time.monotonic() < deadline:
            time.sleep(0.02)
            entries = capture_flow(client, app, identifier, wires)["tables"][
                "project_knowledge_entries"
            ]
        assert len(entries) == 1
        detail = client.get(
            f"/api/v1/projects/{entries[0]['project_id']}/knowledge/{entries[0]['id']}"
        ).json()
        assert detail["review_status"] == "pending_review" and not detail["reusable"]
        save_evidence(
            "bounded-" + str(optional_bytes), capture_flow(client, app, identifier, wires)
        )


def wait_published(client, identifier):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/planning-requests/{identifier}/plan")
        domain = client.app.state.contract_reviews.planning
        with domain.store.read() as conn:
            busy = conn.exec_driver_sql(
                "SELECT count(*) FROM contract_review_jobs WHERE review_id=? "
                "AND status IN ('queued','running')",
                (identifier,),
            ).scalar_one()
        if response.status_code == 200 and not busy:
            return response.json()
        time.sleep(0.02)
    raise AssertionError(response.text)


def test_explicit_required_investigation_overflow_keeps_published_plan_and_never_dispatches(
    context_flow,
):
    with context_flow(50000, automatic=False) as (client, app, identifier, wires, _):
        plan = wait_published(client, identifier)
        before = capture_flow(client, app, identifier, wires)
        assert before["extractions"] == [] and len(wires) == 8
        required = next(
            item
            for item in before["checkpoint_state"]["observations"]
            if item["result"]["evidence"][0]["path"] == "optional-1.txt"
        )
        state = before["api"]
        response = client.post(
            f"/api/v1/planning-requests/{identifier}/memory-extractions",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "source_receipts": [{"kind": "investigation", "receipt_id": required["call_id"]}],
                "reason": "该明确调查原文为必要提炼来源，不允许缩短或换引用。",
            },
            headers={"Idempotency-Key": "required-investigation"},
        )
        assert response.status_code == 202, response.text
        extraction = wait_extraction(client, identifier, response.json()["extraction_id"])
        after = capture_flow(client, app, identifier, wires)
        save_evidence("required-investigation-overflow", after)
        assert extraction["status"] == "blocked"
        assert extraction["blocked_reason"] == "CONTEXT_REQUIRED_SET_TOO_LARGE"
        assert not extraction.get("call_id") and not extraction.get("job_id")
        assert after["plan_status"] == 200 and after["plan"]["plan_id"] == plan["plan_id"]
        assert after["api"]["phase"] == "delivered" and len(wires) == 8
        assert after["api"]["budget"] == before["api"]["budget"]
        assert not any(
            row["role"] == "extraction" for row in after["tables"]["contract_review_steps"]
        )
        body = json.loads(
            next(
                row["body"]
                for row in after["tables"]["planning_governance_records"]
                if row["kind"] == "memory_extraction"
            )
        )
        data = body["model_data"]
        assert required["call_id"] in data["extraction_context"]["required_call_ids"]
        kept = next(item for item in data["observations"] if item["call_id"] == required["call_id"])
        assert kept == required


def test_extraction_cannot_cite_an_omitted_original_even_if_host_has_it(context_flow):
    with context_flow(50000, forged_ref=True) as (client, app, identifier, wires, _):
        extraction = wait_extraction(client, identifier)
        snapshot = capture_flow(client, app, identifier, wires)
        save_evidence("omitted-evidence-rejected", snapshot)
        assert extraction["status"] == "failed"
        assert extraction["blocked_reason"] == "KNOWLEDGE_PROVENANCE_INVALID"
        assert snapshot["plan_status"] == 200 and snapshot["api"]["phase"] == "delivered"
        assert snapshot["tables"]["project_knowledge_entries"] == []
        assert snapshot["api"]["budget"]["grant"]["model_calls"] == 12
        assert snapshot["api"]["budget"]["model_calls"] == len(wires) == 9
        call = next(
            row
            for row in snapshot["tables"]["contract_review_calls"]
            if row["id"] == extraction["call_id"]
        )
        assert call["status"] == "rejected"
