"""S1/S2/S3 composition through API, shared Worker and persisted input history."""

import json
import threading
from pathlib import Path

from test_governance_runtime import approve
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, answer, command, get, wait
from test_s2 import app_client as app_client
from test_s3 import rule
from test_s3_faults import ContractEncoder, ProposalAdapter
from test_s3_lifecycle import GOV


class SeedAdapter(ProposalAdapter):
    def action(self, data):
        pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
        if pending:
            return self.wrap(
                "record_progress",
                dispositions=[
                    {"item_id": item["item_id"], "outcome": "kept", "reason": "按新输入整体核对。"}
                    for item in pending
                ],
            )
        value = super().action(data)
        if value["action"] == "record_progress":
            first = value["memory_proposals"][0]
            first["logical_path"] = "notes/settings-current.md"
            value["memory_proposals"].append(
                {
                    **first,
                    "proposal_key": "settings-alternative",
                    "logical_path": "notes/settings-alternative.md",
                    "text": "设置调查线索可能要求新增配置界面；尚未核验必要性。",
                }
            )
        return value

    def plan(self, data, unknown):
        return {**super().plan(data, unknown), "work_items": []}


class CombinedAdapter(Adapter):
    def action(self, data):
        observations = data["observations"]
        tools = [item["result"].get("tool") for item in observations]
        if "build_index" not in tools:
            return self.wrap("read_tool", arguments={"tool": "build_index"})
        if "retrieve" not in tools:
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "retrieve",
                    "query": "设置配置 settings",
                    "mode": "hybrid",
                    "path_prefixes": ["notes"],
                    "limit": 5,
                },
            )
        candidate = next(
            (
                item
                for observation in observations
                for item in observation["result"].get("candidates", [])
                if item.get("source_kind") == "candidate_memory"
                and item["path"].endswith("settings-current.md")
            ),
            None,
        )
        if candidate and not any(
            observation["result"].get("candidate", {}).get("id") == candidate["source_id"]
            for observation in observations
        ):
            return self.wrap(
                "read_tool",
                arguments={"tool": "directory", "level": "L2", "path_prefix": candidate["path"]},
            )
        if "read_file" not in tools:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        if not data["questions"]:
            return super().action(data)
        read = {
            ref["path"]
            for observation in observations
            for ref in observation["result"].get("evidence", [])
        }
        for document in data["source_bundle"]:
            if document["document_key"] not in read:
                return self.wrap(
                    "read_tool",
                    arguments={"tool": "read_document", "document_key": document["document_key"]},
                )
        value = super().action(data)
        if value["action"] == "record_progress" and not data["memory_uses"]:
            candidates = [
                item
                for observation in observations
                for item in observation["result"].get("candidates", [])
                if item["source_kind"] == "candidate_memory"
            ]
            assert len(candidates) == 2
            refs = [
                ref["evidence_id"]
                for observation in observations
                if observation["result"].get("tool") == "read_file"
                for ref in observation["result"]["evidence"]
            ]
            value["memory_uses"] = [
                {
                    "entry_id": candidate["source_id"],
                    "outcome": "adopted"
                    if candidate["path"].endswith("settings-current.md")
                    else "rejected",
                    "reason": "当前固定原文已核对，保留已有值作为调查线索。"
                    if candidate["path"].endswith("settings-current.md")
                    else "当前原文已有设置入口，不据此未验证候选新增界面。",
                    "current_evidence_refs": refs,
                    "assessment": {
                        "status": "true"
                        if candidate["path"].endswith("settings-current.md")
                        else "false",
                        "condition_refs": [data["input_id"], *refs],
                    },
                }
                for candidate in candidates
            ]
        return value

    def plan(self, data, unknown):
        assert data["rules_basis"]["active"]
        value = super().plan(data, unknown)
        value["constraints"].append("遵守当前显式项目规则，候选不是正式政策或答案。")
        value["existing_behavior"] += ["已接受固定Git、授权Markdown与TXT原文。"]
        return value


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def capture(client, app, key):
    base = "/api/v1/planning-requests/" + key
    state = checked(client.get(base))
    with app.state.contract_reviews.store.read() as conn:
        tables = {
            table: [dict(row) for row in conn.exec_driver_sql("SELECT * FROM " + table).mappings()]
            for table in (
                "contract_review_inputs",
                "contract_review_jobs",
                "contract_review_calls",
                "contract_review_events",
                "contract_review_budget_accounts",
                "contract_review_runtime",
                "planning_acceptances",
                "planning_checkpoints",
                "planning_candidates",
                "planning_reviews",
                "planning_plans",
                "project_knowledge_entries",
            )
        }
        cp, checkpoint = app.state.contract_reviews.planning.checkpoint(conn, key)
    return {
        "state": state,
        "checkpoint_row": dict(cp),
        "checkpoint": checkpoint,
        "plan": checked(client.get(base + "/plan")),
        "history": checked(client.get(base + "/plans")),
        "tables": tables,
    }


