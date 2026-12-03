# SpecFlow 持续交付接续包

日期：2026-11-06，Asia/Shanghai。唯一 checkout：`C:/Users/50469/specflow-h04-f03-20261023`。
已核实 HEAD：`d2d5a65226ba661ea152c960e37c4c82552d90d4`，工作区有大量已完成但未提交的修改，必须保留。

## 用户最新要求与授权

- 用户要求持续产出可运行代码、演示和验证证据，参考近期热点选取有价值的内容，并持续建立 goal、同步状态。
- 用户明确“额度”为当前 Codex 使用额度，不是 DeepSeek 等模型 API 预算。只做离线实现与验证，不发起真实模型调用、不读取或打印凭据，不购买额度、不消耗重置券。
- 账户工具读取时周额度已使用 36%、约剩余 64%，这是账户共享配额快照，不是上下文占用，也不保证之后仍有相同余额。每个交付里程碑按需重新查额度，不频繁轮询，不为了消耗额度增加无价值工作。
- 用户已明确批准“现在新开持久聊天，复用当前 checkout”。不新建 worktree，不重新克隆，不提交或推送，不自动发布到外部。
- 用户追加授权可并行使用子代理。主代理负责 goal、公共接口、集成与全库门禁；子代理按独立文件范围或只读问题分工，保留共享工作区改动，避免重复实现或全库验证。
- 上下文可靠读数达到 50% 时，先保存交接再新开持久聊天接续，沿用同一 checkout；交接后旧聊天停止写入。若读数不可用，记录“比例未知”，不能把周额度或猜测当作上下文百分比。不要为凑时间休眠或重复检查。
- 实现部分由助手承担，不冒充用户本人填写、独立编码或学习掌握的证据。已有用户确认的减法决策原文保持。

## 2026-11-07 唯一真实 F01 已收尾

当前架构为 `01a1b624-1109-79d0-a4ce-a5f5f9f0a4e5`，旧架构已登记交接并释放写入权；工程执行仍为 `01a1b60d-dbb1-7cc2-98b7-a20ed2de5c46`（Sol/high）。
实际唯一试次03已完成：review `cr_35a049afa2d54c05a9c5a2826b75fb25`，job `job_3145a7ea923541b39b909f33d4eb90c5`，input `ir_83dfeb7506624e258ff6f4c8cb88506e`，report `report_ff1998b9cef8486d8c662ecd3e9c9de3`。
21:10:41启动、21:11:33正常收尾；4次模型HTTP、2次工具，pilot OBSERVED/exit0、job completed。CNY0.050638 usage上界已结算，未知预占0；共用账本历史保守4＋本轮＝4.050638。
原exec session77100已退出，不存在可恢复的运行任务；试次已消耗，不得重启启动器、创建retry或换身份再跑。
助手六条核查：F01-1 PARTIAL（兼容字段过强建议）；F01-2/4/6 PASS；F01-3/5 FAIL（实现只在目录、无正文且报告未判断）。用户语义PENDING，不能写人工PASS或业务全通过。
现有诊断的原输入封装错误与独立派生包装均保留，最终诊断投影一致PASS、内容完整性UNDETERMINED/FROZEN_INPUT_NOT_CAPTURED。固定四份正文核查另以原始请求证明实现未投影，不覆盖诊断边界。
最终产物目录 `C:/Users/50469/Documents/Codex/2026-11-07/01a1b60d-dbb1-7cc2-98b7-a20ed2de5c46/outputs/cr02-f01-live-one/TR02-F01-COMMON-03`；单次启动/控制记录在相邻`outputs/cr02-f01-live-one-control`；初次阻塞预检在`outputs/cr02-f01-live-one-preflight`。
实际唯一账本 `C:/Users/50469/Documents/Codex/specflow-budget/cr02-sprint-budget.sqlite3`，同目录provenance保存架构确认的-01/-02历史集合与2元上限，不得用别的账本清零。
本轮未改生产代码、测试或guard，保留全部既有未提交成果，未提交/推送；复用1958项通过最终全库。只完成真实运行、诊断、证据和文档，不扩下一轮。
[工程完成报告](CR02-F01-LIVE-ONE-2026-11-07.md)已交当前架构只读验收。后续只更新验收结论和收尾监督，不改原模型输出/判据，不重新派发。

