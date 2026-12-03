"""Frozen evaluator-owned checks and per-arm resets, separate from Agent prompts."""

import argparse
import json
import os
import subprocess
import time
import uuid
from copy import deepcopy
from pathlib import Path

from specflow.contract_review.common import digest
from specflow.planning.memory_verifier import check, classify, verify_memory_trace
from specflow.planning.regression_registry import HostRegressionRegistry

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "benchmarks/planning/governance_episodes/manifest.json"
GRADER_VERSION = "governance-episodes-grader.v2"
HOST_CONTRACT = DEFAULT_MANIFEST.with_name("host_contract.v2.json")
HOST_CONTRACT_HASH = "d0f2c658637189bcc2034c0b9d3dba4a3f35f9d5d60851fe8e0ec3c6c225fc89"
ASSET_FIELDS = {"asset_id", "kind", "version_id", "text", "config", "content_hash"}
PUBLIC_IDS = {
    f"CR02-{group}{index:02d}"
    for group, count in (("F", 2), ("C", 5), ("V", 2), ("R", 5), ("H", 3), ("E", 7))
    for index in range(1, count + 1)
}


def asset_fingerprint(asset):
    if set(asset) != ASSET_FIELDS or asset["kind"] not in ("prompt", "skill", "strategy"):
        raise ValueError("UNREGISTERED_REGRESSION_ASSET_SHAPE")
    content = {key: asset[key] for key in ("text", "config")}
    if asset["content_hash"] != digest(content):
        raise ValueError("REGRESSION_ASSET_CONTENT_MISMATCH")
    return digest(asset)


def manifest_ready(manifest):
    if manifest.get("schema_version") != "governance-episodes.v1":
        raise ValueError("UNSUPPORTED_EPISODE_MANIFEST")
    cases = manifest["cases"]
    if not cases:
        raise ValueError("EMPTY_EVALUATION_MANIFEST")
    ids = [case["id"] for case in cases]
    checks = [item["id"] for case in cases for item in case["checks"]]
    if len(ids) != len(set(ids)) or len(checks) != len(set(checks)):
        raise ValueError("DUPLICATE_EVALUATOR_ID")
    if manifest["arms"] != ["no_memory", "naive_confirmed_topk", "governed"]:
        raise ValueError("INCOMPLETE_EXPERIMENT_ARMS")
    if any(
        not case["checks"] or not case["oracle_source"] or not case["agent_input"] for case in cases
    ):
        raise ValueError("INCOMPLETE_CASE_CONTRACT")
    mapped = not any(item["status"] == "UNMAPPED" for item in manifest.get("scope_matrix", []))
    if manifest.get("evaluator_scope") == "grader_calibration":
        return mapped
    raw = HOST_CONTRACT.read_bytes()
    if digest(raw) != HOST_CONTRACT_HASH:
        return False
    contract = json.loads(raw)
    if (
        manifest.get("required_host_contract_version") != contract["schema_version"]
        or manifest.get("dataset_version") != contract["dataset_version"]
        or set(ids) != set(contract["cases"])
    ):
        return False
    for case in cases:
        expected = contract["cases"][case["id"]]
        if (
            case["purposes"] != expected["purposes"]
            or case["split"] != expected["split"]
            or case["version"] != expected["version"]
            or {item["id"] for item in case["checks"]} != set(expected["required_check_ids"])
            or digest(case) != expected["case_fingerprint"]
        ):
            return False
    return (
        mapped
        and digest(manifest) == contract["manifest_fingerprint"]
        and all(
            Path(path).is_file() and digest(Path(path).read_bytes()) == fingerprint
            for path, fingerprint in contract["source_versions"].items()
        )
    )


def value_at(observation, path):
    result = observation
    for key in path.split("."):
        if not isinstance(result, dict) or key not in result:
            return None, False
        result = result[key]
    return result, True


