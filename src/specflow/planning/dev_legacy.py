"""Explicit controlled legacy protocols; no semantic PASS or external provider."""

import json
import os
import subprocess
from pathlib import Path

from specflow.contract_review.common import canonical

REVIEW_PROFILE_ID = "controlled-review"
IMPACT_PROFILE_ID = "controlled-impact"
MESSAGE = "受控程序链；事实与业务效果尚未独立核验，保持证据不足和NOT_RUN。"


class ControlledLegacyAdapter:
    execution_mode = "test"

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "change_request" in data:
            value = self.impact(data)
        elif "candidate_report" in data:
            value = {
                "schema_version": "contract-review-review-result.v2",
                "type": "review_result",
                "candidate_report_hash": data["candidate_report_hash"],
                "outcome": "accept",
                "issues": [],
                "revision_feedback": "",
            }
        else:
            value = self.review(data)
        return {
            "content": canonical(value),
            "usage": {"input_tokens": 3, "output_tokens": 4},
            "model": payload["model"],
        }

    @staticmethod
    def review(data):
        targets = data["targets"]
        ask = "澄清" in data["request"] and not data.get("resolutions")
        findings = [
            {
                "id": "controlled-finding-" + str(index),
                "target_ids": [target["target_id"]],
                "judgment_status": "needs_decision"
                if ask and index == 0
                else "insufficient_evidence",
                "affected_artifacts": ["documentation"],
                "labels": [],
                "claim": MESSAGE,
                "rule_refs": [],
                "source_refs": [],
                "observation_refs": [],
                "verification_evidence_refs": [],
                "execution_verification": "NOT_RUN",
                "limitations": [MESSAGE],
            }
            for index, target in enumerate(targets)
        ]
        finding_ids = {item["target_ids"][0]: item["id"] for item in findings}
        questions = (
            [
                {
                    "id": "review-scope",
                    "kind": "scope_choice",
                    "prompt": "本次先只交接文档范围，还是保留范围不足？",
                    "blocking": True,
                    "target_ids": [targets[0]["target_id"]],
                    "finding_ids": [findings[0]["id"]],
                    "work_item_ids": [],
                    "rule_refs": [],
                    "evidence_refs": [],
                    "why_blocking": "当前用户明确要求澄清范围，源码不替代业务选择。",
                    "options": [
                        {
                            "id": "docs-only",
                            "label": "只交接文档范围",
                            "consequence": "不授权实现或权限改动。",
                        },
                        {
                            "id": "keep-open",
                            "label": "保留范围不足",
                            "consequence": "继续保留证据和决策缺口。",
                        },
                    ],
                    "allowed_answer_types": ["select", "clarify", "mark_insufficient"],
                }
            ]
            if ask
            else []
        )
        report = {
            "schema_version": "contract-review-report-payload.v2.1",
            "summary": MESSAGE,
            "coverage": [
                {
                    "target_id": target["target_id"],
                    "status": "partial",
                    "source_refs": [],
                    "missing_information": [MESSAGE],
                }
                for target in targets
            ],
            "check_results": [
                {
                    "check_id": check["check_id"],
                    "status": "not_checked",
                    "finding_ids": [finding_ids[check["target_id"]]],
                    "source_refs": [],
                    "observation_refs": [],
                    "missing_information": [MESSAGE],
                }
                for check in data["check_manifest"]
            ],
            "rule_uses": [],
            "findings": findings,
            "questions": questions,
            "work_items": [],
            "acceptance_items": [],
            "adopted_child_result_refs": [],
            "limitations": [MESSAGE],
        }
        return {
            "schema_version": "contract-review-action.v2.1",
            "action": "submit_report",
            "reason": {
                "gap": MESSAGE,
                "evidence_refs": [],
                "expected_information": "保存可追踪的受控不足报告与实际人答。",
            },
            "report": report,
        }

    @staticmethod
    def impact(data):
        refs = {
            item["source_ref"]["source_id"]: item["source_ref"]
            for item in [*data["authority_materials"], *data["cited_materials"]]
        }
        sources = data["source_catalog"]["items"]
        unread = next((source for source in sources if source["source_id"] not in refs), None)
        reason = {
            "gap": MESSAGE,
            "evidence_refs": [],
            "expected_information": "只读取当前固定来源，候选关系仍待核。",
        }
        if unread:
            return {
                "schema_version": "contract-impact-action.v1",
                "action": "tool_call",
                "reason": reason,
                "tool": "read_source",
                "arguments": {
                    "source_id": unread["source_id"],
                    "start_line": 1,
                    "end_line": unread["line_count"],
                },
            }
        return {
            "schema_version": "contract-impact-action.v1",
            "action": "submit_candidates",
            "reason": reason,
            "candidates": [
                {
                    "local_key": "candidate-" + str(index),
                    "source_path": source["path"],
                    "artifact_role": source["roles"][0],
                    "api_version": "v1",
                    "endpoint": {"method": "GET", "path": "/items"},
                    "relation": "hypothesized",
                    "rationale": "当前资料字面关联，须显式采用且不证明业务语义召回。",
                    "suggested_checks": [
                        {"key": "response-shape", "behavior": "根据明确采用的契约核对响应资料。"}
                    ],
                    "source_refs": [refs[source["source_id"]]],
                    "observation_refs": [],
                    "unknowns": [MESSAGE],
                }
                for index, source in enumerate(sources)
                if source["roles"][0] != "contract"
            ],
            "unresolved": [MESSAGE],
        }


def prepare_legacy_fixture(workspace):
    workspace = Path(workspace).resolve()
    repository, marker = (
        workspace / "legacy-repository",
        workspace / "CONTROLLED-LEGACY-FIXTURE.json",
    )
    if marker.exists():
        record = json.loads(marker.read_text(encoding="utf-8"))
        if record.get("kind") != "specflow-controlled-legacy.v1":
            raise RuntimeError("Unrecognized controlled legacy marker")
        return repository, record["commit"]
    if repository.exists() and any(repository.iterdir()):
        raise RuntimeError("Refusing to overwrite nonempty legacy repository")
    files = {
        "contracts/openapi.json": canonical(
            {
                "openapi": "3.0.0",
                "info": {"title": "Controlled API", "version": "v1"},
                "paths": {
                    "/items": {
                        "get": {
                            "responses": {
                                "200": {
                                    "description": "Item array",
                                    "content": {
                                        "application/json": {
                                            "schema": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "properties": {"id": {"type": "integer"}},
                                                },
                                            }
                                        }
                                    },
                                }
                            }
                        }
                    }
                },
            }
        )
        + "\n",
        "src/items.py": (
            "# v1 GET /items; controlled fixture, no server is executed.\n"
            "def get_items():\n    return [{'id': 1}]\n"
        ),
        "docs/api.md": "# v1 GET /items\nCurrent documentation requires independent review.\n",
        "examples/items.json": (
            '{"api_version":"v1","request":"GET /items","response":[{"id":1}]}\n'
        ),
    }
    for name, text in files.items():
        path = repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="Controlled fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="Controlled fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
        GIT_AUTHOR_DATE="2026-01-01T00:00:00Z",
        GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
    )

    def git(*args):
        return (
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                env=env,
                check=True,
                capture_output=True,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            .stdout.decode()
            .strip()
        )

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "Controlled legacy API fixture")
    commit = git("rev-parse", "HEAD")
    marker.write_text(
        canonical({"kind": "specflow-controlled-legacy.v1", "commit": commit}), encoding="utf-8"
    )
    return repository, commit
