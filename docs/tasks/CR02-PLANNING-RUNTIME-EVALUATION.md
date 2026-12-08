# Planning 独立运行与评分工程包

## 执行收尾（2026-11-09）

本冻结范围已完成；同QG实质问题闭合，最终Ruff两项及正确环境全库2135 passed/3 skipped/10 warnings、1039.45秒、exit0。首轮环境隔离错误导致6失败的原始日志、6节点因果复验和第二次完整全库均保留，产品/测试未为此修改。详见[完成报告](../reports/CR02-PLANNING-RUNTIME-EVALUATION-2026-11-09.md)。当前无在途命令；真实业务语义PENDING/NOT_RUN、远程0、live未实跑，未来P3不由本次完成自动授权。下方冻结原文与当时NOT_RUN状态保留供追溯。


2026-11-09，Asia/Shanghai。状态：用户已明确授权实际实施，**本轮Astra goal_guard已实际ON_TRACK/有条件PASS，五项约束已收口，任务FROZEN**；本阶段仅恢复/基线/任务/交接，新包产品实现与测试均NOT_RUN。已授权，不重复开工确认。

唯一checkout `C:/Users/50469/specflow-h04-f03-20261023`，branch `codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。主聊天 `01a1bdf2-2703-7e61-b0ee-27c608ba6a0b` 唯一架构/调度owner；`/root/s4_executor`只恢复与交接，释放后由主协调实际派发全新Sol/xhigh独占实施，禁止自扩派。保留全部他人WIP，不撤销、不另建worktree/Goal、不提交推送部署。

新包根 `C:/Users/50469/Documents/Codex/2026-11-09/specflow-planning-runtime-evaluation/`。首写baseline已完成：759份Git tracked/untracked非忽略可交付文件、7019849bytes、缺失0、保存前后源status一致（143行，与S4 final一致）。未复制凭据、运行DB、旧真实账本、权重；固定Git仓库只记路径/SHA/1564路径证明，不再复制。P0快照按agent_visible/evaluator_only物理分隔。

S4最终2120 passed/3 skipped/3 warnings、1060.11s，Ruff373及独立QG PASS仅为本包起点；不重跑、不混记为本包结果。

## 冻结目标与最小切片

交付一个不import tests、不手工插plan的独立工程入口，贯通：配置校验→真实API受理→单共享Worker→固定Git实际资料工具→接受/checkpoint→有界Reviewer→plan发布/查询→归档→P0适用项评分材料。真实远程派发默认关闭；当前只用受控任务/Reviewer与MockTransport证明工程合同，不称P3/真实语义通过。

1. **A：实际模型协议与显式profile。** 显式S3 live profile/provider binding及注册/派发校验；mode/model/binding/policy不一致必须在启动/派发前拒绝。保留旧test profile的默认值、冻结序列化/哈希、旧输入接续与S1/S2/S3协议兼容，不能因新增None字段或默认prompt重写使历史失配。实际发送给adapter/传输的请求必须包含完整Action/ReviewResult schema、可用工具参数、当前规则、允许引用域和既有来源不可信边界；不是仅宿主可校验、模型不可见。非法动作不能未经接受就发布，纠错有界。
2. **B：独立runtime与窄guard。** 窄装配planning app，复用一个Worker、原调用/接受/预算/物理槽位和A+B资源/HTTP复用。新增 `run_paperless_trial.py` 默认prepare零派发，显式offline通过独立子进程真实API/Worker和受控Provider传输走完整闭环，不依赖测试模块或插库制造交付。窄guard复用现有机制，planning试次必须有独立显式身份/合成政策/账本；不得继承旧F01的授权、模型渠道、费率、窗口、额度或真实账本。无授权0真实派发；预算先提交本轮合成ledger再进入受控HTTP，过期/超额/重复身份不新增派发，未知usage保留责任。
3. **C：版本化归档与独立评分。** 归档trial/config/profile/binding/请求、input/source/实际读取原文、call/instance/接受/checkpoint、current/history plan、事件与累计预算，保留当前/历史的对应关系。`score_planning.py`独立绑定plan_id/input_id/规范内容hash与候选/复核/发布证据，错plan/input/hash拒绝。结构/证据与人工语义分开；缺证据UNDETERMINED，无独立初评/用户结论PENDING/NOT_RUN，受控输出不得自动业务PASS。复用旧评分的通用有界读取/哈希机制可以，不能把ReportPayload/report_revision_id改名冒充planning评分。

## 单Sol文件归属与已核缺口

全新执行者一人拥有必要源码/脚本/测试/文档/新包证据写入权，你不是独自在代码库，必须保留基线759份全部旧WIP，不回退他人修改。主协调只架构/验收，避免guard/profile并行修改。

| 责任 | 允许的主要接点与现证据 |
|---|---|
| A | `src/specflow/planning/protocol.py:39—68`仅test/无binding；`service.py:29—36`注册model_dump、`:416—429`enqueue硬编码test；`workflow.py:420—460`缺完整schema投影；`contract_review/worker.py:244—260`实际wire仅json_object+短prompt。必要时新增planning profiles helper。 |
| B | 新 `scripts/planning/planning_runtime.py`、窄 `trial_guard.py`、`run_paperless_trial.py`；仅必要时抽取旧guard公共机制/公开扩展点。旧`review_runtime.py:5/9/19/31—46`绑定旧类型，`f01_trial_guard.py:27—30/103起/379—387`固定旧policy，不放宽旧F01。`app_factory`现有装配参数可优先复用，默认`main.py`行为不得改变。 |
| C | 新 `scripts/planning/score_planning.py`与必要的窄归档helper；旧`score_review.py:15/20/62—77/398—412`绑定Report类型，保持旧入口和旧F01合同。不得建第二通用运行/评分平台。 |
| 验证/文档 | 针对上述接点的测试、必要旧回归、任务/完成报告/CURRENT/调度/恢复及本包证据。产品修改必须来自本任务已证缺口/实际联测，不顺带改检索策略或其他模块。 |

## 来源与评分隔离

固定裸库 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-s1-implementation/sources/paperless.git`，commit `fc29f3511f427e365a7d6fe19b232c13445b9343`，本轮只读核实为commit且完整1564路径。模型侧唯一用户输入为 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-p0-paperless/agent-inputs/CONFIG_CONTROL_REQUEST.md`；首包不额外注入知识文档、评分规则、oracle或18份精选来源。

评分侧只读同P0根 `review-v0.2/case-manifest.json`、`scoring-template.json`及`P0_REVIEW_PACKET_v0.2.md`。manifest:97—106与审阅包:82固定CONFIG适用C08/C09/C10/N01/N02，其他NA、允许零代码任务；审阅包:99—111给五项原文要求，:119—124的F01—F06按条件仍检查。C08实际出处/不虚构验证，C09配置交接，C10不无故开发，N01入口/权限/步骤，N02 Web/API/新旧对象/文档边界。P0 F01编号不等于旧真实F01试次身份。

scorer/独立评审可读取评分侧资料，但不得送入被测prompt、tool返回、允许来源根或检索索引；归档必须可核隔离界面。评分适用集合在观察输出前固定，不按结果改分母。冻结P0 manifest的NOT_PREPARED是原历史快照，保留不改，另记录当前来源准备receipt。禁止改冻结24Dev/P0/oracle/旧Holdout。

## 验收与运行顺序

- 捕获实际adapter/受控传输wire，证明schema/参数/规则/引用合同确实送达；无效动作、错误引用、Reviewer绑定和格式纠正受既有接受/发布边界限制。
- 独立子进程真实API/Worker/Git/持久化/归档，无test import/手工插plan；默认prepare和缺授权零Provider派发。只准受控Provider MockTransport及窄loopback API，真实远程Provider请求为0；不运行/部署Paperless或执行生成方案。
- guard/合成ledger检验先预占再受控HTTP、过期/超额/重复身份零新增派发、unknown保留预算；A+B取消/关闭/HTTP复用/逐次guard/物理收尾保持，旧F01合同不变。
- 评分错plan/input/hash拒绝，缺证据与缺人工结论诚实；CONFIG五项材料和按条件fatal检查保留，不能以结构齐全替代语义。
- 保留S1—S4部分答案/新input/连续修订/迟到隔离/历史/取消/真实物理收尾，不新增双Worker、多租户、SSE或无关演化。
- 顺序：最小相关/独立进程离线闭环/故障→本轮全新独立Sol QG→实质问题闭合→最终两Ruff→一次必要全库。新包最终全库可加 `--durations=30` 与 `--junitxml=<新包路径>`；全部命令显式唯一checkout，LLM宿主四配置隔离、HTTP阻断、UV_NO_SYNC/UV_OFFLINE、已批准optional依赖，无深basetemp。每次等待≤60秒，长测每1—2分钟读原日志，不重复启动。

旧主只读耗时审计作为待保留材料：三阶段各一次正式全库，S3 logs/final-delivery是同日志副本。S4定向replay45项110.232s、report_queries26项51.191s约占42.1%，最慢10项仅12.85%；尚无setup/call分期证据，不能直接改fixture或宣称提速，普通S3 pytest使用ContractEncoder，不能归因真实ONNX。不得为采样重跑S4、删skip/改物理timeout、装xdist或并行共享资源；性能优化另开有证据的聚焦任务。

## 禁止与接管门槛

无真实远程试跑、凭据读取/打印、旧真实F01账本/窗口/费率/额度沿用、对外发送资料、提交推送部署、新Goal/worktree/自扩派或多人化/退役。未来真正P3仍需另授权模型渠道、政策费率、试次窗口、单轮总预算和停止条件；不阻塞本离线工程包。

本轮GG返回后仅同步必要约束，任务冻结；恢复者写RELEASE released=true并停止后，主协调实际派全新Sol/xhigh独占实现。新执行者先核baseline/释放/本任务/恢复包，不沿S4长聊天或历史PASS冒充当前验证。


## 本轮GG收口：必须实际验证的五项

本轮Astra GG实际ON_TRACK/有条件PASS，无需用户新决策；本任务自本节落盘冻结。以下是验收，不是额外研究或开工审批：

1. 以 `compatibility/old-profile-samples.json` 为旧序列化/hash基准，包含未改baseline代码生成的S1/S2/S3 profile和S4已有实际接受合成S3输入/checkpoint/plan。样本记录baseline源码hash；未来必须证明旧冻结profile、输入、source/checkpoint与预算恢复前后兼容，不能仅Pydantic解析成功。
2. 配置有效、offline许可、真实远程授权三者分开。默认prepare零派发；offline必须显式MockTransport和本轮合成策略/账本，不读真实凭据或复用旧F01授权。配置通过本身不赋予真实派发权。
3. 每个实际调用（含格式纠错、Reviewer、其一次返工）先校验trial/call/instance/输入/profile/adapter身份并持久预算预占，再进入受控传输；重复身份不再派发，UNKNOWN保留费用/责任，旧F01保护不得弱化。
4. 捕获实际wire，证明完整Action/ReviewResult schema、所有可用工具参数、当前规则与引用域确实送达；核实际Git原文被接受。P0评分表/oracle/精选来源不得进入模型上下文或资料工具，不能仅靠文档声明隔离。
5. 归档必须绑定同一plan/input/hash/profile/来源/checkpoint/事件/累计预算/adapter身份；错绑定拒绝，缺证据UNDETERMINED、缺人工语义PENDING/NOT_RUN。CONFIG五项和P0 F01—F06按原适用条件核实，不把受控输出自动判业务PASS。

首批实现仍仅A/B/C，所有产品与本轮测试NOT_RUN。GG/基线/旧样本就绪后恢复者明确RELEASE并停止；全新Sol先核释放和本冻结任务，再直接实施，不重复向用户开工确认。

实际派工：主协调已派 `/root/planning_runtime_executor`（全新Sol/xhigh）先只读准备。原恢复者 `/root/s4_executor` 完成本任务/基线/旧样本/恢复与调度后，以新包RELEASE.json为唯一释放凭据；released=true后该新执行者独占全部实际实现/测试/工程文档，不与恢复者并行写入。
