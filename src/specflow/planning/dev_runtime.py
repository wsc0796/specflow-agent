"""Local synthetic driver: actual API/ledger/files, never a semantic evaluation."""

import json
import os
import subprocess
from pathlib import Path

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical

PROFILE_ID = "controlled-governance"
SUMMARY_PROFILE_ID = "controlled-summary"
EXPERIENCE_PROFILE_ID = "controlled-experience"
SYNTHETIC_KEY = "specflow-controlled-local"


class ControlledGovernanceAdapter:
    execution_mode = "test"

    def __init__(self):
        self.requests = []
        from specflow.planning.dev_legacy import ControlledLegacyAdapter

        self.legacy = ControlledLegacyAdapter()

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        self.requests.append(payload)
        if payload["model"] in ("controlled-review", "controlled-impact"):
            return self.legacy.complete(payload)
        kind = data.get("model_protocol", {}).get("response_kind")
        observations = data.get("observations", [])
        refs = [
            evidence["evidence_id"]
            for observation in observations
            if observation["result"].get("tool") in ("read_file", "read_document")
            for evidence in observation["result"].get("evidence", [])
        ]
        refs.extend(
            ref["evidence_id"] for ref in data.get("summary_context", {}).get("source_refs", [])
        )
        refs = list(dict.fromkeys(refs))
        if kind == "summary":
            value = {
                "summary": "受控观察摘要；权限结论仍须原文，当前义务从正式状态重建。",
                "covered_call_ids": [item["call_id"] for item in observations],
                "evidence_refs": refs,
            }
        elif kind == "review":
            value = {
                "schema_version": "planning-review.s1.v1",
                "candidate_id": data["candidate_id"],
                "candidate_hash": data["candidate_hash"],
                "input_id": data["input_id"],
                "rules_version": data["rules_version"],
                "basis_sequence": data["basis_sequence"],
                "outcome": "accept",
                "issues": [],
            }
        elif kind == "extraction":
            value = {
                "memory_proposals": [
                    {
                        "proposal_key": "controlled-method",
                        "kind": "procedure",
                        "text": "按已保存纠正："
                        + data["reason"]
                        + "；仍须按固定原文核对，当前未实施。"
                        if data.get("corrects_entry_id")
                        else "先核对当前需求和完整适用条件，再逐项回查固定原文；当前未实施。",
                        "applicability": "仅同项目和当前固定来源，全部适用条件须重新核对。",
                        "applicability_guard": {
                            "version": "activity-guard.v1",
                            "scope": "required",
                            "required_activities": ["investigate"],
                            "remaining_conditions": [],
                        },
                        "evidence_refs": refs,
                        "origin_refs": data["source_receipts"],
                        "counterexamples": ["需求取消不授权删组、撤权或复活旧任务。"],
                        **(
                            {"corrects_entry_id": data["corrects_entry_id"]}
                            if data.get("corrects_entry_id")
                            else {}
                        ),
                        "execution_status": "NOT_RUN",
                    }
                ]
                if data.get("profile_id") == EXPERIENCE_PROFILE_ID
                else []
            }
        elif kind == "improvement":
            value = {
                "new_text": data["asset"]["text"] + "\n保留当前需求与未经验证标记。",
                "rationale": "受控生成演示，不宣称真实模型收益。",
                "feedback_refs": data["allowed_feedback_refs"],
            }
        else:
            value = self.action(data, refs)
        return {
            "content": canonical(value),
            "usage": {"input_tokens": 12, "output_tokens": 16},
            "model": payload["model"],
        }

    @staticmethod
    def wrap(action, **body):
        return {"schema_version": "planning.s2.v1", "action": action, **body}

    def action(self, data, refs):
        read_paths = {
            evidence["path"]
            for observation in data["observations"]
            for evidence in observation["result"].get("evidence", [])
        }
        read_paths.update(
            ref["path"] for ref in data.get("summary_context", {}).get("source_refs", [])
        )
        for path in ("docs/guide.md", "settings.ts"):
            if path not in read_paths:
                return self.wrap(
                    "read_tool",
                    arguments={"tool": "read_file", "path": path, "start_line": 1, "end_line": 40},
                )
        if "澄清" in data["request"] and not data["questions"]:
            return self.wrap(
                "ask_questions",
                questions=[
                    {
                        "id": "administrator-policy",
                        "prompt": "本次是否允许管理员例外？",
                        "consequences": "决定方案例外范围，不改变已有权限。",
                        "options": ["允许例外", "不允许例外"],
                        "blocking": True,
                        "reason": "受控政策问题不能由源码代替用户决定。",
                        "evidence_refs": [data["input_id"]],
                    }
                ],
            )
        pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
        if pending:
            return self.wrap(
                "record_progress",
                dispositions=[
                    {
                        "item_id": item["item_id"],
                        "outcome": "cancelled"
                        if "edit" in item["item_id"] and "仅" in data["request"]
                        else "kept",
                        "reason": "按当前需求复核；取消配置不授权删除已有组。",
                    }
                    for item in pending
                ],
            )
        if (
            data.get("profile_id") == EXPERIENCE_PROFILE_ID
            and "复用已批准经验" in data["request"]
            and not any(item["outcome"] == "adopted" for item in data.get("memory_uses", []))
        ):
            navigation = next(
                (
                    item["result"]
                    for item in data["observations"]
                    if item["result"].get("tool") == "directory"
                    and item["result"].get("level") == "L1"
                ),
                None,
            )
            if navigation is None:
                return self.wrap(
                    "read_tool",
                    arguments={"tool": "directory", "level": "L1", "path_prefix": "memory"},
                )
            paths = [
                item["path"] for item in navigation["entries"] if item["path"].startswith("memory/")
            ]
            full = next(
                (
                    (index, item["result"]["candidate"])
                    for index, item in enumerate(data["observations"])
                    if item["result"].get("tool") == "directory"
                    and item["result"].get("level") == "L2"
                    and item["result"].get("candidate")
                ),
                None,
            )
            if paths and full is None:
                return self.wrap(
                    "read_tool",
                    arguments={"tool": "directory", "level": "L2", "path_prefix": paths[0]},
                )
            if full:
                index, candidate = full
                checked = [
                    ref
                    for observation in data["observations"][index + 1 :]
                    for ref in observation["result"].get("evidence", [])
                ]
                for original in candidate["source_refs"]:
                    if not any(
                        ref["path"] == original["path"]
                        and ref["excerpt_hash"] == original["excerpt_hash"]
                        for ref in checked
                    ):
                        document = original.get("source_kind") == "local_document"
                        return self.wrap(
                            "read_tool",
                            arguments={
                                "tool": "read_document" if document else "read_file",
                                "document_key" if document else "path": original["path"],
                                "start_line": original["start_line"],
                                "end_line": original["end_line"],
                            },
                        )
                return self.wrap(
                    "record_progress",
                    memory_uses=[
                        {
                            "entry_id": candidate["id"],
                            "outcome": "adopted",
                            "reason": (
                                "受控同项目同固定来源，完整条件和当前原文已重读；"  # 保留证据边界。
                                "不证明实际实施。"
                            ),
                            "current_evidence_refs": refs,
                            "assessment": {
                                "status": "true",
                                "condition_refs": [data["input_id"], *refs],
                            },
                        }
                    ],
                )
        evidence_refs = [data["input_id"], *refs]
        acceptance = {
            "criterion": "当前需求与原文一致，不增加未授权配置或删除。",
            "method": "按当前范围独立核对；本地演示不执行组权限。",
            "evidence_refs": evidence_refs,
            "execution_status": "NOT_RUN",
        }
        items = []
        if "文档" in data["request"]:
            items = [
                {
                    "id": "document-update",
                    "title": "更新配置说明",
                    "purpose": "只修改获准文档并保留权限边界。",
                    "locations": ["docs/guide.md"],
                    "readiness": "ready",
                    "evidence_refs": evidence_refs,
                    "acceptance": [acceptance],
                    "execution_authorized": False,
                }
            ]
        return self.wrap(
            "propose_plan",
            delivery="complete",
            plan={
                "schema_version": "planning-plan.s2.v1",
                "goal": data["request"],
                "constraints": [
                    "取消编辑配置义务不授权删除现有组或撤回已有权限。",
                    "查看是否包含下载、默认编辑权限和管理员前提仍须独立取证。",
                ],
                "existing_behavior": ["已读取受控固定Git中的配置说明与设置材料。"],
                "recommendation": "按当前范围交接，权限事实缺口明确保留。",
                "scope": ["仅本次需求；不执行真实组权限操作。"],
                "failure_and_rollback": ["遇权限或证据缺口停止，不扩大授权或修改原仓库。"],
                "steps": ["核对当前配置入口与授权。", "按验收核对，不宣称已实施。"],
                "work_items": items,
                "changes": ["当前input下重新复核全部继承责任。"],
                "evidence_refs": evidence_refs,
                "acceptance": [acceptance],
                "limitations": ["受控替身仅证明程序链，真实模型语义与ROI未验收。"],
                "execution_status": "NOT_RUN",
            },
        )


