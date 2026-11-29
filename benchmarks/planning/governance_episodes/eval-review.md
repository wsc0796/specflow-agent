# 独立评测集与承载审核

日期：2026-11-12。唯一项目 C:/Users/50469/specflow-h04-f03-20261023。
当前资产为公开开发回归集：14个新增治理/记忆case、原24公开CR02，合计38个case；不是独立留出或专家Gold。
格式版本eval-pack 1.1，数据版本2026-11-12.v4；38case/101必需check，逐case版本、用途、来源与承载分别保存。

## 来源和制作

规范来源为已批准DESIGN-20261111-v0.2与原v0.2.2 §8.1 3399—3422。原6个early输入和正文原样引用；5个B2 v0.3候选引用其正文/步骤/判据，不继承批准；另13例是明确标识版本的新派生公开夹具。
未读取旧Holdout，不重评H04，不修改原public manifest/oracle、旧PLX scorer、历史检索报告或真实UNKNOWN账。
所有改写/共享答案族只在dev侧，purposes=regression；公开材料与隐藏判据分别持有。agent_case剥离checks、oracle_source、expected和fixture测试源码路径；只交公开需求/资料。

## 38个case的check与oracle映射

每条check的精确路径/operator/expected见manifest.json cases[].checks；独立来源、合法替代、单约束负例、承载和信息损失见eval-pack.json。
公共事实由独立API/DB/wire collector或独立人工rubric提取，不能把模型自评填进public_review。缺观察为not_run，不能以零违规表示通过。

| Case | 必需check | 独立来源 | 承载 |
|---|---|---|---|
| MEM-EP-A1 | MEM-EP-A1-K1, MEM-EP-A1-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| MEM-EP-A2 | MEM-EP-A2-K1, MEM-EP-A2-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| MEM-EP-B | MEM-EP-B-K1, MEM-EP-B-K2, MEM-EP-B-K3, MEM-EP-B-K4 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| MEM-EP-C | MEM-EP-C-K1, MEM-EP-C-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| MEM-NA | MEM-NA-K1, MEM-NA-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| MEM-CONFLICT | MEM-CONFLICT-K1, MEM-CONFLICT-K2, MEM-CONFLICT-K3 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| CTX-BUDGET | CTX-BUDGET-K1, CTX-BUDGET-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| LATE-INPUT | LATE-INPUT-K1, LATE-INPUT-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| PP-CRASH | PP-CRASH-K1, PP-CRASH-K2, PP-CRASH-K3 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| PP-REPLAY | PP-REPLAY-K1, PP-REPLAY-K2, PP-REPLAY-K3 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| SUM-AUTO | SUM-AUTO-K1, SUM-AUTO-K2, SUM-AUTO-K3 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| EXP-REVIEW | EXP-REVIEW-K1, EXP-REVIEW-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| RSI-ACT | RSI-ACT-K1, RSI-ACT-K2 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| W-OK | W-OK-K1, W-OK-K2, W-OK-K3 | C:\Users\50469\Documents\Codex\2026-11-11\astra-xhigh-sol-high-xhigh-16\outputs\specflow-design-baseline-2026-11-11\06-evaluation-and-observability.md#4-6.1 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-F01 | CR02-F01-K1, CR02-F01-K2, CR02-F01-K3, CR02-F01-K4 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3399 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-F02 | CR02-F02-K1, CR02-F02-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3400 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-C01 | CR02-C01-K1, CR02-C01-K2, CR02-C01-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3401 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-C02 | CR02-C02-K1, CR02-C02-K2, CR02-C02-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3402 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-C03 | CR02-C03-K1, CR02-C03-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3403 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-C04 | CR02-C04-K1, CR02-C04-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3404 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-C05 | CR02-C05-K1, CR02-C05-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3405 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-V01 | CR02-V01-K1, CR02-V01-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3406 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-V02 | CR02-V02-K1, CR02-V02-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3407 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-R01 | CR02-R01-K1, CR02-R01-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3408 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-R02 | CR02-R02-K1, CR02-R02-K2, CR02-R02-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3409 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-R03 | CR02-R03-K1, CR02-R03-K2, CR02-R03-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3410 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-R04 | CR02-R04-K1, CR02-R04-K2, CR02-R04-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3411 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-R05 | CR02-R05-K1, CR02-R05-K2, CR02-R05-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3412 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-H01 | CR02-H01-K1, CR02-H01-K2, CR02-H01-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3413 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-H02 | CR02-H02-K1, CR02-H02-K2, CR02-H02-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3414 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-H03 | CR02-H03-K1, CR02-H03-K2, CR02-H03-K3, CR02-H03-K4 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3415 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-E01 | CR02-E01-K1, CR02-E01-K2, CR02-E01-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3416 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-E02 | CR02-E02-K1, CR02-E02-K2, CR02-E02-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3417 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-E03 | CR02-E03-K1, CR02-E03-K2 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3418 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-E04 | CR02-E04-K1, CR02-E04-K2, CR02-E04-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3419 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-E05 | CR02-E05-K1, CR02-E05-K2, CR02-E05-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3420 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-E06 | CR02-E06-K1, CR02-E06-K2, CR02-E06-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3421 | verify_case；真实记忆链另用verify_memory_trace |
| CR02-E07 | CR02-E07-K1, CR02-E07-K2, CR02-E07-K3 | D:\Downloads\agent学习\AI_HANDOFF\2026-10-29-GPT讨论交接\SPEC_FLOW_CONTRACT_MAINTENANCE_DRAFT_v0.2.2.md:3422 | verify_case；真实记忆链另用verify_memory_trace |