下方均为历史检查点，不按旧“运行中/待派发/阻塞”恢复执行。

## 2026-11-07 唯一真实 F01 运行检查点（历史）

架构已确认两次受控真实历史和各CNY2上限，执行方已用opening_cny=4建立唯一账本 `C:/Users/50469/Documents/Codex/specflow-budget/cr02-sprint-budget.sqlite3`，同目录有保守占额来源记录。
架构已确认本次应用内部通过现有DEEPSEEK_API_KEY做子进程认证绑定；移除继承的ANTHROPIC_API_KEY，不读凭据文件、不输出秘密、不改User或父Codex环境、不额外探针。
唯一 `TR02-F01-COMMON-03` 已通过原pilot --run启动并受理。review `cr_35a049afa2d54c05a9c5a2826b75fb25`，job `job_3145a7ea923541b39b909f33d4eb90c5`，input `ir_83dfeb7506624e258ff6f4c8cb88506e`。共享账本已提交CNY2预占，目前保守占额6，未结算。
运行持有者为执行聊天本地exec session `77100`；复接只能轮询原进程，不重启脚本/重跑试次。guard上限12次、CNY2、窗口至今日23:55终点排除保持。
实际运行目录 `C:/Users/50469/Documents/Codex/2026-11-07/01a1b60d-dbb1-7cc2-98b7-a20ed2de5c46/outputs/cr02-f01-live-one/TR02-F01-COMMON-03`；控制/启动日志在相邻 `outputs/cr02-f01-live-one-control`。
下一步只等待原进程终态、归档、诊断、六条证据表和CURRENT/报告收尾；失败/中断/未知不新增试次。

下方是此前派发前阻塞记录，预算和认证条件已在上节闭合。

## 2026-11-07 单次真实 F01 工程接续结论（前阶段）

