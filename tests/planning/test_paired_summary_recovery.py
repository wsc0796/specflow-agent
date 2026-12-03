"""Same queued input: complete rerun versus COMMIT-rollback summary recovery.

Only model I/O is a shared, arm-blind fixture. API, worker, source reads, summary
capture/acceptance, rollback, resume, reviewer and publication are real. This is
an offline paired experiment, not provider billing or a production restart API.
"""

import hashlib
import json
import os
import sqlite3
import subprocess
import threading
from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import get, wait
from test_semantic_summary import SummaryAdapter

from specflow.contract_review.common import canonical, digest
from specflow.planning.embeddings import TOKENIZER_HASH
from specflow.planning.governance_protocol import GOVERNANCE_VERSION

REQUEST = "保留当前管理员要求，说明设置入口与配置权限；给出具体步骤和验收。"
REQUIRED = [
    "保留 settings.ts 中 adminRequired: true。",
    "在 readme.md 说明：仅具备 configuration permission 的用户可以打开 Settings。",
]
PROFILE = {
    "engine_version": "planning-engine.s3",
    "governance_version": GOVERNANCE_VERSION,
    "governance": {"summary_trigger_fraction": 0.1, "automatic_experience": False},
    "model_timeout_seconds": 5.0,
}


def _write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def _backup(source, target):
    # sqlite3.Connection.backup, as used by test_replay and the source-control pair.
    with sqlite3.connect(source) as origin, sqlite3.connect(target) as destination:
        origin.backup(destination)


class CompleteSummaryAdapter(SummaryAdapter):
    """No arm/failure flag, call-count shortcut, or knowledge of expected results."""

    def __init__(self):
        super().__init__()
        self.ready = threading.Event()
        self.wires = []

    def complete(self, payload):
        assert self.ready.wait(10), "Observers must be installed before fixture model I/O"
        result = super().complete(payload)
        data = json.loads(payload["messages"][1]["content"])
        if data.get("model_protocol", {}).get("response_kind") == "summary":
            value = json.loads(result["content"])
            value["summary"] = (
                "settings.ts 保留 adminRequired: true；readme.md 要求 configuration permission。"
            )
            result["content"] = canonical(value)
        role = (
            "summary"
            if data.get("model_protocol", {}).get("response_kind") == "summary"
            else "reviewer"
            if "candidate_plan" in data
            else "analysis"
        )
        self.wires.append({"role": role, "payload": deepcopy(payload), "result": deepcopy(result)})
        return result

    def action(self, data):
        if not data.get("summary_context"):
            return super().action(data)
        refs = [item["evidence_id"] for item in data["summary_context"]["source_refs"]]
        acceptance = {
            "criterion": "adminRequired: true；说明 configuration permission。",
            "method": "逐项比对 settings.ts 与 readme.md 的固定 Git 原文；实施未执行。",
            "evidence_refs": refs,
        }
        plan = self.plan(data, set())
        plan.update(
            recommendation=" ".join(REQUIRED),
            steps=REQUIRED.copy(),
            evidence_refs=refs,
            acceptance=[acceptance],
            work_items=[
                {
                    "id": "document-settings",
                    "title": "保留现有设置并补充权限说明",
                    "purpose": " ".join(REQUIRED),
                    "locations": ["settings.ts", "readme.md"],
                    "depends_on": [],
                    "blockers": [],
                    "readiness": "ready",
                    "evidence_refs": refs,
                    "acceptance": [acceptance],
                    "execution_authorized": False,
                }
            ],
        )
        return self.wrap("propose_plan", delivery="complete", plan=plan)


def _records(domain, key):
    with domain.store.read() as conn:
        calls = [
            {
                "id": row["id"],
                "status": row["status"],
                "role": row["role"],
                **json.loads(row["body"]),
            }
            for row in conn.exec_driver_sql(
                "SELECT c.id,c.status,s.role,c.body FROM contract_review_calls c "
                "JOIN contract_review_steps s ON s.id=c.step_id "
                "JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=? ORDER BY c.rowid",
                (key,),
            ).mappings()
        ]
        acceptances = [
            dict(row)
            for row in conn.exec_driver_sql(
                "SELECT call_id FROM planning_acceptances WHERE review_id=?", (key,)
            ).mappings()
        ]
        frozen = (
            conn.exec_driver_sql(
                "SELECT body FROM contract_review_inputs WHERE review_id=? ORDER BY rowid", (key,)
            )
            .scalars()
            .all()
        )
        budget = json.loads(
            conn.exec_driver_sql(
                "SELECT body FROM contract_review_budget_accounts WHERE review_id=?", (key,)
            ).scalar_one()
        )
    return {"calls": calls, "acceptances": acceptances, "frozen": frozen, "budget": budget}


