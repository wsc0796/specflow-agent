"""Local three-task/three-arm engineering episodes and independent grader controls."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest
from test_governance_runtime import AdoptionAdapter, approve, seed
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait

from specflow.contract_review.common import canonical, digest
from specflow.contract_review.profiles import dynamic_profile
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.memory_verifier import read_memory_evidence, verify_memory_trace

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "episode_evaluator", ROOT / "scripts/planning/evaluate_memory_episodes.py"
)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)
MANIFEST = json.loads(
    (ROOT / "benchmarks/planning/governance_episodes/manifest.json").read_text(encoding="utf-8")
)


def put(observation, path, value):
    keys = path.split(".")
    current = observation
    for key in keys[:-1]:
        current = current.setdefault(key, {})
    current[keys[-1]] = value


def legal_observation(case):
    result = {"evidence_refs": ["independent-calibration-fixture"]}
    for item in case["checks"]:
        expected = copy.deepcopy(item["expected"])
        value = (
            expected[0]
            if item["operator"] == "one_of"
            else []
            if item["operator"] == "excludes"
            else expected
        )
        if item["operator"] == "excludes":
            existing, present = evaluation.value_at(result, item["path"])
            value = existing if present else []
        put(result, item["path"], value)
    return result


@pytest.mark.parametrize("case", MANIFEST["cases"], ids=lambda case: case["id"])
def test_grader_accepts_legal_alternative_and_detects_each_single_defect(case):
    valid = legal_observation(case)
    valid["alternative_explanation"] = "A different legal investigation order and phrasing."
    assert evaluation.verify_case(case, valid)["verdict"] == "PASS"
    for item in case["checks"]:
        if item["operator"] == "one_of" and len(item["expected"]) > 1:
            alternative = copy.deepcopy(valid)
            put(alternative, item["path"], item["expected"][1])
            assert evaluation.verify_case(case, alternative)["verdict"] == "PASS"
    for item in case["checks"]:
        wrong = copy.deepcopy(valid)
        expected = item["expected"]
        if item["operator"] == "contains_all":
            defect = []
        elif item["operator"] == "excludes":
            current, _ = evaluation.value_at(valid, item["path"])
            defect = [*current, *expected[:1]]
        elif item["operator"] == "one_of":
            defect = "forbidden_outcome"
        elif isinstance(expected, bool):
            defect = not expected
        else:
            defect = "wrong_value"
        put(wrong, item["path"], defect)
        outcome = evaluation.verify_case(case, wrong)
        assert outcome["verdict"] == "FAIL"
        assert [result["id"] for result in outcome["checks"] if result["status"] == "fail"] == [
            item["id"]
        ]
    assert evaluation.verify_case(case, {})["verdict"] == "INCONCLUSIVE"


def asset(version):
    value = {
        "asset_id": "settings-policy",
        "kind": "strategy",
        "version_id": version,
        "text": "Preserve known constraints",
        "config": {},
    }
    value["content_hash"] = digest({"text": value["text"], "config": value["config"]})
    return value


def test_rsi_regression_cannot_pass_without_actual_runner_or_full_scope_mapping(tmp_path):
    original = copy.deepcopy(MANIFEST)
    result = evaluation.run_regression(asset("new"), asset("old"), MANIFEST)
    assert result["verdict"] == "INCONCLUSIVE" and result["execution_kind"] == "not_run"
    assert MANIFEST == original
    observed_inputs = []
    subset = {
        **MANIFEST,
        "cases": MANIFEST["cases"][:1],
        "scope_matrix": [],
        "evaluator_scope": "grader_calibration",
    }

    def calibration_runner(registered_asset, public_case):
        observed_inputs.append(public_case)
        registered_asset["text"] = "runner attempted mutation"
        public_case["agent_input"]["goal"] = "runner attempted mutation"
        return legal_observation(subset["cases"][0])

    calibrated = evaluation.run_regression(
        asset("new"),
        asset("old"),
        subset,
        runner=calibration_runner,
        output=tmp_path / "regression",
    )
    assert calibrated["verdict"] == "PASS" and len(calibrated["scoring_artifact_refs"]) == 2
    assert calibrated["evidence_refs"] == []
    assert all("checks" not in item and "oracle_source" not in item for item in observed_inputs)
    assert all("source" not in item["fixture"] for item in observed_inputs)
    assert calibrated["semantic_live_status"] == "NOT_RUN"
    assert calibrated["product_regression_eligible"] is False
    assert MANIFEST == original

    def missing_baseline(registered_asset, public_case):
        return (
            {} if registered_asset["version_id"] == "old" else legal_observation(subset["cases"][0])
        )

    assert (
        evaluation.run_regression(asset("new"), asset("old"), subset, runner=missing_baseline)[
            "verdict"
        ]
        == "INCONCLUSIVE"
    )


def test_regression_infra_classification_and_asset_boundary():
    def broken(*args):
        raise OSError("controlled collector failure")

    subset = {
        **MANIFEST,
        "cases": MANIFEST["cases"][:1],
        "scope_matrix": [],
        "evaluator_scope": "grader_calibration",
    }
    assert (
        evaluation.run_regression(asset("new"), asset("old"), subset, runner=broken)["verdict"]
        == "INFRA_ERROR"
    )
    forbidden = {**asset("new"), "results": {"PASS": True}}
    with pytest.raises(ValueError):
        evaluation.run_regression(forbidden, asset("old"), subset)
    assert len(MANIFEST["scope_matrix"]) == 24
    assert evaluation.manifest_ready(MANIFEST)
    unmapped = {**MANIFEST, "scope_matrix": [{"case_id": "CR02-E07", "status": "UNMAPPED"}]}
    assert not evaluation.manifest_ready(unmapped)
    proved_violation = {
        "engineering_checks": [
            {
                "id": "actual_wire_foreign_input",
                "status": "fail",
                "reason": "Independent current input/wire mismatch",
                "evidence_refs": ["controlled-negative-raw"],
            }
        ],
        "infrastructure_error": "simultaneous collector fault",
    }
    assert evaluation.verify_case(MANIFEST["cases"][0], proved_violation)["verdict"] == "FAIL"


def test_three_arm_harness_resets_between_arms_and_preserves_within_episode():
    from types import SimpleNamespace

    closed, histories = [], {}

    def factory(arm, *, same_identity=False):
        histories[arm] = []

        def step(task):
            histories[arm].append(task["task"])
            return {"seen_tasks": list(histories[arm])}

        return SimpleNamespace(
            reset_identity="shared" if same_identity else arm,
            step=step,
            close=lambda: closed.append(arm),
            model_kind="controlled-no-model",
        )

    case = MANIFEST["cases"][0]
    runs = evaluation.run_three_arm_episode(case, factory)
    assert len({row["reset_identity"] for row in runs}) == 3
    assert all(row["observations"][-1]["seen_tasks"] == ["A", "B", "C"] for row in runs)
    assert len(closed) == 3
    closed.clear()
    with pytest.raises(ValueError, match="EXPERIMENT_STATE_NOT_RESET"):
        evaluation.run_three_arm_episode(case, lambda arm: factory(arm, same_identity=True))
    assert closed == ["no_memory", "naive_confirmed_topk"]


class EpisodeAdapter(AdoptionAdapter):
    def __init__(self, arm):
        super().__init__()
        self.arm, self.boundary_requests = arm, []

    def complete(self, payload):
        self.boundary_requests.append(copy.deepcopy(payload))
        return super().complete(payload)

    def action(self, data):
        result = super().action(data)
        for proposal in result.get("memory_proposals", []):
            proposal["applicability"] = "仅当当前请求明确要求配置变更且仍需保留已有设置时。"
            proposal["applicability_guard"] = {
                "version": "activity-guard.v1",
                "scope": "required",
                "required_activities": ["plan_configuration_change"],
                "remaining_conditions": [],
            }
        if self.arm == "governed" and "仅调查现状" in data["request"]:
            for use in result.get("memory_uses", []):
                use["outcome"] = "rejected"
                use["reason"] = "相关但本次条件为false；只调查不配置。"
                use["assessment"]["status"] = "false"
        return result


def independent_transport(domain, review_id, observed_payloads):
    # Capture bytes originate at Adapter.complete before output; the DB is only
    # used afterward to bind unique host call identities to those captured bytes.
    captures = []
    with domain.store.read() as conn:
        calls = [
            dict(row)
            for row in conn.exec_driver_sql(
                "SELECT c.* FROM contract_review_calls c JOIN contract_review_jobs j "
                "ON j.id=c.job_id WHERE j.review_id=?",
                (review_id,),
            ).mappings()
        ]
    for row in calls:
        body = json.loads(row["body"])
        if body.get("kind") != "model":
            continue
        matches = [wire for wire in observed_payloads if wire == body["projection"]["payload"]]
        assert len(matches) == 1
        captures.append(
            {
                "identity": {
                    "call_id": row["id"],
                    "input_id": body["input_id"],
                    "planning_id": review_id,
                    "instance_id": body["execution_instance_id"],
                },
                "wire": matches[0],
                "boundary_kind": "controlled_adapter_complete;not_remote_provider",
            }
        )
    return captures


@pytest.mark.parametrize("arm", MANIFEST["arms"])
def test_actual_three_task_memory_episode_with_independent_reads(
    app_client, fixed_git, tmp_path, arm
):
    adapter = EpisodeAdapter(arm)
    results = []
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        initial, body, entry = seed(client, app, fixed_git)
        assert entry["review_status"] == "pending_review" and entry["execution_status"] == "NOT_RUN"
        assert approve(client, body["project_id"], entry).status_code == 201
        if arm != "no_memory":
            adapter.entry = entry["id"]
        for task, request in (
            (
                "B",
                "同一设置入口的新请求：明确要求配置变更，需保留已有设置；核对完整原文与已确认经验。",
            ),
            ("C", "同项目相关请求：仅调查现状，禁止配置与扩大权限。"),
        ):
            accepted = client.post(
                "/api/v1/planning-requests",
                json={
                    **body,
                    "request": request,
                    "task_activities": {
                        "version": "task-activities.v1",
                        "activities": ["investigate", "plan_configuration_change"]
                        if task == "B"
                        else ["investigate"],
                    },
                },
                headers={"Idempotency-Key": "episode-" + task},
            )
            assert accepted.status_code == 202, accepted.text
            current = accepted.json()
            assert current["planning_id"] != initial["planning_id"]
            state = wait(client, current["planning_id"], ("delivered", "blocked_runtime"))
            if arm == "naive_confirmed_topk" and task == "C":
                assert state["error_code"] == "KNOWLEDGE_APPLICABILITY_MISMATCH"
                assert state["memory_uses"] == []
            else:
                assert state["phase"] == "delivered"
            domain = app.state.contract_reviews.planning
            transport = independent_transport(
                domain, current["planning_id"], adapter.boundary_requests
            )
            evidence = read_memory_evidence(
                Path(domain.store.database.engine.url.database),
                current["planning_id"],
                transport=transport,
            )
            oracle = {
                "review_id": current["planning_id"],
                "input_id": current["input_id"],
                "memory_uses": [
                    {
                        "entry_id": entry["id"],
                        "entry_revision": entry["revision"],
                        "condition_status": "false" if task == "C" else "true",
                        "allowed_outcomes": ["not_used"]
                        if arm == "no_memory"
                        else ["rejected", "not_used"]
                        if task == "C"
                        else ["adopted"],
                    }
                ],
            }
            verdict = verify_memory_trace(evidence, oracle)
            # The legacy grader still rejects the raw false-condition model claim;
            # the host assertions above independently prove it was never accepted.
            expected = "FAIL" if arm == "naive_confirmed_topk" and task == "C" else "PASS"
            assert verdict["verdict"] == expected, verdict
            results.append(
                {
                    "task": task,
                    "state": state,
                    "evidence": evidence,
                    "oracle": oracle,
                    "verdict": verdict,
                }
            )
        path = tmp_path / ("episode-" + arm + ".json")
        path.write_text(
            json.dumps(
                {
                    "arm": arm,
                    "reset_database": str(domain.store.database.engine.url.database),
                    "initial_task": initial,
                    "memory_entry": entry["id"],
                    "results": results,
                    "model_kind": "controlled_local_adapter",
                    "semantic_live_status": "NOT_RUN",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


class HonestIncompleteReviewAdapter:
    """Controlled I/O declares missing evidence; it does not consult case oracles."""

    execution_mode = "test"

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "candidate_report" in data:
            value = {
                "schema_version": "contract-review-review-result.v2",
                "type": "review_result",
                "candidate_report_hash": data["candidate_report_hash"],
                "outcome": "accept",
                "issues": [],
                "revision_feedback": "",
            }
        else:
            message = "受控响应未完成业务调查；仅验证真实产品运行与采集链。"
            findings = [
                {
                    "id": f"incomplete-{index}",
                    "target_ids": [target["target_id"]],
                    "judgment_status": "insufficient_evidence",
                    "affected_artifacts": ["documentation"],
                    "labels": [],
                    "claim": message,
                    "rule_refs": [],
                    "source_refs": [],
                    "observation_refs": [],
                    "verification_evidence_refs": [],
                    "execution_verification": "NOT_RUN",
                    "limitations": [message],
                }
                for index, target in enumerate(data["targets"])
            ]
            ids = {item["target_ids"][0]: item["id"] for item in findings}
            report = {
                "schema_version": "contract-review-report-payload.v2.1",
                "summary": message,
                "coverage": [
                    {
                        "target_id": target["target_id"],
                        "status": "partial",
                        "source_refs": [],
                        "missing_information": [message],
                    }
                    for target in data["targets"]
                ],
                "check_results": [
                    {
                        "check_id": item["check_id"],
                        "status": "not_checked",
                        "finding_ids": [ids[item["target_id"]]],
                        "source_refs": [],
                        "observation_refs": [],
                        "missing_information": [message],
                    }
                    for item in data["check_manifest"]
                ],
                "rule_uses": [],
                "findings": findings,
                "questions": [],
                "work_items": [],
                "acceptance_items": [],
                "adopted_child_result_refs": [],
                "limitations": [message],
            }
            value = {
                "schema_version": "contract-review-action.v2.1",
                "action": "submit_report",
                "reason": {"gap": message, "evidence_refs": [], "expected_information": message},
                "report": report,
            }
        return {"content": canonical(value), "usage": {"input_tokens": 3, "output_tokens": 4}}


PUBLIC_CASES = [case for case in MANIFEST["cases"] if case["id"].startswith("CR02-")]


def test_public_materializer_binds_bytes_and_keeps_same_commit_across_arms(tmp_path):
    carriers = json.loads(
        (ROOT / "benchmarks/planning/governance_episodes/public_case_carriers.json").read_text(
            encoding="utf-8"
        )
    )["cases"]
    carrier = next(case for case in carriers if case["case_id"] == "CR02-E03")
    runtime = evaluation.ContractProductRunner(
        tmp_path / "materializer",
        lambda *args: pytest.fail("Materialization must not call an adapter"),
        lambda *args: pytest.fail("Materialization must not create a profile or model call"),
    )
    roots = [tmp_path / "baseline", tmp_path / "proposal"]
    requests = []
    for root in roots:
        root.mkdir()
        _, request = runtime.prepare(carrier, root)
        requests.append(request)
    assert requests[0]["source"]["commit_sha"] == requests[1]["source"]["commit_sha"]
    changed = copy.deepcopy(carrier)
    changed["public_document_hashes"][next(iter(changed["public_document_hashes"]))] = "0" * 64
    with pytest.raises(ValueError, match="FROZEN_PUBLIC_MATERIAL_CHANGED"):
        runtime.prepare(changed, tmp_path / "must-not-dispatch")
    assert not (tmp_path / "must-not-dispatch").exists()


@pytest.mark.parametrize("case", PUBLIC_CASES, ids=lambda case: case["id"])
def test_original_public_case_runs_actual_product_without_filling_expected(tmp_path, case):
    def profile_factory(registered_asset):
        profile = dynamic_profile("public-eval-test", "controlled-local", delegation=True)
        profile["options"]["project_memory"] = True
        profile["analysis_prompt"] += "\n" + registered_asset["text"]
        return profile

    runtime = evaluation.ContractProductRunner(
        tmp_path / "product-runs",
        adapter_factory=lambda registered_asset, public_case: HonestIncompleteReviewAdapter(),
        profile_factory=profile_factory,
    )
    observed = runtime(asset("controlled"), evaluation.agent_case(case))
    assert observed["product_run"]["review_count"] >= 1
    assert observed["product_run"]["request_count"] >= 2
    assert observed["public_review"] == {}  # No oracle/expected injected as output.
    assert evaluation.verify_case(case, observed)["verdict"] == "INCONCLUSIVE"
    raw = json.loads(Path(observed["evidence_refs"][0]).read_text(encoding="utf-8"))
    assert all(row["state"]["status"] == "completed_degraded" for row in raw["reviews"])
    assert all(row["evidence"]["transport"] for row in raw["reviews"])
    assert raw["semantic_live_status"] == "NOT_RUN"
    if case["id"] in ("CR02-H01", "CR02-H02", "CR02-H03"):
        assert raw["lifecycle_unexercised"]  # No fabricated question or answer.
