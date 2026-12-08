# CR02 协议 grammar 与委派关闭：30 分钟接续记录

日期：2026-11-06（Asia/Shanghai）。执行窗口：20:30–21:00。
唯一 checkout：`C:/Users/50469/specflow-h04-f03-20261023`。
起点 HEAD：`d2d5a65226ba661ea152c960e37c4c82552d90d4`。
收尾：20:55 左右完成本轮实现与验证，处于 30 分钟窗口内。215 项定向回归、Ruff 及隔离 Provider 后的单次全库验证通过。本轮目标完成，不代表整个 P1 或真实语义验收完成。

## 授权与范围

接续 `CR02-SPRINT-P1-FEEDBACK-2026-11-06.md` 的已保存反馈修复，只实施计划 Task 1.7、1.8：让模型可见 grammar 输出已有引用身份域说明，关闭委派时不再展示委派动作与父动作验收字段。原有非法引用拒绝、报告 schema v2.1、数据库和历史迁移保持不变。

当前持久聊天已成功创建内置 goal。用户后续明确允许子代理，因此仅委派一个只读核查，检查冻结 profile 与重放兼容边界；子代理不修改文件、不运行测试。其他未提交改动保留。本轮不调用真实模型、不读取凭据值、不提交、不推送、不创建 worktree。

## 实际变更

- `src/specflow/contract_review/profiles.py`：从字段 description 生成带所属模型/字段名的 `FIELD_NOTES`；无 description 的 grammar 保持原格式；按委派开关生成父动作提示。
- `src/specflow/contract_review/actions.py`：新增供提示使用的父动作 schema 投影。关闭委派时去掉 DelegateAction 和 ToolAction/ParentSubmit 的 child_result_reviews；不修改 parse_action 的既有拒绝逻辑。
- `tests/contract_review/test_protocol_grammar.py`：8 项受控检查覆盖引用说明进入真实 analysis_prompt、关闭/开启委派、开启侧不受关闭侧生成影响、协议版本保持及关闭侧非法输出仍被拒绝。
- 本报告记录本轮真实执行结果；不改写上一轮的失败或验证历史。
- `docs/tasks/CR02-SPRINT-P1.md` 与 `docs/reports/CR02-CURRENT.md` 只追加本轮完成记录和报告入口，保留其他窗口已有内容。

`report.adopted_child_result_refs` 是现有 v2.1 报告字段，仍在 grammar 中，关闭委派时明确要求为空数组；本轮不删除或改名该报告字段。

## 验证记录

| 检查 | 已观察结果 |
|---|---|
| 修改前新增 grammar 测试 | 4 failed / 4 passed / 1 warning；失败对应缺少字段说明、关闭委派仍展示 DelegateAction |
| 修改后定向回归 | 215 passed / 1 warning，281.77s，退出 0；含本轮 8 项及此前反馈、动态流程、F01、重放、检查点回归 |
| Ruff check | 通过；既有 tests/test_coordinator.py:113 noqa 告警保留 |
| Ruff format --check 首轮 | 1 file would be reformatted，309 files already formatted；保留原失败记录，随后仅修正本次 profiles.py 排版 |
| 格式修正及最终 Ruff | 仅格式化本轮 profiles.py；最终 check 通过、format --check 为 313 files already formatted，均退出 0 |
| 隔离 Provider 后全库 | 单次运行收集 1842 项，1839 passed / 3 skipped / 3 warnings，883.88s（14 分 43 秒），退出 0 |
| 最终差异检查 | git diff --check 通过；仅既有 LF/CRLF 提示，未改 Git 配置 |
| 真实模型语义 | NOT_RUN |

日志目录：`C:/Users/50469/Documents/Codex/2026-11-06/learning-specflow-cr02-r04-2-checkout/work/cr02-grammar`。

日志与退出码分别保存：`grammar-red.log`/`grammar-red-exit.txt`、`focused-green.log`/`focused-green-exit.txt`、`ruff-check-final.log`/`ruff-check-final-exit.txt`、`ruff-format-final.log`/`ruff-format-final-exit.txt`、`full-suite-isolated.log`/`full-suite-isolated-exit.txt`。格式首轮未通过的记录为 `ruff-format.log`；`ruff-format-fix.log` 记录仅格式化本次 profiles.py。三个 skip 均为既有 Windows symlink 权限场景；三个 warning 为 Starlette 弃用及两个测试类收集提示，不以修改旧测试消除。

