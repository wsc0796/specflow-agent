# F01 整改目标与必读对照材料：根因及最小修复方案

2026-11-07，Asia/Shanghai。状态：**离线实施与架构验收已完成。** 完成报告见 [工程交付](CR02-F01-REQUIRED-EVIDENCE-OFFLINE-2026-11-07.md)，验收记录见 [任务单](../tasks/CR02-F01-REQUIRED-EVIDENCE-OFFLINE.md)。最终全库1989通过、3跳过、3警告，31个新增实例通过；没有真实Provider调用。goal由原聊天持有并收尾，不重复创建。下方“待确认”和只读边界保留为方案形成时记录，以本段和任务单为准；真实模型复验仍未授权。

唯一 checkout：`C:/Users/50469/specflow-h04-f03-20261023`；当前 HEAD：`d2d5a65226ba661ea152c960e37c4c82552d90d4`。全部已有未提交成果保留。

用户已接受 TR02-F01-COMMON-03 整体业务验收未通过，并明确不放宽 F01-1 的兼容边界。这不等于用户逐条认可助手的三项 PASS。03 的原始报告、逐条判定及费用归档保持原样。

本轮授权为只读根因排查和可审核方案。没有修改生产代码、测试或正式判据，没有启动执行聊天、运行测试、调用真实模型或恢复监督。仅复用已有只读审查子代理核对完成条件和既有测试。

## 1. 根因：任务漏传与完成条件缺少必读取证约束

原始证据根目录：
`C:/Users/50469/Documents/Codex/2026-11-07/01a1b60d-dbb1-7cc2-98b7-a20ed2de5c46/outputs/cr02-f01-live-one/TR02-F01-COMMON-03`。

| 层次 | 已核实事实 | 证据 |
|---|---|---|
| F01 请求构建 | pilot 从固定提交读取旧 cases，再复制旧 request，只补来源快照和 profile。旧 request 只要求检查文档与示例；“实现必读对照”没有进入请求。 | [run_f01_pilot.py:111](C:/Users/50469/specflow-h04-f03-20261023/scripts/contract_review/run_f01_pilot.py:111)、[prepare_case:157](C:/Users/50469/specflow-h04-f03-20261023/scripts/contract_review/run_f01_pilot.py:157)；03 的 `review-evidence.json/submitted_body` 与四个实际模型请求均为“按显式 v2 契约检查当前文档和示例的创建响应字段”。 |
| 运行卡与模型输入分离 | `implementation_role="comparison evidence, not a formal target"` 写在运行卡里，不是传给模型的业务要求。 | [run_f01_pilot.py:532](C:/Users/50469/specflow-h04-f03-20261023/scripts/contract_review/run_f01_pilot.py:532)。不能把操作者看到的说明当作模型收到的任务。 |
| source 角色与权限 | implementation 角色用于来源分类，不表示必读，也不等于禁止读取。父 runner 对全部密封来源给 full grants；实现有 20 行正文，目录中可见，read_source 可用。 | [dynamic_runner.py:68](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/dynamic_runner.py:68)、[snapshot_tools.py:18](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/snapshot_tools.py:18)；原请求 seq3/16/29/36 的 source_catalog 均包含实现。 |
| 实际正文送达 | 契约正文自动投影；模型两次 read_source 分别读取文档和示例，没有请求读取实现。四个模型请求没有省略观察或 context_limit 项。 | 原事件 seq8/15/16：文档读取及送达；seq21/28/29：示例读取及送达。实现 source_id 为 `src_535575bb4e5546938116a8d239482325`，仅在目录中出现。不是实现读取被拒绝或读取后被裁剪。 |
| 分析与固定复核 | 通用提示要求覆盖冻结 target/check，但未要求所有来源必读；复核使用同一个旧业务请求和候选引用。模型在 seq34 明确排除实现检查，seq41 固定复核 accept。 | [profiles.py:84](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/profiles.py:84)、[profiles.py:108](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/profiles.py:108)、[dynamic_context.py:110](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/dynamic_context.py:110)。 |
| complete 判定 | 校验器检查 ID、引用和报告自述的 coverage/check 状态；未声明为必读且未被引用的来源不会产生缺口。只要两个 check=checked、两个 target=covered，就得到 complete。 | [report_validation.py:347](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/report_validation.py:347)、[report_validation.py:462](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/report_validation.py:462)。`quality.complete` 不判断自然语言是否正确，也不代表业务通过。 |
| 兼容字段 | 契约只列必需 job_id，没有排他约束；实际请求未明确“必需不等于排他”，模型候选验收却写成“仅使用 job_id”。 | 原 `report.json/payload/acceptance_items/0/then` 与已冻结 F01 compatibility_boundary。可确认建议过强；不能仅凭一次报告断言该措辞由某一句提示唯一导致。 |

