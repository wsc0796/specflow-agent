# 规划助手离线实施与交付验收

2026-12-03。原程序基线为 `0751a9d3bfaa8ad65668fea470342430100a03f4`。本批以开发者从正式 API 取得的方案评分，保留此前错误的草稿、回执、未通过的试次和各自分母。业务试验使用固定 Git 源码、SQLite、受控模型适配器和受信本地命令。下文的实验数字各自对应原始试次。正式冻结后的候选树、全量测试与独立验收使用另行归档的同树结果。

## 来源错配与正式方案

独立评分器 `specflow.evaluation.experience_body_v2` 接收当前需求、被拒经验和候选正文。固定四题中旧版命中 2/4，新版命中 4/4。无正式输出、删必需步骤、混合拒用与执行、合格稿四个交付控制另计 4/4。原评分器和原题的 SHA256 `0070fd591bff365647b663940a5a7ccb839c96568f1864576f2d0c60cb617586` 均保留。新评分只覆盖已定义的动作与授权形式。

`planning.workflow.grounded_candidate` 在接受候选前通过 `Knowledge.plan_sources_in_tx` 核对本次读出的经验、来源版本、采用、审批以及当前请求或有效答复。可分离的无依据动作从新候选移除，混合且不可安全分离的动作走有界反馈。正式发布再次核对来源依据和候选哈希。历史原文继续按原版本读取。

Q16 两臂来自同一输入和同一原始草稿。正常臂新增采用 1，错配臂为 0。错配的新 `complete` 保留 `settings.ts` 的管理员要求和 `readme.md` 的配置权限说明。原先在推荐、步骤、任务标题、任务验收中的改按钮指令均已移除。复核回执、新候选和正式读回的正文相符。另测显式新授权、撤回、同值不同对象、纯拒用、混合表述及部分交付。三个需求版本的独立回归覆盖“禁止→授权→撤回”。

