# CR02 第一批入口收口交付记录

日期为 2026-11-06，唯一 checkout 为 `C:/Users/50469/specflow-h04-f03-20261023`。起点 HEAD 为 `d2d5a65226ba661ea152c960e37c4c82552d90d4`。任务范围见 `docs/tasks/CR02-SPRINT-P2-ENTRY.md`。

## 本轮交付

用户批准先同步范围，再完成共享装配、无 key 演示和验证。采用脚本层 `build_review_app`，由既有 `create_app` lifespan 管理 Worker、实例锁、迁移和数据库。F01 pilot 和 demo 共用该工厂。pilot 的父子进程监督及账本收尾沿用原路径。

离线演示使用公开 F01 材料、专用 `demo-f01-offline-v1` profile 和脚本内受控 adapter，经正式 API 和实际 Worker 生成 `completed_degraded` 报告。受控响应明确标注证据不足，语义状态为 `NOT_RUN`。独立 API key 在进程内生成，用户无需配置凭据。

实际运行命令如下，输出目录需为 checkout 外的新目录。

```powershell
uv run --offline --no-sync python scripts/contract_review/demo_offline_review.py --output C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-offline-demo
```

本次命令退出 0，运行结果为 `COMPLETED`，Provider HTTP 请求数为 0。报告和诊断已生成。

- `C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-offline-demo/report.md`
- `C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-offline-demo/review-evidence.json`
- `C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-offline-demo/diagnosis/diagnosis.md`
- `C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-offline-demo/run.json`

诊断中的 transport 一致性和正文完整性为 `UNDETERMINED`，与无模型 transport、未进行业务语义审查的演示范围一致。

## 文件

本批代码、测试和 README 共 6 个文件。

| 文件 | 变更 |
|---|---|
| `scripts/contract_review/review_runtime.py` | 新增共用工厂，前置校验 mode、API 安全配置、profile 身份/模式/provider binding 和 live adapter 类型 |
| `scripts/contract_review/run_f01_pilot.py` | `_serve` 使用共用工厂 |
| `scripts/contract_review/demo_offline_review.py` | 新增无凭据命令、受控响应、报告与诊断归档 |
| `tests/contract_review/test_review_runtime.py` | 无凭据子进程、共享接线、配置拒绝、目录保护、正常及异常清理 |
| `tests/contract_review/test_f01_pilot.py` | 既有接线经共用工厂，增加 live 模式 MockTransport 和 `_serve` 实际接线验证 |
| `README.md` | 无 key 命令、预期受控结果和产物路径 |

另同步任务单、设计入口说明、计划 Task 2.1/2.2、当前检查点和本报告。开始时已存在的协议、grammar、README 和学习/冲刺记录修改均保留。两位子代理按文件分工实现，完成后进行一次限定范围交叉审查。

## 验证

| 检查 | 结果 |
|---|---|
| 工厂、演示、pilot 组合测试 | 67 passed，1 warning，32.45 秒 |
| 无 key 独立命令 | 退出 0，报告及诊断已生成 |
| 子进程网络阻断 | 清除模型/API 环境后执行实际命令体，封禁 httpx 实际 transport，测试通过 |
| live 装配 | 真实 GuardedFlashAdapter 配合 MockTransport 和合成凭据通过 API/Worker 链路 |
| 正常与异常清理 | Worker 退出、SQLite 重开及实例锁重用检查通过 |
| Ruff check | 通过，保留既有 `tests/test_coordinator.py:113` noqa 提示 |
| Ruff format --check | 313 文件通过 |
| git diff --check | 通过 |
| 全库 pytest | 1839 passed / 3 skipped / 3 warnings，868.83 秒，退出 0 |
| 真实模型 | 本轮未调用 |

首次新增测试出现 2 项诊断失败。原因是 pilot 归档的 `report_json`/`report_markdown` 尚未包装为诊断器用于索引报告的 `reports` 映射。demo 已将同一 API 响应按 `report_revision_id` 包装，并显式选择该报告，后续 67 项组合测试通过。原始失败日志保留。

全库 3 项跳过均为 Windows 符号链接权限条件。3 项警告分别为 Starlette 的现有 httpx 弃用提示及 TestStrategyAgent、TestStrategyOutput 的既有测试收集提示。本次全库检查包含当前工作区的前序协议/grammar 改动，全部通过。

日志目录为 `C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-entry-first-batch`，包含 `runtime-tests.log`、`targeted-tests.log`、`demo-command.log`、`full-pytest.log` 和 `full-pytest-exit.txt`。

测试进程使用 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`、`PYTHONDONTWRITEBYTECODE=1`、`PYTHONIOENCODING=utf-8`，移除本次子进程的 `SPECFLOW_LLM_API_KEY`、`SPECFLOW_LLM_BASE_URL`、`SPECFLOW_LLM_MODEL`、`SPECFLOW_LLM_TIMEOUT_SECONDS`，避免前序已确认的旧 CLI 环境污染。

```powershell
uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_review_runtime.py tests/contract_review/test_f01_pilot.py
uv run --offline --no-sync pytest -v -p no:cacheprovider
uv run --offline --no-sync ruff check --no-cache .
uv run --offline --no-sync ruff format --check --no-cache .
git diff --check
```

## 交付边界

本批保留现有工作区改动，产品仓库未提交或推送。新增共享装配属于 checkout 内脚本用法。真实启用仍需参数化窗口及累计预算的派发前持久预占、幂等结算和中断占额验证；本批类型校验只验证 guarded adapter 接线。B0、真实语义及记忆评测按后续任务执行。

上下文占用比例无可靠指标，本轮恢复入口为本报告和任务单。全库测试 session `10911` 已结束，退出 0，无本轮运行中测试。产品 HEAD 仍为起点提交。
