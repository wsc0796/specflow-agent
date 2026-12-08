"""Run the public F01 workflow with controlled responses and no model credentials."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from pathlib import Path

from diagnose_review import Archive, export
from fastapi.testclient import TestClient
from review_runtime import build_review_app
from run_f01_pilot import BASELINE, CASE, load_case, prepare_case, submit_and_observe

from specflow.contract_review.common import digest
from specflow.contract_review.profiles import dynamic_profile
from specflow.contract_review.schemas import ExecutionProfile

PROFILE = "demo-f01-offline-v1"
TRIAL = "TR02-F01-OFFLINE-DEMO"
DEMO_MESSAGE = "离线演示使用受控响应，仅验证程序链，业务证据尚未审查。"


class OfflineDemoAdapter:
    """Submit an honest incomplete report, then accept its controlled review."""

    execution_mode = "test"

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "candidate_report" in data:
            result = {
                "schema_version": "contract-review-review-result.v2",
                "type": "review_result",
                "candidate_report_hash": data["candidate_report_hash"],
                "outcome": "accept",
                "issues": [],
                "revision_feedback": "",
            }
        else:
            findings = [
                {
                    "id": f"demo-finding-{index}",
                    "target_ids": [target["target_id"]],
                    "judgment_status": "insufficient_evidence",
                    "affected_artifacts": ["documentation"],
                    "labels": [],
                    "claim": DEMO_MESSAGE,
                    "rule_refs": [],
                    "source_refs": [],
                    "observation_refs": [],
                    "verification_evidence_refs": [],
                    "execution_verification": "NOT_RUN",
                    "limitations": [DEMO_MESSAGE],
                }
                for index, target in enumerate(data["targets"])
            ]
            target_findings = {finding["target_ids"][0]: finding["id"] for finding in findings}
            report = {
                "schema_version": "contract-review-report-payload.v2.1",
                "summary": DEMO_MESSAGE,
                "coverage": [
                    {
                        "target_id": target["target_id"],
                        "status": "partial",
                        "source_refs": [],
                        "missing_information": [DEMO_MESSAGE],
                    }
                    for target in data["targets"]
                ],
                "check_results": [
                    {
                        "check_id": check["check_id"],
                        "status": "not_checked",
                        "finding_ids": [target_findings[check["target_id"]]],
                        "source_refs": [],
                        "observation_refs": [],
                        "missing_information": [DEMO_MESSAGE],
                    }
                    for check in data["check_manifest"]
                ],
                "rule_uses": [],
                "findings": findings,
                "questions": [],
                "work_items": [],
                "acceptance_items": [],
                "adopted_child_result_refs": [],
                "limitations": [DEMO_MESSAGE],
            }
            result = {
                "schema_version": "contract-review-action.v2.1",
                "action": "submit_report",
                "reason": {
                    "gap": DEMO_MESSAGE,
                    "evidence_refs": [],
                    "expected_information": "保存受控的证据不足报告。",
                },
                "report": report,
            }
        return {
            "content": json.dumps(result, ensure_ascii=False, allow_nan=False),
            "model": payload["model"],
            "usage": {"input_tokens": 0, "output_tokens": 0},
        }


def write_json(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def run_demo(repository: Path, output: Path) -> dict:
    repository, output = Path(repository).resolve(), Path(output).resolve()
    if output == repository or repository in output.parents:
        raise ValueError("OUTPUT_MUST_BE_OUTSIDE_CHECKOUT")
    if output.exists():
        raise ValueError("OUTPUT_ALREADY_EXISTS")
    output.mkdir(parents=True, exist_ok=False)
    record = {
        "status": "STARTED",
        "mode": "offline",
        "case_id": CASE,
        "trial_id": TRIAL,
        "profile_id": PROFILE,
        "fixture_source_commit": BASELINE,
        "semantic_verdict": "NOT_RUN",
        "business_model_http_attempts": 0,
        "output": str(output),
    }
    write_json(output / "run.json", record)
    try:
        case_root, body = prepare_case(repository, output, load_case(repository))
        body["execution_profile_id"] = PROFILE
        profile = ExecutionProfile.model_validate(
            dynamic_profile(PROFILE, "controlled-offline", delegation=False)
        ).frozen()
        api_key = secrets.token_hex(24)
        app = build_review_app(
            root=output,
            profiles={PROFILE: profile},
            adapter=OfflineDemoAdapter(),
            allowed_roots=(str(case_root),),
            api_key=api_key,
            mode="offline",
        )
        with TestClient(app, headers={"X-API-Key": api_key}) as client:
            evidence = submit_and_observe(
                client, case_root, body, trial_id=TRIAL, seconds=30, interval=0.02
            )
        evidence.update(mode="offline", semantic_verdict="NOT_RUN")
        if evidence.get("report_json"):
            report_id = evidence["report_json"]["report_revision_id"]
            evidence["reports"] = {
                report_id: {
                    "json": evidence["report_json"],
                    "markdown": evidence.get("report_markdown", ""),
                }
            }
        evidence_path = output / "review-evidence.json"
        write_json(evidence_path, evidence)
        record.update(evidence["accepted"])
        record["review_status"] = evidence["status"]["status"]
        if (
            evidence["supervision_timeout"]
            or record["review_status"] not in ("completed", "completed_degraded")
            or not evidence.get("report_markdown")
            or not evidence.get("report_json")
            or not evidence["collection_complete"]
        ):
            raise RuntimeError("OFFLINE_DEMO_INCOMPLETE")
        (output / "report.md").write_text(evidence["report_markdown"], encoding="utf-8")
        archive = Archive(evidence, source=str(evidence_path))
        subject = archive.select(
            report_id=evidence["status"]["current_report_revision_id"],
            review_id=record["review_id"],
            job_id=record["job_id"],
        )
        diagnosis = archive.diagnose(subject)
        diagnosis["source_coverage"]["evidence_sha256"] = digest(evidence_path.read_bytes())
        export(diagnosis, output / "diagnosis")
        record["status"] = "COMPLETED"
    except Exception as error:
        record.update(status="FAILED", reason=getattr(error, "code", type(error).__name__))
    write_json(output / "run.json", record)
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description="无模型凭据的 F01 离线演示")
    parser.add_argument("--output", type=Path, required=True, help="checkout 外的新目录")
    args = parser.parse_args(argv)
    try:
        result = run_demo(Path(__file__).resolve().parents[2], args.output)
    except (ValueError, OSError) as error:
        print(json.dumps({"status": "NOT_STARTED", "reason": str(error)}), file=sys.stderr)
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result["status"] == "COMPLETED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
