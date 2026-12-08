# P3 最小恢复与唯一新真实试次

2026-11-10，Asia/Shanghai。当前状态：**独立派发前QG通过；唯一新真实试次失败，业务UNSCORABLE，无候选/Reviewer/方案。真实调用已停止；唯一全库有1个回归已一行修复并定向20项通过，最终源码未重跑全库。**

任务 [CR02-P3-MINIMAL-RECOVERY-2026-11-10](../tasks/CR02-P3-MINIMAL-RECOVERY-2026-11-10.md)。主协调 `01a1c39e-5247-7110-b3e6-c353ac769d0d`（Astra/xhigh），唯一 writer `/root/p3_minimal_executor`（Sol/xhigh）。唯一 checkout、branch、HEAD 保持，全部旧 WIP 保留，无提交、推送、部署、新 Goal/worktree 或依赖。

统一证据根 `C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-minimal-recovery/`。

## 改动及边界

S3 在接受模型工具行动的事务中、计工具动作和写 pending 前核对当前输入、固定授权 catalog、规则及权限。明确未ready的 retrieve、无显式encoder的 build_index、固定授权目录误作 L2 文件使用专用 ToolPreflightError，反馈字段、原因和通用替代工具；沿用现有连续一次纠错。未知路径、权限、预算、UNKNOWN、取消、过期和基础设施错误不在纠错allowlist中，直接停止。未改变已持久 FAILED/UNKNOWN 工具意图的不重派语义。

剩余模型/工具调用量只读投影，Reviewer调用同样计费；通用说明建议定位后读短行段，证据不足时保留缺口。这没有阶段硬预留，也未注入本例路径、oracle或评分材料。旧 profile canonical/hash 完全保留。新建 live 请求的累计 grant 明确为 profile 的12模型/20工具/300秒，历史输入及grant不改写。

固定新授权 `P3-20261110-DEEPSEEK-MINIMAL-5CNY-1T12R`、唯一试次 `PLX-CONFIG-01-minimal-01`、独立绝对 ledger 和单向marker，必须明确链接旧真实历史才可初始化。本轮上限5元/1trial/12calls，旧2T24R授权和评分仍能解析；不能任意换batch/path/trial清零。prepare不注册试次或派发，HTTP前预占仍2161152micro-CNY，未知仍保责停止。

