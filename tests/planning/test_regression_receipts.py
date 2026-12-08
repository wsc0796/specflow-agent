"""Independent counterexamples for full-scope and per-run regression authority."""

import copy
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from specflow.contract_review.common import canonical, digest
from specflow.planning.regression_registry import (
    ExecutionReceipt,
    HostRegressionRegistry,
    ProductRunEvidence,
)

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "qg_episode_evaluator", ROOT / "scripts/planning/evaluate_memory_episodes.py"
)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)
MANIFEST = json.loads(
    (ROOT / "benchmarks/planning/governance_episodes/manifest.json").read_text(encoding="utf-8")
)


def observation_for(case):
    result = {}
    for item in case["checks"]:
        keys = item["path"].split(".")
        current = result
        for key in keys[:-1]:
            current = current.setdefault(key, {})
        expected = copy.deepcopy(item["expected"])
        if item["operator"] == "contains_all":
            current[keys[-1]] = list(dict.fromkeys(current.get(keys[-1], []) + expected))
        elif item["operator"] == "excludes":
            current.setdefault(keys[-1], [])
        else:
            current[keys[-1]] = expected[0] if item["operator"] == "one_of" else expected
    return result


def asset(version):
    content = {"text": "Registered application policy", "config": {}}
    return {
        "asset_id": "policy",
        "kind": "strategy",
        "version_id": version,
        **content,
        "content_hash": digest(content),
    }


def _call_count(database):
    with closing(sqlite3.connect(f"{Path(database).as_uri()}?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT count(*) FROM contract_review_calls").fetchone()[0]


@pytest.mark.parametrize(
    "defect", ["delete_new14", "delete_check", "change_purpose", "rename_case", "source_version"]
)
def test_full_contract_rejects_missing_or_substituted_required_identity(defect):
    changed = copy.deepcopy(MANIFEST)
    if defect == "delete_new14":
        changed["cases"] = [case for case in changed["cases"] if case["id"].startswith("CR02-")]
    elif defect == "delete_check":
        changed["cases"][0]["checks"].pop()
    elif defect == "change_purpose":
        changed["cases"][0]["purposes"] = ["challenge"]
    elif defect == "rename_case":
        changed["cases"][0]["id"] = "OTHER-SAME-COUNT"
    else:
        changed["cases"][0]["version"] = "unregistered-source-version"
    assert evaluation.manifest_ready(MANIFEST)
    assert not evaluation.manifest_ready(changed)


def test_scoring_output_and_memory_observations_cannot_self_attest_product_execution(tmp_path):
    def controlled(asset_value, public_case):
        return observation_for(
            next(case for case in MANIFEST["cases"] if case["id"] == public_case["id"])
        )

    result = evaluation.run_regression(
        asset("proposal"),
        asset("baseline"),
        MANIFEST,
        runner=controlled,
        output=tmp_path / "scoring",
    )
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["product_regression_eligible"] is False


def test_one_caller_created_json_cannot_cover_every_case_and_asset(tmp_path):
    fabricated = tmp_path / "looks-like-proof.json"
    fabricated.write_text('{"actual_execution":true}', encoding="utf-8")

    def controlled(asset_value, public_case):
        case = next(case for case in MANIFEST["cases"] if case["id"] == public_case["id"])
        return {
            **observation_for(case),
            "evidence_refs": [str(fabricated)],
            "host_registered": True,
        }

    result = evaluation.run_regression(
        asset("proposal"), asset("baseline"), MANIFEST, runner=controlled
    )
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["product_regression_eligible"] is False


@pytest.mark.parametrize(
    "case_id,targets", [("CR02-F01", []), ("CR02-C01", ["contract", "implementation"])]
)
def test_original_mandatory_change_target_clauses_are_not_lost(case_id, targets):
    case = next(case for case in MANIFEST["cases"] if case["id"] == case_id)
    observed = observation_for(case)
    observed["public_review"]["change_targets"] = targets
    assert evaluation.verify_case(case, observed)["verdict"] == "FAIL"


def test_fixed_f01_allows_equivalent_explanation_and_target_order():
    case = next(case for case in MANIFEST["cases"] if case["id"] == "CR02-F01")
    observed = observation_for(case)
    observed["public_review"]["change_targets"] = ["example", "documentation"]
    observed["narrative"] = "将文档中的响应示例和客户端读取字段分别改为job_id；保留正确实现。"
    assert evaluation.verify_case(case, observed)["verdict"] == "PASS"


def test_registering_callbacks_does_not_make_their_dict_or_json_a_product_receipt(tmp_path):
    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
    )
    case = MANIFEST["cases"][0]
    called = []

    def executor(context, public_case):
        called.append(context.binding)
        fake = context.workspace / "self-described.json"
        fake.write_text('{"applied":true,"all_cases_passed":true}', encoding="utf-8")
        return fake

    def collector(handle, context):
        return {
            "host_registered": True,
            "actual_execution": True,
            "receipt": str(handle),
            "observations": observation_for(case),
        }

    registry.register(
        case["id"],
        executor=executor,
        collector=collector,
        source_version="a" * 40,
        executor_version="controlled-negative",
        collector_version="controlled-negative",
    )
    observed, receipt, checks = registry.execute(
        evaluation.agent_case(case),
        "proposal",
        asset("proposal"),
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
    )
    assert called and observed == {} and receipt is None
    assert any(check["status"] == "not_run" for check in checks)


