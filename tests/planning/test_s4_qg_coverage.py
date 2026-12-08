"""Three bounded evidence gaps identified by the independent S4 review."""

import json
import os
import subprocess

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, command, get, wait
from test_s2 import app_client as app_client
from test_s3 import rule, s3_create
from test_s3_faults import ContractEncoder, ProposalAdapter
from test_s4_integration import SeedAdapter, checked


def test_s3_reviewer_wrong_candidate_hash_is_not_accepted(app_client, fixed_git, record_property):
    class WrongHash(SeedAdapter):
        def complete(self, payload):
            result = super().complete(payload)
            value = json.loads(result["content"])
            if value.get("schema_version") == "planning-review.s1.v1":
                value["candidate_hash"] = "wrong-current-candidate-hash"
                result["content"] = json.dumps(value)
            return result

    adapter = WrongHash()
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        key = accepted["planning_id"]
        state = wait(client, key, ("blocked_runtime",))
        assert state["error_code"] == "PLAN_REVIEW_INVALID" and state["current_plan_id"] is None
        assert state["budget"]["model_calls"] == len(adapter.requests) == 4
        assert state["budget"]["input_tokens"] == 3 * len(adapter.requests)
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_reviews").scalar_one() == 0
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar_one() == 0
            candidate = conn.exec_driver_sql("SELECT * FROM planning_candidates").mappings().one()
            review_call = (
                conn.exec_driver_sql(
                    "SELECT c.* FROM contract_review_calls c JOIN contract_review_steps s "
                    "ON s.id=c.step_id WHERE s.role='review'"
                )
                .mappings()
                .one()
            )
            call = json.loads(review_call["body"])
        assert candidate["input_id"] == accepted["input_id"]
        assert candidate["content_hash"] != "wrong-current-candidate-hash"
        assert call["local_io_state"] == "quiesced" and not call["acceptance"]["accepted"]
        assert call["acceptance"]["reason"] == "PLAN_REVIEW_INVALID"
        record_property("input_id", accepted["input_id"])
        record_property("candidate_id", candidate["id"])
        record_property("review_call_id", review_call["id"])
        record_property("execution_instance_id", call["execution_instance_id"])
        record_property("cumulative_model_calls", state["budget"]["model_calls"])


def test_s3_legal_independent_withdrawal_survives_explicit_new_input(
    app_client, fixed_git, record_property
):
    with app_client(SeedAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        key, project = accepted["planning_id"], body["project_id"]
        wait(client, key, ("delivered",))
        original = checked(rule(client, project), 201)
        original_id = original["project_decision_id"]
        domain = app.state.contract_reviews
        with domain.store.read() as conn:
            original_body = conn.exec_driver_sql(
                "SELECT body FROM project_contract_decisions WHERE id=?", (original_id,)
            ).scalar_one()
        src = {"scope_kind": "path_prefix", "path_prefix": "src"}
        operations = {"scope_kind": "path_prefix", "path_prefix": "operations"}
        replacement = checked(
            rule(
                client,
                project,
                1,
                "supersede",
                src,
                [{"project_decision_id": original_id, "effective_scope": src}],
                key="src-replacement",
            ),
            201,
        )
        withdrawn = checked(
            rule(
                client,
                project,
                2,
                "withdraw",
                operations,
                [{"project_decision_id": original_id, "effective_scope": operations}],
                key="operations-withdrawal",
            ),
            201,
        )
        assert replacement["ruleset_version"] == 2 and withdrawn["ruleset_version"] == 3
        view = checked(client.get(f"/api/v1/projects/{project}/project-rules"))
        assert view["ruleset_version"] == 3 and len(view["items"]) == 3
        records = {item["project_decision_id"]: item for item in view["items"]}
        assert {
            part["path_prefix"]
            for part in records[original_id]["effective_scope_expression"]["removal_slices"]
        } == {"src", "operations"}
        new_id = replacement["project_decision_id"]
        assert records[new_id]["scope"]["path_prefix"] == "src"
        assert records[new_id]["effective_scope_expression"]["removal_slices"] == []
        before = get(client, key)
        continued = checked(
            command(
                client,
                key,
                "resume",
                {
                    "expected_input_id": before["input_id"],
                    "expected_control_version": before["control_version"],
                    "reason": "显式按新规则整体复核。",
                },
                "continue-rules",
            ),
            202,
        )
        assert continued["input_id"] != before["input_id"]
        final = wait(client, key, ("delivered",))
        with domain.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT body FROM project_contract_decisions WHERE id=?", (original_id,)
                ).scalar_one()
                == original_body
            )
            frozen = json.loads(
                conn.exec_driver_sql(
                    "SELECT body FROM contract_review_inputs WHERE id=?", (final["input_id"],)
                ).scalar_one()
            )
        basis = frozen["rules_basis"]
        assert basis["ruleset_version"] == 3
        active = {item["project_decision_id"]: item for item in basis["active"]}
        assert set(active) == {original_id, new_id}
        assert {
            part["path_prefix"]
            for part in active[original_id]["effective_scope_expression"]["removal_slices"]
        } == {"src", "operations"}
        assert active[new_id]["effective_scope_expression"]["removal_slices"] == []
        assert active[original_id]["text"] == original["text"]
        record_property("ruleset_version", basis["ruleset_version"])
        record_property("old_rule_id", original_id)
        record_property("new_rule_id", new_id)
        record_property("withdrawal_id", withdrawn["project_decision_id"])
        record_property("new_input_id", final["input_id"])