借鉴 [PydanticAI官方工具机制](https://pydantic.dev/docs/ai/tools-toolsets/tools-advanced/) 的前置参数校验、类型反馈和有限次数，映射到现有service/接受事务/纠错循环及能力投影。未引入框架、自动HTTP/超时重试或新通用运行器。

## 实际验证

| 证据 | 结果 |
|---|---|
| `logs/minimal-targeted-01.*` | exit1，41passed/8failed/1warning，79.31s；8fail均为新增测试在TestClient lifespan前访问未初始化服务对象 |
| `logs/minimal-targeted-02.*` | 修正上述测试注入时机后exit0，32passed/1warning，53.08s；含新回放/边界/授权/prepare、旧S2恢复及S3生命周期边界 |
| `logs/offline-full-source.*` / `OFFLINE_FULL_SOURCE_REPLAY.json` | exit0；原两失败动作、原用户输入、固定SHA及完整1564路径，各9次Mock Provider调用，均complete→同候选Reviewer accept→发布；真实0、业务语义NOT_RUN |
| `logs/pre-qg-ruff-check.*` / `pre-qg-ruff-format.*` | 两项exit0，7个源码/测试文件 |

第一轮其余41项已覆盖旧guard/runtime的canonical/hash、UNKNOWN、取消、过期、持久身份及原失败动作。第二轮没有重新跑无关全库。新增测试验证再次错误最多两次模型响应、无工具意图/动作计费；未知路径和所有非allowlist错误仅一次模型响应；实际耗尽工具grant不进入纠错。新授权第13次请求、第二身份、路径/额度放宽及marker重建均被拒绝。完整固定源码回放只读验证旧两份budget快照仍通过费用重算。

红灯原样保留，修的是测试构造，没有放宽产品接受、路径或预算边界。该离线候选形成时最终全库尚未启动、QG待审；随后QG通过及最终门禁见下文。冻结候选与相对11文件baseline差异见 `candidate-01/`，后续产品源码变更须重新说明对应验证。

## 历史及真实派发状态

旧真实批次原账本/marker/失败归档只读保留：2trial、8HTTP、163937micro-CNY、UNKNOWN0、0plan，试次用尽。在该离线候选冻结检查点，新授权尚未初始化真实账本、注册试次或派发；随后实际10HTTP详见下文，不把该检查点0请求表述成最终或历史零请求。

独立QG通过并由主协调转达后，使用实际时钟短窗口、实时官方价格及冻结profile只跑唯一新试次。无论成功失败立即归档准确exit/请求/费用/收尾；不会追加第二次。正式complete产物才准备隐去生成来源的独立语义包，由主协调另派新上下文初评，用户终审待定。partial不算完整成功，不运行Paperless或执行方案，不宣称ROI。


## 唯一新真实试次：已失败并停止

独立 `/root/p3_next_quality_guard` 实际总体PASS，主协调转达后运行；原正式回执 `QUALITY_GUARD_RECEIPT.json` 仅离线/派发前门槛，不是业务PASS。准备于UTC `2026-11-10T04:51:18.722095+00:00` / 上海12:51:18冻结30分钟窗口，prepare0calls0trial、完整1564路径；官方价格源与04:46:54Z核验在 `PRICE_VERIFICATION.json`。真实Task/Reviewer profile冻结为12/20/300/45/120000/8000，未扩容。

实际试次 `PLX-CONFIG-01-minimal-01`：父命令exit1、API子进程exit0，墙钟133.86秒，10HTTP；前9次已结算110727micro-CNY（0.110727元），第10次 `call_d312685693e74c00b1e4486aa1514d45` 发生 `PROVIDER_TIMEOUT`，response complete=false、usage/model未知，2161152micro-CNY预占保留，batch halt `PLANNING_PROVIDER_UNKNOWN`、trial UNKNOWN。这个预占不是实际费用；未查询账号扣款。离线费用重算含未知责任通过。

作业终态 failed / blocked_runtime / CALL_RESULT_UNKNOWN。API/Popen/runtime PID均33720、parent37192、launch一致，身份核对通过；process_exited=true，无强停，Worker已退出，adapter closed/active_calls0。物理收尾不能消除远端结果未知。`LIVE_RESULT.json` 汇总，原run-receipt、child-lifecycle、budget、worker、events和失败日志完整保留。

本轮接受5个工具观察（目录、搜索），正文证据0；模型格式/伪造附加标签或多余字段共3次被拒后各一次纠正。checkpoint11，候选0、Reviewer0、正式plan0。未调用未ready的retrieve，也没有再把目录作为L2精确文件；这说明本次没有再次观察到原参数错误，不能证明自主业务成功或本轮前置反馈被真实触发。失败落在第10个模型HTTP的超时未知边界，停止且无重派。

无方案可供独立业务评分，记UNSCORABLE，不伪造隐源语义包、评分或用户确认。不运行Paperless，不执行方案，不宣称ROI。本授权1trial已用完，即使请求和金额尚有余量，也不追加第二次、额外Reviewer或hello探针。

| 两个归档P3批次 | trials | HTTP | 已知usage计算micro-CNY | UNKNOWN保留预占micro-CNY | plan |
|---|---:|---:|---:|---:|---:|
| 旧批次2T24R | 2 | 8 | 163937 | 0 | 0 |
| 本新授权1T12R | 1 | 10 | 110727 | 2161152 | 0 |
| 这两个P3批次累计 | 3 | 18 | 274664 | 2161152 | 0 |

累计不是账号全部历史扣费；更早offline01归属UNKNOWN仍按旧记录保留。旧4文件hash读回不变，旧账本和失败未改写。本轮运行没有引起源码/测试变更，仍为candidate01冻结版本。下一步仅最终离线工程门禁与独立最终证据复核。


## 最终门禁与版本边界

唯一全库session63211正常跑完，无中断或重开：**2168 passed / 1 failed / 3 skipped / 10 warnings，1056.39秒，pytest exit1**，2172 collected。共同版本为 `final-candidate/MANIFEST.json` 的779仓库文件；原log/XML/exit完整保留。两全Ruff均exit0、385文件。

唯一失败是本轮allowlist收窄遗漏PLAN_REVIEW_INVALID：错误Reviewer候选hash仍被拒绝、0review/0plan、4模型调用，但未先记录 `acceptance.accepted=false`，破坏已有明确拒绝审计。主协调确认按最新用户“不重复全库”要求，仅加回workflow allowlist一行PLAN_REVIEW_INVALID；kind=review仍立即终止，无纠错及额外HTTP，不改测试断言。精确差异和旧新hash在 `POST_FULL_ONE_LINE.patch` / `POST_FULL_DELTA.json`。

该一行后必要定向20项 **20passed/2warnings、35.45秒、exit0**，覆盖原失败节点、17项本轮恢复/参数/预算硬停、新旧Reviewer来源绑定和完整wire的修订/accept链；两全Ruff再次exit0，385文件。原全库没有重跑，**最终一行版本只有上述定向与Ruff覆盖，不能写成全门禁全部绿或全库最终字节均通过。**

`FINAL_IDENTITY_AND_PRESERVATION.json` 核对源码/测试/脚本/配置的唯一full后变化就是该一行，测试源码未改；旧4历史hash不变，新账仍10HTTP、9settled、UNKNOWN1、trial UNKNOWN、未知预占2161152micro-CNY，无额外真实派发。HEAD/branch保持，全部WIP保留，无提交推送、新Goal/worktree、依赖或部署，无本轮在途。

独立真实失败处置QG已正式PASS，业务UNSCORABLE，见 `LIVE_QUALITY_GUARD_RECEIPT.json`；最终独立QG已实际核对8个关键raw源码/测试hash、旧4历史、门禁/报告和无在途并返回通过（明确全库边界）；唯一元数据条件已补 `POST_FULL_DELTA.hash_basis=normalized_utf8_lf`，FINAL_SOURCE_MANIFEST为raw_file_bytes，主协调已实际最小读回关闭该唯一元数据条件。原before/after文本hash值未改，另保raw前后hash。

## 补充只读诊断

按用户新诊断授权已另写外部 `DIAGNOSIS_AND_NEXT_MINIMAL_PLAN.md/.json` 与 `DIAGNOSIS_EVIDENCE.json`，不修改产品/测试。A第10次45秒宿主wait先超时、约46.79秒物理收尾，现HTTPX映射丢失具体timeout subtype；4种合成异常通过现有映射函数离线Mock复现，零网络。B前9从未请求read_file/read_document，而不是读取被拒或正文成功后未接受；两条因果链分开。后续双接点方案经Astra及实际goal_guard ON_TRACK方向复核：只保安全timeout元数据、精确重复无新增覆盖search检测和真实进度/安全loc-type反馈；四导航硬门槛已淘汰。仅外部提案，未实施、无新试次预算，不循环复用本轮5元/1trial/12calls。


最终源码/测试写入已释放，外部 `FINAL_DELIVERY.json`、`FINAL_ARTIFACT_MANIFEST.json`、`STATE.json`、`HANDOFF.md` 给出可恢复状态。`POST_FULL_DELTA` 的before/after字段是UTF-8经LF规范化文本hash，显式口径normalized_utf8_lf；另列raw_before/raw_after。原workflow CRLF534→535，剔除精确CRLF新增行后raw完全一致；FINAL_SOURCE_MANIFEST每项是原始字节SHA-256。没有用规范化hash冒充raw hash。主协调已实际读回该口径并完成最后条件，无新测试、功能、实现或试跑。