测试进程设置 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`、`PYTHONDONTWRITEBYTECODE=1`、`PYTHONIOENCODING=utf-8`，仅对子进程移除 `SPECFLOW_LLM_API_KEY`、`SPECFLOW_LLM_BASE_URL`、`SPECFLOW_LLM_MODEL`、`SPECFLOW_LLM_TIMEOUT_SECONDS`；不读取或打印其值。沿用 tests/conftest.py 的同步/异步 HTTP 传输阻断。

已执行命令（唯一 checkout 中）：

```powershell
uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_protocol_grammar.py
uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_protocol_grammar.py tests/contract_review/test_protocol_feedback.py tests/contract_review/test_reference_feedback.py tests/contract_review/test_dynamic_workflow.py tests/contract_review/test_f01_pilot.py tests/contract_review/test_replay.py tests/contract_review/test_checkpoints.py
uv run --offline --no-sync ruff check --no-cache .
uv run --offline --no-sync ruff format --check --no-cache .
uv run --offline --no-sync ruff format --no-cache src/specflow/contract_review/profiles.py
uv run --offline --no-sync pytest -v -p no:cacheprovider
git diff --check
```

## 兼容与证据边界

本轮修改模型可见提示，不证明真实模型会正确引用或纠错。此前历史 F01 原始归档回放仍未完成；不新增真实试次，不修改 pilot 注册代码、profile_id 或 guard，不实施跨试次预算功能。

只读子代理沿实际调用方确认：

- 当前新生成提示同时影响 `run_f01_pilot.make_profile()` 的 v3 profile 与并行新增离线 demo 的 profile；二者使用 delegation=False，并通过共享 runtime 工厂注册。工厂不迁移历史冻结配置。两个命令入口要求新输出目录，正常新试次不会复用旧 trial 数据库；本轮没有运行真实 pilot。Task 1.9 的新 profile 身份升级仍待后续任务。
- 已冻结输入保存完整 execution_profile，原记录不重写；新生成 profile 的哈希会变化。`RetryService.submit()`、领取/后续入队路径保留 profile 一致性检查，因此旧数据库的任务跨版本续跑可能返回 RETRY_PROFILE_UNAVAILABLE，而不是自动用新提示继续。
- HTTP 幂等重放仍可返回已保存响应；步骤前缀复用另受源码 build 指纹约束。版本不兼容时，按既有显式 stop/restart_fresh 策略拒绝或重新执行，本轮不放宽保护。
- 现有 `test_retry_refuses_profile_drift_without_fallback_replacement` 和前缀兼容测试覆盖相关拒绝/fallback 行为；测试通过不等于保证所有旧数据库跨版本兼容。新 grammar 的直接测试只证明模型可见说明与结构，不证明历史 profile 兼容或真实模型收益。

核查入口：`scripts/contract_review/run_f01_pilot.py`、`demo_offline_review.py` 的 profile 生成/新目录要求及 `review_runtime.py` 的注册，`src/specflow/contract_review/inputs.py` 的冻结 profile，`retries.py` 的 profile 一致性检查，`replay.py` 的 compatibility()。子代理仅阅读，未运行验证。本轮不将 D0、整个 P1 或真实语义验收标为完成。

## 共享工作区变化

20:39 核对发现其他窗口新增了 P2 入口文件 `review_runtime.py`、`demo_offline_review.py`、`test_review_runtime.py` 及任务单，并修改 pilot 脚本与测试。本线程未修改这些文件；本轮全库的 1842 项包含这些并行新增检查，不全部归为本轮成果。全库运行开始后，本线程不再修改源码；20:41 记录的源码文件时间戳与大小，到全库结束核对未出现变化。此核对用于识别并行改动，不冒充供应商或真实模型验证。

全库 exec session `38143` 已结束，退出 0，日志时间为 20:39–20:54；定向 session `87426` 已结束，退出 0。本线程无遗留测试进程；不据此断言其他窗口的进程状态。未暂存、未提交、未推送，HEAD 仍为起点值。

## 后续范围

历史 F01 原始归档回放、新 pilot profile 身份升级、guard/跨试次预算及真实模型试次均不在本轮完成范围内。grammar 说明可见与受控流程通过，不证明真实模型会纠正引用错误。保留原有调用账本、引用拒绝及冻结配置兼容边界，不将本轮结果计为用户独立编写或学习证据。
