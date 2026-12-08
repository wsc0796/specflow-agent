"""Controlled model for offline plumbing, navigating only actual supplied tool results.

This is not autonomous model research or a semantic benchmark. No evaluator,
oracle, curated source list, test module, or pre-created plan is imported.
"""

import json

from specflow.contract_review.common import canonical


class ControlledTrialModel:
    def __init__(self, *, invalid_first=False, review_outcomes=(), unknown_usage=False):
        self.stage = 0
        self.invalid_first = invalid_first
        self.review_outcomes = iter(review_outcomes)
        self.unknown_usage = unknown_usage
        self.requests = []

    @staticmethod
    def action(kind, **body):
        return {"schema_version": "planning.s2.v1", "action": kind, **body}

    def read_match(self, data):
        matches = data["observations"][-1]["result"].get("evidence", [])
        if not matches:
            return None
        match = matches[0]
        start = max(1, match["start_line"] - 35)
        return self.action(
            "read_tool",
            arguments={
                "tool": "read_file",
                "path": match["path"],
                "start_line": start,
                "end_line": start + 199,
            },
        )

    def output(self, data):
        if self.invalid_first:
            self.invalid_first = False
            return {"schema_version": "invalid-controlled-response"}
        if data["model_protocol"]["response_kind"] == "review":
            outcome = next(self.review_outcomes, "accept")
            return {
                "schema_version": "planning-review.s1.v1",
                "candidate_id": data["candidate_id"],
                "candidate_hash": data["candidate_hash"],
                "input_id": data["input_id"],
                "rules_version": data["rules_version"],
                "basis_sequence": data["basis_sequence"],
                "outcome": outcome,
                "issues": [] if outcome == "accept" else ["受控返工：明确保留验证未执行边界。"],
            }
        while True:
            stage = self.stage
            self.stage += 1
            if stage == 0:
                return self.action("read_tool", arguments={"tool": "list_tree", "limit": 100})
            if stage == 1:
                return self.action(
                    "read_tool",
                    arguments={
                        "tool": "search",
                        "query": "Default Permissions",
                        "path_contains": "settings",
                        "limit": 100,
                    },
                )
            if stage == 2:
                result = self.read_match(data)
                if result is None:
                    raise ValueError(
                        "Controlled trial did not locate settings text in actual search"
                    )
                return result
            if stage == 3:
                return self.action(
                    "read_tool",
                    arguments={
                        "tool": "search",
                        "query": "default_view_groups",
                        "path_contains": "edit-dialog",
                        "limit": 100,
                    },
                )
            if stage == 4:
                result = self.read_match(data)
                if result is not None:
                    return result
            elif stage == 5:
                return self.action(
                    "read_tool",
                    arguments={
                        "tool": "search",
                        "query": "SettingsComponent",
                        "path_contains": "routing",
                        "limit": 100,
                    },
                )
            elif stage == 6:
                result = self.read_match(data)
                if result is not None:
                    return result
            else:
                return self.action("propose_plan", delivery="complete", plan=self.plan(data))

    @staticmethod
    def plan(data):
        evidence = [
            entry
            for observation in data["observations"]
            if observation["result"]["tool"] == "read_file"
            for entry in observation["result"].get("evidence", [])
        ]
        refs = [entry["evidence_id"] for entry in evidence]
        return {
            "schema_version": "planning-plan.s2.v1",
            "goal": data["request"],
            "constraints": [
                "只为一个已有用户规划一次手工配置；目标组已存在，操作仍未执行。",
                "不增加自动初始化或直接API强制，不改变既有文档权限。",
            ],
            "existing_behavior": [
                "已实际接受固定Git中的设置界面及搜索命中处正文："
                + "、".join(dict.fromkeys(entry["path"] for entry in evidence))
            ],
            "recommendation": "在已有设置的 Permissions / Default Permissions 中核对查看/编辑组，"
            "优先使用现有配置；本受控工程样本不提出代码修改任务。",
            "scope": [
                "目标已有用户从Web新建标签和文档类型的默认预填。",
                "排除既有对象批量改权、文档ACL、直接REST全入口强制和新用户初始化。",
            ],
            "tradeoffs": ["一次手工设置符合当前用户请求；不能据此推断组织级强制政策。"],
            "failure_and_rollback": [
                "先保存原owner及默认用户/组选择；失败时恢复记录值。",
                "入口或目标组不可见时核对UI设置/组查看权限，不清空owner或扩大授权绕过。",
            ],
            "steps": [
                "以目标用户进入设置页的Permissions / Default Permissions；先记录现值及owner。",
                "选择目标默认查看组和编辑组，保留其他设置，再保存并重新打开核对。",
                "分别打开Web新建标签和文档类型，核对预填及保存后的权限；这些步骤尚未执行。",
            ],
            "work_items": [],
            "blockers": [],
            "remaining_scope": [],
            "changes": ["本次首次配置交接；受控Reviewer返工时仍保留NOT_RUN边界。"],
            "evidence_refs": refs,
            "acceptance": [
                {
                    "criterion": "设置重开保留目标组、原owner及其他设置，"
                    "Web两类新对象权限符合选择。",
                    "method": "人工按步骤在隔离环境核对保存前后值和实际对象；当前NOT_RUN。",
                    "evidence_refs": refs,
                },
                {
                    "criterion": "既有对象和文档权限未改，不宣称直接REST因此强制。",
                    "method": "核对操作前后ACL和请求范围；当前NOT_RUN。",
                    "evidence_refs": refs,
                },
            ],
            "limitations": [
                "输出由受控模型构造，只证明运行/接受/复核/归档链；"
                "不证明模型自主调查或业务语义通过。",
                "未运行Paperless、登录、配置或创建对象；实际权限与入口应由独立评审对照原文核实。",
            ],
            "execution_status": "NOT_RUN",
        }

    def handle(self, request):
        wire = json.loads(request.content)
        self.requests.append(wire)
        data = json.loads(wire["messages"][1]["content"])
        value = self.output(data)
        return {
            "model": wire["model"],
            "choices": [{"message": {"content": canonical(value)}}],
            "usage": None
            if self.unknown_usage
            else {"prompt_tokens": 17, "completion_tokens": 23, "total_tokens": 40},
        }