def _tokenizer():
    directory = os.environ.get("SPECFLOW_RECOVERY_PAIR_TOKENIZER")
    if not directory:
        return None, {"status": "NOT_CONFIGURED", "scope": "wire/call counts only"}
    import tokenizers

    path = Path(directory) / "tokenizer.json"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == TOKENIZER_HASH
    tokenizer = tokenizers.Tokenizer.from_file(str(path))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer, {
        "status": "VERIFIED",
        "path": str(path),
        "sha256": TOKENIZER_HASH,
        "library_version": tokenizers.__version__,
        "model_revision": "e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
        "count_scope": "sum message content; no role/envelope/chat template/special tokens",
        "output_scope": "returned response content; no special tokens",
        "billing": "local content-only proxy; fixture usage is not billing",
    }


def _cost(wires, records, tokenizer):
    def count(value):
        return len(tokenizer.encode(value, add_special_tokens=False).ids)

    rows = []
    for wire in wires:
        rows.append(
            {
                "role": wire["role"],
                "input_content_tokens": sum(
                    count(message["content"]) for message in wire["payload"]["messages"]
                )
                if tokenizer
                else None,
                "output_content_tokens": count(wire["result"]["content"]) if tokenizer else None,
            }
        )
    return {
        "model_requests": len(wires),
        "roles": dict(Counter(row["role"] for row in rows)),
        "tool_dispatches": sum(call["kind"] == "tool" for call in records["calls"]),
        "input_content_tokens": sum(row["input_content_tokens"] for row in rows)
        if tokenizer
        else None,
        "output_content_tokens": sum(row["output_content_tokens"] for row in rows)
        if tokenizer
        else None,
        "per_request": rows,
    }