当前执行聊天为 `01a1b60d-dbb1-7cc2-98b7-a20ed2de5c46`，已从 turn_context 核实为 `gpt-6.1-sol` / high；旧联测执行聊天空闲，不唤醒。
唯一 checkout `C:/Users/50469/specflow-h04-f03-20261023`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`，保留全部原有未提交改动。
用户已确认 F01 六条标准并授权今日固定窗口内单个真实试次、整轮 CNY 2、共用累计 CNY 20、最多 12 次请求；不重试、不顺延、不提交/推送。

本轮在预检 **BLOCKED_BEFORE_DISPATCH**：两次历史真实原始目录均为空，完整历史费用/未结算占额未知；记录产物根下找到的 5 份 SprintBudget SQLite 均有合成测试来源，不可用于真实准入。
当前 ANTHROPIC 环境指向卷几网关，未验证指定 DeepSeek 官方通道绑定。仅记录秘密变量存在性，没有读取/复制/输出秘密值或凭据文件，没有付费探针。
没有调用 `run_f01_pilot.py --run`，真实请求 0、新增费用 CNY 0、无预算预占，无新 review/job/input/report。
候选 -03 未分配、未证明唯一，六条本轮结果均为 NOT_RUN，标准确认不能冒充用户对结果的人工通过。

执行方已完成本轮允许的预检、原始证据、六条表、报告及 CURRENT；生产代码未改，无执行逻辑补丁，复用上轮 1958 项通过门禁，不重跑。
下一步由架构核对阻塞报告及保守重建方案：仓库记载 -01/-02 两次真实 F01，历史 v1/v2 源码均限 CNY 2；若足以证明完整真实历史，可采用 CNY 4 保守期初，不要求精确费用。原始运行卡缺失，运行上限绑定及完整集合仍待核对，尚未初始化或派发；官方通道绑定仍需满足。当前不自动恢复或新开下一轮。
[工程报告](CR02-F01-LIVE-ONE-2026-11-07.md)；完整预检目录 `C:/Users/50469/Documents/Codex/2026-11-07/01a1b60d-dbb1-7cc2-98b7-a20ed2de5c46/outputs/cr02-f01-live-one-preflight`。
本轮仅运行只读搜索、现有 SQLite mode=ro 核对及产物/文档写入；无运行中模型进程或测试。架构拥有 AGENTS/任务书/判据/调度，执行方未改这些文件。

下方为已完成离线联测的历史接续记录，其中旧“当前聊天”和“判据待确认”不再代表当前状态。

## 2026-11-07 执行接续（历史联测）

当前唯一执行聊天为 `01a1b19b-a53d-7513-b1d0-4093c4ad53a2`，已从该聊天
turn_context 核实为 GPT-6.1 Sol / high，旧执行聊天已空闲。架构聊天仍为
`01a1b188-3f54-74a0-98d1-c8eb33705898`，负责决定下一项。
唯一 checkout 为 `C:/Users/50469/specflow-h04-f03-20261023`，HEAD 为 `d2d5a65`。
本轮拥有任务单、联测文件、CURRENT、工程接续包及完成报告的写入权。其余工作区改动继续保留。

同一 F01 job 离线联测的 4 个分支已通过，包含在 186 项定向回归内。
Ruff 与差异检查退出 0。首轮全库 1954 通过、4 失败、3 跳过、3 条警告，退出 1。
深层 `--basetemp` 使 Git 读取原 B2 fixture 时触发 `Filename too long`。只读 Git A/B 和
默认临时目录下的 4 项定向复查均已留证。按架构授权使用修正设置完成最终全库。
最终全库 1958 通过、3 跳过、3 条警告，853.73 秒，退出 0，
已核对 `C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/work/cr02-f01-end-to-end/full-pytest-final.log` 与 `.exit`。
本轮验证已结束，工程交付完成，下一项由架构窗口决定。
已知/未知 usage 的复查产物位于 `C:/Users/50469/Documents/Codex/2026-11-07/01a1b19b-a53d-7513-b1d0-4093c4ad53a2/outputs/cr02-f01-end-to-end`。
实测身份、接缝、日志和复跑命令见 [本轮验证记录](CR02-F01-END-TO-END-OFFLINE-2026-11-07.md)。

架构聊天已记录用户确认 F01-1 单条，F01-2 与其余候选待确认。
本轮判分仍为合成断言，语义 NOT_RUN。下一项交架构判断。

## 2026-11-06 事实与恢复顺序（历史）

先读取本文件、适用 AGENTS、`docs/00-SPEC-BASELINE.md`、`docs/reports/CR02-CURRENT.md`，再核对当前 diff 和以下报告，不重走整仓库导览。

1. `docs/reports/CR02-SPRINT-P1-FEEDBACK-2026-11-06.md`：结构化引用错误反馈已交付，19 项新增测试通过；其当轮全库环境失败与复验历史完整保留。
2. `docs/reports/CR02-SPRINT-P1-GRAMMAR-2026-11-06.md`：Task 1.7/1.8 已交付；引用说明进入模型提示，关闭委派时收窄 grammar，8 项新增检查、定向 215 passed。不能重新实现这一项。
3. `docs/reports/CR02-SPRINT-P2-ENTRY-2026-11-06.md`：第一批入口收口已完成。脚本层 build_review_app 被 demo/pilot 共用；无 key F01 演示已通过正式 API/Worker 产出 completed_degraded 报告、review-evidence 与诊断，Provider HTTP 为 0。组合 67 passed，全库 1839 passed / 3 skipped / 3 warnings、868.83 秒、退出 0，Ruff 与 diff 检查通过。这是报告已有记录，接管时查对应原日志，不说成本轮新实测。
4. 入口批次日志：`C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-entry-first-batch`；已有演示：`C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-offline-demo`。
5. `docs/superpowers/specs/2026-11-05-interview-sprint-eval-memory-design.md` 与 `docs/superpowers/plans/2026-11-06-cr02-interview-sprint.md`：当前计划。原代码示例是参考，须对照最新源码和下述不变量，不机械复制。

近期三个交付都未提交/推送；源码、测试、README、设计/计划和报告的现有改动不能恢复或覆盖。之前 full-suite 会话均已结束；接管仍核对是否有新运行，避免重复启动。

## 第一项正式 goal：跨试次预算准入（离线交付）

先调用 get_goal；没有活动目标时，用下述 objective 创建正式 goal，不设置未请求的 token_budget。已有同目标就继续，已有不同未完成目标不要擅自完成或覆盖。

> 在唯一 checkout 完成既有 Task 1.10 的时间窗口参数化与跨试次累计预算准入，先修正与最新入口收口不兼容的计划细节，再交付最小代码、离线测试和演示证据。必须证明：不合法/过期窗口在网络派发前拒绝；跨试次预算在派发前持久预占；同一 trial_id 的重复预占/结算不会重复记账；已结算费用与未结算预留共同占额；中断和未知用量不会被当作零或错误释放；超额、账本损坏或无法可靠读取时不派发；demo 离线路径及 guarded pilot 接线保持。只修改相关脚本、测试和说明，不改产品数据库迁移，不调用真实模型，不提交推送。用针对性失败再通过测试、MockTransport/受控时钟、相关回归及隔离 Provider 环境的项目门禁证明结果；保存实际命令、退出码、产物和剩余限制后才完成 goal。

范围入口：`scripts/contract_review/f01_trial_guard.py`、`run_f01_pilot.py`，拟新增 `sprint_budget.py`、`tests/contract_review/test_sprint_budget.py`，以及必要的现有 pilot/入口接线测试。检查 Task 1.9 的 profile 版本是否已随前序工作变化，按事实处理，不重复升级。

关键审查：原计划中“开始前检查余额、结束后追加费用”的示例不足以证明持久预占、trial_id 幂等或中断占额。以 `CR02-SPRINT-P2-ENTRY.md` 明确的真实启用前置和本 goal 不变量为准。允许采用更简单且能证明这些性质的本地实现；不建设通用计费平台，不合并项目内其他预算实现。所谓 live 装配验证只用 MockTransport，不是获准发送真实付费请求。

## 完成后可接续的有界 goal

1. **薄判分器工程切片**：沿 Task 2.4，让 `review-evidence.json` 和结构断言产生协议层、逐条结构断言层与语义层的机器可读结果。先使用明确标为合成/助手草案的断言测试引擎，不修改冻结数据，不代替用户冻结 oracles-v2/assertions 或填写人工语义；人工判断缺失即 NOT_RUN，证据不足不能自动 PASS。交付 CLI、测试和真实命令生成的示例报告。
2. **可展示的工程案例**：复用已验证运行产物，做一份可复现演示说明和有证据的技术稿，围绕失败、根因、修复和验证边界展开。不能宣称真实模型质量提升、成本降低或生产效果；不对外发布。已有离线演示不重复建设。

每项完成后更新 CURRENT、完成报告及本接续包，核对额度再创建下一项 goal。若遇到必须由人决定的业务判据或新的付费/发布授权，只暂停依赖步骤并推进独立工作；不要捏造确认。完成已授权工作后，不为耗尽配额虚构任务。

## 近期资料如何用于当前项目

- LangChain，2026-10-15：[The Most Common Questions About Agent Evals, Answered](https://www.langchain.com/blog/common-questions-about-agent-evals)。可借鉴从单个真实失败行为建立数据集、基线和回归的做法；不能用供应商文章代替本项目实测。
- Anthropic，2026-01-09：[Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)。可借鉴同时核对轨迹和最终环境状态，区分模型表现与运行支撑。不是本周新闻，不包装为最新发布。

本轮采用这些工程方法辅助选题，不迁移 LangChain/其他框架，不新增向量库或通用评测平台。技术稿以本项目代码、失败日志和验证结果为主体。

## 已知验证环境

使用现有 `.venv`，`uv run --offline --no-sync`；不安装新依赖。测试进程设置 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`、`PYTHONDONTWRITEBYTECODE=1`、`PYTHONIOENCODING=utf-8`。仅从测试子进程按变量名移除 `SPECFLOW_LLM_API_KEY`、`SPECFLOW_LLM_BASE_URL`、`SPECFLOW_LLM_MODEL`、`SPECFLOW_LLM_TIMEOUT_SECONDS`；不读取其值，不改变宿主全局配置。保持 `tests/conftest.py` 的真实 HTTP 阻断。