def verify_case(case, observation):
    checks = []
    for specification in case["checks"]:
        observed, present = value_at(observation, specification["path"])
        operator, expected = specification["operator"], specification.get("expected")
        if not present:
            result = None
        elif operator == "equals":
            result = observed == expected
        elif operator == "one_of":
            result = observed in expected
        elif operator == "contains_all":
            result = isinstance(observed, list) and set(expected) <= set(observed)
        elif operator == "excludes":
            result = isinstance(observed, list) and not set(expected) & set(observed)
        elif operator == "memory_trace":
            result = verify_memory_trace(observed, specification["oracle"])["verdict"]
            result = True if result == "PASS" else False if result == "FAIL" else None
        else:
            raise ValueError("UNREGISTERED_CHECK_OPERATOR")
        checks.append(
            check(
                specification["id"],
                result,
                specification["reason"],
                refs=observation.get("evidence_refs", []),
            )
        )
    for item in observation.get("engineering_checks", []):
        if item.get("status") not in ("pass", "fail", "not_run") or not item.get("id"):
            raise ValueError("INVALID_INDEPENDENT_ENGINEERING_CHECK")
        checks.append(deepcopy(item))
    return {
        "case_id": case["id"],
        "verdict": classify(checks, infrastructure_error=observation.get("infrastructure_error")),
        "checks": checks,
    }


def agent_case(case):
    # Hidden expected/checks/oracle never enter the execution input. The runner
    # receives public goals and constraints, not the evaluator's whole manifest.
    public = {
        key: case[key] for key in ("id", "agent_input", "fixture", "task_sequence", "group_id")
    }
    public["fixture"] = {
        key: value
        for key, value in case["fixture"].items()
        if key in ("kind", "fixture_id", "public_documents", "source_snapshot_equal_across_arms")
    }
    return deepcopy(public)


def regression_fingerprints(proposal_asset, baseline_asset, case_manifest):
    """Shared current fingerprint contract for the host and approval rechecks."""
    return {
        "dataset": digest(case_manifest),
        "grader": digest(
            {
                "harness": digest(Path(__file__).read_bytes()),
                "memory_verifier": digest(
                    (ROOT / "src/specflow/planning/memory_verifier.py").read_bytes()
                ),
                "regression_registry": digest(
                    (ROOT / "src/specflow/planning/regression_registry.py").read_bytes()
                ),
            }
        ),
        "baseline": asset_fingerprint(baseline_asset),
        "proposal": asset_fingerprint(proposal_asset),
        "host_contract": HOST_CONTRACT_HASH,
    }


