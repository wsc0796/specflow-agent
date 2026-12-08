"""Paperless configuration template driver, prepared from complete Git source inspection.

This controlled driver is an engineering example. Paths/ranges are scripted and
are not evidence of model autonomy. The evaluator's oracle is never imported.
"""

import json

from specflow.contract_review.common import canonical
from specflow.planning.demo import ControlledPlanningAdapter


class PaperlessConfigAdapter(ControlledPlanningAdapter):
    READS = (
        ("src-ui/src/app/components/admin/settings/settings.component.html", 338, 415),
        ("src-ui/src/app/components/admin/settings/settings.component.ts", 580, 611),
        ("src-ui/src/app/app-routing.module.ts", 210, 239),
        ("src-ui/src/app/components/common/edit-dialog/edit-dialog.component.ts", 62, 108),
        ("src-ui/src/app/components/common/edit-dialog/edit-dialog.component.ts", 155, 198),
        ("src-ui/src/app/data/ui-settings.ts", 88, 100),
        (
            "src-ui/src/app/components/common/edit-dialog/tag-edit-dialog/tag-edit-dialog.component.ts",
            1,
            45,
        ),
        (
            "src-ui/src/app/components/common/edit-dialog/document-type-edit-dialog/"
            "document-type-edit-dialog.component.ts",
            1,
            46,
        ),
    )

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "candidate_plan" in data:
            return super().complete(payload)
        self.requests.append(payload)
        observations = [item["result"] for item in data["observations"]]
        index = len(observations)
        if index == 0:
            value = self.tool("list_tree", limit=20)
        elif index == 1:
            value = self.tool(
                "search", query="defaultPerms", path_contains="settings.component", limit=20
            )
        elif index - 2 < len(self.READS):
            path, start, end = self.READS[index - 2]
            value = self.tool("read_file", path=path, start_line=start, end_line=end)
        else:
            refs = [
                entry["evidence_id"]
                for observation in observations
                if observation["tool"] == "read_file"
                for entry in observation["evidence"]
            ]
            value = {
                "schema_version": "planning.s1.v1",
                "action": "submit_plan",
                "plan": {
                    "schema_version": "planning-plan.s1.v1",
                    "summary": "现有用户级 Default Permissions 可为本用户从 Web 新建标签"
                    "和文档类型预填组权限；"
                    "本次使用已有功能手工设置一次，无需代码修改任务。",
                    "settings_entry": "用目标已有用户登录，进入 /settings，打开 Permissions 页签的 "
                    "Default Permissions；设置 Default View Permissions / Groups 与 "
                    "Default Edit Permissions / Groups。",
                    "permission_prerequisites": [
                        "按题设用户已具备保存 UI 设置、创建标签和文档类型的权限，"
                        "目标查看/编辑组已经存在。",
                        "进入 /settings 需要 Change UISettings；"
                        "组选择器及组列表需要 View Group 权限。"
                        "看不到组时先核对该权限，不清空 owner 或扩大文档权限作为绕过。",
                    ],
                    "steps": [
                        "先记录当前默认 owner、用户及组选择；保留原 owner 和不相关设置，"
                        "尤其不要把 owner 清为空。",
                        "在 Default View Permissions 的 Groups 选择题设目标查看组；"
                        "在 Default Edit Permissions 的 "
                        "Groups 选择题设目标编辑组。界面提示编辑权限同时授予查看权限。",
                        "保存设置，再次进入 /settings 的 Permissions 页签，"
                        "确认两个组选择已持久保存。",
                        "分别打开 Web 新建 Tag 与新建 Document Type 对话框，"
                        "检查权限区域已预填目标组和原 owner；"
                        "按需保存测试对象并核对实际对象权限。以上是待执行的验证步骤，本轮没有操作服务。",
                    ],
                    "web_api_boundary": "这些是当前用户从 Web 新建元数据对象时的默认预填；"
                    "公共创建对话框在 CREATE 模式读取设置并在请求内发送 owner/set_permissions。"
                    "不会回写既有标签或文档类型，也不构成直接 REST API 的组织强制策略；"
                    "不增加新用户自动初始化或登录同步。",
                    "document_permissions_boundary": "设置页原文明确 "
                    "These settings do not apply to documents。"
                    "本次不修改任何既有文档的 owner、查看或编辑 ACL，也不批量共享文档；"
                    "元数据对象的组权限不能当作文档已共享的证据。",
                    "evidence_refs": refs,
                    "acceptance": [
                        {
                            "criterion": "目标用户保存后重新打开设置，查看组和编辑组均保持所选值，"
                            "原 owner 与其他设置不变。",
                            "method": "在测试环境按步骤保存、重开并对照设置前记录；本轮未执行。",
                            "evidence_refs": refs,
                        },
                        {
                            "criterion": "Web 分别新建标签和文档类型时预填目标组，"
                            "保存后的两类对象权限符合选择。",
                            "method": "检查两个创建对话框及保存请求的 owner/set_permissions，"
                            "再核对对象权限；本轮未执行。",
                            "evidence_refs": refs,
                        },
                        {
                            "criterion": "既有标签/文档类型和所有文档现有 ACL 保持不变，"
                            "不宣称直接 REST 被强制。",
                            "method": "对比操作前后的既有对象/文档 ACL，"
                            "并将直接 REST 行为记为单独边界；本轮未执行。",
                            "evidence_refs": refs,
                        },
                    ],
                    "work_items": [],
                    "limitations": [
                        "这是依据完整固定 Git 静态源码编写的受控模板，用于验证内容合同和工程链；"
                        "不是一次真实模型自主定位或 N01/N02 业务评分。",
                        "没有运行 Paperless、登录、保存设置、创建对象或实际权限回归；"
                        "以上验收全部 NOT_RUN。",
                    ],
                    "execution_status": "NOT_RUN",
                },
            }
        return {
            "content": canonical(value),
            "usage": {"input_tokens": 3, "output_tokens": 4},
            "model": payload["model"],
        }
