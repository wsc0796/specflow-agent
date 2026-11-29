# P3 原生场景夹具与真实执行条件

2026-11-11。六个基础场景已改为显式的 pytest 模块级夹具。单选 R03 的墙钟时间从 34.835 秒降至 6.016 秒，达到本轮减半目标。整模块两组差值方向相反，28 个原节点均保留。相邻新增的 8 个纯规则测试单跑通过，含启动 wall 为 1.671 秒；原两条正文交付集成测试继续保留。最终合并快照完整回归为 2213 passed、3 skipped、10 warnings，进程 exit 0。 [测量合同](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/MEASUREMENT_CONTRACT.json) · [最终合并门禁](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/final-batch/FINAL_GATES.json)

## 默认夹具与选择入口

R03、R02、H03、DEMO、R04、R05 各由一个 `scope="module"` 夹具调用原 `run()`。单场景测试直接声明所需夹具，完整交付测试使用显式依赖六者的原六键字典。R03 故障注入沿用原来在变异处的深复制。原场景构建、HTTP 阻断、独立临时 Git/SQLite 目录和应用收尾保持原契约。静态比对将注入语法规范化后，测试体、断言、参数化、运行函数和超时与原文件一致。 [夹具源码](C:/Users/50469/specflow-h04-f03-20261023/tests/contract_review/test_memory_case_prep.py:318) · [比对记录](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/COMPARISON.json)

开发时可按原生 node ID 单选 R03；模块入口保留完整 28 节点。正式门禁按稳定改动批次执行，本次采用串行完整套件。上一阶段的两进程记录继续作为独立的可选测量证据。 [上一阶段并行对照](C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-test-feedback-speed/COMPARISON.json)

```powershell
uv run --no-sync pytest -q tests/contract_review/test_memory_case_prep.py::test_r03_reuses_confirmed_rule_without_reapproval
uv run --no-sync pytest -q tests/contract_review/test_memory_case_prep.py
```

## 同口径实测

| 范围与运行顺序 | 原版 wall | 候选 wall | 原版 JUnit suite time | 候选 JUnit suite time |
|---|---:|---:|---:|---:|
| R03，原版后候选 | 34.835s | 6.016s | 31.088s | 3.510s |
| 28 节点，原版后候选 | 82.160s | 82.795s | 79.797s | 79.138s |
| 28 节点，候选后原版 | 91.626s | 80.911s | 89.134s | 78.249s |

R03 基础场景数由 6 降到 1，setup 由 30.988 秒降到 3.377 秒，wall 降幅 82.73%。各完整模块样本都构建六个基础场景各一次，`guess_v1` 独立变体各一次，节点集合与顺序均一致。观测到的所有应用关闭后，活动 Worker 和 pending IO 计数均为零。 [原始样本、phase 和收尾](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/COMPARISON.json)

模块首组候选增加约 0.634 秒，反向组减少约 10.715 秒。依据预定门槛，模块净退化未复现，本轮采纳夹具。模块稳定提速与总交付周期收益仍缺少匹配基线。测试阈值、节点和时限保持原值。

## 规划校验相关快测

新增 `test_general_plan_validation.py` 直接调用真实 `validate_general_plan`，手写合法 plan、state 和 `planning-engine.s3` context，深复制后每例只改变目标条件。8 个独立参数实例覆盖完整计划、无正文但引用合法、待办未完成、外来引用、重复任务 ID、自循环、阻塞问题未答和部分交付缺剩余范围。预期错误码采用独立字面值，并逐例核对输入不突变。调用范围内局部禁止文件、数据库、网络与 DNS、子进程和线程启动；不使用 API、Worker、Git 或 DB 夹具，不改生产校验器。

单跑最终 8 项：8 passed，pytest 0.58 秒，含进程启动 wall 1.671 秒。首次“8 项 + 原两条正文交付集成”组合为 10 passed、1 warning，pytest 7.46 秒、wall 9.529 秒；其后仅补齐 IO 别名拦截，最终版本由单跑 8 项和完整合并门禁覆盖。两种集合的耗时分别记录，不作为等价覆盖的提速对照；先前 stdin 0.69 秒只证明可行性。原两条集成仍验证正文→候选→Reviewer→发布，以及只有用户输入引用、没有正文时拒绝交付。

```powershell
uv run --no-sync pytest -q tests/planning/test_general_plan_validation.py
uv run --no-sync pytest -q "@C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/plan-validation-fast.txt"
```

