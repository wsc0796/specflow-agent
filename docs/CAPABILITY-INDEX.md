# SpecFlow 能力与证据索引

更新：2026-11-16。本页是当前能力导航；[README](../README.md)下半部分保留各阶段历史记录。
源码入口表示当前 checkout 中存在的实现，动态结论只采用下列已保存证据。
本次同步既有真实结果与新增隔离离线验证；没有新增真实模型请求、业务实施或完整页面复演。

## 先选目的

| 要做什么 | 入口 | 可观察的结果 |
| --- | --- | --- |
| 看当前需求调查、澄清和正式方案 | [Planning 工作台](#planning) | 固定输入、原文回执、问题/答案、候选与内部复核、不可变正式方案。 |
| 看精确批准后的隔离修改与交付 | [Planning 的受控修改链](#controlled-changes) | 提案 diff、精确批准、隔离副本、宿主预设检查与 ZIP。 |
| 审查 API 契约及项目规则 | [CR02 契约审查](#contract-review) | 契约审查报告、引用、规则采用与人工决策记录。 |
| 查早期仓库分析与技术方案流水线 | [legacy CLI](#legacy)／[六角色 CLI](#six-role) | 历史 Run 产物、分析/方案/测试策略/风险与 trace。 |

当前两条页面演示链只维护一份操作指南：
[两条演示链指南（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/resume-demo-guide-2026-11-13.md)。
协议、义务和预算的三项 P0 核对见
[P0 核对（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/resume-p0-gap-check-2026-11-13.md)。
本页不另复制启动步骤。上述本地证据在这台机器上，克隆仓库不会带走这些文件。

<a id="planning"></a>

## Planning 工作台

用途是把普通需求转成有固定依据的方案：提交需求后，通过只读资料工具调查、记录待办与问题，
接受必要答复或新输入，再经宿主 readiness 校验和内部 Reviewer 发布正式方案。
S3 另提供项目规则、知识候选、显式采用/拒绝、原文回查与历史记录；检索候选不会自动成为规则。

当前入口是 Web `/app/` 与 `/api/v1/planning-requests`，没有 `specflow planning` CLI。
[run_local.py](../scripts/dev/run_local.py)显式选择 `controlled` 或 `workbench`：
[dev_runtime.py](../src/specflow/planning/dev_runtime.py)装配受控 adapter 和合成 fixture；
[workbench_runtime.py](../src/specflow/planning/workbench_runtime.py)装配需独立有效授权的真实 Provider 工作台。
标准 workbench 使用普通 S3，未启用治理 profile，并在 HTTP 层限制部分知识治理、摘要和提炼写入；
不能把内核支持的治理能力写成该入口默认开放。controlled 注册治理 profile，其他 runtime 由调用者显式传入 profiles。
具体开放能力、摘要/提炼与审核边界见
[CB01 装配矩阵（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/three-hour-followup-20261115/cb-diagnostics/CB01-能力装配矩阵.md)。
是否让标准真实工作台接入完整治理仍待产品决定，本次未修改装配。
二者通过[app_factory.py](../src/specflow/app_factory.py)接入持久化服务与同一个共享 Worker，
主要链路见[API](../src/specflow/planning/api.py) → [Service](../src/specflow/planning/service.py) →
[Workflow](../src/specflow/planning/workflow.py)，页面从[App.tsx](../web/src/App.tsx)进入。
这里的 analysis/Reviewer 调用不等于下方六角色 CLI 的固定拓扑。

工程验证分层记录：

- S1/S2/S3/S4 的历史离线能力和兼容性分别保留在 README 的日期章节；
  [独立运行与评分任务](tasks/CR02-PLANNING-RUNTIME-EVALUATION.md)及其
  [完成报告](reports/CR02-PLANNING-RUNTIME-EVALUATION-2026-11-09.md)说明真实 API、Worker、SQLite、
  固定 Git、受控 Provider 传输、归档与独立评分的工程范围。任务文件中的旧规划路径是当时设计，
  当前装配实现位于[planning/runtime.py](../src/specflow/planning/runtime.py)。
- 最新历史全库 full-A3 为 2561 passed / 3 skipped / 3 warnings，随后 E01—E05 定向 38 项、
  简历补证 2 项各自有独立日志和快照，见[定向核验证据索引（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/resume-followup/validation/VALIDATION-INDEX-2026-11-13.md)。
  这些结果不合并为当前 WIP 的一次最终全库全绿。
- E01—E05 的独立审查为 `PASS_WITH_LIMITATIONS`，见
  [审查记录（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/e01-e05-followup/QUALITY-REVIEW.md)。
  受控预算对照、反馈恢复与失败保护已经过工程验证，真实 readiness 纠正仍未测。

### 真实验证到哪里

已保存的真实 Provider 业务验证仍局限于 **Tiny Tasks**。初次正式方案交付来自一个已澄清替代任务：
`planreq_cd819e8e6f8b4a05bde09b6d1cb87ea3`，正式方案
`plan_fe88939e32d1481c91ce3e448a38ffae`。该次记录为 7 次模型调用、5 次只读工具调用，
内部 Reviewer accept；输入、候选、复核和方案绑定已核对，见
[真实工作台交接（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/live-onboarding/HANDOFF.md)、
[最终回执（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/live-onboarding/replacement-final.json)及
[正式方案原文（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/Tiny-Tasks-截止时间与逾期筛选-真实方案-2026-11-13.md)。

原任务 `planreq_c260e342d858488fb0f42ec9920eaeb3` 仍 blocked、未恢复；新任务同时改变了输入、
五项澄清前置、Prompt 和证据，因此不能证明反馈修复的独立效果或旧任务无缝续跑。
内部 Reviewer accept 是运行内的发布事件。独立业务语义复评为 **FAIL（9 PASS / 1 FAIL）**，
五项业务规则表达均 PASS，固定源码摘录及实际支撑核对通过；ACC01 的拟验收缺少具体合法/拒绝输入、
同瞬时不同 offset 用例、受控 now 下相等边界的操作设计，以及旧 `TaskStore` 直接调用回归验收。
详见[独立业务语义验收（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/Tiny-Tasks-独立业务语义验收-2026-11-13.md)。
这是非盲测的独立方案复评；未实施本身不构成 FAIL，原正式方案未改，修订建议另列。
真实模型收到 `PLAN_NOT_READY` 后能否正确纠正仍未验证，业务功能实施与执行验收均为 `NOT_RUN`，
`execution_authorized=false`。
这个小样本不能外推为 Paperless 或任意仓库的真实任务质量、稳定成功率或 ROI。

### ACC01 补充与 B0 真实比较

[B0 公平比较协议（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/Planning-B0公平比较协议-2026-11-13.md)
之后已获单独授权并于 **2026-11-13 完成一对真实比较，共 8 次调用（B0 1、Planning 7）**。
独立业务语义判定两组均为 **FAIL（各 9 PASS / 1 FAIL，ACC01）**；B0 在本例覆盖更完整、投入更低，
仍未达全部必需门槛，不能称为合格方案的效率收益。见
[真实结果与独立审查入口（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/Planning-B0真实对比结果-2026-11-13.md)。
旧协议中的 PREPARED / NOT_RUN 是当时状态，不代表当前执行情况；旧授权窗口不能复用。

[ACC01 独立验收补充 v1（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/acc01-b0-preflight/acc01/ACC01-独立验收补充-v1.md)
已有 53 条规格、fixture 检查与验收工具故障自测；没有修改原正式方案或原 FAIL 判定，新增业务实施与验收仍为 `NOT_RUN`。
原 blocked 任务未恢复，真实 readiness 纠正未验证。

### Reviewer 来源与效果证据

[逐项源码审查离线验证（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/Planning-Reviewer逐项源码审查验证-2026-11-14.md)
保存通用 S3 review_prompt 的离线补丁及分批合同验证；这些受控结果不证明模型纠错收益。
[新旧提示真实对照（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/outputs/Reviewer新旧提示真实对照结果-2026-11-14.md)
已完成 30/30 真实调用：四类目标缺陷实例命中 old 0/10、new 3/10，原四错两臂均空 accept、0/4；
实际所述理由全部无据的拒绝计数由 0 增至 2。执行/记账完成与目标映射有效不等于整体实验有效。
原输入遗漏 source.commit_sha，名义合法对照不足，整体为 **PARTIAL**，总体误报比较 **INCONCLUSIVE**。
历史输入、原判、账本与这 30 个已用调用位均保留，不补写、不补跑。

2026-11-15 另建
[Reviewer 来源 v2 包（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/three-hour-followup-20261115/reviewer-source-v2/eval-review.md)：
逐例核对 Git/material/rollback，明确合成变体身份，复核全部候选及合法对照，验证 prepared→匿名→冻结→MockTransport 实际请求。
这是新增隔离输入与合同验证；新 Reviewer 真实语义效果仍为 **NOT_RUN**，不能回填旧批次误报率或宣称提示收益改善。

收尾与维护额度的状态对账见
[CB02 预算报告（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/three-hour-followup-20261115/cb-diagnostics/CB02-收尾与维护预算对账.md)。
现有单步/任务累计额度保护不等于通用完结成本预测；本次未改预算机制或新增维护额度。
另有 [CB03 长调查提炼受控复现（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/three-hour-followup-20261115/cb-diagnostics/CB03-长调查提炼受控复现.md)：
显式 governed Provider 的长例在 analysis/review 选择原文后成功发布，自动提炼却重装 306061 字符，
在创建模型 call 前触发动态账本字符上限并 blocked；任务调用仍为 8/12，已发布方案保留，短对照提炼完成。
该历史复现保留。2026-11-16 的 CB03 修复现已在注册时冻结有界 v2 提炼材料，去除重复原文，
保留必要来源、正式状态和完整条件，明确省略及回查；必要集合超限时登记 blocked intent，
不回滚已发布方案或已接收的知识纠正。旧 intent、严格 wire 绑定、预算及 UNKNOWN 行为沿用。
新回归20项、直接影响30项、自动发布与知识纠正事务补证2项各有独立原件；
完整稳定批短路径复验已取得2627 passed / 3 skipped / 3 warnings，exit0；
运行期间源码及测试快照无漂移，全Ruff/check-format也已通过。原长路径门禁红结果保留，
四个Git准备失败经原fixture底层探针及短路径原测试文件28项复验确认；未改断言或旧准备器。
见[本轮修复与门禁记录（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/cb03-followup-20261115/CB03-REPAIR-REPORT.md)。
此结果不证明真实供应商超限、标准 workbench 已有该故障或既有 Reviewer 漏检根因；
真实摘要保真、全任务 token/费用与公平压缩效果仍未验证，标准 workbench 的治理开放范围未变。

2026-11-16 的[摘要边际效果准备与离线记录（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/context-effect-comparison-20261115/PREPARATION-RESULT.md)
已冻结六对任务及独立判据并实际执行Mock链：原pilot保留8次方案交付和4次预编响应的
PLAN_NOT_READY失败；另有2条合法answers完成补证，不回填原分母。实际wire/正式状态/原文回查
审计通过，未知及预算负控结果单列。新真实调用仍0，费用和语义收益NOT_RUN；
[新调用申请（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/context-effect-comparison-20261115/request/REQUEST.md)
须新授权，不借旧30槽或旧账本。

<a id="controlled-changes"></a>

### Planning 的受控修改链

它是正式方案之后单独授权的交付路径：提案和完整 diff → 绑定当前身份、内容与政策的精确批准 →
隔离副本逐项执行 → 宿主登记的预设检查 → 封存 ZIP。源码入口为
[Write 页面](../web/src/pages/Write.tsx)、[changes API](../src/specflow/changes/api.py)、
[Service](../src/specflow/changes/service.py)、[execution.py](../src/specflow/changes/execution.py)与
[validation.py](../src/specflow/changes/validation.py)。

历史受控 W13 已走真实本地 HTTP、SQLite、文件写入、预设检查子进程与 ZIP，含丢失受理响应后
恢复同一 execution、apply 一次、回执与完整副本核对。原件入口见
[Web 交接（本地）](C:/Users/50469/Documents/Codex/2026-11-11/astra-xhigh-sol-high-xhigh-16/work/web-execution/HANDOFF-WEB-MINIMAL-W08B-2026-11-12.md)，
具体回看和 fresh 复演均使用上方两链指南。本轮没有重跑该完整页面链。

受控 adapter 决定模型输出；检查 PASS 证明登记的检查及交付完整性，不能替代业务语义验收。
当前展示范围以文档、配置和示例的受控修改为主，不能说成任意业务源码自动实施、任意命令执行或
Tiny Tasks 截止时间功能已经完成。页面 actor label 是未认证标签，不是多用户强身份审批。

<a id="contract-review"></a>

## CR02 契约审查

用途是审查同一 Git 快照中的 API 契约、文档、示例与实现；有界工具取证后，结合显式采用的
项目规则、问题和人工决策输出带引用报告。其 project memory 指版本化结构规则，不能与
Planning 的知识检索/候选采用或旧六角色流水线混称同一种机制。

入口为[contract_review/api.py](../src/specflow/contract_review/api.py)和
[review_runtime.py](../scripts/contract_review/review_runtime.py)；`specflow contract-review` 经
[cli.py](../src/specflow/contract_review/cli.py)发送认证 HTTP 请求，本身不启动 Worker 或模型。
执行和持久化由[Service](../src/specflow/contract_review/service.py)与
[共享 Worker](../src/specflow/contract_review/worker.py)负责。

[F01 离线工程案例](reports/CR02-OFFLINE-ENGINEERING-CASE-2026-11-06.md)保存受控 API/Worker/SQLite
演示与评分路径，受控输出不构成业务语义 PASS。README 的 1994 项通过属于 **2026-11-07**
历史检查点；当时真实试次虽产出报告，仍未满足全部业务判据，修复后真实复验为 `NOT_RUN`。
[CR02-CURRENT](reports/CR02-CURRENT.md)保留后续日期记录，其中的历史授权窗口不能沿用。
后来的 Tiny Tasks Planning 成功不回填 CR02 的语义结论。

<a id="legacy"></a>

## legacy 线性 CLI

`specflow run` 默认 `--mode legacy`，从[CLI 分派](../src/specflow/cli.py)到
[runner.py](../src/specflow/runner.py)，调用 Analyze → Generate → Review workers，输出仓库分析、
技术方案和 Run 产物。它用于早期线性基线及兼容性回看，不是 Planning 请求、问题/答案或隔离实施入口。
[历史发布演示](demo/portfolio-release-demo.md)说明 mock 产物合同与真实记录边界。
本轮仅静态核对入口，没有重新运行该 CLI 或补做真实质量验证。

<a id="six-role"></a>

## 六角色历史 CLI

`specflow run --mode multi-agent` 从同一 CLI 转到[runner_multi.py](../src/specflow/runner_multi.py)及
[Coordinator](../src/specflow/coordinator/coordinator.py)的固定拓扑：Repository Analyst、Design、
Test Strategy、Risk Review、Synthesis、Review，含并行专长阶段和最多一轮修订。
它生成仓库分析与技术方案产物，不承载当前 Planning 的持续输入、知识治理或受控修改链。

[12 例 mock 基准](../benchmarks/results/mock-baseline.json)验证确定性产物与合同；
历史 M6 的 DeepSeek 运行采用旧 best-effort 合同，六份输出中五份未经过 Schema 验证，
不能拿来证明当前严格合同已由真实模型验证，见[T-081 证据纠正](reports/T-081-evidence-correction.md)。
本轮没有新增六角色真实调用、复验或收益对照。

## 复演与材料维护边界

默认按最新两链指南新建 **fresh controlled**：新目录、新 SQLite、独立 Web `dist`，
通过当前 `run_local.py --mode controlled` 使用合成 fixture；不重用旧 live DB、旧任务 ID、
旧授权或正在被服务使用的输出目录。历史 PID、监听、idle 和页面深链只代表原记录时刻，
本页不确认服务目前是否运行，也不要求启动服务或点击旧任务 resume。
新的真实 Provider 调用须另有当前有效的明确授权、试次身份、窗口和预算。

旧冲刺计划的 [Task 0.3／4.1／4.2](superpowers/plans/2026-11-06-cr02-interview-sprint.md)用于追溯当时
README、干净 clone 复现和用户架构解释的计划。本轮未执行 clean-clone 复现，也未代写用户的
架构解释或掌握证据，不因入口整理把这些任务补标完成。

性能目标仍为 `NOT_ACHIEVED`：fixture 候选已撤回，full-B3 未运行；单次受控通过或不同快照的
日志不能证明全库提速，见[性能交接（本地）](C:/Users/50469/Documents/Codex/2026-11-12/astra-high-specflow-goal-c-users/work/test-speed/HANDOFF.md)。
维护本页时继续分开记录实现、受控工程验证、真实语义验证与业务实施，保留各自的日期和原始证据。