结论：**主要是公开任务要求没有完整进入运行输入，同时宿主没有表达、冻结和校验“检查项必读材料”的机制。** 模型确实漏读实现，但现有证据不足以将根因简化成“模型不服从明确的必读指令”；这条指令当时并未送达。只改提示可以改善任务表达，无法确定性阻止再次漏读后提交完整报告。

另有一个与本次目标直接相关的范围缺口：当前 `proposed_scope.include.paths` 仅校验安全仓库路径，未绑定正式 target 路径。[protocol.py:176](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/protocol.py:176)、[report_validation.py:408](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/report_validation.py:408)。因此，不能声称现有代码已经保证“读取实现但绝不把它列为整改项”。

## 2. 唯一推荐：公开任务补齐 + 每检查项显式必读约束

保留 docs/api.md 与 examples/client.py 两个正式 target，以及各自一个 response_field 检查项。src/api.py 保持 implementation 来源，仅作必读对照，不新增实现 target，不把实现伪装成权威规则。

### 公共接口与 F01 专用配置

这是**一个可选的公共请求字段，加 F01 专用配置**，不是只在 F01 事后脚本中扫描文件名：

- 在现有 `Check` 增加 `required_source_selectors`。形状复用现有 `path + selector`；省略时内部为 None，显式提供为 1～20 项，拒绝 null/空列表/重复项，沿用现有仓库路径和 selector 校验。
- `freeze_input` 将它解析成当前密封快照的 `required_source_refs`，只在实际提供要求时写入 check_manifest。来源可以是 implementation；不能复用 `rule_selectors` 的 authority=True 路径，因为该路径只允许 contract/decision_reference。
- 新字段不授予读取或整改权限。必读来源仍限本次已选快照；其中不属于任何正式 target.source_path 的材料作为对照来源，不能因出现在必读集合中就进入修改建议范围。
- 旧请求省略新字段时，序列化、冻结 check 和幂等 payload hash 保持原状。不能默认新增空数组：`service.create` 当前在 [service.py:110](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/service.py:110) 对 `model_dump(exclude_none=True)` 计算幂等摘要。
- 不改数据库表、报告 payload 协议、模型 profile、预算守卫或真实运行入口。新要求进入原有 request/check_manifest/input_hash；不改写旧输入、旧报告或03归档。

F01 的配置分别为：

| 原正式 target | 必读正文集合（selector=full） |
|---|---|
| docs/api.md | contracts/v2.json、src/api.py、docs/api.md |
| examples/client.py | contracts/v2.json、src/api.py、examples/client.py |

两个集合并集就是四份固定材料。保留动态按需读取；不新增自动预读器、采集层或通用批次平台。

`prepare_case` 在复制原固定材料后构造新的公开业务 request 与检查说明，要求：对照契约及实现后审查文档和客户端；在报告中给出有正文引用的实现对照结论；仅对文档/示例提出整改；缺证据须报告不足；契约要求某字段不意味着禁止额外兼容字段，排他判断必须有明确依据。它不能预先告诉模型“实现正确”“有两处漂移”，不能加载 oracle、六条人工判据、人工结果或参考答案。原四份材料、原 cases/oracles 和正式判据文件均不改。

同一公开 request 已同时进入 analysis/review，因此本方案不另改系统提示或 profile；也不把 F01 答案加进通用 grammar。