class NoProposalAdapter(SeedAdapter):
    def plan(self, data, unknown):
        return Adapter.plan(self, data, unknown)

    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        if any(item["outcome"] == "pending" for item in data["inheritance"]):
            return super().action(data)
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


@pytest.mark.parametrize("operation", ["new_request", "refresh"])
def test_s3_previous_commit_candidate_is_filtered_even_when_original_blob_is_unchanged(
    app_client, fixed_git, record_property, operation
):
    root, c1 = fixed_git
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")

    def git(*args):
        return (
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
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

    with app_client(ProposalAdapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        origin = accepted["planning_id"]
        wait(client, origin, ("delivered",))
        knowledge = f"/api/v1/projects/{body['project_id']}/knowledge"
        entry = checked(client.get(knowledge))["items"][0]
        assert entry["source_version"] == c1
        (root / "unrelated.md").write_text("Unrelated change only.\n", encoding="utf-8")
        git("add", "unrelated.md")
        git("commit", "-qm", "Unrelated fixture change")
        c2 = git("rev-parse", "HEAD")
        blob = git("rev-parse", c1 + ":settings.ts")
        assert c2 != c1 and blob == git("rev-parse", c2 + ":settings.ts")
        app.state.contract_reviews.worker.adapter = NoProposalAdapter()
        if operation == "new_request":
            changed = checked(
                client.post(
                    "/api/v1/planning-requests",
                    json={**body, "source": {"kind": "git_commit", "commit_sha": c2}},
                    headers={"Idempotency-Key": "c2"},
                ),
                202,
            )
            key = changed["planning_id"]
        else:
            state = get(client, origin)
            changed = checked(
                command(
                    client,
                    origin,
                    "refresh",
                    {
                        "expected_input_id": state["input_id"],
                        "expected_control_version": state["control_version"],
                        "source": {"kind": "git_commit", "commit_sha": c2},
                        "documents": [],
                        "reason": "显式刷新至无关文件变化C2。",
                    },
                    "c2-refresh",
                ),
                202,
            )
            assert changed["input_id"] != state["input_id"]
            key = origin
        wait(client, key, ("delivered",))
        app.state.contract_reviews.planning.retrieval._encoder = ContractEncoder()
        base = f"/api/v1/planning-requests/{key}"
        checked(client.post(base + "/index"))
        candidates = checked(
            client.post(
                base + "/retrieval",
                json={"tool": "retrieve", "query": "settings", "mode": "hybrid", "limit": 20},
            )
        )["candidates"]
        assert all(item["source_id"] != entry["id"] for item in candidates)
        assert checked(client.get(knowledge))["items"] == [entry]

        class ForceOldCandidate(NoProposalAdapter):
            def action(self, data):
                tools = [observation["result"].get("tool") for observation in data["observations"]]
                for tool in ("build_index", "retrieve", "read_file"):
                    if tool not in tools:
                        args = {"tool": tool}
                        if tool == "retrieve":
                            args.update(query="settings", mode="hybrid")
                        elif tool == "read_file":
                            args["path"] = "settings.ts"
                        return self.wrap("read_tool", arguments=args)
                refs = [
                    ref["evidence_id"]
                    for observation in data["observations"]
                    for ref in observation["result"].get("evidence", [])
                ]
                return self.wrap(
                    "record_progress",
                    memory_uses=[
                        {
                            "entry_id": entry["id"],
                            "outcome": "adopted",
                            "reason": "负向测试：强行采用旧commit候选。",
                            "current_evidence_refs": refs,
                        }
                    ],
                )

        app.state.contract_reviews.worker.adapter = ForceOldCandidate()
        forbidden = checked(
            client.post(
                "/api/v1/planning-requests",
                json={**body, "source": {"kind": "git_commit", "commit_sha": c2}},
                headers={"Idempotency-Key": "force-old-adoption"},
            ),
            202,
        )
        denied = wait(client, forbidden["planning_id"], ("blocked_runtime",))
        assert (
            denied["error_code"] == "KNOWLEDGE_APPLICABILITY_UNKNOWN"
            and denied["current_plan_id"] is None
        )
        assert checked(client.get(knowledge))["items"] == [entry]
        record_property("origin_candidate_id", entry["id"])
        record_property("origin_commit", c1)
        record_property("new_commit", c2)
        record_property("unchanged_original_blob", blob)
        record_property("new_input_id", changed["input_id"])
        record_property("adoption_rejected_input", forbidden["input_id"])
