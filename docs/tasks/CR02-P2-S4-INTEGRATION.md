# S4 完整第一版工程整合

**执行结果（2026-11-09）：本轮S4冻结P2工程范围已完成，独立QG定点PASS及最终三门禁exit0；2120 passed/3 skipped/3 warnings。详见[完成报告](../reports/CR02-P2-S4-INTEGRATION-2026-11-09.md)。下文NOT_RUN为冻结开工时状态，不替代该实际完成回执；范围条款保持。**

2026-11-09，Asia/Shanghai。状态：用户已明确“发送并继续S4”；本轮Astra goal_guard实际PASS/ON_TRACK，范围据此冻结。**S4产品实现及所有本轮验证均NOT_RUN。** 已保存基线和任务/交接不代表实现完成。

## 归属与起点

唯一checkout `C:/Users/50469/specflow-h04-f03-20261023`；分支 `codex/h04-f03-offline-verification`；HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。主架构/调度所有者 `01a1bdf2-2703-7e61-b0ee-27c608ba6a0b`。原S3执行者 `/root/s3_executor` 本轮只保存基线、任务、矩阵、交接与调度，不写产品、不启动测试；这些文档完成并明确释放后，由主协调派全新Sol/xhigh独占工程。新执行者未被实际派发前不得声称已接管。

外部根 `C:/Users/50469/Documents/Codex/2026-11-09/specflow-s4-integration/`。首个工程持久写入为baseline：752文件、6937116bytes，无缺失项；完整保留tracked/untracked非忽略可交付文件、原status/diff/HEAD/branch，附P1与S3最终回执。凭据、运行DB、模型权重、旧真实试次/账本不属于可交付基线，按git忽略/清单排除，未扩大扫描。不得覆盖baseline。

S1/S2/A+B/S3与旧WIP均属于S4起点。S3的2091通过/3跳过/3警告与真实CPU Dev是历史证据，不算本轮S4验收。

## 冻结依据

P1目录虽名candidate-v0.2，内容确为v0.3：01_PROTOCOL.md:1/:3、00_REVIEW.md:1/:5明示版本及保留目录原因，04_REVIEW_RECORD.md §7:85—108记录用户默认项确认和GG/QG文档收口；DOCUMENT_CHECKS.json标记P1-v0.3。原文快照随baseline/P1-v0.3保留。

原03_ACCEPTANCE_AND_SEQUENCE.md:100定义S4为S1—S3组合后的交付/接续/追溯与必要历史兼容；:106要求真实API→受理→Worker→资料工具→持久接受/checkpoint→复核→发布→查询，只替换模型/Reviewer；:124要求ENG-01—23逐子场景有证据，未做仍NOT_RUN；:132排除旧API退休/物理删除；:136—140规定相关回归及最终门禁。来源绝对根为 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-p1-business-state/candidate-v0.2/`。

## 实施与验收范围

1. 以S3 profile组合普通需求、固定Git与授权本地MD/TXT、独立问题/部分答案、连续输入整体复核、正式规则basis、混合检索与candidate、原子方案/历史查询。正式入口沿现有API；CLI核已有支持合同、兼容及准确文档，不默认新增CLI平台。
2. 首故事仅是一个切片：前序带出处candidate＋显式规则→真实本地检索→实际读取/接受原文→两个政策问题及独立调查/诚实partial→部分答案新input→全部继承复核→当前来源核验后的adopt/rejected理由→有界Reviewer→新版方案与历史JSON/Markdown。保留零WorkItem配置分支，不以这个故事替代23场景。
3. 逐子场景核实ENG-01—23，覆盖连续输入/并发、旧结果/旧失败/旧Reviewer、持久pending、接受/发布故障、缺原文、UNKNOWN、预算、暂停取消、规则失效、candidate/索引失败与权限/版本/状态隔离。复用已有测试，避免照抄实现或23套新流程；只修整合实际暴露的必要缺口，不预定新迁移或新依赖。
4. A+B的有界准备、排队、取消/关闭、**实际物理线程/调用收尾**、HTTP连接复用、逐次guard与累计预算必须有本轮相关证据落点，不能仅断言数据库状态。使用既有受控阻塞、取消/释放及窄loopback合同，不重做A/B选型或扩大物理并发。
5. candidate不是答案、规则或已读证据；当前原文接受才可引用，采用/拒绝有理由。无答案仍可能返回不相关候选，不能自动adopt/有答案/ready。模型/Reviewer替身仅证明工程组合，真本地embedding只证明固定范围检索。不得修改冻结Dev/P0/oracle/Holdout或检索策略制造通过；策略变化必须先提供当前缺口证据和范围判断。
6. 历史报告/Impact/replay、新planning的类型隔离、迁移/兼容构建保全与回退在适用范围回归；不退休旧API、不删旧实现。API key不冒充多用户身份。

覆盖矩阵：外部根/ENG_COVERAGE.md；必须持续记录每个适用子场景的本轮输入身份、状态前后、call/instance/接受/发布/事件、日志/exit、运行边界与剩余NOT_RUN。不得直接把历史S3 PASS抄作本轮PASS。

## 验证与交付顺序

先确认baseline与本任务冻结、新Sol独占写入，再做相关整合/并发/恢复/故障及必要真CPU链路；红灯留原日志，按实际缺口最小修复。主协调安排本轮独立Sol quality_guard，闭合实质问题后，先Ruff两项，再唯一最终pytest -v；只有失败或新变动/未决风险才复验。保持四项SPECFLOW_LLM配置隔离、HTTP阻断、UV_NO_SYNC与已批准optional依赖，不设深basetemp。每次等待≤60s；长测自然断点约1—2分钟轻量回报，不重复启动在途测试。

交付S4工程报告、CURRENT/调度/恢复、23场景实际证据清单、相对S4 baseline差异、命令/原始日志/exit/时间、代码与审查版本一致性及真实限制。所有命令显式在唯一checkout；不以S3最终结果代替S4门禁。

## 禁止范围

不建Goal/worktree，不提交推送/部署，不自行扩派；无真实远程Provider/付费API，不读打印密钥，不触旧真实F01试次/账本，不外发源码资料。复用本机固定模型，不重复下载、改全局Python或安装Torch/ST/框架整包。无P3业务语义/ROI、多人化实施、旧系统退役、新调度/存储平台或无关功能。已有S4开工授权不因换Sol重复询问用户。
