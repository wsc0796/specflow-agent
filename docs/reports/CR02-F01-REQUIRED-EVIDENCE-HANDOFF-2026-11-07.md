# CR02 F01 必读对照离线工程接续

2026-11-07，Asia/Shanghai。唯一执行 checkout：`C:/Users/50469/specflow-h04-f03-20261023`。

- 已读 AGENTS、冻结基线、任务与批准方案；保留原有未提交成果。
- 本轮日志根：`C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/work`。
- 日志运行器复用前轮 `run-pytest.py`：离线 no-sync、禁外部插件/bytecode，仅在子进程移除四项 Provider 配置，使用 pytest 默认临时目录。
- 原有 diff 已保存为日志根 `preexisting.diff`。
- 红灯：`required-red.log/.exit`，8 failed、33 deselected、1.91 秒、退出1；session 30201 已结束。首轮绿灯：`required-green-first.log/.exit`，41 passed、7.98秒、退出0，session 67955已结束。
- 实现已落在规定4文件；新增回归均在规定4测试文件。`baseline/` 保存本轮前8文件等价基线，最终以相对基线 diff 归属成果。
- 链路测试中间失败为新增测试字段适配（accepted 身份、event_type、payload/projection_hash、工具与模型投影筛选）和规则范围夹具。原日志 `required-chain-first`、`required-chain-fix`、`required-chain-projection` 保留，不作为产品已通过证据。
- 定向/相关回归 session 36007 已结束，306 passed / 1 failed，266.04秒。唯一失败是新增测试查询 snapshots 表误用 body 列；按既有 manifest 列修正，`focused-failure-recheck.log/.exit` 单项复验已退出0。其余已通过内容不重复跑。
- 唯一最终全库：exec session **91563已结束，退出0**；`full-pytest-final.log/.exit`，1989 passed、3 skipped、3 warnings，779.74秒。使用默认临时目录。本轮无遗留测试进程，不重跑全库。
- Ruff check、format --check（320文件）和 diff --check 已退出0，`ruff-check-final`、`ruff-format-final`、`diff-check-final` 日志及退出码在 work。
- 六种实际链路产物已复制到 `C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs`；`evidence-index.json` 提供 review/job/input/report 与正文入口。
- 完成报告 `CR02-F01-REQUIRED-EVIDENCE-OFFLINE-2026-11-07.md`、CR02-CURRENT已同步；work/this-round.diff及摘要归属本轮8文件，baseline与preexisting.diff保留。
- 无真实 Provider 调用、无新 trial、无提交推送，HEAD仍为d2d5a65226ba661ea152c960e37c4c82552d90d4。下一步由架构窗口做最终验收；本执行窗口收尾后停止，不自动真实复验。