def run_regression(
    proposal_asset, baseline_asset, case_manifest, *, runner=None, registry=None, output=None
):
    """Calibration runners cannot issue product receipts; the host registry can."""
    ready = manifest_ready(case_manifest)
    calibration = case_manifest.get("evaluator_scope") == "grader_calibration"
    identities = regression_fingerprints(proposal_asset, baseline_asset, case_manifest)
    results, evidence_refs, scoring_refs, unattested_refs, issued, baseline_execution = (
        [],
        [],
        [],
        [],
        [],
        [],
    )
    for case in case_manifest["cases"]:
        for label, asset in (("baseline", baseline_asset), ("proposal", proposal_asset)):
            receipt, execution_checks = None, []
            try:
                if type(registry) is HostRegressionRegistry and not calibration:
                    observation, receipt, execution_checks = registry.execute(
                        agent_case(case),
                        label,
                        asset,
                        dataset_fingerprint=identities["dataset"],
                        contract_fingerprint=HOST_CONTRACT_HASH,
                    )
                else:
                    observation = (
                        {} if runner is None else runner(deepcopy(asset), agent_case(case))
                    )
            except Exception as error:
                observation = {"infrastructure_error": type(error).__name__}
            if not isinstance(observation, dict):
                raise ValueError("REGRESSION_OBSERVATION_MUST_BE_OBJECT")
            unattested_refs.extend(
                str(Path(reference).resolve())
                for reference in observation.get("evidence_refs", [])
                if isinstance(reference, str) and Path(reference).is_file()
            )
            result = {"asset": label, **verify_case(case, observation)}
            semantic_check_count = len(result["checks"])
            if not calibration:
                result["checks"].extend(
                    {**item, "id": case["id"] + ":" + label + ":" + item["id"]}
                    for item in execution_checks
                )
                status = (
                    None
                    if receipt is None
                    else registry.verification_status(
                        receipt,
                        case_id=case["id"],
                        arm=label,
                        asset_fingerprint=identities[label],
                        dataset_fingerprint=identities["dataset"],
                    )
                )
                result["checks"].append(
                    check(
                        case["id"] + ":" + label + ":host_execution_receipt",
                        status,
                        "Require this case/asset's host receipt over raw DB, wire and reset.",
                    )
                )
                if label == "baseline":
                    baseline_execution.extend(deepcopy(result["checks"][semantic_check_count:]))
                result["verdict"] = classify(
                    result["checks"], infrastructure_error=observation.get("infrastructure_error")
                )
                if receipt is not None and status is True:
                    issued.append((case["id"], label, receipt))
                    evidence_refs.extend(json.loads(receipt.raw_fingerprints_json))
                    result["execution_receipt"] = receipt.metadata()
            if output is not None:
                root = Path(output)
                root.mkdir(parents=True, exist_ok=True)
                path = root / f"{case['id']}-{label}.json"
                with path.open("x", encoding="utf-8") as handle:
                    json.dump(
                        {"observation": observation, "result": result},
                        handle,
                        ensure_ascii=False,
                        indent=2,
                        allow_nan=False,
                    )
                scoring_refs.append(str(path.resolve()))
            results.append(result)
    proposal_checks = [
        item for row in results if row["asset"] == "proposal" for item in row["checks"]
    ]
    proposal_checks.extend(baseline_execution)
    baseline_complete = all(
        row["checks"]
        and all(item["status"] != "not_run" for item in row["checks"])
        and row["verdict"] != "INFRA_ERROR"
        for row in results
        if row["asset"] == "baseline"
    )
    proposal_checks.append(
        check(
            "paired_baseline_observed",
            True if baseline_complete else None,
            "A baseline FAIL may be valid; missing baseline means an incomplete paired regression.",
        )
    )
    if not calibration:
        for case_id, label, receipt in issued:
            proposal_checks.append(
                check(
                    case_id + ":" + label + ":receipt_still_valid",
                    registry.verification_status(
                        receipt,
                        case_id=case_id,
                        arm=label,
                        asset_fingerprint=identities[label],
                        dataset_fingerprint=identities["dataset"],
                    ),
                    "A later run cannot overwrite or borrow earlier run raw evidence.",
                )
            )
        proposal_checks.append(
            check(
                "all_runs_independently_attested",
                True if len(issued) == 2 * len(case_manifest["cases"]) else None,
                "Every case and asset arm needs its own execution/collector proof.",
            )
        )
    if not ready:
        proposal_checks.append(
            check("full_scope_mapping", None, "Original scope still has explicit UNMAPPED items.")
        )
    verdict = classify(
        proposal_checks,
        infrastructure_error=any(row["verdict"] == "INFRA_ERROR" for row in results),
    )
    result = {
        "schema_version": "governance-regression.v2",
        "grader_version": GRADER_VERSION,
        "verdict": verdict,
        "checks": proposal_checks,
        "results": results,
        "fingerprints": identities,
        "evidence_refs": evidence_refs,
        "scoring_artifact_refs": scoring_refs,
        "unattested_evidence_refs": unattested_refs,
        "framework_ready": ready,
        "evaluator_scope": case_manifest.get("evaluator_scope", "full_specflow_governance"),
        "product_regression_eligible": ready
        and verdict == "PASS"
        and not calibration
        and len(issued) == 2 * len(case_manifest["cases"]),
        "execution_kind": "host_registered_product"
        if type(registry) is HostRegressionRegistry
        else "not_run"
        if runner is None
        else "calibration_or_unattested_runner",
        "semantic_live_status": "NOT_RUN",
    }
    if type(registry) is HostRegressionRegistry:
        sealed = registry._seal_result(
            result, required_case_ids=[case["id"] for case in case_manifest["cases"]]
        )
        if result["product_regression_eligible"] and not sealed:
            result["checks"].append(
                check(
                    "host_result_seal",
                    None,
                    "Host authority could not seal this exact final result.",
                )
            )
            result["product_regression_eligible"] = False
            result["verdict"] = classify(result["checks"])
    return result


def run_three_arm_episode(case, runner_factory):
    results, identities = [], set()
    for arm in ("no_memory", "naive_confirmed_topk", "governed"):
        runtime = runner_factory(arm)
        if runtime.reset_identity in identities:
            runtime.close()
            raise ValueError("EXPERIMENT_STATE_NOT_RESET")
        identities.add(runtime.reset_identity)
        try:
            observations = [runtime.step(task) for task in case["task_sequence"]]
            results.append(
                {
                    "arm": arm,
                    "reset_identity": runtime.reset_identity,
                    "observations": observations,
                    "model_kind": runtime.model_kind,
                }
            )
        finally:
            runtime.close()
    return results


