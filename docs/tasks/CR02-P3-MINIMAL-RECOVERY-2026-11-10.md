# P3 最小恢复与唯一新真实试次

2026-11-10，Asia/Shanghai。用户明确授权按最小方案直接实施：先修复、离线回放、独立质量复核，再跑 **1 个新真实试次，总上限 CNY 5 / 12 次 Provider 请求**，包含任务、Reviewer、纠错及失败。任一上限到即停止；不提交推送，不运行 Paperless，不执行方案。

主协调 `01a1c39e-5247-7110-b3e6-c353ac769d0d`（Astra/xhigh）；唯一实现、测试、公共文档及运行产物 writer `/root/p3_minimal_executor`（Sol/xhigh）。其他 WIP 保留，无扩派、新 Goal/worktree、依赖、部署。唯一 checkout `C:/Users/50469/specflow-h04-f03-20261023`，branch `codex/h04-f03-offline-verification`，HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。

## 恢复事实与借鉴

旧批次 `P3-20261110-DEEPSEEK-5CNY-2T24R` 已实际 **2 试次、8 HTTP、163937 micro-CNY、UNKNOWN0、0 plan**，试次用尽，原账本、marker、原响应、失败及初评只读保留。旧能力投影和通用 L2 说明属于开工基线，不能声称本轮首创或已真实复测。

旧 attempt01 第4次模型调用请求未就绪 retrieve；attempt02 第4次调用 `directory/L2/path_prefix=src` 被当精确文件读取而拒绝。后者不是已实证越权。既有工具失败在 pending 后直接终止，本轮在接受事务、计动作与写 pending **之前**识别窄错误，复用一次纠错，不改变旧 FAILED 意图及 UNKNOWN 的不重派语义。

已在线核对 [PydanticAI Advanced Tool Features](https://pydantic.dev/docs/ai/tools-toolsets/tools-advanced/)：仅借鉴 `args_validator` 前置验证、`ModelRetry` 类型反馈和有限次数、`prepare` 按状态提供工具的机制。映射至现有 service 接受事务、ToolPreflightError、一次纠错和 tool_availability；不安装 PydanticAI，不复制其超时重试，不引入 LangChain 或新循环。

## 允许改动及验收

- `service.py`：S3 在相同事务核对当前来源/权限/版本，只对未 ready 的 retrieve、未显式配置 encoder 的 build_index，以及固定授权目录误作 L2 精确文件，产生带字段、原因与通用替代工具的类型反馈。未知路径及越权终止。新建 live 请求 grant 与 profile 明确一致，历史 frozen input/grant不改写。
- `workflow.py`：新错误限类型和 code allowlist；保留现有合法格式、引用及业务状态纠错。预算（含 BUDGET_EXHAUSTED）、权限、UNKNOWN、取消、期限、fence和基础设施错误停止。只读投影剩余模型/工具预算；这不是阶段硬预留。
- `model_protocol.py`：仅通用短行段调查/有限纠错/剩余预算说明，无本例路径、oracle、评分表或答案。旧 profile canonical/hash 不变。
- `live_guard.py`、`scoring.py`、`run_paperless_trial.py`：保留旧固定授权解析，新增唯一新批次 `P3-20261110-DEEPSEEK-MINIMAL-5CNY-1T12R` / `PLX-CONFIG-01-minimal-01`，绑定绝对账本 `C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-minimal-recovery/batch-budget.sqlite` 及单向 marker；新授权初始化明确链接旧历史，不允许任意批次、路径或身份换名重置。
- 新测试、本文、对应报告、`CR02-CURRENT.md`、`CR02-ARCHITECT-CONTROL-2026-11-06.md` 及外部恢复证据由同一 writer 维护。窄 baseline 在外部 `baseline/MANIFEST.json`，不反复全仓 hash。

离线验收须实际执行旧失败动作的回放、合法精确文件读取、再次错误停止、未知/越界拒绝、预算/UNKNOWN/取消/过期零新增派发、旧 profile/hash/恢复/账本评分、新 1T12R 边界及 prepare 零派发，并证明 complete → 同候选 Reviewer accept → 正式发布。MockTransport 合同通过不代表业务语义通过。

## 真实派发门槛

主协调转达本轮独立 Sol quality_guard 通过后才可派发；授权已存在，无需再询问用户。派发前实时核官方价格、用实际时钟冻结短窗口，单试次 profile 为 model12/tool20/300秒、model timeout45秒、context120000字符、maxout8000，不扩容。Task/Reviewer 同 profile；`deepseek-v4-flash`、`https://api.deepseek.com`、json_object、thinking enabled/high。

每次 HTTP 前身份校验和持久预占 2161152 micro-CNY，返回后依 usage/cache 和官方费率结算；禁 HTTP 自动重试、redirect、trustenv，UNKNOWN 保责并停止。仅运行时使用 `DEEPSEEK_API_KEY`，不读取或打印凭据值、不入 argv/log/archive、不读 .env/auth，无 fallback 或 hello 探针。prepare 仍为零派发。

固定裸库 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-s1-implementation/sources/paperless.git`，SHA `fc29f3511f427e365a7d6fe19b232c13445b9343`，完整1564路径；输入 `C:/Users/50469/Documents/Codex/2026-11-08/specflow-p0-paperless/agent-inputs/CONFIG_CONTROL_REQUEST.md`。P0 review-v0.2 manifest/scoring/oracle 仅评审侧，不进入被测模型、工具或检索。

成功必须 complete、同候选 Reviewer accept、正式发布；partial不算完整成功。产物齐全才准备隐去生成来源的独立语义包，主协调另派独立上下文初评 C08/C09/C10/N01/N02 及适用 fatal，用户终审待定。无产物为 UNSCORABLE。不宣称 ROI。

真实试次无论成功失败立即报告 exit/HTTP/成本/物理收尾/产物，禁止第二次。产品稳定后统一冻结，执行一次最终全库及两项全 Ruff；复用离线 HTTP 阻断、移除四 LLM 子环境变量的 launcher、UV_NO_SYNC、已有 optional 依赖和短 tmp，附 durations30/JUnit。源码冻结期间不写代码；所有原始红灯保留。
