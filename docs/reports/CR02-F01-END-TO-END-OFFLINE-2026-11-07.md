# CR02 F01 同一 job 离线联测

2026-11-07，Asia/Shanghai。测试基于 checkout HEAD `d2d5a65` 及已有未提交的冲刺实现。
本次新增 4 个测试实例，生产代码和脚本接口未改。 [任务单](../tasks/CR02-F01-END-TO-END-OFFLINE.md)

本轮离线联测已完成。最终全库 1958 通过、3 跳过、3 条警告，853.73 秒，退出 0。
定向回归 186 项及 Ruff 检查通过，原始失败日志与复查结果均保留。

## 同一 job 的证据

两次正向试次都调用 `run_pilot(live=True)` 的正常入口，由现有代码校验时窗、按 trial_id
提交累计账本预占、准备冻结的 F01 材料，并在归档后决定是否结算。测试替换 `_run_api`
的子进程及本地监听边界，在进程内用 TestClient 调用相同的应用装配和
`submit_and_observe`，通过真实 API 提交、轮询并查询同一 job 的事件和报告。
GuardedFlashAdapter 使用原版 live policy、合成凭据和受控时钟。
既有 demo 仅提供 MockTransport 的响应正文。

每次 MockTransport 回调通过独立只读 SQLite 连接按本次 trial_id 查到
`reserved=2000000, settled=NULL`，单位为微元。相同请求摘要同时出现在 Guard 的
`reserved_before_adapter_http`、MockTransport 回调和 Worker 的 `request_projected`。
Guard 日志以 `trial_call_id` 对应 `http_transport_entered`，Worker 事件以
review/job/input 对应真实 API 报告，判分另核对报告版本。汇总保留同一 job 的身份和三层计数。

退出 TestClient 后实测 Worker 线程已停止，TrialLedger 文件已关闭。测试此时写入
`cleanup.json`。其中 `worker_stopped` 和 `journal_closed` 来自实测，
`local_process_exited`、`forced_stop`、`exit_code` 是供现有结算逻辑读取的
接缝兼容字段。实际子进程退出、Uvicorn 监听及真实 Provider 网络超出这条联测的证据范围。

## 可复查试次

下表来自定向回归日志对应的复制产物，case 均为 `CR02-F01`，时钟和费用均为离线合成值。

| 试次 | MockTransport 派发 | 持久预算结果 |
|---|---:|---|
| `TR02-F01-COMMON-91` | 2 | 两次 usage 各核算 CNY 0.000019，累计结算 CNY 0.000038 |
| `TR02-F01-COMMON-92` | 2 | 末次无 usage。Guard 保留 CNY 1.080576 单次预占，累计账本保留 CNY 2 |
| `TR02-F01-COMMON-93` | 0 | 已占 CNY 18.000001，拒绝 `SPRINT_BUDGET_EXHAUSTED`，无试次记录 |
| `TR02-F01-COMMON-94` | 0 | 时钟正好达到结束时刻，拒绝 `TRIAL_OFF_PEAK_WINDOW_REQUIRED`，无试次记录 |
| 重提 `91` 和 `92` | 各 0 | 同一账本与 trial_id，拒绝 `SPRINT_TRIAL_ALREADY_RESERVED`，占额及结算记录一致 |

| 试次 | Review | Job | Input | Report |
|---|---|---|---|---|
| 91 | `cr_6706a42aaa474b0f9268cc9306308e5f` | `job_f35282d06d994ca6ae5c963187eebfc7` | `ir_731ea0d426ad45028af2661c24f7c659` | `report_a8d1f43267c44c94a69efbb762a51003` |
| 92 | `cr_803a7601b6c44766bd078c15f0af8b10` | `job_817818c29281441c822cdd1dbfe41c68` | `ir_fde9fb7bc8d54c53b3435012c69fe74d` | `report_9fd95c68936a4a7795276021949c84ca` |

