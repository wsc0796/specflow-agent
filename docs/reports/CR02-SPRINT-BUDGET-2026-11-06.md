# CR02 Task 1.10 跨试次预算与执行窗口

日期为 2026-11-06，Asia/Shanghai。唯一 checkout 为
`C:/Users/50469/specflow-h04-f03-20261023`，起点 HEAD 为
`d2d5a65226ba661ea152c960e37c4c82552d90d4`。预算切片定向与 CLI 验证通过。全库有一项既有项目记忆用例失败，单独复跑通过。

## 实际行为

- F01 pilot 的 `--run` 要求新试次身份、带偏移的起止时间和 checkout 外的共用账本。
  时间必须在同一上海自然日的 18:00 至次日 00:00 范围内，终点排除。父进程、子进程、
  adapter 和底层传输都检查窗口。独立审查用受控时钟与 MockTransport 复现了刷盘跨过
  截止时刻后仍能派发的问题，修复在调用底层传输前再次检查。
- 在准备 case 和启动本地 API 前，SQLite 写事务同时检查累计余额和写入 CNY 2 预占。
  只有事务提交成功的首次预占可以派发。CNY 20 上限包含期初占额、未结算预占和已知
  费用，以整数微元保存。同一身份或旧试次 -01/-02 不能重派。
- 观察返回、子进程正常退出、调用日志闭合且全部费用可核对时，父进程将预占替换为
  已知费用上界。重复提交同一结算值不会重复记账。日志损坏、中断、强停或未知用量
  保留 CNY 2 预占。缺失、损坏或无法打开的累计账本拒绝新试次。
- 新试次使用 v4 冻结 profile，承接前序协议提示变更。共享应用工厂和无 key demo
  的入口继续可用。

## 账本与使用条件

整个冲刺须使用同一份 checkout 外的本地 SQLite 文件。初始化时输入经过核对的历史
试次占额，包含未结算的历史预留。使用不同账本会产生独立余额。下面是本轮合成演示
的初始化命令，CNY 18 只属于该演示。

```powershell
uv run --offline --no-sync python scripts/contract_review/sprint_budget.py $ledgerFile --opening-cny 18
```

窗口约束使用本地时钟。单次估价继续使用 2026-11-01 核验的固化费率和模型约束。
未来付费试跑仍需重新核对费率、模型身份、历史占额和当批授权。本轮真实 Provider
请求为 0，真实语义为 NOT_RUN。

## 验证与可复查产物

日志目录为 `C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-sprint-budget`。
下面命令在 checkout 执行。测试子进程禁用第三方 pytest 插件和 bytecode，输出为
UTF-8，只按名称移除四项 Provider 环境变量。仓库的 conftest 保持 HTTP 阻断。

| 证据 | 命令或产物 | 结果 |
|---|---|---|
| 实现前失败 | `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_sprint_budget.py`，`red-budget.log`、`red-budget.exit` | 退出 1。新模块尚未实现，5 个测试在加载时失败 |
| 首次定向验证 | `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_sprint_budget.py tests/contract_review/test_f01_pilot.py tests/contract_review/test_review_runtime.py`，`targeted-initial.log` | 退出 0，91 passed |
| 最终定向验证 | 同一命令，`targeted-final.log` | 退出 0，93 passed，74.41 秒 |
| 全库 | `uv run --offline --no-sync pytest -v -p no:cacheprovider`，`full-pytest.log`、`full-pytest.exit` | 退出 1，1864 passed / 1 failed / 3 skipped / 3 warnings，1634.47 秒 |
| 静态门禁 | `uv run --offline --no-sync ruff check .` 和 `uv run --offline --no-sync ruff format --check .` | 两项退出 0，315 文件格式通过 |
| Git 差异检查 | `git diff --check`，`diff-check.log`、`diff-check.exit` | 退出 0 |
| 失败项隔离复跑 | `uv run --offline --no-sync pytest -vv --showlocals -p no:cacheprovider tests/contract_review/test_project_memory.py::test_publication_never_rewrites_running_queued_or_completed_inputs`，`project-memory-isolated.log` | 退出 0，1 passed，4.70 秒 |

全库失败项直接使用项目测试的 `ControlledAdapter`，不经过 F01 pilot 或累计账本。
只读查询原失败 fixture 的 SQLite 得到 `CALL_RESULT_UNKNOWN`，从
`dispatch_started` 到 `job_failed` 约 5.05 秒，与该用例 5 秒模型超时一致。
受控调用随后才达到 `call_quiesced`。原始查询证据为
`full-failed-fixture-jobs.log` 和 `full-failed-fixture-events.log`。单测复跑通过，
原全库运行仍为退出 1。随后薄判分器的综合全库门禁退出 0，1914 通过，原失败用例在该次全库中通过。详见 [判分器报告](CR02-SPRINT-SCORER-2026-11-06.md)。


测试中，MockTransport 收到请求时重新打开 SQLite 读到 CNY 2 预占。已知的合成用量
结算为 CNY 0.000019。缺用量、异常中断、强停或损坏日志的四个分支均保留 CNY 2。
两个并发 SQLite 连接争夺最后 CNY 2，只有一笔准入。截止时刻和历史身份回归均通过。

独立 CLI 演示产物位于日志目录的 `cli-offline` 子目录。只设置固定的公开通道元数据
`ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic` 和
`ANTHROPIC_MODEL=deepseek-v4-flash`。初始化退出 0，然后执行两条拒绝用例。

```powershell
uv run --offline --no-sync python scripts/contract_review/run_f01_pilot.py --run --trial-id TR02-F01-COMMON-03 --not-before 2026-11-01T18:00:00+08:00 --expires 2026-11-02T00:00:00+08:00 --sprint-ledger $ledgerFile --output $runDir
uv run --offline --no-sync python scripts/contract_review/run_f01_pilot.py --run --trial-id TR02-F01-COMMON-04 --not-before 2026-11-06T18:00:00 --sprint-ledger $ledgerFile --output $invalidDir
```

过期用例退出 3，`expired/run.json` 为 `TRIAL_OFF_PEAK_WINDOW_REQUIRED`，派发数为
0。无效用例退出 3，`invalid.log` 为 `TRIAL_WINDOW_INVALID`，没有创建输出目录。
`ledger-readback.log` 从只读 SQLite 连接确认期初为 18,000,000 微元、试次行数为 0，
退出 0。
