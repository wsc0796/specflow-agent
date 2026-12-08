# CR02 第一批入口收口

日期为 2026-11-06，状态为第一批实现与离线验收完成。唯一 checkout 为 `C:/Users/50469/specflow-h04-f03-20261023`，起点 HEAD 为 `d2d5a65226ba661ea152c960e37c4c82552d90d4`。结果见 `docs/reports/CR02-SPRINT-P2-ENTRY-2026-11-06.md`。

## 目标与授权

交付脚本层共享应用装配和一条无 key 的 F01 演示命令，完成离线验证。用户明确要求保留当前工作区改动，本轮不调用真实模型、不提交、不推送。允许子代理按文件分工。已有协议、grammar、README 和冲刺记录改动属于前序工作。

本任务替代原计划 Task 2.1 的 `src` 内 `ReviewRuntime` 类方案，并提前执行 Task 2.1/2.2 的离线部分。实际付费试跑另待执行窗口和累计预算准入完善。阶段 1 的其余协议实验与阶段 2 的评测、B0、记忆验证仍按各自任务推进。

## 文件与职责

| 文件 | 职责 |
|---|---|
| `scripts/contract_review/review_runtime.py` | 新增薄工厂 `build_review_app`，统一数据库/artifact 路径、安全配置、profile/adapter 注入与模式校验 |
| `scripts/contract_review/run_f01_pilot.py` | `_serve` 接入工厂，保留父子进程监督及 TrialLedger 收尾 |
| `scripts/contract_review/demo_offline_review.py` | 新增无凭据命令，公开 F01 材料、受控响应、API 提交、报告和归档诊断 |
| `tests/contract_review/test_review_runtime.py` | 工厂、命令、网络隔离和清理验收 |
| `tests/contract_review/test_f01_pilot.py` | 既有 guarded adapter 接线测试改经工厂，验证 pilot 正式启动接入 |
| `README.md` | 增加一条演示命令及实际输出说明 |

同步本任务、冲刺计划、设计中的入口描述、当前检查点和本轮完成报告。产品包、数据库迁移、guard 策略和 B1/B2 离线守卫不在本批修改范围。

## 实现约定

工厂接受显式 `root`、`profiles`、`adapter`、`allowed_roots`、`api_key` 和 `mode`。`mode` 使用 `offline`/`live`，分别匹配 adapter/profile 的 `test`/`live`。live 装配仅接受 `GuardedFlashAdapter`；该检查只覆盖适配器接线，不能代替待完成的累计预算准入。

工厂返回 FastAPI app，`create_app` lifespan 负责实例锁、迁移、Worker 启停和数据库释放。TestClient 或 Uvicorn 各驱动一次 lifespan。Provider HTTP client 沿用每次请求关闭；pilot 在应用退出后关闭 TrialLedger。

演示使用专属 test profile，复用 F01 材料准备与 `submit_and_observe`。受控响应在脚本中定义，不导入测试 fixture，不访问模型凭据或模型网络。通过正式 API 和实际 Worker 生成带演示标记的证据不足报告。输出目录要求位于 checkout 外且不存在，避免覆盖既有产物。生成 `report.md`、`review-evidence.json`、`diagnosis/diagnosis.json`、`diagnosis/diagnosis.md` 及运行记录。

## 验收

1. 无凭据子进程执行 demo，正式 API/Worker 完成受控审查，生成可读取的报告与诊断，Provider 网络派发为零。
2. demo 与 pilot 均实际调用共用工厂。现有 `GuardedFlashAdapter` 配合 MockTransport 和受控时钟验证接线，普通 live adapter 或 profile 模式不一致在启动前拒绝。既有窗口和单次预算拒绝测试保持通过。
3. 正常退出及用例异常时清理 Worker，SQLite 可再次打开。pilot 的失败子进程回收与账本导出测试保持通过。
4. 运行相关 pytest、全库 pytest、Ruff check/format 和 git diff --check。子进程移除已知会污染旧 CLI 测试的 Provider 配置，保留原始日志与实际退出码。

真实模型结果保持未运行。累计预算的派发前持久预占、按 trial_id 幂等结算及中断占额属于后续真实启用前置，不以本批类型检查声称已完成。
