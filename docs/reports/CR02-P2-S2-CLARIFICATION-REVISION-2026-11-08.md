# S2 澄清、部分答案与变更复核工程报告

2026-11-08，Asia/Shanghai。状态：S2离线工程完成，独立质量定点PASS及唯一最终全库/Ruff通过；交主架构最后日志/文档验收。唯一checkout `C:/Users/50469/specflow-h04-f03-20261023`，分支 `codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。本轮相对完整S1/WIP基线交付，不把S1历史2021通过当作S2证据。

范围来自[冻结S2任务](../tasks/CR02-P2-S2-CLARIFICATION-REVISION.md)。Astra/xhigh负责协调/验收，Sol/xhigh独占实现/测试，已实际goal_guard ON_TRACK；旧窗口只读。严格离线、不提交推送，不启动S3/S4/P3或退役。

## 实现与契约

新增S2 profile/动作/通用方案合同，保留S1解析与配置方案读取。问题修订、答案、调查待办与结论不依附报告；只剩业务问题依赖时，保存waiting_user并结束业务job。partial有未完成独立事项时继续同job，complete要求无关键未答问题、调查完成及全部继承项有去向。实施任务分别声明依赖、blockers、readiness及execution_authorized=false，不把已知任务顺序误当信息阻塞。

新增questions.py/inputs.py/workflow.py并扩展现有三个事务接点。答案/修订按归属→幂等重放→输入/控制/问题修订顺序处理，原子保存新input、完整继承种子、current失效、pending、事件及响应。单活动job唯一约束保留，Worker持久扫描最新pending，不靠内存回调。连续输入继承已处理/未处理全部责任，已取消项不自动复活；同源码需求变化也整体复核。

迟到正文capture以原boot/job/call身份保存，与当前input业务fence分离；旧失败/Reviewer批准不更新新输入checkpoint/方案/phase。实际迟到已知原文可记录response_recorded及was_unknown/旧状态事件，UNKNOWN不被当作未执行或免费重派；原token/费用维护沿用既有账本。pause允许保存新输入但不派发，cancel拒绝后续变更，resume检查兼容checkpoint/正文及UNKNOWN；restart必须有原因、新input和restart_id，保留原输入/答案/问题/完整复核责任与累计预算。

追加迁移9，旧1—8 checksum未改。已通过真实v8 S1规划数据升级、失败DDL整体回滚、升级前一致备份与S1原方案JSON/Markdown保全。没有第二套job/call/event/预算或通用调度框架。

## 实测与证据

产物根 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-s2-implementation/`。所有测试子进程先按变量名移除四项SPECFLOW_LLM配置，未读取/打印值；原离线HTTP阻断保留。

| 验证 | 实际结果 | 日志 |
|---|---|---|
| S1首轮回归 | 25 passed，1 warning，29.80s，exit0 | logs/s1-first-regression.log |
| 首条API/Worker S2闭环 | 4 passed，1 warning，5.95s，exit0 | logs/s2-first-integration.log |
| 扩展竞争/控制/故障 | 13 passed，1 warning，18.30s，exit0 | logs/s2-boundaries-02.log |
| planning+迁移/生命周期/import相关回归 | 76 passed，1 warning，103.09s，exit0 | logs/s2-related-regression.log |
| 队列满修复及S2回归 | 18 passed，1 warning，30.75s，exit0；原1项红灯保留 | logs/queue-capacity-red.log、queue-capacity-and-s2-green.log |
| 独立审查反例 | 3项红灯复现→3 passed，4.98s，exit0 | logs/quality-counterexamples-red.log、quality-counterexamples-green.log |
| 修复后合并相关回归 | **80 passed，1 warning，113.91s，exit0** | logs/s2-quality-fixed-regression.log |
| 最新完整API故事 | delivered，107事件，12受控模型、1工具，exit0 | logs/s2-story-final.log、s2-story-final/ |
| 独立quality_guard | 本轮首审PARTIAL；两P1及连续partial责任经实际红绿修复，定点正式PASS | 主架构调度 |
| 最终pytest | **2042 passed、3 skipped、3 warnings，915.04s，exit0**；进程墙钟916.7680815s | logs/full-pytest-final.log、final-gates.json |
| 最终Ruff check/format | **均exit0，345文件格式通过** | logs/ruff-check-final.log、logs/ruff-format-final.log |

扩展首轮9 passed/1 failed：取消任务已经被正确阻断，但错误分类为INHERITANCE_INCOMPLETE；已将该分支精确分类为CANCELLED_ITEM_REVIVED，原断言保留。原失败日志s2-boundaries-01.log未覆盖。

独立审查发现两项P1，均以真实API/Worker复现并保留红灯：complete错误接受含blocked任务的候选；已接受但未发布候选的新任务未进入后续输入继承。相邻反例还确认较早partial的任务会被较晚partial覆盖。修复为complete拒绝任何信息阻塞任务，任务责任在候选接受时即持久登记，partial发布不覆盖责任集合；明确取消仍保留取消去向且不能复活。新input把这些责任置pending，再逐项复核；不把任务依赖顺序当信息阻塞。此外新input尚有pending复核时，宿主不能未经一次复核就直接进入等待。