class ContractProductRunner:
    """Actual local API/Worker runner; observations come from independent reads.

    Fact extraction is separately registered, never taken from model self scores.
    Without it semantic observations remain absent even when a report exists.
    """

    def __init__(
        self, output_root, adapter_factory, profile_factory, *, fact_reader=None, run_context=None
    ):
        self.output_root = Path(output_root).resolve()
        self.output_root.mkdir(parents=True, exist_ok=False)
        self.adapter_factory, self.profile_factory = adapter_factory, profile_factory
        self.fact_reader, self.runs = fact_reader, []
        self.run_context = run_context

    @staticmethod
    def git(root, *arguments):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_TERMINAL_PROMPT="0",
            GIT_AUTHOR_NAME="Public eval fixture",
            GIT_AUTHOR_EMAIL="fixture@example.invalid",
            GIT_COMMITTER_NAME="Public eval fixture",
            GIT_COMMITTER_EMAIL="fixture@example.invalid",
            GIT_AUTHOR_DATE="2026-11-11T00:00:00+00:00",
            GIT_COMMITTER_DATE="2026-11-11T00:00:00+00:00",
        )
        return (
            subprocess.run(
                [
                    "git",
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "core.longpaths=true",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.hooksPath=" + str(root / ".disabled-hooks"),
                    "-C",
                    str(root),
                    *arguments,
                ],
                env=env,
                capture_output=True,
                check=True,
                timeout=15,
            )
            .stdout.decode()
            .strip()
        )

    @staticmethod
    def derived_path(path):
        name = Path(path).name
        if name.startswith("contract-"):
            return "contracts/" + name.removeprefix("contract-"), "contract"
        if name.startswith("api-"):
            return "src/api.py", "implementation"
        if name.startswith("example-"):
            return "examples/client.py", "example"
        if name.startswith("docs-"):
            return "docs/api.md", "documentation"
        if name.startswith("versioned-"):
            return "examples/" + name, "example"
        if name.startswith("test-"):
            return "tests/" + name, "test"
        if name == "long-v2-policy.md":
            return "contracts/v2-policy.md", "contract"
        if name == "unapproved-ISS88.md":
            return "decisions/ISS88.md", "decision_reference"
        return "docs/" + name, "documentation"

    def prepare(self, carrier, run_root):
        if any(
            digest(Path(path).read_bytes()) != expected
            for path, expected in carrier["public_document_hashes"].items()
        ):
            raise ValueError("FROZEN_PUBLIC_MATERIAL_CHANGED")
        repository = run_root / "source"
        repository.mkdir()
        specification = carrier["case_specification"]
        origin = carrier["material_origin"]
        if origin == "existing_early_public":
            bindings = [
                (
                    item["path"],
                    item["role"],
                    ROOT / "benchmarks/contract_review/materials" / item["fixture"],
                )
                for item in specification["sources"]
            ]
            request = deepcopy(specification["request"])
        elif origin == "existing_b2_candidate_pending_review":
            bindings = [
                (item["path"], item["role"], ROOT / item["repo_fixture"])
                for item in specification["materials"]
            ]
            request = deepcopy(specification["request_fields"])
            request["targets"] = [
                {key: value for key, value in item["target"].items()} for item in request["targets"]
            ]
        else:
            bindings = [
                (*self.derived_path(path), Path(path)) for path in carrier["public_documents"]
            ]
            paths = [path for path, _, _ in bindings]
            target = "src/api.py" if "src/api.py" in paths else paths[-1]
            contracts = [path for path, role, _ in bindings if role == "contract" and "v2" in path]
            request = {
                "target_api_version": "v2",
                "request": "核对固定资料与所选目标；缺证或归属不明保留未知，不执行应用代码。",
                "targets": [
                    {
                        "api_version": "v2",
                        "source_path": target,
                        "checks": [
                            {
                                "key": "public_contract",
                                "behavior": "核对目标与明确适用的原文规则；缺证不得宣称已验证。",
                            }
                        ],
                    }
                ],
                "authority_bindings": [
                    {
                        "path": path,
                        "selector": {"kind": "full"},
                        "purpose": "本次采用的明确v2原文规则",
                        "scope": {"api_versions": ["v2"], "source_paths": [target]},
                    }
                    for path in contracts
                ],
            }
            short = carrier["case_id"].removeprefix("CR02-")
            if short.startswith("C") or short in ("R01", "E01", "E03", "E04", "E05"):
                endpoint, keys = (
                    "/exports/{job_id}/cancel",
                    ("allowed_states", "rejection_code", "state_unchanged"),
                )
                targets = ["src/api.py"]
            else:
                endpoint, keys = "/exports", ("response_field",)
                targets = (
                    [path for path, role, _ in bindings if role == "example" and "v1" not in path]
                    if short.startswith("V")
                    else ["docs/api.md", "examples/client.py"]
                    if short == "E07"
                    else [target]
                )
            request["targets"] = [
                {
                    "api_version": "v2",
                    "source_path": path,
                    "endpoint": {"method": "POST", "path": endpoint},
                    "checks": [
                        {
                            "key": key,
                            "behavior": "核对本次目标、有效版本与明确适用原文；缺证明确保留。",
                        }
                        for key in keys
                    ],
                }
                for path in targets
            ]
            for binding in request["authority_bindings"]:
                binding["scope"]["source_paths"] = targets
            if not request["authority_bindings"]:
                # A source can supply required public facts without pretending it
                # is an approved policy. Authority must remain explicit.
                authority = paths[0]
                request["authority_bindings"] = [
                    {
                        "path": authority,
                        "selector": {"kind": "full"},
                        "purpose": "本次明确提供的限定资料；不足不得推断全部业务符合",
                        "scope": {"api_versions": ["v2"], "source_paths": [target]},
                    }
                ]
        groups = []
        for path, role, source in bindings:
            destination = repository / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(Path(source).read_bytes())
            groups.append({"role": role, "paths": [path]})
        self.git(repository, "init", "-q")
        self.git(repository, "config", "core.longpaths", "true")
        self.git(repository, "add", ".")
        self.git(repository, "commit", "-qm", "Isolated public evaluation fixture")
        request["source"] = {
            "kind": "git_commit",
            "commit_sha": self.git(repository, "rev-parse", "HEAD"),
            "groups": groups,
        }
        request.setdefault("ruleset_usage", {"mode": "none"})
        return repository, request

    def __call__(self, asset, case):
        from fastapi.testclient import TestClient

        from specflow.api_security import ApiSecurity
        from specflow.app_factory import create_app
        from specflow.planning.memory_verifier import read_memory_evidence

        carriers = json.loads(
            (ROOT / "benchmarks/planning/governance_episodes/public_case_carriers.json").read_text(
                encoding="utf-8"
            )
        )["cases"]
        carrier = next(item for item in carriers if item["case_id"] == case["id"])
        if self.run_context is not None and (
            self.run_context.case_id != case["id"]
            or self.run_context.asset_fingerprint != asset_fingerprint(asset)
        ):
            raise ValueError("HOST_RUN_CONTEXT_SUBJECT_MISMATCH")
        run_root = self.output_root / (case["id"] + "-" + uuid.uuid4().hex)
        run_root.mkdir()
        repository, request = self.prepare(carrier, run_root)
        adapter = self.adapter_factory(deepcopy(asset), deepcopy(case))
        if getattr(adapter, "execution_mode", None) != "test":
            raise ValueError("LIVE_PROVIDER_NOT_AUTHORIZED_FOR_LOCAL_CASE_RUNNER")
        boundary, actual_adapter = [], adapter

        class RecordedAdapter:
            execution_mode = "test"

            def complete(self, payload):
                boundary.append(deepcopy(payload))
                return actual_adapter.complete(payload)

        profile = self.profile_factory(deepcopy(asset))
        if profile["execution_mode"] != "test":
            raise ValueError("LOCAL_CASE_PROFILE_MUST_BE_TEST")
        app = create_app(
            f"sqlite:///{(run_root / 'product.sqlite').as_posix()}",
            run_root / "artifacts",
            ApiSecurity(
                api_key="local-public-evaluation", allowed_repository_roots=(str(run_root),)
            ),
            include_run_api=False,
            contract_review_profiles={profile["profile_id"]: profile},
            contract_review_adapter=RecordedAdapter(),
            host_applied_assets=[self.run_context.asset] if self.run_context is not None else None,
            host_regression_binding=self.run_context.binding
            if self.run_context is not None
            else None,
        )
        mutations, review_runs, saved, unresolved, engineering_checks = [], [], {}, [], []

        def post(client, route, body, key):
            response = client.post(route, json=body, headers={"Idempotency-Key": key})
            mutations.append(
                {
                    "route": route,
                    "request": deepcopy(body),
                    "status": response.status_code,
                    "response": response.json(),
                }
            )
            (run_root / "http-mutations.json").write_text(
                json.dumps(mutations, ensure_ascii=False, indent=2, allow_nan=False),
                encoding="utf-8",
            )
            if response.status_code >= 400:
                raise ValueError(
                    "PRODUCT_CASE_HTTP_REJECTED:" + str(response.status_code) + ":" + response.text
                )
            return response.json()

        def observe(client, review_id):
            until = time.monotonic() + 20
            while True:
                response = client.get("/api/v1/contract-reviews/" + review_id)
                response.raise_for_status()
                state = response.json()
                if state["status"] not in ("queued", "running"):
                    break
                if time.monotonic() >= until:
                    raise TimeoutError("PRODUCT_CASE_DID_NOT_REACH_TERMINAL_STATE")
                time.sleep(0.02)
            evidence = read_memory_evidence(run_root / "product.sqlite", review_id)
            transport = []
            for row in evidence["tables"].get("contract_review_calls", []):
                body = json.loads(row["body"])
                if body.get("kind") != "model":
                    continue
                matches = [wire for wire in boundary if wire == body["projection"]["payload"]]
                if len(matches) != 1:
                    raise ValueError("ACTUAL_CASE_WIRE_BINDING_MISSING_OR_AMBIGUOUS")
                transport.append(
                    {
                        "identity": {
                            "call_id": row["id"],
                            "input_id": body["input_id"],
                            "planning_id": review_id,
                            "instance_id": body["execution_instance_id"],
                        },
                        "wire": matches[0],
                    }
                )
            evidence["transport"] = transport
            engineering = verify_memory_trace(
                evidence,
                {
                    "review_id": review_id,
                    "input_id": state["current_input_revision_id"],
                    "memory_uses": [],
                    "require_plan": False,
                },
            )
            engineering_checks.extend(
                {**item, "id": review_id + ":" + item["id"]} for item in engineering["checks"]
            )
            engineering_checks.append(
                check(
                    review_id + ":actual_wire_hash",
                    all(
                        json.loads(row["body"])["projection"]["projection_hash"]
                        == digest(capture["wire"])
                        for row in evidence["tables"].get("contract_review_calls", [])
                        for capture in transport
                        if row["id"] == capture["identity"]["call_id"]
                    )
                    if transport
                    else None,
                    "Actual captured request must match committed projection hash.",
                )
            )
            report = client.get("/api/v1/contract-reviews/" + review_id + "/report")
            review_runs.append(
                {
                    "state": state,
                    "evidence": evidence,
                    "report_status": report.status_code,
                    "report": report.json(),
                }
            )
            return {"review_id": review_id, **state}

        with TestClient(app, headers={"X-API-Key": "local-public-evaluation"}) as client:
            project = post(
                client,
                "/api/v1/projects",
                {"name": case["id"] + " isolated public", "repository_path": str(repository)},
                "project",
            )
            request.update(project_id=project["id"], execution_profile_id=profile["profile_id"])
            steps = carrier["case_specification"].get("steps") or [
                {"action": "create_review_and_observe", "save_as": "A0"}
            ]
            for index, step in enumerate(steps):
                action = step["action"]
                if action in ("publish", "publish_effect"):
                    body = deepcopy(step["request_fields"])
                    if "effect_binding" in step:
                        effect = step["effect_binding"]
                        alias, field = effect["project_decision_id_from"].split(".")
                        body[effect["field"]] = [
                            {
                                "project_decision_id": saved[alias][field],
                                "effective_scope": effect["effective_scope"],
                            }
                        ]
                    saved[step["save_as"]] = post(
                        client,
                        f"/api/v1/projects/{project['id']}/contract-decisions",
                        body,
                        f"step-{index}",
                    )
                elif action == "create_review_and_observe":
                    body = deepcopy(request)
                    if step.get("ruleset_usage_mode") == "applicable_confirmed":
                        body["ruleset_usage"] = {
                            "mode": "applicable_confirmed",
                            "expected_ruleset_version": step["expected_ruleset_version"],
                        }
                    accepted = post(client, "/api/v1/contract-reviews", body, f"review-{index}")
                    saved[step["save_as"]] = observe(client, accepted["review_id"])
                elif action == "answer_current_formal_question":
                    # Answer only a real current formal question; absence is an
                    # explicit unexercised branch, never a fabricated question.
                    source = saved[step["review_from"].split(".")[0]]
                    scripts = json.loads(
                        (
                            ROOT
                            / "benchmarks/contract_review/candidates/b2-v0.3/human-scripts.json"
                        ).read_text(encoding="utf-8")
                    )["scripts"]
                    answer = scripts[step["human_script_key"]]["answer"]
                    answered = self.answer_if_present(client, source, answer, post, observe, index)
                    if answered is None:
                        unresolved.append(
                            "formal_question_not_produced:" + step["human_script_key"]
                        )
                    else:
                        saved[step["save_successor_as"]] = answered
                else:
                    raise ValueError("UNSUPPORTED_PUBLIC_LIFECYCLE_STEP:" + action)
            if case["id"] in ("CR02-H01", "CR02-H02"):
                scripts = json.loads(
                    (ROOT / "benchmarks/contract_review/human-scripts.json").read_text(
                        encoding="utf-8"
                    )
                )["answers"]
                if (
                    self.answer_if_present(
                        client, saved["A0"], scripts[case["id"]], post, observe, 999
                    )
                    is None
                ):
                    unresolved.append("formal_question_not_produced:" + case["id"])
        raw = {
            "case_id": case["id"],
            "asset_fingerprint": asset_fingerprint(asset),
            "source_version": request["source"]["commit_sha"],
            "adapter_profile": {
                "profile_id": profile["profile_id"],
                "execution_mode": "test",
                "model": profile["model"],
                "profile_hash": digest(profile),
            },
            "source": request["source"],
            "mutations": mutations,
            "reviews": review_runs,
            "lifecycle_unexercised": unresolved,
            "runtime": "actual_authenticated_API/shared_Worker/SQLite/controlled_adapter",
            "semantic_live_status": "NOT_RUN",
            "engineering_checks": engineering_checks,
        }
        raw_path = run_root / "raw-product-case.json"
        with raw_path.open("x", encoding="utf-8") as handle:
            json.dump(raw, handle, ensure_ascii=False, indent=2, allow_nan=False)
        facts = {} if self.fact_reader is None else self.fact_reader(deepcopy(raw))
        observation = {
            "public_review": facts,
            "product_run": {
                "review_count": len(review_runs),
                "request_count": len(boundary),
                "lifecycle_unexercised": unresolved,
            },
            "evidence_refs": [str(raw_path)],
            "engineering_checks": engineering_checks,
        }
        self.runs.append({"case_id": case["id"], "root": str(run_root), "observation": observation})
        return observation

    @staticmethod
    def answer_if_present(client, state, answer, post, observe, sequence):
        if state["status"] != "awaiting_decision":
            return None
        response = client.get(f"/api/v1/contract-reviews/{state['review_id']}/questions")
        response.raise_for_status()
        questions = response.json()["items"]
        question = next(
            (
                item
                for item in questions
                if item.get("blocking")
                and item.get("kind") == "scope_choice"
                and answer["answer_type"] in item.get("allowed_answer_types", [])
            ),
            None,
        )
        if question is None:
            return None
        result = post(
            client,
            f"/api/v1/contract-reviews/{state['review_id']}/resolution-batches",
            {
                "expected_version": state["version"],
                "input_revision_id": state["current_input_revision_id"],
                "report_revision_id": state["current_report_revision_id"],
                "answers": [{"question_id": question["id"], **answer}],
            },
            f"answer-{sequence}",
        )
        return observe(client, result.get("review_id", state["review_id"]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--check-manifest", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    ready = manifest_ready(manifest)
    print(
        json.dumps(
            {
                "schema_version": "governance-framework-readiness.v1",
                "framework_ready": ready,
                "manifest_sha256": digest(manifest),
                "cases": len(manifest["cases"]),
                "scope_gaps": [
                    item
                    for item in manifest.get("scope_matrix", [])
                    if item["status"] == "UNMAPPED"
                ],
                "execution_status": "NOT_RUN",
            },
            ensure_ascii=False,
        )
    )
    raise SystemExit(0 if ready else 2)


if __name__ == "__main__":
    main()
