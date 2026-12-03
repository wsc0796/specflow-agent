# P3 下游幂等与结果恢复适用性

2026-11-11，只读评估。结论：直接复用现有入口幂等、capture/accept、fence/checkpoint、本地发布事务及 UNKNOWN 停止规则。Responses 和 Agents 各有特定恢复窗口的官方依据，均需独立适配评估；AWS `StartAsyncInvoke` 当前模型集合不适合作为 P3 文本规划的直接替代。本地 lab 不应复制进项目。这些候选均不能恢复已有两笔 DeepSeek UNKNOWN。

## 本地实验的证据边界

[lab 原报告](C:/Users/50469/Documents/Codex/2026-11-11/specflow-idempotency-recovery-lab/REPORT.md)及两轮原日志/RESULTS 已读回。run01 为 10 通过、1 错误；run02 为 11 通过，结构化计时 5.637726 秒。第二轮兼容 Windows 的 `ConnectionResetError` 与 EOF 断连表现，仍要求服务崩溃 exit 23、同库重启、原操作结果和唯一效果；客户端崩溃 exit 17、持久意图恢复也保留。SQLite 连接在 `finally` 关闭。

`lab.py:57` 的操作记录与 synthetic effect 由同一 SQLite `BEGIN IMMEDIATE` 事务控制；按客户端键查询是实验服务自行提供的能力。PROCESSING 完成、TTL 到期和假 404 都是受控注入。8 次并发 HTTP 只产生一次本地效果是已观测样本，不能推出任意并发保障、远端费用原子性或供应商只扣一次。真实供应商、SpecFlow 接入及计费均为 NOT_RUN。

## 项目已有保证：复用映射

以下函数为本轮静态核证；列出的旧测试实例均在已冻结完整回归中通过，精确 16 节点及结果见 [来源索引](C:/Users/50469/Documents/Codex/2026-11-11/specflow-p3-idempotency-adapter-fit/SOURCES.json)。复用快照 `47461a6f…f9b4c` 的原 JUnit，不重跑，也不以 2213 总数代替故障覆盖。

| 边界 | 现有接点与实际保证 | 对应既有测试及限制 |
|---|---|---|
| 入口命令 | [InputService.command/remember](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/planning/inputs.py:139) 使用 scope、键摘要和 payload hash；同键同参重放、异参拒绝，先于输入视图版本检查 | `test_s2_competition::test_question_revision_conflict_and_idempotency_precede_view_checks` 明确断言重放与 `IDEMPOTENCY_KEY_REUSED`。这是项目入口幂等，不是模型供应商幂等 |
| 捕获与接受分离 | [S2Runner.capture/recover_model_response](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/planning/workflow.py:286) 保存原 call 的结果，不直接推进业务；恢复只采用同 input 的已保存响应 | `test_s1::test_same_input_resume_preserves_calls_budget_and_atomic_progress` 三参数覆盖工具结果接受前/后和发布前中断；`test_s2::test_running_revision_keeps_late_original_result_out_of_new_checkpoint` 验证迟到模型原文仅留历史。前者不能冒充新供应商模型恢复实测 |
| 接受与检查点 | [accept_result_in_tx](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/planning/acceptance.py:41) 复核 call/result、input/profile、checkpoint sequence；由调用者提交接受记录与新检查点。[ledger.fence](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/execution.py:64) 约束 owner、attempt、active job、当前 input 和期限；[verify_checkpoint](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/planning/inputs.py:505) 检查 schema 与正文引用存在性 | 既有 immutable-context、同输入原子进度和迟到 Reviewer 测试提供相应局部证据；这些检查共同形成边界，并非 `verify_checkpoint` 单独验证全部身份 |
| 本地发布事务 | [publish_plan_in_tx/publish_general_in_tx](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/planning/plans.py:9) 复核 publication 内容、候选/Reviewer/input，并同事务写 plan、checkpoint、当前指针和事件 | `test_s2::test_publication_failure_rolls_back_plan_checkpoint_and_pointer`；S3 `test_s3_publication_rolls_back_each_write_boundary[plan/checkpoint/pointer/event]`。本地回滚不会撤销已发生的远端调用或费用 |
| 未知结果停止 | [recover_model_response](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/planning/workflow.py:336) 和 [resume](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/planning/inputs.py:591) 拒绝用新调用替代同 input UNKNOWN | `test_unknown_model_cannot_be_replaced_after_slot_settlement[analysis/review]`、`test_old_unknown_or_failed_call_never_replaces_new_phase[False/True]` 保留调用/预算与新阶段隔离。物理退出不证明远端未执行，不释放费用预占 |

