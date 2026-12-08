# CR02-P2-S1-CONFIG-PLAN：离线配置方案纵向闭环

日期：2026-11-08，Asia/Shanghai。状态：用户已授权实施；范围固定于 P1 v0.3 的 S1，不自动进入 S2/S3/P3。

用户原话：“开始 S1 实现，按既定范围离线推进，不调用真实 Provider，不提交推送。按 Astra xhigh 指挥、Sol xhigh 实现和测试的分工执行，完成后集中给我结果。”

## 1. 唯一工作区与依据

- checkout：`C:/Users/50469/specflow-h04-f03-20261023`；分支 `codex/h04-f03-offline-verification`；开工 HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。
- 已有大量 WIP 全部保留；HEAD 不代表完整基线。实施者首次写入前保存拥有文件的基线及 git 状态，最终区分本轮差异。
- [P1 统一入口](C:/Users/50469/Documents/Codex/2026-11-08/specflow-p1-business-state/candidate-v0.2/00_REVIEW.md)、[运行接口 §2.1—2.3](C:/Users/50469/Documents/Codex/2026-11-08/specflow-p1-business-state/candidate-v0.2/02_CHANGE_MAP.md)、[S1 验收 §5.1](C:/Users/50469/Documents/Codex/2026-11-08/specflow-p1-business-state/candidate-v0.2/03_ACCEPTANCE_AND_SEQUENCE.md)。
- [冻结 P0](C:/Users/50469/Documents/Codex/2026-11-08/specflow-p0-paperless/review-v0.2/P0_REVIEW_PACKET_v0.2.md)：不改评分、答案、来源边界或旧失败记录。

## 2. 本轮完成条件

通过真实 API → 服务 → Worker → Git 资料工具 → 接受/checkpoint → 有界复核 → 原子发布 → JSON/Markdown 查询，交付 PLX-CONFIG-01 的配置方案路径。模型/Reviewer 使用可控替身，不以直接插库或直接调用 plans 方法代替集成链路。

1. 普通需求可受理，不强制 API target/finding；具备访问控制、来源/profile 固定、幂等响应与作业状态。
2. 完整固定 Git 树可列举/搜索/按需读取，包含 TS；不可读/超限项、搜索覆盖与截断明确，实际引用来自已接受结果。不能把精选的 18 份证据预装为 Agent 的定位结果。
3. 有效观察与最小 checkpoint 同事务接受；同输入中断可接续，已接受结果不重复生效；原 call、物理槽位、累计预算和 UNKNOWN 语义保留。
4. 交付设置入口、权限前提、操作步骤、Web/API 与文档边界、方案级验收；允许 WorkItem 为空。
5. 首批完整方案经过有界内部复核，最多一次修订和再复核；非法引用/拒绝/预算不足不能静默放行。复核绑定当前候选，发布动作幂等。
6. plan、current 指针、checkpoint、事件原子提交，故障无半份正式交付；JSON/Markdown 读同一版本。
7. 必要工作类型隔离、旧历史读取、追加迁移与兼容构建的数据保全退路成立；不把旧系统正式退役当作本轮前提。

工程契约用本地固定 Git 夹具进行故障与边界验证；固定完整 Paperless 提交为 `fc29f3511f427e365a7d6fe19b232c13445b9343`，当前完整仓库尚未准备，执行阶段需落实该数据条件并如实记录所用输入。不得将小夹具/18份副本称为完整 Paperless 试次。任何固定材料准备不授权安装/运行 Paperless、目标仓库脚本或真实模型。真实模型自主定位、N01/N02语义质量与ROI保持 NOT_RUN。

## 3. 运行层必须落实的接点

- `load_execution_context`：类型化、不可变、有限运行上下文；不塞 ReviewService/容器，不沿用旧 claim 的全量正文预载。保留领取、fence、预留与物理槽位原语义。
- `accept_result_in_tx`：调用方唯一事务持有者；接受标识、业务增量、checkpoint、指针、事件及去重一起提交。不能先调用旧 accept_action 自行 commit 再存 checkpoint。
- `publish_plan_in_tx`：候选/复核/input/规则/basis 绑定检查与发布幂等；原子提交产物及指针。复用底层账本，不复制预算或执行权系统。

## 4. 文件责任与允许范围

Sol 执行者独占源码、测试和工程报告：

- 新增 `src/specflow/planning/` 中 S1 必需协议/服务/状态/资料/runner/上下文/接受/发布/查询模块，沿用现有栈，不要求创建所有候选文件或七张表。
- 必要适配 `src/specflow/contract_review/` 的 store、execution、dynamic_ledger、worker、sources/snapshot_tools、service/profiles/query 等共享接点，以及 `src/specflow/app_factory.py`。只改当前闭环需要的调用链，保留旧 wrapper 与行为。
- 新增/更新 S1 相关测试（优先 `tests/planning/` 与直接受影响的现有回归）；必要的离线 demo 脚本、README 使用说明。
- 工程报告 `docs/reports/CR02-P2-S1-CONFIG-PLAN-2026-11-08.md`、工程 `CR02-CURRENT.md` 与本轮恢复记录；不改 `docs/study/CURRENT.md` 或 AGENTS。
- 产物目录 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-s1-implementation/`：基线、实际命令/退出码、测试日志、集成输入输出与恢复记录。

Astra 架构方只写本任务规格、架构调度和验收意见，不与执行者同时修改工程文件；必要的范围调整须先与本规格对齐。审查代理只读，不改文件、不跑写入型测试、不自行扩派。

## 5. 排除与授权边界

不实现 S2 的多问题/部分答案/新输入竞争，不实现 S3 的非 Git 资料与长期记忆，不启用委派平台、不安装 OpenViking/Mem0/LangGraph/向量依赖，不正式退休旧 API、不物理删除旧系统。未支持操作明确拒绝，不受理后丢弃。

不调用真实 Provider、不运行旧 F01 pilot 或消耗/重置旧试次、不提交/推送、不部署、不新建 worktree、不读/打印密钥。无需为常规实现细节重复询问用户。没有新建 goal 的请求，不自动创建。

## 6. 验证与交付

按 P1 的 S1 子场景覆盖 ENG-01/02/10/11/13、ENG-14/15 配置相关部分、ENG-19 必要隔离/回退、ENG-20 同输入恢复、ENG-21/22。不将未实现的 S2/S3 子场景标为通过。

先做有意义的定向测试与集成失败复现，修复后通过；最终完成一次 `uv run pytest -v`、`uv run ruff check .`、`uv run ruff format --check .`（均保存原始日志与退出码）。仅在新改动/失败/新风险时重跑必要检查，不重复消耗全库验证。新网络依赖或新增服务不是默认方案。

实际派发 goal_guard（Astra xhigh）核对目标/范围，交付前实际派发 quality_guard（Sol xhigh）只读核对最终差异与证据。命名角色未加载时读取对应 TOML、以 default 兼容职责，不假称已加载。

最终集中报告：本轮实际改动、集成与恢复证据、测试/静态检查、剩余限制和源材料准备状态。离线替身不证明真实模型业务通过；首批完成不等于完整 MVP。保留用户“不提交推送”的明确指令，覆盖仓库旧的自动提交条款。