def _business_check(client, key, input_id, root, sha):
    response = client.get(f"/api/v1/planning-requests/{key}/plan")
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["status"] == "complete" and plan["input_id"] == input_id
    payload = plan["payload"]
    assert payload["steps"] == REQUIRED and payload["work_items"]
    assert all(step in payload["recommendation"] for step in REQUIRED)
    assert payload["goal"] == REQUEST and not payload["remaining_scope"]
    evidence = {item["evidence_id"]: item for item in plan["evidence"]}
    assert set(payload["evidence_refs"]) <= evidence.keys()
    paths = set()
    for ref in payload["evidence_refs"]:
        item = evidence[ref]
        original = subprocess.run(
            ["git", "-C", str(root), "show", f"{sha}:{item['path']}"],
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout.decode("utf-8")
        excerpt = "".join(
            original.splitlines(keepends=True)[item["start_line"] - 1 : item["end_line"]]
        )
        assert item["excerpt"] == excerpt
        assert item["excerpt_hash"] == digest(excerpt.encode())
        paths.add(item["path"])
    assert paths == {"settings.ts", "readme.md"}
    normalized = {
        "goal": payload["goal"],
        "recommendation": payload["recommendation"],
        "steps": payload["steps"],
        "work_items": [
            {key: item[key] for key in ("title", "purpose", "locations", "readiness")}
            for item in payload["work_items"]
        ],
        "criteria": [item["criterion"] for item in payload["acceptance"]],
    }
    return plan, normalized


def test_complete_rerun_and_summary_resume_share_input_and_count_prefix(
    app_client, fixed_git, tmp_path
):
    output = Path(os.environ.get("SPECFLOW_RECOVERY_PAIR_OUTPUT", tmp_path / "pair-evidence"))
    output.mkdir(parents=True, exist_ok=False)
    tokenizer, tokenizer_info = _tokenizer()
    root, sha = fixed_git
    database = tmp_path / "s2.sqlite"
    with app_client(CompleteSummaryAdapter(), **PROFILE) as (client, app):
        app.state.contract_reviews.worker.close()
        project = client.post(
            "/api/v1/projects", json={"name": "paired", "repository_path": str(root)}
        )
        assert project.status_code == 201, project.text
        body = {
            "project_id": project.json()["id"],
            "request": REQUEST,
            "source": {"kind": "git_commit", "commit_sha": sha},
            "execution_profile_id": "s2-test",
        }
        response = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "paired-seed"}
        )
        assert response.status_code == 202, response.text
        accepted = response.json()
        key, input_id = accepted["planning_id"], accepted["input_id"]
        seed = _records(app.state.contract_reviews.planning, key)
        assert not seed["calls"]
    _backup(database, output / "queued-seed.sqlite")
    _write(
        output / "preregistration.json",
        {
            "experiment": "paired-summary-commit-recovery.v1",
            "registered_at_utc": datetime.now(UTC).isoformat(),
            "business_request": REQUEST,
            "accepted_seed": accepted,
            "git_commit": sha,
            "frozen_input": json.loads(seed["frozen"][0]),
            "original_budget": seed["budget"],
            "fault": "first real summary acceptance COMMIT raises database is locked; rollback",
            "arms": {
                "complete_rerun": "after common fault, replay exact pre-dispatch queued seed",
                "resume": "after common fault, same interrupted DB; explicit idempotent resume",
            },
            "business_acceptance": REQUIRED,
            "comparison": "same input ID/revision/request/Git/profile/grant; nonempty complete",
            "cost": "common interrupted prefix + all subsequent physical calls for each arm",
            "budget_rule": "inclusive totals checked against original grant and per-attempt limits",
            "tokenizer": tokenizer_info,
            "external_model_calls": 0,
            "fixture_usage_is_billing": False,
        },
    )
    prefix_adapter = CompleteSummaryAdapter()
    triggered = []
    with app_client(prefix_adapter, **PROFILE) as (client, app):
        domain = app.state.contract_reviews.planning

        def fail_summary_commit(conn):
            if triggered:
                return
            row = conn.exec_driver_sql(
                "SELECT g.id,c.id FROM planning_governance_records g "
                "JOIN contract_review_calls c ON c.id=json_extract(g.body,'$.call_id') "
                "WHERE g.kind='summary' AND g.status='completed' AND c.status='accepted'"
            ).first()
            if row:
                triggered.append({"summary_id": row[0], "call_id": row[1]})
                raise OperationalError("COMMIT", {}, sqlite3.OperationalError("database is locked"))

        event.listen(domain.store.database.engine, "commit", fail_summary_commit)
        try:
            prefix_adapter.ready.set()
            blocked = wait(client, key, ("blocked_runtime",))
            assert blocked["error_code"] == "DATABASE_BUSY" and len(triggered) == 1
            prefix = _records(domain, key)
            captured = next(
                call for call in prefix["calls"] if call["id"] == triggered[0]["call_id"]
            )
            assert captured["status"] == "response_recorded" and captured["acceptance"] is None
            assert captured["id"] not in {row["call_id"] for row in prefix["acceptances"]}
        finally:
            event.remove(domain.store.database.engine, "commit", fail_summary_commit)
    _backup(database, output / "interrupted.sqlite")
    prefix_cost = _cost(prefix_adapter.wires, prefix, tokenizer)
    assert prefix_cost["roles"]["summary"] == 1
    assert len(prefix_adapter.wires) == sum(call["kind"] == "model" for call in prefix["calls"])
    _write(
        output / "common-prefix.json", {"state": blocked, "records": prefix, "cost": prefix_cost}
    )
    _write(output / "common-prefix-wires.json", prefix_adapter.wires)
    arms, normalized = {}, []
    for arm, snapshot in (
        ("complete_rerun", "queued-seed.sqlite"),
        ("resume", "interrupted.sqlite"),
    ):
        _backup(output / snapshot, database)
        adapter = CompleteSummaryAdapter()
        with app_client(adapter, **PROFILE) as (client, app):
            domain = app.state.contract_reviews.planning
            adapter.ready.set()
            if arm == "resume":
                current = get(client, key)
                command = {
                    "expected_input_id": current["input_id"],
                    "expected_control_version": current["control_version"],
                    "reason": "摘要提交故障解除，只接受已捕获原响应。",
                }
                resumed = client.post(
                    f"/api/v1/planning-requests/{key}/resume",
                    json=command,
                    headers={"Idempotency-Key": "paired-resume"},
                )
                duplicate = client.post(
                    f"/api/v1/planning-requests/{key}/resume",
                    json=command,
                    headers={"Idempotency-Key": "paired-resume"},
                )
                assert resumed.status_code == duplicate.status_code == 202
                assert resumed.json() == duplicate.json()
            final = wait(client, key, ("delivered", "blocked_runtime", "failed"))
            assert final["phase"] == "delivered", canonical(final)
            assert final["input_id"] == input_id
            final_records = _records(domain, key)
            assert final_records["frozen"] == seed["frozen"]
            plan, business = _business_check(client, key, input_id, root, sha)
            normalized.append(business)
            if arm == "resume":
                summary = next(
                    call for call in final_records["calls"] if call["id"] == captured["id"]
                )
                assert summary["result"] == captured["result"]
                assert summary["projection"] == captured["projection"]
                assert (
                    sum(row["call_id"] == captured["id"] for row in final_records["acceptances"])
                    == 1
                )
                assert not any(wire["role"] == "summary" for wire in adapter.wires)
            cost = _cost(adapter.wires, final_records, tokenizer)
            if arm == "resume":
                cost["tool_dispatches"] -= prefix_cost["tool_dispatches"]
            totals = {
                name: prefix_cost[name] + cost[name]
                for name in ("model_requests", "tool_dispatches")
            }
            totals["roles"] = dict(Counter(prefix_cost["roles"]) + Counter(cost["roles"]))
            for name in ("input_content_tokens", "output_content_tokens"):
                totals[name] = prefix_cost[name] + cost[name] if tokenizer else None
            budget = final_records["budget"]
            totals["execution_seconds_charged"] = budget["execution_seconds_charged"] + (
                prefix["budget"]["execution_seconds_charged"] if arm == "complete_rerun" else 0
            )
            grant = seed["budget"]["grant"]
            within_grant = (
                totals["model_requests"] <= grant["model_calls"]
                and totals["tool_dispatches"] <= grant["tool_actions"]
                and totals["execution_seconds_charged"] <= grant["execution_seconds"]
            )
            assert within_grant
            assert totals["model_requests"] == len(adapter.wires) + len(prefix_adapter.wires)
            physical_model_calls = sum(call["kind"] == "model" for call in final_records["calls"])
            assert physical_model_calls == len(adapter.wires) + (
                len(prefix_adapter.wires) if arm == "resume" else 0
            )
            frozen_profile = json.loads(seed["frozen"][0])["execution_profile"]
            within_profile = (
                totals["model_requests"] <= frozen_profile["model_call_limit"]
                and totals["tool_dispatches"] <= frozen_profile["tool_action_limit"]
                and totals["execution_seconds_charged"] <= frozen_profile["attempt_seconds"]
            )
            assert within_profile
            arms[arm] = {
                "state": final,
                "records": final_records,
                "plan": plan,
                "business_projection": business,
                "post_fault_cost": cost,
                "inclusive_cost": totals,
                "within_original_grant": within_grant,
                "within_original_profile_limits": within_profile,
                "summary_redispatches_after_fault": sum(
                    wire["role"] == "summary" for wire in adapter.wires
                ),
            }
            _write(output / f"{arm}.json", arms[arm])
            _write(output / f"{arm}-wires.json", adapter.wires)
        _backup(database, output / f"{arm}.sqlite")
    assert normalized[0] == normalized[1]
    assert (
        arms["complete_rerun"]["inclusive_cost"]["model_requests"]
        > arms["resume"]["inclusive_cost"]["model_requests"]
    )
    result = {
        "experiment": "paired-summary-commit-recovery.v1",
        "same_input_id": input_id,
        "same_input_revision": True,
        "same_business_terminal": True,
        "common_prefix_cost": prefix_cost,
        "original_grant": seed["budget"]["grant"],
        "original_profile_limits": {
            key: json.loads(seed["frozen"][0])["execution_profile"][key]
            for key in ("model_call_limit", "tool_action_limit", "attempt_seconds")
        },
        "tokenizer": tokenizer_info,
        "arms": {
            name: {
                key: arm[key]
                for key in (
                    "inclusive_cost",
                    "within_original_grant",
                    "within_original_profile_limits",
                    "summary_redispatches_after_fault",
                )
            }
            for name, arm in arms.items()
        },
        "external_model_calls": 0,
        "scope": "one offline fixture pair; local proxy, no billing/performance generalization",
    }
    _write(output / "paired-result.json", result)
    print("PAIRED_RECOVERY=" + canonical(result))