def prepare_fixture(workspace):
    workspace = Path(workspace).resolve()
    repository = workspace / "repository"
    marker = workspace / "CONTROLLED-FIXTURE.json"
    if marker.exists():
        info = json.loads(marker.read_text(encoding="utf-8"))
        if info.get("kind") != "specflow-controlled.v1":
            raise RuntimeError("Workspace is not an owned controlled fixture")
        return repository, info["commit"]
    if repository.exists() and any(repository.iterdir()):
        raise RuntimeError("Refusing to overwrite an existing nonempty repository")
    repository.mkdir(parents=True, exist_ok=True)
    (repository / "docs").mkdir()
    (repository / "examples").mkdir()
    (repository / "docs" / "guide.md").write_text(
        "# Controlled document fixture\nViewing and editing are separate requirements.\n"
        "No real permissions are configured by this fixture.\n",
        encoding="utf-8",
    )
    (repository / "settings.ts").write_text(
        "// Synthetic fixture, not Paperless.\n"
        "export const viewGroup = 'viewers';\nexport const editGroup = 'editors';\n",
        encoding="utf-8",
    )
    (repository / "examples" / "request.json").write_text(
        '{"group":"viewers","execution":"NOT_RUN"}\n', encoding="utf-8"
    )
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    prefix = [
        "git",
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.hooksPath=",
        "-c",
        "user.name=SpecFlow Controlled Fixture",
        "-c",
        "user.email=fixture@invalid",
        "-C",
        str(repository),
    ]
    for command in (["init"], ["add", "."], ["commit", "-m", "Controlled local fixture"]):
        subprocess.run(prefix + command, env=environment, capture_output=True, check=True)
    commit = subprocess.run(
        prefix + ["rev-parse", "HEAD"], env=environment, capture_output=True, check=True, text=True
    ).stdout.strip()
    marker.write_text(
        canonical({"kind": "specflow-controlled.v1", "commit": commit}), encoding="utf-8"
    )
    return repository, commit