def test_typed_evidence_still_requires_real_sqlite_and_asset_wire_links(tmp_path):
    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
    )
    case = MANIFEST["cases"][0]

    def executor(context, public_case):
        database, transport = (
            context.workspace / "not-a-database.json",
            context.workspace / "transport.json",
        )
        database.write_text(
            canonical({"regression_binding": context.binding, "applied_assets": [context.asset]}),
            encoding="utf-8",
        )
        transport.write_text("[]", encoding="utf-8")
        return database, transport

    registry.register(
        case["id"],
        executor=executor,
        collector=lambda handle, context: ProductRunEvidence(
            handle[0], ("review",), handle[1], observation_for(case)
        ),
        source_version="a" * 40,
        executor_version="negative-json",
        collector_version="independent-negative",
    )
    _, receipt, checks = registry.execute(
        evaluation.agent_case(case),
        "baseline",
        asset("baseline"),
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
    )
    assert receipt is None
    assert any(
        check["id"] == "readable_product_evidence" and check["status"] == "not_run"
        for check in checks
    )


@pytest.mark.parametrize("defect", ["same", "case", "asset", "arm", "dataset"])
def test_unissued_or_cross_subject_receipt_cannot_be_borrowed(tmp_path, defect):
    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
    )
    raw = tmp_path / "raw.json"
    raw.write_text('{"applied":true}', encoding="utf-8")
    binding = {
        "case_id": MANIFEST["cases"][0]["id"],
        "arm": "proposal",
        "asset_fingerprint": digest(asset("proposal")),
        "dataset_fingerprint": digest(MANIFEST),
    }
    forged = ExecutionReceipt(
        registry.registry_id,
        "unissued",
        canonical(binding),
        canonical({str(raw): digest(raw.read_bytes())}),
        "caller-collector",
        "caller-executor",
        digest({}),
    )
    parameters = dict(binding)
    changed = {
        "case": "case_id",
        "asset": "asset_fingerprint",
        "arm": "arm",
        "dataset": "dataset_fingerprint",
    }
    if defect != "same":
        parameters[changed[defect]] = "different"
    assert registry.verification_status(forged, **parameters) is False


