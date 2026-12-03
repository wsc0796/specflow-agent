# CR02 P2 S1 配置方案工程报告

日期：2026-11-08（Asia/Shanghai）。唯一 checkout：`C:/Users/50469/specflow-h04-f03-20261023`；开工/交付 HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`，分支 `codex/h04-f03-offline-verification`。状态：S1离线工程实现与最终门禁通过，交主架构集中验收；没有提交或推送。

依据：[冻结任务](../tasks/CR02-P2-S1-CONFIG-PLAN.md)。用户已授权离线实施，明确禁止真实 Provider、提交和推送；本轮遵守。既有 WIP 已保全，历史 1994 项通过及 F01-03 失败均未改写。

## 实际交付

普通需求通过 `/api/v1/planning-requests` 受理，不需要 API target/finding。输入固定项目、完整 Git 提交、只读目录、S1 协议和离线 profile。幂等键重放返回原结果，同键异内容冲突；S2/S3 写操作返回明确不可用。

新增 `src/specflow/planning/`，包含严格协议、完整 Git 目录/分页字面搜索/按需读取、不可变上下文、受理和同输入恢复服务、事务内接受、候选绑定发布、后台 runner、查询与 Markdown。使用原有 jobs/calls/steps/actions/events/预算/物理槽位，不引入第二套账本或依赖。app_factory 继续为单一装配入口，Worker 按明确工作类型分派；旧资源路由和列表隔离 planning。

三个运行接点已落地：

- `load_execution_context` 在领取的短事务内返回 frozen dataclass；只有有限身份、profile JSON 和依据引用，没有来源正文、数据库连接或容器。加载失败回滚领取和时间预留。
- `accept_result_in_tx` 由调用方持唯一事务，将接受标识、call/action/step、业务增量、checkpoint、指针与事件同时写入。原始响应另存为 `response_recorded`，不等于业务已接受；提交前中断可以按原 call 采用，提交后不重复生效。工具意图与工具结果各有独立接受身份。
- `publish_plan_in_tx` 从已保存候选和复核读取内容，绑定 input、候选 hash、规则版本、candidate basis；与 current plan、发布 checkpoint、事件及结束/时间结算原子提交。同发布身份重放不增版，不同内容冲突。

完整方案必须具备设置入口、权限前提、操作步骤、Web/API 边界、文档对象权限边界（`document_permissions_boundary`）和方案级验收；WorkItem 可为空，引用必须来自实际接受的工具结果，执行验证固定 `NOT_RUN`。内部 Reviewer 同样经过原模型调用/费用账本，最多一次修订及再复核；拒绝、非法绑定或预算不足不能发布 complete。修订计数独立于候选指针，补读不能重置上限。

## 完整固定来源与实际链路

公开仓库为 [paperless-ngx](https://github.com/paperless-ngx/paperless-ngx)，固定 SHA `fc29f3511f427e365a7d6fe19b232c13445b9343`。通过 `git init --bare` 和对该 SHA 的 `fetch --no-tags --depth=1` 获取完整提交树，1564 个路径。bare 仓库保存在产物根的 `sources/paperless.git`，没有 checkout、安装或执行 Paperless/其脚本，没有从 P0 的 18 份精选证据或评分答案驱动定位。

目录记录所有路径和不可读原因，稳定 source_id 来自 snapshot/path。首次正文读取校验固定 blob/大小/UTF-8，按需保存完整正文到既有 source_blobs；只有实际接受结果才能成为方案引用。孤立缓存不算已读。已缓存正文在 Git 暂不可用时仍能恢复并校验。

完整 Paperless 的真实 API→受理→后台 Worker→目录/搜索/TS 正文→持久接受→Reviewer→发布→JSON/Markdown 已用受控替身运行。最终配置内容证据为 **`paperless-config-chain-03/`**：输入逐字使用冻结 `agent-inputs/CONFIG_CONTROL_REQUEST.md`，仅一个已有用户手工设置 Web 新建标签/文档类型的默认查看/编辑组，不增加自动初始化、REST 强制或文档 ACL 变化。源码路径/行范围脚本化，来自完整 Git 静态检查，不是模型自主定位；未使用 18 份 oracle。

该链路实际接受10个工具结果、12次受控模型调用，发布 checkpoint sequence=23，零 WorkItem。操作说明明确 `/settings` → `Permissions` → `Default Permissions` → View/Edit Groups，Change UISettings 与 View Group 前提，保留 owner、已有对象/文档 ACL，及两个创建对话框的验证步骤。保存 input、受理响应、status、完整目录、调用、模型投影、事件、plan JSON/Markdown 和 SQLite。`paperless-chain-01/02` 是之前泛化输入的工程历史，保留用于追溯，不作为冻结 PLX-CONFIG-01 的可交接内容证据。

## 验证证据

产物根：`C:/Users/50469/Documents/Codex/2026-11-08/specflow-s1-implementation/`。

| 检查 | 实际结果 | 原始日志 |
|---|---|---|
| 首批 API/Worker 集成 | 8 passed，1 warning，23.99s，exit 0 | `logs/planning-first.log` |
| 扩展故障与受影响回归 | 50 passed，1 warning，118.18s，exit 0 | `logs/planning-recovery-02.log` |
| v7→v8 迁移/失败回滚/旧历史 | 2 passed，1 warning，4.64s，exit 0 | `logs/planning-migration.log` |
| S1 扩展定向 | 23 passed，1 warning，52.77s，exit 0 | `logs/planning-final-focused.log` |
| 独立复核问题回归及迁移 | 27 passed，1 warning，67.30s，exit 0 | `logs/planning-quality-fixes.log` |
| 冻结 PLX 配置模板完整链 | completed，1564 路径，固定 SHA，12模型/10工具，exit 0 | `logs/paperless-config-chain-03.log` |
| 首轮全库 | 2 failed、2019 passed、3 skipped、3 warnings，1348.14s，exit 1 | `logs/full-pytest-final.log` |
| 清除子进程配置后原2用例复现 | 2 passed，0.49s，exit 0 | `logs/legacy-provider-env-isolation.log` |
| 最小测试隔离后两个CLI文件 | 31 passed，2.67s，exit 0 | `logs/legacy-cli-corrected.log` |
| 首轮 Ruff check / format | 均 exit 0；337 files already formatted | `logs/ruff-check-final.log`、`logs/ruff-format-final.log` |
| 修正后最终全库 | **2021 passed、3 skipped、3 warnings，852.49s，exit 0**；进程墙钟870.900215s | `logs/full-pytest-corrected.log`、`corrected-gates.json` |
| 修正后最终 Ruff check / format | **均 exit 0**；337 files already formatted | `logs/ruff-check-corrected.log`、`logs/ruff-format-corrected.log` |
| 独立 quality_guard | 首轮PARTIAL；三项修复与PLX内容合同定点通过；最终日志及两CLI隔离最小diff核对通过，无剩余本轮实质问题 | 主架构 `/root/s1_quality_guard` 调度记录 |

初轮恢复测试有 3 个失败：测试以未规范化、缺默认 cursor 的 delta 重放已接受动作，不能匹配原接受身份；已改为使用同一严格协议规范化，未削弱生产断言。原失败保存在 `logs/planning-recovery-01.log`。

已验证接受提交前/后中断、已知原文复用、原 call 不变、累计预算不清零、UNKNOWN 不当作未执行、旧物理线程未收尾时不领取、发布事务故障无半份交付、发布/接受幂等及冲突、claim loader 回滚、Reviewer 拒绝和上限、非法引用、正文缓存不等于接受、分页与认证。独立复核后增加三类实际回归：analysis/Reviewer 的 UNKNOWN 在物理槽位释放后同输入 resume 仍不能新增调用/预算；单文件21匹配后游标前进并显式列出未搜余段；不兼容 checkpoint 领取回滚后独立失败事务记因，后续合法作业继续。

迁移 v8 仅追加 planning 表，旧 1—7 checksum 保持，失败回滚 DDL，升级前一致备份保存。未修改的旧二进制明确拒绝 v8 活动库；兼容构建的 `planning_read_only=True` 拒绝业务写入/派发并保留查询与原调用维护，不用旧备份覆盖已有新数据。

quality_guard实际只读复核确认：冻结PLX输入逐字一致，8个方案引用均来自已接受工具结果；最终SQLite中22 calls、22 acceptances、1 plan、1次发布，JSON与持久方案一致，checkpoint23绑定一致。其定点结论与最终全库证据分别记录，不用模型审查代替测试。

首轮全库的两个失败来自旧 CLI“缺配置”用例继承宿主环境，实际退出4/3而非预期2。只检查到 BASE_URL/API_KEY/MODEL 存在、TIMEOUT 不存在，未读取或打印任何值；移除子进程四项配置后原2用例通过。`tests/conftest.py` 的 autouse fixture 已阻断 httpx 同步/异步标准HTTP传输，两用例均进程内调用，首次旧CLI配置分支可能构造真实adapter，但实际HTTP传输被离线fixture拦截。S1全程使用显式替身。随后按主架构授权仅在这两个用例增加 `monkeypatch.delenv`，保留原退出码与“没有执行代理”断言，未改生产CLI/LLM；两个CLI文件31项通过。

本轮28文件清单保存在 `changed-files.json`；`this-round.diff` 相对首写前文件副本生成，排除既有WIP。恢复入口为 `ENGINEERING_RECOVERY.md`。首轮门禁20255结果完整保留于 `final-gates.json`，不把2019+2拼接称为全库通过。因明确失败及必要测试隔离修复，修正后门禁48179于19:11:40+08:00启动，脚本 `run-corrected-gates.ps1` 先清除子进程配置，再顺序执行相同三命令；19:26:13+08:00全部退出0，结果 `corrected-gates.json`。两门禁会话均已结束，无本轮遗留测试；不再另起全库。

## 范围与未验证部分

本轮只交付 S1。ENG-01/02/10/11/13/21/22 的 S1 路径，以及 ENG-14/15/19/20 的配置、同输入恢复和必要保全子场景有上述工程证据；不能把 S2 的输入竞争/部分答案/暂停取消、S3 的正式规则/本地文档/跨任务记忆标为通过。

S1受控工程链与配置demo的真实 Provider 调用数为0，N01/N02真实模型语义、自主定位和ROI均 `NOT_RUN`；全库旧CLI的构造/传输边界已单独说明。Paperless应用未运行。具体配置模板有真实固定源引用与可交接步骤，用于内容合同/工程链验收，不能代替PLX-CONFIG-01的真实模型业务评分。未知且缺失原文的模型/工具调用保留原身份并显式停止，不以自动重派猜测结果。没有提交、推送、部署、新worktree或真实F01重跑。