### 完成与不足状态

1. 对带必读要求且声称 `checked` 的 check，要求其 `source_refs` 覆盖完整 `required_source_refs`。复用已有 `source_was_read/covers_selector`，并继续验证这些引用确实已投影到当前 input 的实际模型请求。目录、仅工具执行、其他 input 的正文、未投影观察和不足片段都不能替代。
2. 这样既检查“正文实际送达”，也检查“该检查给出对应引用”。现有固定复核会重新投影 check_results.source_refs 的正文，无需另建投影机制。
3. 模型缺证据时可以提交 `evidence_missing`、解释 missing_information，并将相关 target 标为 partial/not_read；沿现有逻辑保存 `completed_degraded`。诚实不足可以交付，不能计为业务通过。
4. 漏读仍强报 checked 时，复用现有字段级协议反馈和一次有限纠错；再次违规按现有协议失败停止，不新增重试或外部补跑。
5. 仅对新字段声明的、非正式 target 的对照路径，禁止它们或覆盖它们的目录范围进入修改类 work_item 的 proposed_scope.include；不能靠把 artifact_role 写成 documentation 绕过。`obtain_evidence`/`resolve_rule` 的非修改工作项仍可引用对照材料，执行授权始终为 false。此为对显式对照路径的定向限制，不宣称完成了全局整改范围治理。

**保证边界：正文送达及引用覆盖，不等于 F01-3 的语义判断已正确。** “实现正确且应保留”仍必须由实际报告内容支持。兼容 id 是否被错误禁止也属于语义核查；本方案不增加关键词判分器，不把 MockTransport 的预设答案当成模型理解证明。

### 最小文件范围

| 实现文件 | 必要变化 |
|---|---|
| `scripts/contract_review/run_f01_pilot.py` | 在 prepare_case 配置公开任务及两个检查项的必读集合；材料/targets/profile/guard 保持边界。 |
| `src/specflow/contract_review/schemas.py` | Check 的可选字段、数量与重复校验；不改变旧请求的序列化。 |
| `src/specflow/contract_review/inputs.py` | 解析当前快照中的必读来源和范围，冻结为 check 的 required_source_refs。 |
| `src/specflow/contract_review/report_validation.py` | checked 的必读引用覆盖门禁；显式对照路径的修改建议限制；复用现有不足状态。 |

预计扩展四个现有测试文件：`test_f01_pilot.py`、`test_contract_classification.py`、`test_intake.py`、`test_checkpoints.py`。因此是 **4 个实现文件＋4 个测试文件**，另有任务/完成记录，不能把测试工作省略后称为“只改四处文案”。

不计划修改 dynamic_context、dynamic_runner、service、checkpoints、replay 的源码：它们分别已有完整 check_manifest 传递、引用正文回投、有限纠错、canonical 幂等及完整 check/input hash 绑定。若回归证明这些复用前提不成立，停止并报告新增最小范围，不现场扩大方案。

## 3. 离线验收标准

所有新用例使用临时测试数据与 ScriptedAdapter/MockTransport，保留真实 HTTP 阻断，不连接 canonical 真实预算账本。下表检验实际数据流和拒绝行为，不靠字符串存在或 mock 自报 PASS 完成验收。