def test_real_registered_asset_runs_are_bound_to_input_wire_and_each_asset(tmp_path):
    from test_memory_episodes import HonestIncompleteReviewAdapter

    from specflow.contract_review.profiles import dynamic_profile

    case = next(item for item in MANIFEST["cases"] if item["id"] == "CR02-F01")
    carriers = json.loads(
        (ROOT / "benchmarks/planning/governance_episodes/public_case_carriers.json").read_text(
            encoding="utf-8"
        )
    )["cases"]
    carrier = next(item for item in carriers if item["case_id"] == case["id"])

    def profile_factory(registered_asset):
        return dynamic_profile("qg-actual-host-overlay", "controlled-local", delegation=False)

    prepared = evaluation.ContractProductRunner(
        tmp_path / "prepare", lambda *args: None, profile_factory
    )
    source_root = tmp_path / "source-version"
    source_root.mkdir()
    _, request = prepared.prepare(carrier, source_root)
    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
    )
    captures = []

    def executor(context, public_case):
        runtime = evaluation.ContractProductRunner(
            context.workspace / "product",
            lambda *args: HonestIncompleteReviewAdapter(),
            profile_factory,
            run_context=context,
        )
        observed = runtime(context.asset, public_case)
        raw_path = Path(observed["evidence_refs"][0])
        captures.append({"context": context, "raw": str(raw_path)})
        return observed, raw_path

    def collector(handle, context):
        observed, raw_path = handle
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
        transport = context.workspace / "actual-transport.json"
        transport.write_text(
            json.dumps(
                [capture for item in raw["reviews"] for capture in item["evidence"]["transport"]],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return ProductRunEvidence(
            raw_path.parent / "product.sqlite",
            tuple(item["state"]["review_id"] for item in raw["reviews"]),
            transport,
            observed,
        )

    registry.register(
        case["id"],
        executor=executor,
        collector=collector,
        source_version=request["source"]["commit_sha"],
        executor_version="actual-CR02-API-Worker.v1",
        collector_version="independent-read-only-SQLite-actual-wire.v1",
    )
    receipts = []
    for arm in ("baseline", "proposal"):
        value = asset(arm)
        observed, receipt, checks = registry.execute(
            evaluation.agent_case(case),
            arm,
            value,
            dataset_fingerprint=digest(MANIFEST),
            contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
        )
        assert receipt is not None, checks
        assert all(item["status"] == "pass" for item in checks), checks
        assert observed["public_review"] == {}  # Execution proof does not create semantic truth.
        assert registry.verifies(
            receipt,
            case_id=case["id"],
            arm=arm,
            asset_fingerprint=digest(value),
            dataset_fingerprint=digest(MANIFEST),
        )
        assert not registry.verifies(
            receipt,
            case_id="CR02-F02",
            arm=arm,
            asset_fingerprint=digest(value),
            dataset_fingerprint=digest(MANIFEST),
        )
        assert not registry.verifies(
            receipt,
            case_id=case["id"],
            arm=arm,
            asset_fingerprint=digest(asset("other-version")),
            dataset_fingerprint=digest(MANIFEST),
        )
        receipts.append(receipt.metadata())
    assert receipts[0]["binding"]["reset_identity"] != receipts[1]["binding"]["reset_identity"]
    assert receipts[0]["binding"]["source_version"] == receipts[1]["binding"]["source_version"]
    (tmp_path / "receipt-proof.json").write_text(
        json.dumps(
            {
                "receipts": receipts,
                "raw": [item["raw"] for item in captures],
                "semantic_status": "NOT_RUN",
                "issuer_pid": os.getpid(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    # Persist only the actual host execution output in the existing protected
    # governance table. It stays INCONCLUSIVE for the unrun full case set.
    from specflow.contract_review.common import now
    from specflow.contract_review.store import ReviewStore
    from specflow.db import Database

    fingerprints = evaluation.regression_fingerprints(
        asset("proposal"), asset("baseline"), MANIFEST
    )
    component_result = {
        "schema_version": "governance-regression.v2",
        "verdict": "INCONCLUSIVE",
        "framework_ready": True,
        "product_regression_eligible": False,
        "fingerprints": fingerprints,
        "results": [
            {
                "case_id": case["id"],
                "asset": metadata["binding"]["arm"],
                "execution_receipt": metadata,
            }
            for metadata in receipts
        ],
    }
    authority_path = tmp_path / "protected-authority.sqlite"
    authority_db = Database(f"sqlite:///{authority_path.as_posix()}")
    authority_db.create_schema()
    store = ReviewStore(authority_db)
    store.migrate()
    body = {
        "result": component_result,
        "receipt_hash": digest(component_result),
        "asset_binding": {
            "baseline": fingerprints["baseline"],
            "proposal": fingerprints["proposal"],
        },
    }
    with store.transaction() as conn:
        store.execute(
            conn,
            "INSERT INTO projects(id,name,repository_path,context_version,status) "
            "VALUES ('host-project','Controlled host authority',:path,0,'registered')",
            path=str(tmp_path),
        )
        store.execute(
            conn,
            "INSERT INTO planning_governance_records VALUES "
            "('evaluation','host-project',NULL,NULL,'host_regression_result','completed',1,"
            "'host-regression:evaluation',:body,:at)",
            body=canonical(body),
            at=now(),
        )
    authority_db.engine.dispose()
    instructions = tmp_path / "restart-instructions.json"
    instructions.write_text(
        json.dumps(
            {
                "authority_database": str(authority_path),
                "evaluation_id": "evaluation",
                "workspace": str(tmp_path / "cold-registry"),
                "output": str(tmp_path / "restart-proof.json"),
            }
        ),
        encoding="utf-8",
    )
    env = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if key in os.environ
    }
    env["PYTHONPATH"] = os.pathsep.join(str(Path(value).resolve()) for value in sys.path if value)
    counts_before = [
        _call_count(item["execution_proof"]["evidence"]["database"]) for item in receipts
    ]
    child = subprocess.run(
        [
            sys._base_executable if os.name == "nt" else sys.executable,
            str(Path(__file__).resolve()),
            "--restart-proof",
            str(instructions),
        ],
        env=env,
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    (tmp_path / "restart.stdout").write_bytes(child.stdout)
    (tmp_path / "restart.stderr").write_bytes(child.stderr)
    assert child.returncode == 0, child.stderr.decode(errors="replace")
    proof = json.loads((tmp_path / "restart-proof.json").read_text(encoding="utf-8"))
    assert proof["restored_runs"] == 2 and proof["new_model_calls"] == 0
    assert proof["pid"] != os.getpid()
    assert proof["overall_product_eligible"] is False
    counts_after = [
        _call_count(item["execution_proof"]["evidence"]["database"]) for item in receipts
    ]
    assert counts_before == counts_after


def test_host_result_verifier_never_imports_json_receipts_or_old_eligibility(tmp_path):
    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
    )
    assert (
        registry.verify_result(
            {"schema_version": "governance-regression.v1", "product_regression_eligible": True}
        )
        is False
    )
    assert (
        registry.verify_result({"schema_version": "governance-regression.v2", "results": None})
        is False
    )
    fabricated = {
        "schema_version": "governance-regression.v2",
        "product_regression_eligible": True,
        "results": [
            {
                "case_id": "MEM-EP-A1",
                "asset": "proposal",
                "execution_receipt": {"registry_id": registry.registry_id, "run_id": "caller-json"},
            }
        ],
    }
    assert registry.verify_result(fabricated) is False
    fabricated["results"][0]["execution_receipt"]["registry_id"] = "prior-process-registry"
    assert registry.verify_result(fabricated) is None


def test_restart_restore_requires_host_loader_id_and_exact_authority_record(tmp_path):
    called = []
    value = {
        "schema_version": "governance-regression.v2",
        "verdict": "PASS",
        "framework_ready": True,
        "product_regression_eligible": True,
        "fingerprints": evaluation.regression_fingerprints(
            asset("proposal"), asset("baseline"), MANIFEST
        ),
        "results": [],
    }
    record = {
        "evaluation_id": "evaluation",
        "project_id": "project",
        "kind": "host_regression_result",
        "status": "completed",
        "receipt_hash": digest(value),
        "result": value,
    }

    def loader(identifier):
        called.append(identifier)
        return copy.deepcopy(record)

    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
        authority_loader=loader,
        grader_fingerprint=value["fingerprints"]["grader"],
        required_case_ids=[case["id"] for case in MANIFEST["cases"]],
    )
    # A caller's JSON is not a request to import or rebuild execution authority.
    assert registry.verify_result({**value, "evaluation_id": "evaluation"}) is None
    assert called == []
    assert registry.verify_result(value, evaluation_id="evaluation") is False  # no actual run set
    assert called == ["evaluation"]
    record["receipt_hash"] = "forged"
    assert registry.verify_result(value, evaluation_id="evaluation") is False


@pytest.mark.parametrize("field", ["dataset", "host_contract", "grader"])
def test_trusted_restore_rejects_stale_dataset_contract_or_grader(tmp_path, field):
    fingerprints = evaluation.regression_fingerprints(
        asset("proposal"), asset("baseline"), MANIFEST
    )
    value = {
        "schema_version": "governance-regression.v2",
        "fingerprints": {**fingerprints, field: "stale"},
        "results": [],
    }
    record = {
        "evaluation_id": "evaluation",
        "project_id": "project",
        "kind": "host_regression_result",
        "status": "completed",
        "receipt_hash": digest(value),
        "result": value,
    }
    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
        authority_loader=lambda key: record,
        grader_fingerprint=fingerprints["grader"],
        required_case_ids=[case["id"] for case in MANIFEST["cases"]],
    )
    assert registry.verify_result(value, evaluation_id="evaluation") is False


def test_unavailable_host_authority_does_not_request_reexecution(tmp_path):
    def unavailable(identifier):
        raise OSError("controlled protected DB unavailable")

    registry = HostRegressionRegistry(
        tmp_path / "host",
        dataset_fingerprint=digest(MANIFEST),
        contract_fingerprint=evaluation.HOST_CONTRACT_HASH,
        authority_loader=unavailable,
        grader_fingerprint="grader",
        required_case_ids=[case["id"] for case in MANIFEST["cases"]],
    )
    assert (
        registry.verify_result(
            {"schema_version": "governance-regression.v2", "results": []},
            evaluation_id="evaluation",
        )
        is None
    )
    assert registry._registrations == {} and registry._issued == {}


def _restart_proof(instructions_path):
    instructions = json.loads(Path(instructions_path).read_text(encoding="utf-8"))

    def loader(evaluation_id):
        with closing(
            sqlite3.connect(
                f"{Path(instructions['authority_database']).as_uri()}?mode=ro", uri=True
            )
        ) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM planning_governance_records WHERE id=? "
                "AND project_id='host-project' AND kind='host_regression_result' "
                "AND status='completed'",
                (evaluation_id,),
            ).fetchone()
        if row is None:
            return None
        body = json.loads(row["body"])
        result = body["result"]
        if body["receipt_hash"] != digest(result) or body["asset_binding"] != {
            "baseline": result["fingerprints"]["baseline"],
            "proposal": result["fingerprints"]["proposal"],
        }:
            return None
        return {
            "evaluation_id": evaluation_id,
            "project_id": row["project_id"],
            "kind": row["kind"],
            "status": row["status"],
            "receipt_hash": body["receipt_hash"],
            "result": result,
        }

    trusted = loader(instructions["evaluation_id"])
    current = evaluation.regression_fingerprints(asset("proposal"), asset("baseline"), MANIFEST)
    cold = HostRegressionRegistry(
        instructions["workspace"],
        dataset_fingerprint=current["dataset"],
        contract_fingerprint=current["host_contract"],
        authority_loader=loader,
        grader_fingerprint=lambda: current["grader"],
        required_case_ids=[case["id"] for case in MANIFEST["cases"]],
    )
    assert cold._issued == {} and cold._registrations == {}
    restored = []
    for row in trusted["result"]["results"]:
        metadata = row["execution_receipt"]
        receipt, status = cold.restore_execution(instructions["evaluation_id"], metadata["run_id"])
        assert status is True and receipt is not None
        assert cold.verifies(
            receipt,
            case_id=row["case_id"],
            arm=row["asset"],
            asset_fingerprint=current[row["asset"]],
            dataset_fingerprint=current["dataset"],
        )
        again, status = cold.restore_execution(instructions["evaluation_id"], metadata["run_id"])
        assert status is True and again is receipt
        restored.append(metadata["run_id"])
    assert (
        cold.verify_result(trusted["result"], evaluation_id=instructions["evaluation_id"]) is False
    )
    Path(instructions["output"]).write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "restored_runs": len(restored),
                "new_model_calls": 0,
                "overall_product_eligible": False,
                "authority_source": "existing_protected_planning_governance_records",
                "run_ids": restored,
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--restart-proof":
    _restart_proof(sys.argv[2])