def controlled_app(workspace, *, embedding_directory=None, web_directory=None, enable_legacy=False):
    from specflow.contract_review.impact_schemas import discovery_profile
    from specflow.contract_review.profiles import dynamic_profile
    from specflow.planning.dev_legacy import (
        IMPACT_PROFILE_ID,
        REVIEW_PROFILE_ID,
        prepare_legacy_fixture,
    )

    workspace = Path(workspace).resolve()
    repository, commit = prepare_fixture(workspace)
    legacy_repository, legacy_commit = (
        prepare_legacy_fixture(workspace) if enable_legacy else (None, None)
    )
    app = create_app(
        f"sqlite:///{(workspace / 'local.sqlite3').as_posix()}",
        workspace / "artifacts",
        ApiSecurity(api_key=SYNTHETIC_KEY, allowed_repository_roots=(str(workspace),)),
        include_run_api=False,
        planning_profiles={
            PROFILE_ID: {
                "profile_id": PROFILE_ID,
                "engine_version": "planning-engine.s3",
                "governance_version": "planning-governance.v1",
            },
            SUMMARY_PROFILE_ID: {
                "profile_id": SUMMARY_PROFILE_ID,
                "engine_version": "planning-engine.s3",
                "governance_version": "planning-governance.v1",
                "governance": {"summary_trigger_fraction": 0.1},
            },
            EXPERIENCE_PROFILE_ID: {
                "profile_id": EXPERIENCE_PROFILE_ID,
                "engine_version": "planning-engine.s3",
                "governance_version": "planning-governance.v1",
            },
        },
        contract_review_adapter=ControlledGovernanceAdapter(),
        contract_review_profiles={
            REVIEW_PROFILE_ID: dynamic_profile(
                REVIEW_PROFILE_ID, REVIEW_PROFILE_ID, delegation=False
            )
        }
        if enable_legacy
        else None,
        contract_impact_profiles={
            IMPACT_PROFILE_ID: discovery_profile(IMPACT_PROFILE_ID, IMPACT_PROFILE_ID)
        }
        if enable_legacy
        else None,
        planning_embedding_directory=embedding_directory,
        change_configuration={
            "enabled": True,
            "execution_root": str(workspace / "executions"),
            "allowed_profile_ids": (PROFILE_ID, SUMMARY_PROFILE_ID, EXPERIENCE_PROFILE_ID),
            "validation_profiles": {"documents": {"profile_id": "documents"}},
        },
        web_directory=web_directory,
    )
    app.state.controlled_fixture = {
        "mode": "controlled",
        "repository_path": str(repository),
        "commit_sha": commit,
        "profile_id": PROFILE_ID,
        **(
            {"legacy_repository_path": str(legacy_repository), "legacy_commit_sha": legacy_commit}
            if enable_legacy
            else {}
        ),
    }
    return app