两个 job 都产出 `completed_degraded` 报告，明确记录证据不足。现有 `score_review` 及
`summarize_eval_batch` 命令入口均返回 0。协议为 PASS，结构断言分别为 PASS 和 FAIL。
报告未把实现路径列入工作项，`docs/api.md` 正文未送达已接受的模型调用。
语义为 NOT_RUN，原因为缺少人工判断。
试次卡片中的 `requested_live_execution` 表示进入真实准入分支。
`business_model_http_attempts` 计数均来自 MockTransport，实际 Provider 网络派发为 0。
试次卡片原有的判据来源文字来自 pilot 固定字段。评分使用随产物附带的
`synthetic-assertions.json`，用例身份在评分中标记为 `caller_assertion_pack`。

- 已知 usage [派发记录](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/91-known-usage/dispatch-observations.json) · [报告 Markdown](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/91-known-usage/report.md) · [归档 JSON](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/91-known-usage/review-evidence.json) · [评分 JSON](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/91-known-usage/score.json) · [汇总 JSON](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/91-known-usage/batch/summary.json) · [汇总 Markdown](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/91-known-usage/batch/summary.md)
- 未知 usage [试次记录](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/92-unknown-usage/run.json) · [派发记录](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/92-unknown-usage/dispatch-observations.json) · [归档 JSON](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/92-unknown-usage/review-evidence.json) · [汇总 JSON](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/92-unknown-usage/batch/summary.json) · [汇总 Markdown](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/92-unknown-usage/batch/summary.md)
- 零派发 [超额](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/93-over-limit/run.json) · [过期](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/94-expired-window/run.json) · [重复 91](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/91-known-usage/duplicate-run.json) · [重复 92](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end/92-unknown-usage/duplicate-run.json)

## 验证

| 检查 | 结果 | 记录 |
|---|---|---|
| 定向与相关回归 | 186 通过、1 条警告，50.39 秒，退出 0 | [日志](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/focused-pytest.log) · [退出码](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/focused-pytest.exit) |
| Ruff check / format | 检查通过，320 个文件符合格式，均退出 0 | [check](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/ruff-check.log) · [format](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/ruff-format.log) |
| Git 差异检查 | `git diff --check` 退出 0 | [退出码](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/diff-check.exit) |
| 首轮全库 `pytest -v` | 1954 通过、4 失败、3 跳过、3 条警告，908.90 秒，退出 1 | [日志](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/full-pytest.log) · [退出码](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/full-pytest.exit) |
| 默认临时目录定向复查 | 上述 4 项均通过、1 条警告，15.13 秒，退出 0 | [日志](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/full-failures-default-temp.log) · [退出码](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/full-failures-default-temp.exit) |
| 最终全库 `pytest -v` | 使用 pytest 默认临时目录，1958 通过、3 跳过、3 条警告，853.73 秒，退出 0 | [日志](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/full-pytest-final.log) · [退出码](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/full-pytest-final.exit) |

首轮运行器为了保留现场，将整个套件的 `--basetemp` 放在聊天的深层路径。
四项既有 B2 用例因此在 `git show <revision>:contracts/create-only.json` 处触发
`FIXED_GIT_SOURCE_UNAVAILABLE`。在失败现场复查同一条只读 Git 命令，返回
`Filename too long`，退出 128。单命令启用 `core.longpaths=true` 后同一读取退出 0。
修正运行器使用 pytest 默认临时目录后，四项定向复查和最终全库均通过。Git 全局配置、Windows
设置和产品代码均未因此修改。 [Git 路径诊断日志](C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/git-long-path-diagnosis.log)

在唯一 checkout 内可用以下 PowerShell 复跑新增测试。保留 `tests/conftest.py`
的真实 HTTP 阻断。运行器只在测试子进程移除四项 `SPECFLOW_LLM_*` 配置。
运行名需选择新的值，避免覆盖已有日志。

```powershell
& .venv/Scripts/python.exe 'C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/run-pytest.py' verify-f01 -v tests/contract_review/test_f01_end_to_end.py
```

用户已在架构聊天确认 F01-1 单条，即指出 v2 `POST /exports` 成功响应的文档示例缺少
`job_id`，并建议在示例使用该字段。F01-2 及其余候选待确认，完整判据包尚未冻结。
真实模型业务表现仍待验证。本次证据交由架构窗口验收。 [判据记录](CR02-ARCHITECT-CONTROL-2026-11-06.md#业务判据逐条确认2026-11-07)