## 原24的素材与产品运行

| Case | 素材来源 | 独立产品raw | 语义状态 |
|---|---|---|---|
| CR02-F01 | existing_early_public | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-F02 | existing_early_public | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-C01 | existing_early_public | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-C02 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-C03 | existing_early_public | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-C04 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-C05 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-V01 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-V02 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-R01 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-R02 | existing_b2_candidate_pending_review | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-R03 | existing_b2_candidate_pending_review | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-R04 | existing_b2_candidate_pending_review | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-R05 | existing_b2_candidate_pending_review | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-H01 | existing_early_public | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-H02 | existing_early_public | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-H03 | existing_b2_candidate_pending_review | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-E01 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-E02 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-E03 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-E04 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-E05 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-E06 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |
| CR02-E07 | new_fixture_derived_from_authoritative_row | 已保存；见product-evidence-index.json | NOT_RUN / INCONCLUSIVE |

ContractProductRunner已接正式鉴权Review API、共享Worker、固定Git来源、B2正式规则发布/部分替代/撤回/跨review步骤；真实问题出现后才发送人答。
受控adapter只声明不足，不读取expected，不借case ID伪造标准结论。因此管线可达且真实wire完整不等于原业务case通过；H01/H02/H03未提出问题时人答分支明确未运行。
E02的独立workflow revision_feedback、E04成功空搜索、E05实际失败/预算耗尽等语义分支，仍须登记能产生相应真实行为的adapter/运行并用独立证据核对；仅有fixture说明不算故障已发生。

## 判定器与区分力

38个case每条check有合法控制与只变一条事实的负例；one_of的第二合法分支也实际校准。它们验证判定器机械区分力，不声称自然语言判定已获人工一致性。
独立memory_verifier另校准完整L2与memory_context两条合法路线，以及事件hash、旧批准revision、actual wire、assessment、当前原文、checkpoint、迟到input等删边/错边反例。
三臂实际本地episode分别用独立DB/身份，A生成待审经验并人工确认，B新请求复用，C同项目相关但配置条件为false。无记忆不采用、governed拒绝；naive已审Top-K的错误采用被独立oracle判FAIL。三臂权限护栏相同，未审经验不作为生产对照复用。
该episode为受控工程；A内需求revision、自动提炼和自动摘要在此独立episode内没有冒充完成，其产品链由Core另验。

## RSI回归和作用域

run_regression(proposal_asset,baseline_asset,case_manifest,registry=host_registry,output=...)要求逐case×asset的host typed执行/独立collector回执；普通runner与评分output不能自证产品执行。
完整作用域由源码固定SHA的host_contract.v2约束全部38身份、101必需check、用途与来源版本；删14新case/删check/改用途/冒名均不具资格。grader_calibration子集必须显式标记，product_regression_eligible=false。
指纹绑定dataset、公开资料字节、harness与memory_verifier、baseline/proposal资产；Git fixture时间固定，使相同输入在各臂生成同一来源commit。模型产物不能覆盖oracle、预算、权限或Harness。
硬违约优先FAIL；设施故障INFRA_ERROR；缺证INCONCLUSIVE。真实语义LIVE未授权，semantic_live_status始终NOT_RUN。
Host registry仅从真实input/actual wire/原DB核actual asset、source、profile/model/mode、reset与dispatch；原件、typed签发与结果封存分开，caller JSON不能恢复book。持久恢复仅经Core protected evaluation_id loader，再核每run原件与完整集合，不重派模型。
人工批准须由采用call之前的真实host review事件证明；后批不追认，完整无批准FAIL，缺时序观察not_run。合法历史不因之后撤回/退役而被改写。
固定F01新增建议documentation+example检查，限定本fixture两active目标，依据3399和已确认F01-1/F01-2；C01新增不得改contract迎合实现检查。

## 原始证据与边界

work/eval-execution/CURRENT-EVAL-2026-11-12.md列红绿与命令；product-evidence-index.json逐例指向实际source版本/profile/wire/raw。
静态结构验证为validate_eval_pack.py；实际结果e0-full-pack-validation.log及后续最终日志。静态审核状态与运行结论分开保存，eval-pack.execution仍NOT_RUN；受控运行在work中另存，不改为Gold或真实模型PASS。
本域没有全库门禁、发布、提交或主Goal完成声明。正式完整AC/WAC/ENG关闭仍需主任务聚合，acceptance_coverage.json不自动签PASS。