def configure_encoder(app, model):
    domain = app.state.contract_reviews.planning
    if model is None:
        domain.retrieval._encoder = ContractEncoder()
    else:
        domain.embedding_directory = Path(model)


def run_composed_story(start, fixed_git, tmp_path, model=None):
    """Returns raw synthetic evidence; no direct business insert/accept/publish calls."""
    root, sha = fixed_git
    documents = []
    for name in ("policy.md", "operations.txt"):
        path = tmp_path / name
        path.write_text("Original authorized " + name + " permission guidance.\n", encoding="utf-8")
        documents.append({"document_key": "guide/" + name, "path": str(path)})
    adapter = CombinedAdapter()
    snapshots = {}
    with start(SeedAdapter(), **GOV) as (client, app):
        project = checked(
            client.post("/api/v1/projects", json={"name": "S4", "repository_path": str(root)}),
            201,
        )["id"]
        checked(rule(client, project), 201)
        body = {
            "project_id": project,
            "request": "调查新增配置需求，已有用户和管理员例外需独立澄清。",
            "source": {"kind": "git_commit", "commit_sha": sha},
            "documents": documents,
            "execution_profile_id": "s2-test",
            "task_activities": {"version": "task-activities.v1", "activities": ["investigate"]},
        }
        seed = checked(
            client.post(
                "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "seed"}
            ),
            202,
        )["planning_id"]
        wait(client, seed, ("delivered",))
        seed_plan = checked(client.get(f"/api/v1/planning-requests/{seed}/plan"))
        assert seed_plan["payload"]["work_items"] == []
        entries = checked(client.get(f"/api/v1/projects/{project}/knowledge"))["items"]
        assert len(entries) == 2
        assert all(
            item["status"] == "candidate" and item["execution_status"] == "NOT_RUN"
            for item in entries
        )
        for entry in entries:
            assert approve(client, project, entry, "approve-" + entry["id"]).status_code == 201
        app.state.contract_reviews.worker.adapter = adapter
        configure_encoder(app, model)
        accepted = checked(
            client.post(
                "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "story"}
            ),
            202,
        )
        key = accepted["planning_id"]
        for document in documents:
            Path(document["path"]).write_text(
                "Changed on disk; not implicitly refreshed.\n", encoding="utf-8"
            )
        first = wait(client, key)
        assert first["phase"] == "waiting_user"
        assert set(first["unresolved_question_ids"]) == {"exception", "policy"}
        snapshots["01-waiting"] = capture(client, app, key)
        assert snapshots["01-waiting"]["plan"]["status"] == "partial"
        cp = snapshots["01-waiting"]["checkpoint"]
        assert snapshots["01-waiting"]["state"]["retrieval_index"]["encoder"]["provider"] == (
            "CPUExecutionProvider" if model else "contract-double-not-semantic"
        )
        assert cp["todos"]["independent"]["status"] == "done"
        assert cp["todos"]["policy_work"]["status"] == "pending"
        for observation in cp["observations"]:
            if observation["result"].get("tool") == "read_document":
                assert observation["result"]["evidence"][0]["excerpt"].startswith(
                    "Original authorized"
                )
        # The same shared Worker serves another request while the first waits.
        app.state.contract_reviews.worker.adapter = SeedAdapter()
        other = checked(
            client.post(
                "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "other"}
            ),
            202,
        )["planning_id"]
        assert wait(client, other, ("delivered",))["current_plan_id"]
        assert get(client, key)["phase"] == "waiting_user"
    # Reopen the actual SQLite/application; answer one policy at a time.
    with start(adapter, **GOV) as (client, app):
        configure_encoder(app, model)
        recovered = get(client, key)
        assert recovered["input_id"] == first["input_id"]
        assert recovered["budget"] == first["budget"]
        response = answer(client, key, "policy", expected=recovered)
        checked(response, 202)
        assert answer(client, key, "policy", expected=recovered).json() == response.json()
        second = wait(client, key)
        assert second["input_id"] != first["input_id"]
        assert second["unresolved_question_ids"] == ["exception"]
        snapshots["02-partial-answer"] = capture(client, app, key)
        assert (
            snapshots["02-partial-answer"]["checkpoint"]["todos"]["policy_work"]["status"] == "done"
        )
        assert snapshots["02-partial-answer"]["plan"]["status"] == "partial"
        checked(answer(client, key, "exception", expected=second), 202)
        final = wait(client, key, ("delivered",))
        snapshots["03-complete"] = capture(client, app, key)
        assert final["budget"]["model_calls"] > second["budget"]["model_calls"]
        previous_plan = final["current_plan_id"]
        checked(
            command(
                client,
                key,
                "revisions",
                {
                    "expected_input_id": final["input_id"],
                    "expected_control_version": final["control_version"],
                    "request": "取消第二项，其他要求整体复核。",
                    "reason": "同SHA变更范围。",
                },
                "revision",
            ),
            202,
        )
        assert (
            next(
                item
                for item in checked(client.get(f"/api/v1/planning-requests/{key}/plans"))["items"]
                if item["id"] == previous_plan
            )["applicability"]
            == "historical"
        )
        wait(client, key, ("delivered",))
        snapshots["04-revised"] = capture(client, app, key)
        last = snapshots["04-revised"]
        assert last["checkpoint"]["inheritance"]["work_item:w2"]["outcome"] == "cancelled"
        assert [item["id"] for item in last["plan"]["payload"]["work_items"]] == ["w1"]
        assert all(
            item["outcome"] != "pending" for item in last["checkpoint"]["inheritance"].values()
        )
        history = last["history"]["items"]
        assert len(history) == 4
        for item in history:
            base = f"/api/v1/planning-requests/{key}/plans/{item['id']}"
            plan = checked(client.get(base))
            rendered = client.get(base + "?format=markdown")
            assert rendered.status_code == 200 and plan["plan_id"] in rendered.text
            item["json"] = plan
            item["markdown"] = rendered.text
        types = [
            json.loads(row["body"])["event_type"]
            for row in last["tables"]["contract_review_events"]
            if row["review_id"] == key
        ]
        for kind in ("retrieved", "projected", "adopted", "rejected", "planning_published"):
            assert kind in types
        jobs = {
            row["id"] for row in last["tables"]["contract_review_jobs"] if row["review_id"] == key
        }
        calls = [
            row
            for row in last["tables"]["contract_review_calls"]
            if row["job_id"] in jobs and json.loads(row["body"]).get("kind", "model") == "model"
        ]
        assert last["state"]["budget"]["model_calls"] == len(calls) == len(adapter.requests)
        runtime = last["tables"]["contract_review_runtime"][0]
        assert runtime["slot_call_id"] is None and runtime["slot_execution_instance_id"] is None
        assert all(json.loads(row["body"])["local_io_state"] == "quiesced" for row in calls)
        assert client.get(f"/api/v1/contract-reviews/{key}").status_code == 404
        assert (
            client.get(f"/api/v1/planning-requests/{key}/plans/{seed_plan['plan_id']}").status_code
            == 404
        )
    return {
        "planning_id": key,
        "source": body,
        "seed_plan": seed_plan,
        "snapshots": snapshots,
        "projections": adapter.requests,
    }