队列满独立红灯确认合法部分答案会因同步派发QUEUE_FULL整体回滚；已改为仅推迟派发、保留新input/pending。具名test_full_dispatch_queue_keeps_valid_partial_answer_as_pending及合并回归通过。首轮审查PARTIAL保留；随后同一审查者定点正式PASS，最终全库现已全部通过。

修复后最新故事为s2-story-final，与s2-story-01使用同一个固定工程Git输入及相同API场景，完整保留旧故事；当前候选任务责任修复对应的审查以s2-story-final为准。

| 冻结场景 | 具名证据 |
|---|---|
| ENG03/04/05，独立提问/局部继续/部分答案 | test_partial_answers_to_general_plan_through_api_worker；partial先发布且job_finished=false，独立待办随后完成，再waiting；两批答案形成三个input |
| ENG06/07，整体及连续复核 | test_continuous_inputs_inherit_processed_and_unprocessed_responsibilities；test_revision_invalidates_current_and_cancelled_work_does_not_revive |
| ENG08/09，版本/幂等/单活动及pending | test_concurrent_answers_have_one_winner_and_do_not_lose_other_question；test_question_revision_conflict_and_idempotency_precede_view_checks；test_unpaused_latest_pending_is_dispatched_after_actual_worker_restart |
| ENG11/12，UNKNOWN/旧结果/旧失败 | test_running_revision_keeps_late_original_result_out_of_new_checkpoint；test_old_unknown_or_failed_call_never_replaces_new_phase[False/True] |
| ENG13/14，原子发布/Reviewer竞争 | test_publication_failure_rolls_back_plan_checkpoint_and_pointer；test_old_reviewer_accept_is_only_history_after_requirement_changes；S1有界Reviewer保留回归 |
| ENG15/20/21，partial/readiness/控制/历史 | test_cancel_rejects_changes_and_restart_preserves_budget_and_history；test_persistent_pending_and_pause_survive_worker_restart；test_resume_rejects_faults_and_explicit_restart_has_new_identity |
| 必要存储兼容 | test_v8_s1_plan_survives_v9_upgrade_and_failed_migration[False/True]及既有迁移/生命周期/import回归 |

s2-story-01为明确的**固定工程Git夹具**，SHA `0b9f4f98df57551b2f07623ecc4defb8efab33bd`，不是完整Paperless业务试次。经真实HTTP路由/受理/后台Worker/资料工具/事务接受/发布查询，保存初始partial、部分答案、完整交付、同SHA新需求整体复核后的交付，以及问题、历史/current、预算、完整分页事件、调用/接受/检查点/候选/复核/方案表快照和SQLite。只有模型/Reviewer是脚本化替身；没有插库冒充受理。测试中的版本损坏、正文删除及事务异常均明确标为故障注入。

## 最终交付状态

唯一最终门禁session84094于2026-11-08 20:53:46+08:00启动，21:09:05+08:00三项全部退出0；没有全库重跑，启动后未再修改产品代码。所有本轮测试会话均已结束，不再启动测试。HEAD仍为d2d5a65226ba661ea152c960e37c4c82552d90d4，未提交推送；S1及全部既有WIP保留。最终25文件清单changed-files.json及this-round.diff相对S2开工完整基线生成，包含另获授权的S3需求登记文档；不把HEAD差异混作本轮差异。命令/退出码/时长见commands.json和final-gates.json，恢复入口ENGINEERING_RECOVERY.md。

## 限制与接续

按用户另行明确的文档授权，[S3语义检索需求](../tasks/CR02-P2-S3-RETRIEVAL-REQUIREMENTS.md)已登记为后续交付目标；实施范围/选型未冻结，未授权S3开工。该登记不改变S2检索代码、真实调用限制或本轮验收，不代表已实现语义检索。

用户追加要求的Mem0/OpenViking参考思想也已写入同一登记：候选提炼与作用域/历史、分层目录与原文权威、主交付与后处理分离、逐次使用事件及独立收益验收。均为后续需求与边界，未安装或接入第三方框架，也未增加本轮产品/测试任务。

原计划的S3知识资料/长期记忆、额外来源、正式规则新范围、P3真实业务质量与ROI均未执行。S2需求/答案修订继续使用当前固定Git/规则版本，不支持后受理丢弃的输入字段；S1配置历史与既有旧接口保留。程序验证版本、引用、依赖/环、阻塞状态和完整复核责任，不能证明模型的全部业务语义正确。

上下文监督已再次执行，2026-11-08 20:26:36返回healthy，但实际对象仍为旧Claude会话 `be50811d-1b92-45d7-a8ca-b35a9acd8581.jsonl`，不能据此报告当前Codex用量。当前比例未知，恢复入口ENGINEERING_RECOVERY.md。本轮基线、差异和清单供独立审查后收口，不自动推进后续切片。
