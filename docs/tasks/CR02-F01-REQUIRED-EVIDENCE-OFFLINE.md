# CR02 F01 必读对照材料离线修复

2026-11-07，Asia/Shanghai。状态：**离线工程交付及架构验收完成。** 执行聊天 `01a1b65b-46ca-7c53-a8dd-e8b4fc97d26f` 已停止；原goal由创建它的聊天收尾。

用户在收到 [修复方案](../reports/CR02-F01-EVIDENCE-ALIGNMENT-PLAN-2026-11-07.md) 后明确要求设置高质量 goal 并快速交付有效产出。goal 由原聊天 `01a1b188-3f54-74a0-98d1-c8eb33705898` 持有，不重复创建。当前架构 `01a1b624-1109-79d0-a4ce-a5f5f9f0a4e5` 持有任务、方案和架构调度，安排新的 Sol/High 执行聊天。

唯一 checkout：`C:/Users/50469/specflow-h04-f03-20261023`；基线 HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。全部工程命令显式 workdir。保留所有已有未提交改动，不提交推送，不建 worktree。

## 目标与接口

让必读对照材料成为公开检查项的冻结要求，漏读或缺引用不能被报告为完整；保留两个整改目标和诚实不足报告。

- Check 新增可选 `required_source_selectors`，形状为既有 path+selector；缺省 None，显式1～20项，拒绝null/空列表/重复项。
- 仅在提供时冻结 `required_source_refs`，绑定当前已选快照中的来源和合法selector；不把implementation当权威规则，不扩大读取权限。
- `checked` 的 source_refs 必须覆盖 required refs，且继续通过当前input实际正文投影、来源完整性及引用范围校验。复用 source_was_read/covers_selector。
- 缺证据允许 evidence_missing＋missing_information＋partial/not_read，经现有逻辑保存 completed_degraded；强报完整使用现有一次有限纠错及失败停止，不新增重试。
- 显式必读来源中，非任何正式 target.source_path 的对照文件及覆盖它的目录，不能进入修改类 work_item.include；不能靠artifact_role伪装绕过。obtain_evidence/resolve_rule 的非修改取证可保留，execution_authorized仍为false。
- 旧请求不带新字段时，序列化、payload hash、冻结check和幂等行为保持不变；显式修订必读集合产生新的输入/相应check身份，旧结果不改写。
- F01 prepare_case 只构造公开任务及两个既有response_field检查的要求：docs/api.md必读契约/实现/文档，examples/client.py必读契约/实现/示例，均full。实现仅对照，不新增target。要求报告给出基于正文的实现对照结论，契约必需字段不自动排他。
- 不把“实现正确”“两处漂移”等答案或oracle/正式人工判据/人工结果塞进模型。原四份材料、cases/oracles及正式判据不改。

## 文件所有权

唯一执行聊天独占下列8个文件及CURRENT、工程报告、工程接续记录、checkout外运行/测试产物：

1. `scripts/contract_review/run_f01_pilot.py`
2. `src/specflow/contract_review/schemas.py`
3. `src/specflow/contract_review/inputs.py`
4. `src/specflow/contract_review/report_validation.py`
5. `tests/contract_review/test_f01_pilot.py`
6. `tests/contract_review/test_contract_classification.py`
7. `tests/contract_review/test_intake.py`
8. `tests/contract_review/test_checkpoints.py`

工程报告：`docs/reports/CR02-F01-REQUIRED-EVIDENCE-OFFLINE-2026-11-07.md`。架构不并行改工程文件。需要改计划外核心源码时，先给具体失败证据与最小范围供架构核对，不静默扩张。可以复用已有只读审查代理；没有另一个工程写入者。

## 验收与验证

先增加有意义的失败用例，保存旧实现失败日志，再做最小补丁并保存通过证据。

1. 实际 prepare_case→API/Worker→analysis/review payload→归档：两个targets、冻结必读refs、完整四份正文、公开范围/兼容要求、来源与引用可对应；真实SnapshotTools读取实现，不伪造read_refs替代链路。
2. 目录-only、工具完成但尚未投影、片段不足、已读却遗漏必需引用、跨input来源不能假完整；诚实不足可保存，错误covered和重复违规不掩盖缺口。
3. 显式对照文件/覆盖目录不能进入修改类include；非修改取证允许。实现不成为第三整改target。
4. 分析和复核都收到不把必需字段解释为排他的要求。离线示例审查保留兼容id；Mock预设结果不计真实语义验证。
5. 旧请求canonical/hash/幂等、原子拒绝、显式修订及既有重放hash/归属回归保持。
6. 定向及直接相关回归通过后，完成一次最终 `uv run pytest -v`、`uv run ruff check .`、`uv run ruff format --check .`、diff检查。复用前轮已验证隔离环境、真实HTTP阻断、默认或短临时目录；日志保存在checkout外，保留进程会话与退出码。只有相关失败或新改动才补跑，不重复已通过门禁。

执行开始后尽快登记日志根与测试session，供两个架构聊天只读增量核对。最终报告包含变更文件、失败→成功证据、实际链路产物、最终测试/静态检查与限制；CURRENT同步。

## 边界与停止

- 只用ScriptedAdapter/MockTransport和临时数据库，真实Provider API费用0；Codex用量另计。
- 不运行新的真实trial/探针，不读凭据，不改canonical预算账本、调用guard、模型profile、03归档、正式判据；不兑换卡、不新增依赖或平台层。
- 原TR02-F01-COMMON-03整体业务未通过保持；F01-1要求包含job_id但不禁止额外兼容id。真实语义不得填PASS。
- 不新建heartbeat，不重复建goal。上下文达到50%时先交接实际文件/进程/日志；不得重启正在运行的全库。
- 完成本任务规定离线交付和架构验收后停止。未来真实复验需要独立次数/窗口/费用授权。

## 完成记录

本轮相对开工基线为规定4实现＋4测试文件，新增31个回归实例。首轮8个有效红灯保留；唯一最终全库1989通过、3跳过、3警告，779.74秒、退出0；Ruff check、320文件format check及收尾差异检查退出0。session91563已结束，架构直接核对原始日志/退出码、六种离线归档、工程报告及CURRENT；限定独立审查未发现阻断。

[工程报告](../reports/CR02-F01-REQUIRED-EVIDENCE-OFFLINE-2026-11-07.md) · [独立差异](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/work/this-round.diff) · [实际链路证据](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/README.md)。没有改计划外核心模块，没有真实Provider调用/新trial/提交推送，HEAD未变。真实语义保持NOT_RUN，03业务未通过的结论不变。本任务停止，不自动启动后续工作。