## 两个丢失窗口与官方候选

窗口一：已持久化真实服务端 ID，随后断流或结果未落盘；需要按该 ID 补查。窗口二：首次请求可能已受理，但受理回执丢失、服务端 ID 尚未知；需要供应商对已持久化客户端身份的明确重放/定位契约。窗口一的查询接口不自动解决窗口二。

| 候选及分类 | 官方文档支持的窗口 | 当前 P3 差异与未建立保证 |
|---|---|---|
| AWS StartAsyncInvoke：不适合当前直接替换 | `clientRequestToken` 明确用于防重复；返回 `invocationArn`，Get 按 ARN 查询状态和输出配置 | 兼容表当前列 Marengo Embed 2.7/3.0、Nova Reel、Luma Ray2、Nova 多模态 Embeddings，面向视频/音频/嵌入，不是当前文本规划。令牌 TTL、完整异参/处理中/失败及计费去重保证在所读文档中未建立，不能外推到 Converse/InvokeModel 或整个 Bedrock。[Start](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_StartAsyncInvoke.html)、[Get](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_GetAsyncInvoke.html)、[兼容表](https://docs.aws.amazon.com/bedrock/latest/userguide/models-api-compatibility.html) |
| OpenAI Responses background：已知 ID 窗口的独立适配候选 | 后台任务可按 `response_id` retrieve，区分 queued/in_progress 与终态；已知 ID 的查询契约明确 | 所读文档未建立 create 丢回执、无 ID 时可按客户端键安全重放。后台临时查询数据、`store` 与项目 data policy 要分开：官方对 ZDR 的后台 `store=false` 描述约十分钟临时存储；MAM 后台只有显式 `store=true` 才超过轮询期保留，省略/false 约十分钟后删除。这不是统一 TTL，也不是本轮账户核验。[Background](https://developers.openai.com/api/docs/guides/background)、[Retrieve](https://developers.openai.com/api/reference/resources/responses/methods/retrieve) |
| OpenAI Agents 已有 session 消息：限定窗口的独立适配候选 | 官方要求发送前保存每次逻辑消息的键；超时/丢响应后沿用相同 `Idempotency-Key`、session ID、消息；saved items 可读取消息、工具调用和完成响应 | 前提是 session 身份已知。初次创建丢失身份的安全恢复、消息键 TTL/异参/处理中及失败重放细则和费用，在本次材料中未建立；环境创建接口的键保留期不能借给 session/message。异步 turn、严格 S3 单 JSON/单动作、本地工具授权、账户可用性和费用需另核，不能因接口名含 Agents 就引入框架。[Sessions](https://developers.openai.com/api/docs/guides/agents-api/sessions)、[Create session](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/methods/create) |

三类均只有官方文本支持，真实供应商行为及账单未测。会话 idle、HTTP 200 或远端 completed 也不能替代 P3 方案/Reviewer 的业务验收。

## 确证缺口与最小可选后续

现 adapter 是 [HTTPX 同步 completions](C:/Users/50469/specflow-h04-f03-20261023/src/specflow/contract_review/provider.py:103)，项目声明依赖中无 OpenAI/AWS SDK；`retries=0`，归一化结果只返回 content/model/usage，尚无统一 server ID、异步状态、查询或客户端逻辑键接口。这不表示 transport 原始归档一定没有供应商 ID。现有本地 capture 只能恢复已持久化的原文，不能向远端补取尚未收到的结果。

若后续另行立项，先选定要覆盖哪个窗口及一个具体 API，再冻结窄 adapter 合同：发送前绑定原 call/input/profile/请求指纹和可重放身份；将受理 ID、查询状态与原调用关联；每次新增真实 HTTP（包括查询/重交）单独受累计请求与费用规则约束。供应商费用核定与业务接受分开，取得可用原文后仍走现有 capture→accept→Reviewer→publish，不直写 plan。过期、查不到、冲突或未知均不换键盲派；不新增通用恢复框架。

当前足以作出“复用本地机制、限定评估远端 adapter”的判断，未实施上述候选。旧 DeepSeek 两 UNKNOWN 的权威逐笔证据、状态处置与下一次执行授权仍独立阻塞；本次不改账本、预占、halt 或窗口。历史完整门禁及上一阶段回执保持冻结，本轮无新实验/测试/Provider。