清单展开对应记录中的 10 个参数化节点；完整命令、节点、phase、JUnit 和含启动 wall 保留在 [纯规则 8 项](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/validation-pure-8/metadata.json) 与 [含原集成的 10 项](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/validation-combined-10/metadata.json)。快测补充完整集成，不替代其验收。

## 原 A+B 候选门禁与最终合并门禁

完整套件收集 2208 项，结果 2205 passed、3 skipped、10 warnings，pytest 尾行耗时 1252.70 秒，JUnit suite time 为 1252.571 秒。两项全 Ruff 均 exit 0，格式检查覆盖 391 文件。冻结版本以此前核验的运行指纹加当前唯一夹具差量构造，夹具原始字节 SHA-256 为 `3a3ec80f3a74dbc598352e3481685edf402918c75f7bc46c540168dd087a81ac`，门禁后复核一致。 [快照](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/GATE_SNAPSHOT.json) · [有效全库原日志](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/gate-valid-pytest.log)

首次门禁启动的 JUnit 路径被 PowerShell 拆成选择项，exit 4，收集 0 项。原日志已保留。修正参数后执行一次有效全库。模块反向对照和参数修正均计入本轮周期记录，从实际代码改动至门禁完成约 30.1–31.9 分钟，区间由原版模块结束、候选单选启动与正式退出记录推定。 [启动记录](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/GATE_INVOCATIONS.json) · [周期记录](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/CYCLE_RECORD.json)

上述 2205 项属于用户追加 8 项之前的 A+B 候选。追加后冻结新的合并快照 `47461a6f9bcd35b90b5e17615ee572d3fc40feb41c80b24b3ef144316b4f9b4c`，再次完成必要完整回归，收集 2216 项，2213 passed、3 skipped、10 warnings、exit 0。pytest 摘要 1152.09 秒，JUnit suite time 1151.760 秒。从 09:20:31.3729551 启动至 09:41:12.0128433 退出码落盘，完整命令观测 wall 为 1240.640 秒。日志最后写入至退出码落盘约 86.854 秒，具体等待原因无留存栈证据。原四 PID 及其直接子进程在读回时均已不存在。

最终两项全 Ruff 均 exit 0，格式检查 392 文件。门禁后两个测试文件与冻结 SHA 完全匹配；随后只更新报告和交付索引。前一候选及其文档原字节保留，不用旧 2205 结果冒充新增 8 项已验收。本轮累计两次有效完整回归，第二次由相邻新增测试改变最终快照触发；首次 exit 4 的零收集记录也保留。没有匹配的完整变更周期基线，不宣称本轮总周期或全库稳定提速。 [最终快照](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/final-batch/SNAPSHOT.json) · [完整回归命令](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/final-batch/COMMAND.json) · [退出证据](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/final-batch/PROCESS_EXIT_EVIDENCE.json)

## UNKNOWN 与真实执行边界

两笔具名请求仍缺可唯一归属的官方 usage 与费用。用户取证步骤、未发送的支持询证稿、拟逐笔差额和未来一次性试验草案已归档。费用归属、远端业务结果和恢复执行权各有独立条件。当前账本口径沿用上一冻结交付的 4 trial、22 HTTP、已知 0.338684 元和预占 4.322304 元。 [取证与申请草案](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/UNKNOWN_EXECUTABILITY.md)

P3 真实验收未成立。零正文时，读取、提交候选和 Reviewer 的理论下界为至少 3 个模型请求，名义剩余为 2 个，尚未计定位、多段正文、澄清或纠错。原单次预占加入现有责任后为 6.822140 元，超过 5 元上限。最短前置是取得能逐笔归属的权威证据，再审阅状态处置、适用费率、明确窗口与新试次执行授权。未来草案上限为一次新试次、最多 12 个模型请求、累计请求拟为 34；历史 profile 上限 6 拟改为 12，与 aggregate cap 都需未来授权后验证实现支持及重新绑定哈希，当前不能直接运行。费用结算不自动解除 halt 或恢复执行权。最新 2213 项通过是离线工程门禁，本阶段真实效果 NOT_RUN。 [原停止记录](C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-cumulative-resume/FINAL_DELIVERY.json) · [最终交付与审查状态](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-native-fixture-executability/final-batch/FINAL_DELIVERY.json)