def test_composed_story_survives_restart_and_whole_input_review(app_client, fixed_git, tmp_path):
    run_composed_story(app_client, fixed_git, tmp_path)


def test_s3_late_reviewer_cannot_publish_after_requirement_change(app_client, fixed_git):
    adapter = SeedAdapter()
    entered, release = threading.Event(), threading.Event()

    def block(data):
        if "candidate_plan" in data and not entered.is_set():
            entered.set()
            assert release.wait(8)

    adapter.before_response = block
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        try:
            root, sha = fixed_git
            project = checked(
                client.post(
                    "/api/v1/projects", json={"name": "race", "repository_path": str(root)}
                ),
                201,
            )["id"]
            checked(rule(client, project), 201)
            created = checked(
                client.post(
                    "/api/v1/planning-requests",
                    json={
                        "project_id": project,
                        "request": "初始范围",
                        "source": {"kind": "git_commit", "commit_sha": sha},
                        "execution_profile_id": "s2-test",
                    },
                    headers={"Idempotency-Key": "race"},
                ),
                202,
            )
            key = created["planning_id"]
            assert entered.wait(5)
            old = get(client, key)
            changed = checked(
                command(
                    client,
                    key,
                    "revisions",
                    {
                        "expected_input_id": old["input_id"],
                        "expected_control_version": old["control_version"],
                        "request": "新的完整范围",
                        "reason": "Reviewer期间更新",
                    },
                    "new",
                ),
                202,
            )
            assert changed["job_id"] is None and changed["continuation"] == "pending"
            release.set()
            final = wait(client, key, ("delivered",))
            assert final["input_id"] == changed["input_id"]
            with app.state.contract_reviews.store.read() as conn:
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_plans WHERE input_id=?", (old["input_id"],)
                    ).scalar_one()
                    == 0
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM planning_reviews r JOIN planning_candidates c "
                        "ON c.id=r.candidate_id WHERE c.input_id=?",
                        (old["input_id"],),
                    ).scalar_one()
                    == 0
                )
            assert final["budget"]["model_calls"] == len(adapter.requests)
        finally:
            release.set()
