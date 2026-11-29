"""Controlled protocol driver for offline engineering demonstrations, never a semantic eval."""

import json


class ControlledPlanningAdapter:
    execution_mode = "test"

    def __init__(self, *, review_outcomes=(), invalid_refs=False):
        self.requests = []
        self.review_outcomes = list(review_outcomes)
        self.invalid_refs = invalid_refs
        self.before_response = None

    def complete(self, payload):
        self.requests.append(payload)
        data = json.loads(payload["messages"][1]["content"])
        if self.before_response:
            self.before_response(data)
        if "candidate_plan" in data and "revision_feedback" not in data:
            outcome = self.review_outcomes.pop(0) if self.review_outcomes else "accept"
            value = {
                "schema_version": "planning-review.s1.v1",
                "candidate_id": data["candidate_id"],
                "candidate_hash": data["candidate_hash"],
                "input_id": data["input_id"],
                "rules_version": data["rules_version"],
                "basis_sequence": data["basis_sequence"],
                "outcome": outcome,
                "issues": [] if outcome == "accept" else ["受控复核要求修订。"],
            }
        else:
            observations = [item["result"] for item in data["observations"]]
            if not observations:
                value = self.tool("list_tree", limit=50)
            elif not any(item["tool"] == "search" for item in observations):
                value = self.tool("search", query="settings", limit=100)
            elif not any(item["tool"] == "read_file" for item in observations):
                matches = [path for item in observations for path in item.get("path_matches", [])]
                paths = [path for path in matches if path.endswith(".ts")]
                if not paths:
                    paths = [
                        item["path"]
                        for observation in observations
                        for item in observation.get("entries", [])
                        if item["path"].endswith(".ts")
                    ]
                value = self.tool("read_file", path=paths[0], start_line=1, end_line=30)
            else:
                refs = [
                    item["evidence_id"]
                    for observation in observations
                    if observation["tool"] == "read_file"
                    for item in observation["evidence"]
                ]
                if self.invalid_refs:
                    refs = ["pe_fabricated"]
                value = {
                    "schema_version": "planning.s1.v1",
                    "action": "submit_plan",
                    "plan": {
                        "schema_version": "planning-plan.s1.v1",
                        "summary": "离线配置方案程序合约演示。",
                        "settings_entry": "从现有 Web 管理界面的设置入口进入；具体入口待人工核对。",
                        "permission_prerequisites": ["使用有配置权限的账户，并核对当前授权范围。"],
                        "steps": [
                            "打开现有配置入口并核对当前值。",
                            "依据需求调整设置，保存后重新打开确认。",
                        ],
                        "web_api_boundary": "优先采用现有 Web 设置；"
                        "API 是否支持须按当前版本另行确认。",
                        "document_permissions_boundary": "文档对象的现有权限保持不变，"
                        "不为本次元数据默认设置修改任何文档 ACL。",
                        "evidence_refs": refs,
                        "acceptance": [
                            {
                                "criterion": "配置能保存且行为符合需求。",
                                "method": "有权限账户执行设置后验证，无权限账户不能修改。",
                                "evidence_refs": refs,
                                "execution_status": "NOT_RUN",
                            }
                        ],
                        "work_items": [],
                        "limitations": [
                            "受控替身仅验证程序链路，未验证 Paperless 配置语义及 N01/N02。"
                        ],
                        "execution_status": "NOT_RUN",
                    },
                }
        return {
            "content": json.dumps(value, ensure_ascii=False),
            "usage": {"input_tokens": 3, "output_tokens": 4},
            "model": payload["model"],
        }

    @staticmethod
    def tool(name, **arguments):
        return {
            "schema_version": "planning.s1.v1",
            "action": "read_tool",
            "arguments": {"tool": name, **arguments},
        }