历史 F01 SQLite 原始归档在旧路径缺失；不把合成回归当作四份原始响应回放。真实模型语义验证保持 NOT_RUN，除非未来用户另外明确授权且执行条件满足。

## 接管状态

持久主聊天 `01a1b0f8-f03c-7f03-b49c-bf364120bab1` 已完成预算切片的实现和专项验收。
定向 93 项、CLI 与静态检查通过。全库退出 1，1864 通过、1 失败、3 跳过；
失败项为既有项目记忆用例，原 fixture 有 5 秒模型超时证据，隔离复跑通过。
查看 `CR02-SPRINT-BUDGET-2026-11-06.md` 与
`C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-sprint-budget`。
预算全库进程已退出。薄判分器已完成，CLI 已用原有无 key demo 生成三层报告，
49 项定向通过。综合全库退出 0，1914 通过、3 跳过、3 条警告，原超时用例复查通过。
证据在 `C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-thin-scorer`，无运行中门禁。
可复现工程案例已交付，见 `CR02-OFFLINE-ENGINEERING-CASE-2026-11-06.md` 与 `C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-engineering-case`。两条命令实际退出 0，HTTP 派发为 0，语义 NOT_RUN。下一独立工程切片为 Task 2.5 的单步 ReviewEvidence 归档接入判分，使用已存在的公开 F02 离线归档，明确拒绝混入其他 job/版本，留待人工的冻结和语义仍独立。模型核对为 GPT-6.1 Sol / high，上下文最近读数
199314 / 828400（约 24.1%），账户周额度已用 43%。上下文取本聊天 rollout 的最新
event_msg/token_count 中 last_token_usage.total_tokens / model_context_window。