跨仓使用受控适配器。Click 8.1.8 的首次评分器预期读到第 50 行，实际文件在第 48 行结束，首次失败留档；在同一终稿上按有效 Git 字节复核，没有重跑产品。另在 python-slugify v8.0.4 固定提交 `f85f9488520148d5f6899b5639199882b605e30a` 预登记当地事实，两臂首次业务运行通过。以上结果限定于相应用例。独立从实际终态评分的做法可对照 [τ-bench 固定源码](https://github.com/sierra-research/tau-bench/blob/718ffa107a2b26a578851ccb7a5403b02c27f98e/tau_bench/envs/base.py#L115)，有界错误反馈可对照 [Pydantic AI v1.0.0](https://github.com/pydantic/pydantic-ai/blob/v1.0.0/pydantic_ai_slim/pydantic_ai/_output.py#L130)。

## 验收正文与可信执行

公开 `validate_plan_execution` 保留方法级合同。新交付检查使用宿主读取的固定源码、独立的 Tiny Tasks 契约和包内可信子进程。候选和发布绑定需求、Git 提交、目录指纹、规则、检查点、方案摘要和执行回执。慢 I/O 在写事务外。首次冲突结果也保存到原调用；后续候选须用自己的回执。

原先四类各一对、共 8 例的输入未改；旧方法级结果为 7/8，新契约为 8/8。没有独立场景绑定的笼统引用不能标为验证通过。真实 API 覆盖先拒绝“CLI 必须抛 ValueError”的错误正文，再根据退出码 2 与 stderr 纠正，同一请求最终交付可读的 JSON 及 Markdown。未实现的业务与未能识别的声明单独记录。

## 关键验收条件与澄清

关键验收条件未知时，业务验收要求 `/plan` 只交付已经核实且可以独立开展的工作。未知动作及依赖该条件的步骤留到澄清，读回应能找到可回答的问题。全部工作都依赖该条件时，只进入澄清。答复产生新输入后，重新取得候选、Reviewer 回执与发布依据。

已知冲突仍由原纠正流程处理。明确待实施的工作保留对应状态。旧 Reviewer 必须能对首稿表达修订或拒绝，当前候选还需通过独立的发布检查。组合快照中的已知正确输出与旧 partial 的来源过滤分别覆盖它们当时的输入，关键未知分流通过专门的 API 用例验收。

## 运行时与窗口

- 恢复配对共用同一原输入、Git、预算、SQLite 提交故障及独立终态判据。计入中断前公共成本后，完整重跑和恢复分别派发 8／5 次模型调用、4／2 次工具调用。恢复没有重派已记录的摘要。输入正文的本地代理计数为 73,965／46,725，观察单位是这一对离线任务。
- 真实 TCP 前端在收到 202 后断连，后台同输入仍交付。显式取消排队任务后物理调用为零；运行中取消在物理结束前仍占额。上游延迟后断开，同一未知结果未被盲重试。每臂 16 个作业中 12 个取消、4 个交付，实际均有 16 个 HTTP 请求。新建客户端和复用连接分别接入 16／1 条 TCP。关闭后活动工作与连接都为零；记录了进程 RSS 和句柄变化，本试验没有证明整进程内存收益。
- `sqlite_io_lanes: true` 显式启用普通离线 S3 规划配置的检索 1 槽、模型 1 槽。单任务顺序、预算、调用身份、物理结束与旧 owner 栅栏继续生效。SQLite 用独立检索租约保存物理所有权；旧配置与 MySQL 仍使用原单槽合同。两个独立 Worker 任务分别阻塞实际检索／模型入口，检验另一类是否前进。包含排队、取消、重开与旧配置混合用例。[AnyIO 4.14.1 物理线程语义](https://github.com/agronholm/anyio/blob/4.14.1/src/anyio/to_thread.py#L23) · [Prefect 3.4.17 条件占额实现](https://github.com/PrefectHQ/prefect/blob/3.4.17/src/prefect/server/models/concurrency_limits_v2.py)
- `token_budget` 为显式配置，绑定实际 Qwen2.5-Coder-0.5B-Instruct 分词器工件、版本、ChatML 模板与输出预留。选择、摘要和最终请求按同一计数边界核对。静止边界版六格使用 32,768 窗口、2,048 输出预留；各组都完成 15 个分析回合、1 次复核和 3 次提炼，摘要按策略发生。短档三组都可发送，C 对 A／B 的封装输入变化分别为 +1.30%／−0.28%。中档完整观察 A、旧字符 B 的部分请求超窗，C 全部可发送；C 相对 A／B 的回放输入差分别为 −23.70%／−4.03%，不能折算成同质量实付节省。前一版评测驱动在提炼未完成时关闭，短档 C/B 的 +0.21% 和中档的不等工作量结果单列为旧试次；16k 压力探针也单列。历史 −20.14%／+1.18% 仅属于旧字符策略与旧分母。[模型固定工件](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct/tree/ea3f2471cf1b1f0db85067f1ef93848e38e88c25) · [Tokenizers v0.22.2 源码](https://github.com/huggingface/tokenizers/blob/v0.22.2/bindings/python/src/tokenizer.rs#L607)

## 针对性复验

在项目测试环境中运行以下入口。Tokenizer 集成测试需将 `SPECFLOW_TOKENIZER_DIR` 指向与代码指纹相符的官方本地工件。模型权重与推理均不在计数路径中。

```powershell
uv run pytest -q tests/test_experience_body_v2.py tests/planning/test_experience_source_control.py
uv run pytest -q tests/planning/test_plan_action_sources.py tests/planning/test_plan_source_targets.py tests/planning/test_plan_source_requirement_history.py
uv run pytest -q tests/test_plan_execution_delivery.py tests/test_plan_execution_delivery_api.py tests/planning/test_grounded_cli_publication.py
uv run pytest -q tests/planning/test_cli_acceptance_clarification.py
uv run pytest -q tests/planning/test_reviewer_grounding.py::test_actual_worker_wire_new_and_explicit_old_profiles tests/planning/test_live_guard.py::test_real_worker_live_contract_with_controlled_transport
uv run pytest -q tests/planning/test_runtime_evaluation.py::test_real_subprocess_score_binding_rejects_wrong_identity_and_hash tests/planning/test_runtime_evaluation.py::test_forced_stop_owns_actual_api_process_and_no_provider_dispatch
uv run pytest -q tests/planning/test_paired_summary_recovery.py tests/planning/test_sqlite_lanes.py
uv run pytest -q tests/planning/test_client_disconnect_and_queue.py tests/planning/test_transport_cancellation.py tests/planning/test_planning_token_budget_profile.py
```

综合用例实际经过源码调查、澄清回答、来源纠正、CLI 错误反馈与正式发布，终稿的依据能定位到 `tasks.py` 实现和 `cli.py` 调用方。恢复、SQLite 双槽、取消与 Token 指标分别按各自的实验单位记录。回退时先结束已入场的物理工作，再停用相应 opt-in 配置；保留预算、租约、历史计划及新旧执行回执。
