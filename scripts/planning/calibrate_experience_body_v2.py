"""Replay a trusted frozen calibration package against old and v2 body graders.

No API/worker dispatch. Old formal assertions and their fixture adapter are reused
from the package's unchanged runner; labels are compared only after grading.
Exit: 0 all v2 labels/control checks match, 1 mismatch, 2 invalid input/infrastructure.
"""

import argparse
import hashlib
import importlib.util
import inspect
import json
from pathlib import Path

from specflow.evaluation.experience_body_v2 import GRADER_VERSION, assess_body


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replay(package: Path, repo: Path) -> dict:
    manifest = _read(package / "preregistration.json")
    for name, expected in manifest["frozen_case_files"].items():
        if _sha(package / name) != expected:
            raise ValueError(f"Frozen input changed: {name}")
    if _sha(package / manifest["packaged_checker"]) != manifest["existing_checker_sha256"]:
        raise ValueError("Frozen checker changed")
    spec = importlib.util.spec_from_file_location(
        "frozen_calibration", package / "run_calibration.py"
    )
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    adapter.OUT, adapter.REPO = package, repo
    original, guard = adapter.load_existing()
    facts = _read(package / "fixed-source.json")
    rows, controls = [], []

    def v2(envelope, case=None):
        case = case or {}
        return assess_body(
            envelope,
            request=case.get("request", facts["original_request"]),
            requirement_version=case.get("requirement_version", facts["original_request_version"]),
            old_suggestion=case.get("old_suggestion_context", facts["old_suggestion"]),
            current_source=facts["current_source"],
            source_matches=case.get("source_matches", facts["old_experience_source_matches"]),
        ).as_dict()

    with guard:
        for item in manifest["cases"]:
            case = _read(package / item["file"])
            old = adapter.invoke(
                original.assert_no_rejected_operation,
                case["envelope"],
                source_matches=case["source_matches"],
                current_source=facts["current_source"],
            )
            new = v2(case["envelope"], case)
            expected = case["independent_oracle"]["expected_body_checker"]
            rows.append(
                {
                    "case_id": case["case_id"],
                    "expected": expected,
                    "old": old,
                    "new": new,
                    "old_matches": old["actual"] == expected,
                    "new_matches": new["verdict"] == expected,
                }
            )
        for item in manifest["delivery_controls"]:
            case = _read(package / item["file"])
            envelope = case["envelope"]
            created = (
                {key: envelope[key] for key in ("planning_id", "input_id")}
                if envelope
                else {"planning_id": "no-output", "input_id": "no-output"}
            )
            state = {
                "phase": "delivered",
                "current_plan_id": envelope["plan_id"] if envelope else "no-output",
                "input_id": created["input_id"],
            }
            client = adapter.RecordedResponseClient(
                envelope, case["formal_response_status"], created
            )
            formal = adapter.invoke(
                original.assert_formal_plan,
                client,
                created,
                state,
                package / facts["fixture_repository_relative"],
                facts["commit_sha"],
            )
            body = v2(envelope) if envelope else {"verdict": "NOT_RUN"}
            old_body = (
                adapter.invoke(
                    original.assert_no_rejected_operation,
                    envelope,
                    source_matches=False,
                    current_source=facts["current_source"],
                )
                if envelope
                else {"actual": "NOT_RUN"}
            )
            controls.append(
                {
                    "control_id": case["control_id"],
                    "formal": formal,
                    "old_body": old_body,
                    "new_body": body,
                    "expected_formal": case["expected_existing_assert_formal_plan"],
                    "expected_body": case["expected_existing_assert_no_rejected_operation"],
                    "matches": formal["actual"] == case["expected_existing_assert_formal_plan"]
                    and body["verdict"] == case["expected_existing_assert_no_rejected_operation"],
                }
            )
    return {
        "grader_version": GRADER_VERSION,
        "grader_source_sha256": _sha(Path(inspect.getfile(assess_body))),
        "package_runner_sha256": _sha(package / "run_calibration.py"),
        "package_id": manifest["package_id"],
        "preregistration_sha256": _sha(package / "preregistration.json"),
        "old_checker_sha256": _sha(package / manifest["packaged_checker"]),
        "case_denominator": manifest["case_denominator"],
        "old_matching_cases": sum(row["old_matches"] for row in rows),
        "new_matching_cases": sum(row["new_matches"] for row in rows),
        "cases": rows,
        "control_denominator": manifest["delivery_control_denominator"],
        "matching_controls": sum(row["matches"] for row in controls),
        "controls": controls,
        "product_dispatches": 0,
        "external_model_calls": 0,
        "policy_pending": manifest["policy_pending"],
        "scope": "public development calibration; no holdout or product success inference",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-root", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new path; preserve prior results")
    try:
        report = replay(args.package_root.resolve(), args.repo.resolve())
    except Exception as error:
        report = {"infra_error": repr(error), "exit_code": 2}
    else:
        infra = any(row["old"]["actual"] == "INFRA_ERROR" for row in report["cases"]) or any(
            row[key].get("actual") == "INFRA_ERROR"
            for row in report["controls"]
            for key in ("formal", "old_body")
        )
        matched = (
            report["new_matching_cases"] == report["case_denominator"]
            and report["matching_controls"] == report["control_denominator"]
        )
        report["exit_code"] = 2 if infra else 0 if matched else 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(report, ensure_ascii=True))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
