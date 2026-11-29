# CR02 P2 S2：澄清、部分答案与需求变更整体复核

日期：2026-11-08（Asia/Shanghai）。状态：已获用户实施授权；Astra/xhigh goal_guard实际返回ON_TRACK。唯一checkout `C:/Users/50469/specflow-h04-f03-20261023`，分支 `codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。S1及全部既有WIP作为本轮基线保留，不按HEAD覆盖。

用户授权：“继续 S2，实现独立问题、部分答案接续和需求变更后的整体复核。仍按 Astra xhigh 指挥、Sol xhigh 实现和测试，离线推进，不调用真实 Provider、不提交推送，完成后集中汇报结果。”本条覆盖前面的宽泛模型调用许可。

## 范围与验收

依据冻结P1 v0.3的01协议§4—8、02运行接点与持久化映射、03的S2及ENG03—09/11/12、14/15/20与13/21回归。本批实际完成：

1. 无报告问题发布/查询，稳定问题ID及修订、待办依赖；独立调查继续，只有阻塞事项时持久waiting并结束业务job，物理调用/费用按原身份维护。
2. 每批合法部分答案原子保存答案、新input、完整继承种子、旧current方案失效、pending及幂等响应。先归属、再幂等重放、后expected_input/control/question_revision；冲突保留客户端文本。
3. queued/running期间也接纳需求/答案变化；保留单活动job唯一约束，通过持久pending由后台Worker晋升最新输入。连续变化保存每版历史，响应准确区分pending/queued及可空job_id。
4. 所有旧结论、实施任务、开放问题及未决复核均有继承去向；连续变化不漏项、不复活取消项。complete需全部去向、足够证据、无关键未答政策；partial保留真实阻塞，不无条件结束仍有独立工作。
5. 迟到响应按原call保存原文/维护费用和物理槽位；不写新input的checkpoint/plan/phase。Reviewer仍绑定当前input/candidate/hash/rules/basis，有界返工和原子发布保持。
6. pause中允许保存输入但不派发；cancel后拒绝答案/修订/恢复；resume验证兼容检查点。显式restart创建新input和独立restart_id，返回原input及原因，调查观察重新开始，适用答案/开放问题/完整复核责任与原账本历史保留；不通过新身份清零UNKNOWN或累计额度，物理槽位未释放仍不得派发。
7. 增加通用方案/任务目的与位置、blockers/readiness、变化说明和execution_authorized=false；保留S1配置方案及其历史读取，普通代码方案不填配置专用占位字段。

本批需求修订/答案沿用当前已授权固定Git来源及规则版本，不引入新来源种类或正式规则范围。接口名称可按现有代码收口，行为与事务责任不减。

## 实现归属与限制

Sol/xhigh独占本任务、当前调度登记、planning必要模块、共享execution/worker/store接点、相关测试/离线demo、README、工程报告/CURRENT和恢复证据。Astra仅协调/验收，审查者只读，旧协调窗口只读跟进，无并行工程写入。

追加迁移，旧checksum、S1协议/读取和旧wrapper保持；复用jobs/calls/events/预算和单Worker，不另造运行平台。允许必要新增questions.py/inputs.py或同等最少模块，不以文件数为目标。

排除S3知识/长期记忆、S4额外整合、P3真实评测、委派平台、旧系统退役、真实Provider/付费探针/旧F01、提交推送、部署、新聊天/worktree/goal/自动任务、凭据读取/输出；不改AGENTS、学习CURRENT、P0/P1。

## 验证与交付

基线、原始命令/退出码/测试日志、本轮差异及ENGINEERING_RECOVERY保存到 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-s2-implementation/`。从首轮起仅在测试子进程移除四项SPECFLOW_LLM配置，保留tests/conftest的HTTP阻断，不改用户全局环境。

用真实API→服务→Worker→固定Git工具→接受/checkpoint→方案查询进行可控替身集成；问题/答案/输入/发布不得插库冒充。故障注入明确标记，覆盖部分答案、连续变化、并发版本、迟到响应/失败、暂停取消、UNKNOWN、pending重启与发布故障。相关回归后实际独立quality_guard审查，问题闭合再运行最终pytest -v与Ruff两门禁，保留原始结果，不用S1历史通过替代S2。报告 `docs/reports/CR02-P2-S2-CLARIFICATION-REVISION-2026-11-08.md`。