Task 2.5 单步 B1 归档接线已完成。F02 旧归档和 F01 CLI 兼容已实测，判分器定向 63 项通过。
全库退出 0，1928 通过、3 跳过、3 条警告。日志在
`C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-b1-scorer`。没有运行中门禁。
下一独立切片为 Task 2.5 的离线批次汇总，用 F01/F02 三层判分产物生成 JSON/Markdown。
真实批次、业务判据冻结及人工语义仍按现有边界。

Task 2.5 离线批次汇总已完成，F01/F02 的 JSON/Markdown 已实际生成。
缺人工来源的合成 PASS 反例已修，89 项定向通过，有效产物与初版字节一致。
最终全库退出 0，1954 通过、3 跳过、3 条警告。没有运行中验证。
日志为 `C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-batch-summary/full-pytest-final.log`。
本执行聊天最近上下文 281536 / 828400（34.0%），账户周额度已用 56%。
架构已切换到 `01a1b188-3f54-74a0-98d1-c8eb33705898`（host local，Astra Ultra），
工程执行继续由当前聊天持有。旧架构已释放写入权，调度文件由新架构维护。


## 收尾边界与待架构检查的候选

当前用户已开始逐条复核 F01/F02 判据。F01-1 尚未收到确认。候选条目保持候选，
不写入冻结判据，不补写人工语义。完整计划的真实批次还需要明确试次身份、当批运行窗口、
费用和重新启用授权。

若架构方确认仍需要独立工程切片，可评估 **Task 2.5 单步受控执行器**，当前未启动。

- 计划依据为冲刺计划 Task 2.5，要求共用运行装配、派发前预算准入、每试次独立归档和批次汇总。
- 现有缺口是已具备 F01 演示、F02 既有归档接线和两份报告的汇总，尚无从材料准备到
  单步批次归档的统一执行入口。若已有组合能满足下一次受控演示，则跳过这项代码。
- 候选最小范围为 `scripts/contract_review/run_eval_batch.py`、
  `tests/contract_review/test_eval_batch.py` 和本轮验收记录。先只验证一个公开单步用例，
  复用既有装配、采集、判分和汇总，不放宽原 B1/B2 守卫。
- 候选验收为 MockTransport 可核对派发前已提交预占，API/Worker 生成独立 job 归档和
  双格式汇总，断言来源为合成或助手草案，语义仍 NOT_RUN。真实批次和多步另有准入。
- 架构审查确认必要性和边界后再建立目标。此处记录候选，不改变当前授权。


支线 goal 工具返回 `Goal tools require a persistent thread.`，所以用户授权创建持久聊天。旧支线准备本包后停止修改源码与测试；新聊天实际创建 goal 成功后记录其状态并立即实施，不停在方案确认。
