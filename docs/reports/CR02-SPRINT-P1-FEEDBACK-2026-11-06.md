# CR02 协议反馈：30 分钟工程切片

日期：2026-11-06（Asia/Shanghai）。窗口：19:53:10–20:23:10。
唯一 checkout：`C:/Users/50469/specflow-h04-f03-20261023`。
起点 HEAD：`d2d5a65226ba661ea152c960e37c4c82552d90d4`。

收尾：20:23，30 分钟窗口结束。局部协议反馈修复、项目记录同步与可审阅补丁已交付；新增 19 项测试通过。全库首轮的两项环境相关失败已定向复验通过，完整过程保留。没有提交、推送或真实模型调用。

## 授权与目标

用户要求同步当前内容，按助手建议持续推进 30 分钟并交付结果。本轮由助手完成局部代码与离线验证，不计入用户独立编写或理解的证据。保留原有工作区修改；不提交、不推送、不派发子代理、不新建 worktree、不进行真实模型调用。

目标：在不放宽报告和材料校验的前提下，为可纠正的引用错误提供字段路径、出错引用值和允许的身份域，并验证运行器能够把这些信息传给后续纠错请求。

应用内 `get_goal` 返回 `Goal tools require a persistent thread.`，因此没有创建成功的应用内 goal。本文件是本轮可恢复的执行记录，不冒充内置 goal 状态。

## 范围与验收

- 修改 `protocol.py`、`report_validation.py`、`dynamic_runner.py` 及直接相关测试。
- 同步 `CR02-CURRENT.md` 与减法决策中的两项助手建议，保留原第一项。
- 先用测试复现旧反馈缺少定位字段，再实现修复，记录失败与通过结果。
- 非法引用仍被拒绝；反馈包含对应字段路径、受限长度的引用 ID 和允许域。
- Pydantic 错误继续不回显原始输入；正文损坏、重复引用等既有拒绝规则不放宽。
- 检查受控运行器纠错、相关回归、Ruff 与差异；完成前按项目要求运行全库离线门禁。
- 不修改协议字段名、报告 schema 版本、数据库表或迁移、`require_test_runtime()`，不展开阶段 1 其余任务。

## 已有内容同步

产品方向：以可靠后端承载 AI 辅助 API 契约审查；实际提效仍须与简单基线及人工流程分别验证。
第一项结构化项目规则记忆沿用已确认记录。第二、第三项由助手提出：调用预算与用量结算、证据引用与范围校验。建议保留其可验证行为，不承诺保留全部当前实现。

讨论形成的工程判断：模型提出解释和动作；证据支持结论；业务状态证明执行完成。推理、检索、记忆、通信中的错误不能未经核实升级成正式事实，调用被接受也不等于业务完成。本轮选用引用错误反馈作为第一个可交付切片，正是为了在维持确定性拒绝边界的同时，让模型获得可操作的纠错信息。

执行方式调整：不再把完整架构教学或逐项问答作为本轮工程前置。用户授权助手实施当前局部修复；主线的真实语义评估、后续任务及本人学习成果仍分别记录，不以本轮通过代替。

## 根因与证据边界

修复前，引用校验经 `report_validation.require()` 只产生 `ValueError(message)`；`dynamic_runner.correction()` 对此只生成 `issues=[{"message": ...}]`。于是引用校验的字段、出错引用和允许域不能进入下一轮纠错反馈。

计划引用的两个 `C:/Users/50469/AppData/Local/Temp/specflow-f01-deepseek-live-20261101-*` SQLite 归档在原路径不可用。本轮先使用受控样例，不能宣称完成四份历史原始响应回放，也不证明真实模型纠错成功率提高。

## 执行状态

20:23：本轮局部交付完成；全库运行结束，环境相关的两项失败已完成隔离复验，产物已导出。`ProtocolViolation` 保留 `ValueError` 兼容性，按具体引用字段携带路径、引用 ID 和允许域；运行器为报告错误添加 `report` 前缀并传入下一次纠错请求。

已覆盖动作 reason 中的 source/rule/observation 引用，以及 findings 的 observation/external evidence、acceptance 的 external evidence 字段。其他校验保持原行为；本轮没有把所有错误都结构化，也没有实施后续 grammar 输出改造。

## 验证结果

| 验证 | 当前结果 |
|---|---|
| 修复前运行层回归 | 2 failed / 1 passed；两项失败定位为反馈缺少 `path`，见 `red-feedback.log` |
| 修复后针对性测试 | 19 passed / 1 warning，5.99s；见 `focused-green.log` |
| 全库 Ruff check | 通过；保留既有 `tests/test_coordinator.py:113` noqa 告警 |
| 全库 Ruff format --check | 309 files already formatted |
| git diff --check | 通过；仅 Git 的 LF/CRLF 提示 |
| 全库 pytest 首轮 | 1815 passed / 2 failed / 3 skipped / 3 warnings，791.80s，退出 1；保留原日志 |
| 环境隔离后的定向复验 | 首轮失败的 2 项 CLI 测试 + 全部 19 项新增测试：21 passed / 1 warning，9.26s，退出 0 |
| 原有关键回归 | R04 部分替代、未知用量保留预留、结算幂等均在本轮全库执行中通过 |
| 真实模型语义验证 | `NOT_RUN` |

日志目录：`C:/Users/50469/Documents/Codex/2026-11-06/learning-specflow-cr02-r04-2-checkout/work/cr02-feedback`。