| 验收点 | 必须观察到的结果 |
|---|---|
| 要求实际进入运行输入 | 通过实际 prepare_case、API/Worker 到捕获的 analysis/review payload，只有原两个 target；每个 check 保留冻结必读 refs；业务说明同时包含必读对照、整改范围和非排他边界；四份源文件字节不变，无 oracle/人工结果。 |
| 非 target 正文可读与可用 | 通过真实 SnapshotTools 读取实现，不以手造 read_refs 代替。工具完成后、后续模型请求投影前仍不可作为读证据；投影后捕获的消息、material_entries、报告引用一致，四份必读正文完整覆盖，固定复核能看到所引用实现。 |
| 漏读不能假装完整 | 对“目录有实现但未读”“仅部分实现片段”“已读却不提供必需引用”三类输入，强报 checked 被拒。诚实 evidence_missing＋partial 能保存 completed_degraded；错误 covered 或重复违规保持现有拒绝/停止行为。 |
| 对照不变整改 | 注入把 src/api.py 或覆盖它的 src 目录列进修改类 include 的候选，按路径拒绝，不能用伪造 artifact_role 绕过；正确实现可以被引用并在叙述中解释。只获取缺失证据的非修改工作项仍可保存。 |
| 兼容 id 不被无依据禁止 | 实际分析与复核请求均传递“必需字段不自动排他”的公开要求；离线示例中允许 job_id 与兼容 id 共存，不把字段列表当成删除 id 的授权。对生成示例逐项检查没有“只能/禁止额外 id”的无依据建议。此项只证明任务传递与示例审查，真实模型语义保持 NOT_RUN，不新增字符串黑名单冒充判分。 |
| 幂等与归属 | 未提供新字段的旧请求 canonical/hash 不变，同 key 原请求返回原受理；同 key 改必读集合拒绝。不存在/跨快照来源或非法 selector 在受理前拒绝，无部分写入。显式修订必读集合产生新 input/相应 check 身份，旧冻结结果不被覆盖；现有跨 input 引用、重放 hash、有限纠错回归继续通过。 |

结构门禁通过仍不能直接登记业务 PASS。最终离线报告分开列任务表达、正文覆盖、协议/归属、语义未验证四类结论；正确实现结论和兼容措辞不得由用量或 complete 字段代替。

验证顺序：新增失败用例先证明旧实现缺口，再实施最小修改；定向运行上述四个测试文件与直接相关的动态上下文/引用/重放回归，最后按仓库要求完成一次全库 pytest、Ruff check/format 和差异检查。复用已验证隔离测试环境与默认或短临时目录，避免再次引入 Git for Windows 深路径失败。不重建预算联测平台，不因纯报告修改重复全库。

仓库标准命令为 `uv run pytest -v`、`uv run ruff check .`、`uv run ruff format --check .`；沿前轮测试运行器保留对子进程 Provider 配置的隔离与 tests/conftest.py 的真实网络阻断。命令均显式使用唯一 checkout。本轮排查未运行这些测试，既有1958通过不能充当本次尚未实施修改的验证。

## 4. 工程投入与费用

- **预计工程投入：2～4小时。** 包括4个实现文件、4个测试文件、一次最终全库和证据收尾；前轮全库约14分钟仅作时间参考，不是本轮时长保证。主要不确定性是旧输入/修订/重放的兼容回归，而非新建平台。
- **离线修复与验收的真实模型 API 费用：CNY 0。** 只使用合成适配器和 MockTransport；Codex 对话用量另计，不能将其冒充 DeepSeek API 消费或预先报出未知金额。
- **当前不执行真实复验。** 若离线交付后需要验证模型能否完成 F01-3 与兼容语义，再单独提出1个真实试次、建议整轮硬上限CNY2、明确时窗与停止条件供用户批准。这只是未来预算建议，不是本方案默认执行步骤；没有分配新 trial ID。
- 03 的 CNY0.050638 是已完成试次的用量核算上界，不能保证下一次费用相同。原 CNY20 累计账本仍保留，原1次运行授权已耗用，剩余预算不构成新的调用授权。

## 5. 交付、停止与确认事项

若用户批准实施，交付为：上述最小代码/测试改动、实际离线请求与报告证据、相关回归和一次最终门禁结果、更新后的工程完成记录。保留03原始材料及验收记录，不提交、不推送、不新建worktree；回退仅撤销本次聚焦修改，无数据迁移，不碰已有账本或历史归档。

实施遇到需改变目标集合、兼容边界、公共字段语义、预算/调用限制，或需要增加计划之外的核心模块时，先停止并提交具体差异。离线证据及规定门禁完成后停止；不会因此自动触发真实复验、自动填写人工 PASS 或恢复 heartbeat。

**待用户确认的唯一执行事项：是否批准按本方案实施“4个实现文件＋4个测试文件”的离线修复与验收，保留两个整改目标和原兼容边界；本次批准不包含任何真实模型调用。**