本轮期间修正了两个测试准备问题：首先，原计划误把 `tool_actions` 当实际派发次数；根据 `dynamic_ledger.propose()` 与调用记录确认其包含非法提议计数，因此保留预算断言并增加实际派发断言。其次，新建合成报告中的 `not_ready` 工作项必须有 blocker，已修正夹具。未降低产品断言。测试复用 fixture 的显式重导出修复了 Ruff F811 告警。

### 全库首轮的环境问题

两项失败分别为 `tests/test_cli.py::test_cli_provider_config_missing_reports_clearly`（返回 4，预期 2）和 `tests/test_cli_multi_agent.py::TestMultiAgentRunner::test_non_mock_provider_is_rejected_without_executing_agents`（返回 3，预期 2）。首轮测试进程继承了宿主的 Provider 配置，而这两项测试没有自行清理环境，前提是 Provider 配置缺失。

仅检查变量名称是否存在，未读取/打印凭据值；发现 `SPECFLOW_LLM_API_KEY`、`SPECFLOW_LLM_BASE_URL`、`SPECFLOW_LLM_MODEL` 存在。仅在复验子进程中移除这三项及 `SPECFLOW_LLM_TIMEOUT_SECONDS` 后，两项测试和 19 项新增测试全部通过。未修改全局环境、Provider 配置源码或旧 CLI 测试；`tests/conftest.py` 的 HTTP 阻断始终启用，没有真实模型调用。

因此，本轮记录“全库首轮两项环境相关失败，经隔离定向复验通过”，不记录为“单次全库全绿”。没有在 30 分钟窗口内再次运行整个 1820 项套件；原失败日志和退出码保留。

命令（在唯一 checkout 中运行；`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`、`PYTHONDONTWRITEBYTECODE=1`、`PYTHONIOENCODING=utf-8`）：

```powershell
uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_protocol_feedback.py tests/contract_review/test_reference_feedback.py
uv run --offline --no-sync pytest -v -p no:cacheprovider
uv run --offline --no-sync ruff check --no-cache .
uv run --offline --no-sync ruff format --check --no-cache .
git diff --check
```

隔离复验（只改变本次 PowerShell 子进程环境）：

```powershell
foreach ($name in @('SPECFLOW_LLM_API_KEY','SPECFLOW_LLM_BASE_URL','SPECFLOW_LLM_MODEL','SPECFLOW_LLM_TIMEOUT_SECONDS')) {
    Remove-Item -LiteralPath ('Env:\' + $name) -ErrorAction SilentlyContinue
}
uv run --offline --no-sync pytest -q -p no:cacheprovider tests/test_cli.py::test_cli_provider_config_missing_reports_clearly tests/test_cli_multi_agent.py::TestMultiAgentRunner::test_non_mock_provider_is_rejected_without_executing_agents tests/contract_review/test_protocol_feedback.py tests/contract_review/test_reference_feedback.py
```

### 回显范围

`value` 只由已通过结构验证的模型引用字段填入，不包含材料正文、provider 原始响应或凭据；字符串限制 120 字符。消息限制 200 字符，允许域来自宿主静态常量。Pydantic 分支仍使用 `include_input=False`，不能把任意原始输入回显给模型。以上是本轮字段级反馈的范围约束，不等于所有输入已得到语义信任。

## 自查与交付物

本轮未派发子代理。自查了 `check_source_ref` 与各引用循环的拒绝顺序、`ProtocolViolation` 的 ValueError 兼容性、路径前缀处理、纠错次数上限与回显字段。没有改动预算计数方式、有效规则范围判定、报告持久化 schema 或既有应用权限。

`outputs/CR02-protocol-feedback.patch` 只含本轮 3 个源码文件与 2 个新增测试，未混入已有 README/设计等改动。已运行 `git apply --reverse --check` 验证该补丁与当前工作区匹配，没有实际应用或回滚。

`outputs/CR02-feedback-before-after.json` 由合成来源触发真实校验函数生成：引用存在但未投影，拒绝保持，反馈新增路径/引用值/允许域。其“before”部分为旧纯文本反馈格式的重建，不是恢复出的历史模型响应。

上述输出目录为 `C:/Users/50469/Documents/Codex/2026-11-06/learning-specflow-cr02-r04-2-checkout/outputs`。

## 恢复入口

阅读本文件、`docs/tasks/CR02-SPRINT-P1.md` 与当前 `git diff`；只继续本轮反馈切片。原始工作区已有 README、CURRENT、冲刺设计/计划/任务单及减法决策的未提交修改，不应覆盖或混合提交。

本轮全库测试 session `98444` 已结束（退出 1），隔离复验 session `15600` 已结束（退出 0）；没有遗留测试进程。全库输出为 `full-suite.log`，原退出码为 `full-suite-exit.txt`，复验输出为 `isolated-recheck.log`。没有读取可信的上下文占用百分比，比例未知；本轮不创建新聊天。

未完成范围：Task 1.1–1.2 的历史 F01 原始归档回放、阶段 1 后续 grammar/profile/guard 与真实试次、D0 本人学习确认和提交。下一次正式全库运行前，沿用上述仅对子进程清理 Provider 变量的方式。本轮局部反馈实现完成，不把这些剩余项隐去，也不自动启动它们。

后续同步（2026-11-06 20:38）：上述未完成范围是本轮 20:23 收尾时的状态。主线后来已写入 grammar 实现并切换到第一批入口收口；最新依据为 `CR02-CURRENT.md` 和 `docs/tasks/CR02-SPRINT-P2-ENTRY.md`。接续目标保存在 `CR02-NEXT-GOAL-2026-11-06.md`，不重复启动旧的 grammar 实现任务。
