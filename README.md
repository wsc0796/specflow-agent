# SpecFlow Agent

## 当前能力与演示入口（2026-11-13）

从[统一能力索引](docs/CAPABILITY-INDEX.md)进入项目。索引区分 legacy 线性 CLI、六角色历史
CLI、CR02 契约审查与 Planning 工作台，逐项给出源码入口、工程验证和真实验证边界。
当前演示围绕 Planning 的两条链：需求调查与方案交付，以及精确批准后的隔离修改、预设检查和 ZIP。
两条链的操作只维护在索引所链接的最新演示指南中。

已保存一次 Tiny Tasks 真实 Provider 的已澄清替代任务正式方案；原任务仍 blocked、未恢复，
业务实施和执行验收为 `NOT_RUN`。内部 Reviewer 的 accept 只表示内部发布步骤完成；
独立业务语义复评为 `FAIL`，缺口是 ACC01 拟验收不够具体，详见索引。真实模型收到 readiness
纠正反馈后的表现仍未验证。
复演默认使用 fresh controlled、独立数据库及独立 Web 输出；旧真实授权已到期，不能沿用。

## 分阶段历史工程记录

以下保留各阶段的原有技术说明、命令与日期检查点。它们用于查实现演进和历史证据；
是否适用于今天的演示、验证范围和授权，均先核对[统一能力索引](docs/CAPABILITY-INDEX.md)。

<a id="s3-组合入口与-s4-工程验证"></a>

## S3 组合入口与 S4 工程验证（2026-11-09 历史）

普通需求继续使用 `/api/v1/planning-requests`。组合知识资料、问题/部分答案、整体复核与候选
记忆时，装配方显式注册 `engine_version="planning-engine.s3"`、
`protocol_version="planning.s2.v1"` 的 test profile，并传入受控任务/Reviewer adapter。
`create_app(..., planning_embedding_directory=Path(...))` 指向事先准备的固定本地模型目录；
程序不会自动下载。现有默认 profile、旧 Report/Impact/replay 入口及 S1/S2 协议保持兼容。

受理正文的 `documents` 可携带获授权的 Markdown/TXT 本地路径与唯一 `document_key`。
Git 和文档原文在输入中固定；磁盘后来变化不会替换已接受的正文。显式 `/refresh` 才产生
新 input。S3 工具包含 `read_document`、`directory`、`build_index` 和三模式 `retrieve`；
API 另提供 `/index-preview`、`/index`、`/directory`、`/retrieval` 及项目级
`/api/v1/projects/{project_id}/project-rules`、`/knowledge` 查询/显式变更接口。
具体字段与边界以认证后的 OpenAPI 为准，所有受理/控制写入仍使用既有幂等键和期望版本。

检索结果保持 `answer_status=not_determined`，不自动采用。候选的 retrieved/projected 与
adopted/rejected 分别留事件；采用必须先接受当前出处原文，拒绝必须给出理由。
候选不成为正式规则，NOT_RUN 不成为成功经验。规则变化使旧 basis 过期，GET 不自动派工，
需显式继续并整体复核。历史版本列表标示 current/historical；单项 JSON/Markdown 返回
同一不可变 plan，结合列表和当前请求状态判断适用性。

checkout 内的组合工程故事复用测试夹具，需 dev 与 retrieval optional 依赖及已准备的固定模型：

```powershell
uv run --offline --no-sync python scripts/planning/demo_s4_offline.py `
  --output <尚不存在的工程产物目录> --model <固定本地模型目录>
```

它保存真实 API、共享 Worker、SQLite、原文接受、重启接续、两批答案、同 SHA 复核与历史
JSON/Markdown 的工程轨迹。任务模型和 Reviewer 为受控替身；业务语义、真实任务质量与 ROI
为 NOT_RUN。`specflow run` CLI 继续提供 legacy/multi-agent 报告流水线，未新增 planning
CLI；上述脚本是 checkout 工程演示入口。S4 当前验证范围见
[冻结任务](docs/tasks/CR02-P2-S4-INTEGRATION.md)。本轮S4冻结P2工程整合已通过独立定点复核与最终三门禁；
完整结果及真实业务未执行边界见[S4工程报告](docs/reports/CR02-P2-S4-INTEGRATION-2026-11-09.md)。

<a id="慢准备准入与http资源ab工程切片"></a>

## 慢准备准入与HTTP资源（2026-11-08 A+B历史切片）

app级慢资料准备默认2执行/4等待/2秒排队，`PreparationLimits`可显式配置；GET、必要控制和
已提交幂等响应使用轻量通道。满额429、未开始排队超时503分开，已开始同步工作不会因调用方
取消而提前释放配额。关闭grace超时只显示draining，物理工作结束后才清理所属资源；不承诺
强杀任意同步线程，也不声称自定义AnyIO limiter是独立物理线程池。

`OpenAIReviewAdapter`复用单个同步HTTPX Client及1连接/1保活/30秒保活Limits；逐次请求仍做
profile/model绑定及guard记账，无隐式POST重试，不传播Set-Cookie。独立使用请显式`close()`或
上下文管理；活动请求期间close返回false/draining，真实返回后自动完成关闭，可`wait_closed()`。
外部注入transport由调用方持有，不被adapter误关。`create_app`默认不接管外部adapter生命周期；
本实例专属adapter可设置`contract_review_adapter_owned=True`，关闭顺序为准备quiesced→Worker
收尾→所属HTTP资源closed→锁/engine。checkout的review_runtime装配默认接管本实例adapter，
共享使用者须显式`adapter_owned=False`并自行收尾。

容量与loopback TCP证据见[A+B工程报告](docs/reports/CR02-RESOURCE-ISOLATION-HTTP-REUSE-2026-11-08.md)，
仅证明受控条件下隔离/复用，不构成生产SLA或提速百分比。S3主线在本切片完成后接回。

<a id="s2-澄清与变更接续离线工程"></a>

## S2 澄清与变更接续（2026-11-08 离线工程历史）

显式注册 `planning-engine.s2` / `planning.s2.v1` 的test profile后，同一planning入口支持
独立问题、部分答案、新需求输入、持久pending及整体复核。S1配置协议和历史查询保持。
`GET /{id}/questions` 不依赖已发布报告；`GET /{id}/progress` 返回phase、问题、待办与复核去向。
`POST /{id}/answers`、`/revisions` 以及 `/pause|cancel|resume|restart` 都携带
`expected_input_id`、`expected_control_version`、`Idempotency-Key`，答案另带问题ID/修订。
已提交的同键响应先重放，过期视图冲突返回当前版本并保留提交文本。

新输入立即使旧current方案失效；后台Worker从持久pending领取最新输入，继续共用原调用、槽位
和累计预算。`GET /{id}/plans` 及 `/plans/{plan_id}?format=json|markdown` 查询不可变历史。
partial明确保留阻塞，有独立调查时不结束作业；complete要求整体复核与关键答案就绪，且经过
有界Reviewer。任务信息ready不代表依赖任务已经执行，`execution_authorized=false`固定。

暂停中可保存输入，取消后拒绝继续变更。restart为明确重做调查，返回新input/restart_id/原input及
原因，保留答案、问题、复核责任和账本历史；它不清空UNKNOWN或费用。纯工程完整故事可运行：

```powershell
uv run python scripts/planning/demo_s2_offline.py --output <尚不存在的工程产物目录>
```

此checkout内演示复用测试驱动/固定Git夹具，需dev依赖；保存真实API/后台Worker的partial、
两批答案、同SHA新需求、历史/当前方案、预算和完整事件。它不是Paperless业务试次，不调用
真实Provider，业务语义与ROI为NOT_RUN。详见[S2工程报告](docs/reports/CR02-P2-S2-CLARIFICATION-REVISION-2026-11-08.md)。

<a id="s1-离线配置方案2026-11-08"></a>

## S1 离线配置方案（2026-11-08 历史）

新增普通需求入口 `/api/v1/planning-requests`：不要求 API target/finding，使用完整固定 Git
目录、分页搜索与按需正文，经 checkpoint、最多一次修订的内部复核后发布方案。
`GET /{id}` 查询作业和累计预算；`GET /{id}/plan?format=json|markdown` 读取同一持久版本，
`GET /{id}/events?after=0&limit=50` 分页读取事件；失败后 `POST /{id}/resume` 仅接续同一输入。
创建和 resume 均需 `Idempotency-Key`，认证与来源允许根沿用现有 ApiSecurity。

装配时显式配置 `planning_profiles={"offline-s1": {"profile_id": "offline-s1"}}`，并传入
`execution_mode="test"` 的受控 adapter。S1 不接真实 Provider；未实现的 answers/revisions/
pause/cancel/restart 等操作明确拒绝。`planning_read_only=True` 为理解 v8 数据的兼容保全模式，
停止业务写入和派发，保留查询与原调用维护；不能用升级前备份覆盖已有新方案的活动库。

完整 Paperless 固定 Git 的配置模板工程演示：

```powershell
uv run python scripts/planning/demo_offline.py --repository <完整固定Git仓库> `
  --commit-sha fc29f3511f427e365a7d6fe19b232c13445b9343 --output <尚不存在的产物目录> `
  --paperless-config --request-file <CONFIG_CONTROL_REQUEST.md>
```

模板动作来自完整源码静态检查，实际经过 API/Worker/工具与引用校验，输出具体 `/settings`
设置、权限前提、Web/API/文档对象权限边界与零代码任务验收。它不证明模型自主定位或 N01/N02
语义质量；没有启动 Paperless 或调用真实 Provider。范围、原始日志及结果见
[S1工程报告](docs/reports/CR02-P2-S1-CONFIG-PLAN-2026-11-08.md)。

<a id="current-main-line-cr02-contract-review"></a>

## CR02 contract review（2026-11-07 历史检查点）

CR02 is a read-only contract-review agent: given an API contract plus documentation,
examples and implementation from one Git snapshot, it gathers evidence with bounded
tools, applies explicitly adopted project rules, asks for a human decision when rules
are ambiguous, and produces a report whose every conclusion cites material it actually read.

Historical status (2026-11-07): the offline engineering gate at that checkpoint passed
1994 tests. The live trial recorded then produced a report but did not meet all business
criteria; its repair had not been rerun against a real model (`NOT_RUN`). This is a dated
checkpoint, not the current Planning validation result. Further CR02 history is tracked
in [CR02-CURRENT](docs/reports/CR02-CURRENT.md).
Project memory here means **structured project-rule memory** (versioned rule publication,
scope matching, frozen adoption, supersede/withdraw, history) — not semantic recall.

Historical CR02 entry points (current navigation is in the [capability index](docs/CAPABILITY-INDEX.md)):

1. [CR02-CURRENT](docs/reports/CR02-CURRENT.md): dated checkpoints and their permission boundaries.
2. [Scope decision](docs/reports/CR02-SPRINT-SCOPE-DECISION.md): retained behavior and deferred work.
3. [Offline F01 case](docs/reports/CR02-OFFLINE-ENGINEERING-CASE-2026-11-06.md): demonstration and evidence.
4. [review_runtime.py](scripts/contract_review/review_runtime.py) →
   [app_factory.py](src/specflow/app_factory.py) → [api.py](src/specflow/contract_review/api.py) →
   [worker.py](src/specflow/contract_review/worker.py): assembly, HTTP boundary and execution.
5. [Task for that checkpoint](docs/tasks/CR02-DECOUPLING-DEV-ENTRY.md) and
   [verification report](docs/reports/CR02-DECOUPLING-DEV-ENTRY-2026-11-07.md).

The historical F01 offline demonstration below needs no credentials. For the current
Planning two-chain demonstration, use the guide linked in the capability index:

```powershell
$demoOutput = Join-Path $env:TEMP ("specflow-cr02-demo-" + [guid]::NewGuid().ToString("N"))
uv run --offline --no-sync python scripts/contract_review/demo_offline_review.py --output $demoOutput
```

The command uses public F01 materials, an explicitly controlled adapter, the
shared application factory and the actual API/Worker/SQLite workflow. It makes
zero model HTTP requests. Its expected result is a `completed_degraded` report
with `insufficient_evidence` findings and a `NOT_RUN` semantic verdict.
Inspect `report.md`, `review-evidence.json`, `diagnosis/diagnosis.md` and
`diagnosis/diagnosis.json` under `$demoOutput`; `run.json` records the execution
result. Choose a new directory outside the checkout for each run. This
checkout-based command requires Git and the F01 fixture commit in local history.

The F01 pilot also uses `scripts/contract_review/review_runtime.py` for application
assembly. Its CLI requires an explicit offset-aware window and one shared SQLite
ledger for the whole sprint. The ledger reserves the trial ceiling before the
local API starts and retains it when usage or shutdown cannot be verified. See
[the budget report](docs/reports/CR02-SPRINT-BUDGET-2026-11-06.md) for setup,
the offline verification evidence, and the historical pricing basis.

The [reproducible F01 case](docs/reports/CR02-OFFLINE-ENGINEERING-CASE-2026-11-06.md)
shows how to run the demo, score its archived evidence independently, and inspect
the budget checks.

For assembly/Provider-boundary changes, start with the focused offline checks:

```powershell
uv run --offline --no-sync pytest -v tests/test_cr02_import_boundary.py tests/contract_review/test_review_runtime.py tests/test_api_security.py tests/test_runs.py tests/test_openai_compatible_provider.py
uv run --offline --no-sync pytest -v tests/contract_review/test_f01_pilot.py tests/contract_review/test_f01_end_to_end.py tests/contract_review/test_lifecycle_and_queue.py tests/contract_review/test_contract_classification.py
```

The final gate remains the whole suite plus Ruff and whitespace checks:

```powershell
uv run --offline --no-sync pytest -v
uv run --offline --no-sync ruff check .
uv run --offline --no-sync ruff format --check .
git diff --check
```

Tests use synthetic credentials and block real Provider HTTP. To reproduce the recorded
isolated run when Provider settings are inherited, unset only `SPECFLOW_LLM_BASE_URL`,
`SPECFLOW_LLM_API_KEY`, `SPECFLOW_LLM_MODEL`, `SPECFLOW_LLM_TIMEOUT_SECONDS` in the test
child process; disable external pytest plugins and bytecode. See the report for exact logs.

This first decoupling batch keeps one application factory/lifespan. CR02 scripts call
`specflow.app_factory.create_app(..., include_run_api=False)` through `review_runtime`;
Project, authentication and existing database migrations remain shared. The default
`specflow.main:app` and `specflow.main.create_app(...)` retain the historical Run API and
startup recovery. Provider configuration no longer imports the old client; explicit public
client imports remain compatible. Historical legacy/six-agent functionality is retained.

Sprint design and plan: `docs/superpowers/specs/2026-11-05-interview-sprint-eval-memory-design.md`,
`docs/superpowers/plans/2026-11-06-cr02-interview-sprint.md`. The sections below describe the
v1.x repository-analysis pipelines, which are frozen as a historical baseline.

## v1.x historical baseline (still supported)

**Historical v1.x release checkpoint: v1.1.1 (unreleased).** Its recorded published release
remains **v1.0.1** at `a4fc16c` (metadata and CI reconciliation following the
merged v1.0.0 portfolio release). The v1.1.1 candidate adds release-truth
verification, a mock-only human-in-the-loop change-review decision slice, and
the T-069 security-boundary remediation.
See [CHANGELOG.md](CHANGELOG.md) and [v1.x resume evidence](docs/resume/current-resume-evidence.md).

A controlled multi-agent repository-analysis system for local Python projects.
It turns a requirement plus read-only repository evidence into structured
analysis, a technical plan, test strategy, risk review and auditable artifacts.
The orchestration is built from scratch without LangGraph or agent frameworks.

### Historical capabilities

- **6-agent fixed topology** with Coordinator-driven deterministic orchestration
- **Parallel specialist execution** — Design, Test Strategy, and Risk Review run concurrently
- **Bounded Revision loop** — max 1 round, business rejection ≠ infrastructure failure
- **Repository evidence pipeline** — read-only tools → evidence → agent prompts → traceable references
- **Structured Agent Handoff** — schema-validated, canonical-JSON-hashed payloads between agents
- **Fail-closed production boundaries** — required-agent failure stops the run; input and output contracts are validated
- **Execution policy** — bounded LLM calls, revisions, wall time, evidence/tool limits, and classified retry behavior
- **Agent-level trace topology** — stage timing, parent/child spans, submission/completion timestamps
- **Dual pipeline** — legacy linear (Analyze→Generate→Review) preserved as A/B baseline
- **Historical M6 execution records** — DeepSeek outputs under the old best-effort
  contract: five of six outputs were not schema-validated. They do not validate
  the current strict contract; see the [dated evidence correction](docs/reports/T-081-evidence-correction.md).
- **Reproducible benchmark** — 12 committed mock cases with a normalized artifact-contract baseline
- **Change-review decision loop** — a reviewer can inspect a bounded completed-Run package and append an unverified `accepted` or `needs_changes` rationale without changing execution state

### Historical CLI quick start

以下保留历史 CLI 用法；真实调用示例不构成新授权。当前受控演示按[统一能力索引](docs/CAPABILITY-INDEX.md)所链接的指南进行。

```powershell
# Legacy linear pipeline (default)
uv run specflow run --repo . --requirement "Add a search endpoint" --output ./out --mock

# Multi-agent pipeline (Live Provider)
$env:SPECFLOW_LLM_BASE_URL = "https://api.deepseek.com"
$env:SPECFLOW_LLM_API_KEY = "<key>"
uv run specflow run --mode multi-agent --provider openai-compatible --model deepseek-v4-flash --repo . --requirement "Add a search endpoint" --output ./out
```

## Portfolio benchmark (mock-only)

Run the committed 12-case fixture suite through the existing multi-agent
pipeline. It produces ignored per-case artifacts plus a normalized, commit-safe
baseline; it proves deterministic artifact and schema contracts, not live model
quality.

```powershell
uv run specflow benchmark `
  --suite benchmarks/cases `
  --repo benchmarks/fixtures/portfolio-python `
  --output artifacts/benchmark-t048 `
  --baseline benchmarks/results/mock-baseline.json
```

Inspect `artifacts/benchmark-t048/benchmark-report.json` for runtime metrics
(including latency) and `benchmarks/results/mock-baseline.json` for the stable
portfolio baseline.

For a credential-free walkthrough, read
`docs/demo/portfolio-release-demo.md`. It distinguishes mock contract evidence
from the separately documented M6 execution records and their schema limits. For an interview
walkthrough, use `docs/demo/specflow-three-minute-talk.md`; the current resume
copy is in `docs/resume/specflow-resume-v0.md`.

<a id="current-milestone"></a>

## Historical v1.x milestone

**M8 independent-review remediation — CLOSED and released to `main` in v1.0.0.** The follow-up T-040
and T-041 work adds RuntimeGuard budget enforcement and strict inter-agent
payload schemas. T-061 adds a separately bounded, mock-only reviewer-decision
record to the Run API. T-062 through T-065 remediate runtime, DLP, HTTP
authentication, response-disclosure, and local observability boundaries. The
current v1.1.1 candidate local baseline is **771 passed, 3 skipped, 3 known
warnings** (verified 2026-08-14); the published tag remains v1.0.1 at
`a4fc16c`.
M8 is local mock acceptance and does not claim a new live-provider run. See `docs/reports/T-040-completion-report.md`,
`docs/reports/T-041-completion-report.md`, and
`docs/roadmap/2026-07-13-portfolio-release-plan.md`.

M6 retains historical execution evidence under its old best-effort contract.
Current validation is offline contract testing; no new live-provider quality or
legacy-versus-multi-agent speed advantage has been established.

M1–M5 milestones (project scanning, technology detection, prompt/context/token
infrastructure, LLM client, trace/fallback, workflow state machine, worker
framework, tool framework, CLI, evaluation) are also complete.
See `docs/records/` for full history.

## T-001 foundation boundary

T-001 included only the FastAPI application package, `GET /health`, pytest, Ruff,
and setup/development-rule documentation. It deliberately excluded persistence,
project APIs, scanning, technology detection, project-context generation, prompts,
LLMs, workers, and workflow logic; later tasks added those capabilities incrementally.

## Prompt Registry

Prompt assets live under `src/specflow/prompt_assets/` and are managed by Git so behavior changes
can be reviewed as ordinary diffs. The current registry supports loading a
prompt by name and version, validating YAML metadata, checking template variables
against declared `required_variables`, rendering with Jinja2 `StrictUndefined`,
and producing a stable `prompt_hash`.

Default prompts load from installed package resources through `importlib.resources`,
independent of the working directory. Source, editable, wheel and sdist installations
use the same assets. `PromptRegistry(custom_root)` explicitly selects a validated
custom directory; a missing/invalid custom root fails without fallback. A target
repository or CWD `prompts/` directory cannot override the defaults.

## Context Builder

The Context Builder combines a sanitized `ProjectContext`, a versioned
`PromptDefinition`, and a user requirement into a deterministic `BuiltContext`.
It tracks sources, carries prompt and project hashes, estimates token count, and
rejects empty or secret-like inputs. It does not scan repositories, call LLMs,
write databases, or modify workflow state.

## Token Budget

The Token Budget Manager accepts a `BuiltContext`, applies a `BudgetPolicy`,
estimates input size deterministically, trims low-priority sections when needed,
records `removed_sections`, and returns a stable `BudgetResult`. It does not
call LLMs, summarize content, use embeddings/RAG, or modify workflow state.

## Runtime Foundation

The runtime foundation now supports provider-neutral LLM requests, deterministic
mock responses, metadata-only trace files, and fallback handling for retry, JSON
repair, and honest degraded baselines. It still does not implement Workers,
Agent Loop, Workflow orchestration, RAG, embeddings, Redis, or LangGraph.

## Workflow State Machine

The Workflow State Machine defines the first M4 boundary. A workflow run starts
in `created` and may move through `analyzing`, `generating`, `reviewing`, and
`completed`, with `failed` available from active states. Illegal transitions and
terminal-state transitions are rejected, while accepted transitions are recorded
in ordered state history.

## Agent Executor

The Agent Executor defines the second M4 boundary. It maps workflow states to
abstract steps, calls fake/stub `StepHandler` implementations, advances the
Workflow State Machine only through legal transitions, records structured
`ExecutionResult` values, and converts handler failures into explicit `failed`
workflow results. Real Workers remain deferred to T-014 and later tasks.

## Worker Framework

The Worker Framework defines the third M4 boundary. It provides `WorkerRole`,
`WorkerContext`, `WorkerResult`, Worker metadata, explicit `WorkerRegistry`
registration, and a `WorkerStepHandler` adapter for the existing Agent Executor.
It now includes `AnalyzeWorker`, the first real business Worker, which produces a
structured `AnalysisOutput` while preserving the Executor/Workflow boundary. It
also includes `GenerateWorker`, which consumes `AnalysisOutput` and produces a
structured `GenerationOutput`. It now includes `ReviewWorker`, which produces a
structured `ReviewOutput` and preserves the rule that `REJECT` is not a runtime
failure.

## Analyze Worker

The Analyze Worker consumes a user requirement and validated `ProjectContext`,
renders the versioned `analyze_requirement` prompt through the Context Builder,
applies token budgeting, calls the provider-neutral LLM abstraction, records a
metadata-only trace, and falls back to an honest degraded analysis when runtime
execution or structured parsing fails. Its output is a stable JSON
`AnalysisOutput` plus `analysis_hash`.

## Generate Worker

The Generate Worker consumes the original user requirement, validated
`ProjectContext`, and prior `AnalysisOutput`. It renders the versioned
`generate_spec` prompt, applies token budgeting, calls the provider-neutral LLM
abstraction, records a metadata-only trace, and falls back to an honest degraded
generation result when runtime execution or structured parsing fails. Its output
is a stable JSON `GenerationOutput` plus `generation_hash`.

## Review Worker

The Review Worker consumes the original user requirement, validated
`ProjectContext`, prior `AnalysisOutput`, and prior `GenerationOutput`. It
renders the versioned `review_generation` prompt, applies token budgeting, calls
the provider-neutral LLM abstraction, records a metadata-only trace, and returns
a stable JSON `ReviewOutput` plus `review_hash`. A business `REJECT` remains a
successful Worker execution and allows the workflow to complete; runtime or
input failures still fail the workflow.

## Tool Framework

The Tool Framework starts M5. It provides `ToolMetadata`, `ToolCall`,
`ToolResult`, `ToolStatus`, a Tool Protocol, explicit `ToolRegistry`, and
`ToolExecutor`. T-018 includes only fake-tool tests and keeps Tool execution
independent of workflow state, retries, and automatic selection.

## Safe Repository Tools

T-019 adds `list_files`, `search_code`, and `read_file` as explicit Tools bound
to one validated repository root. Access rejects absolute paths, traversal,
symlink/reparse-point paths, ignored dependency/cache directories, sensitive
filenames, binary reads, and unbounded output. Search is literal and implemented
in Python without shell or subprocess use. Returned paths are relative and file
content is sanitized. These tools are read-only and cannot modify a repository.

## OpenAI-compatible Provider

T-020 adds a synchronous Provider that implements the existing `LLMClient`
Protocol without a vendor SDK. It reads an HTTP(S) base URL, API key, model, and
timeout from explicit configuration or `SPECFLOW_LLM_*` environment variables,
performs one `/chat/completions` request, and maps the response into the existing
`LLMResponse` and `LLMUsage` models. It does not retry, call fallback, log prompts,
or expose provider error bodies. `MockLLMClient` remains the default test double.

## Repository Evidence Pipeline

T-021 adds a bounded, deterministic evidence collection pipeline that bridges the
Tool Framework with the M4 Agent Workflow. The `EvidenceCollector` extracts
search keywords from the requirement, uses `list_files` / `search_code` /
`read_file` tools to gather real repository evidence, ranks files by match
relevance, and produces a stable `EvidenceBundle` with a deterministic hash.
The serialized evidence is injected into `WorkerContext.project_context` for
consumption by the Analyze/Generate/Review Worker chain. All tool calls are
recorded as sanitized `ToolCallRecord` entries. The pipeline enforces hard
limits on keywords, tool calls, selected files, and total evidence characters.
The multi-agent runner also fails closed with `EVIDENCE_NOT_FOUND` before
Coordinator planning when collection produces zero usable evidence excerpts;
it does not allow deterministic Mock Agents to turn an ungrounded request into
a successful run.

Example process configuration (use your own provider values and never commit the
real key):

```powershell
$env:SPECFLOW_LLM_BASE_URL = "https://provider.example/v1"
$env:SPECFLOW_LLM_API_KEY = "<set-locally>"
$env:SPECFLOW_LLM_MODEL = "provider-model"
$env:SPECFLOW_LLM_TIMEOUT_SECONDS = "60"
```

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)

## Setup and run

```powershell
uv sync --all-groups
$env:SPECFLOW_API_KEY = "<random long ASCII secret>"
uv run uvicorn specflow.main:app --reload
```

The API refuses to start unless `SPECFLOW_API_KEY` is a non-empty ASCII value
and `SPECFLOW_ALLOWED_REPOSITORY_ROOTS` configures at least one repository
root. Without an allowlist every `repository_path` is rejected (fail-closed),
so a missing variable can never silently allow an arbitrary path.
Uvicorn binds to `127.0.0.1` by default; use a reverse proxy and the additional
deployment controls below before exposing it beyond localhost.

Open `http://127.0.0.1:8000/health`. Expected response:

```json
{"status":"ok"}
```

Documentation and OpenAPI routes require the same API key as business routes.

## Run API (mock-only, single process)

The minimal Run API executes the existing controlled multi-agent workflow for a
previously registered local project. It accepts neither arbitrary repository
paths nor output paths, runs only the deterministic mock provider, and stores
the lifecycle in SQLite. It is a portfolio-service slice, not a production job
queue or live-provider endpoint.

```powershell
# First create a registered project, then retain its returned `id`.
$headers = @{"X-API-Key"=$env:SPECFLOW_API_KEY}
$project = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/projects `
  -Headers $headers `
  -ContentType 'application/json' `
  -Body '{"name":"Example API","repository_path":"C:\\projects\\example-api"}'

$run = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/runs `
  -Headers $headers `
  -ContentType 'application/json' `
  -Body (@{project_id=$project.id;requirement="Add a search endpoint"} | ConvertTo-Json)

Invoke-RestMethod -Headers $headers -Uri "http://127.0.0.1:8000/api/v1/runs/$($run.id)"
Invoke-RestMethod -Headers $headers -Uri "http://127.0.0.1:8000/api/v1/runs/$($run.id)/artifacts"
Invoke-RestMethod -Headers $headers -Uri "http://127.0.0.1:8000/api/v1/runs/$($run.id)/review-package"

Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/runs/$($run.id)/review-decisions" `
  -Headers $headers `
  -ContentType 'application/json' `
  -Body '{"decision":"accepted","reviewer_label":"Engineering lead","rationale":"Proceed with implementation after human review."}'
```

Run artifacts are written beneath ignored `data/runs/`. The API returns only a
bounded list of relative filenames: it does not expose an absolute filesystem
path or arbitrary artifact contents. A completed or completed-degraded Run may
also expose a bounded review package and append-only reviewer decisions.
`reviewer_label` is unverified display metadata, not an authenticated identity;
this single-process/mock-only slice has no user accounts, queue, async
execution, or repository write capability. API-key authentication is required;
the repository-root allowlist is required and the reviewer-label allowlist can
also be configured through environment variables (see below).

Run creation is synchronous: the request blocks until the deterministic mock
workflow finishes, with no hard timeout enforced in-process. Put the API behind
a reverse-proxy request timeout (for example 360s) so a stalled worker cannot
hold a connection open indefinitely.

To register a project record (this does not scan or validate the path yet):

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/projects `
  -Headers @{"X-API-Key"=$env:SPECFLOW_API_KEY} `
  -ContentType 'application/json' `
  -Body '{"name":"Example API","repository_path":"C:\\projects\\example-api"}'
```

Project responses expose `repository_alias` for display and never return the
local `repository_path`; the submitted path remains an internal execution
boundary subject to the configured allowlist.

## Security boundaries

The service requires an API key and is designed for a single-user,
localhost-only deployment. The following controls are configured through
environment variables:

| Variable | Effect |
| --- | --- |
| `SPECFLOW_API_KEY` | Required non-empty ASCII credential. Every route except `/health`, including `/docs`, `/redoc`, and `/openapi.json`, must present it via `X-API-Key` or `Authorization: Bearer`. |
| `SPECFLOW_ALLOWED_REPOSITORY_ROOTS` | Required in API mode. Semicolon-separated roots; `repository_path` must resolve inside one of them. The API refuses to start without at least one root, and every `repository_path` is rejected when the allowlist is missing. |
| `SPECFLOW_REVIEWER_LABELS` | Comma-separated approved labels; review decisions must use one of them. |
| `SPECFLOW_MAX_RUNS_PER_MINUTE` | Run-creation burst cap (default `30`). |
| `SPECFLOW_MAX_CONCURRENT_RUNS` | Maximum simultaneous runs (default `1`). |

Runtime quota defaults are defined in `specflow.api_security`; regression tests
keep this table and `.env.example` aligned with those runtime constants.

Example for a LAN-exposed deployment:

```powershell
$env:SPECFLOW_API_KEY = "<random long secret>"
$env:SPECFLOW_ALLOWED_REPOSITORY_ROOTS = "D:\repos;D:\work\sandbox"
$env:SPECFLOW_REVIEWER_LABELS = "engineering-lead"
uv run uvicorn specflow.main:app --host 0.0.0.0
```

Repository evidence is treated as untrusted data: files are only read through
bounded, read-only tools; sensitive paths (`.env`, `.aws/`, `.ssh/`, `.kube/`,
`.docker/`, `credentials`, `kubeconfig`, key/PEM files, ...) are excluded, and
matched lines pass through a DLP redaction pass covering provider-specific
tokens, AWS/GitHub/GitLab/Slack/Google/Azure credentials, PEM blocks, DSNs with
embedded passwords, and sensitive-variable assignments — plus a final scan
in both pipelines before evidence is sent to a live provider or persisted to
`sources.json`. Agent output values pass through the same final DLP ruleset
before multi-agent handoffs and artifact persistence.

Even with all controls enabled, this is a single-process service: for a
multi-user or public deployment add a reverse proxy, per-user ownership and
authorization, a shared rate limiter, and a job queue instead of synchronous
in-request execution.

## Verification

Use three levels of feedback in the current delivery batch:

- **Development fast check:** run the new or failed node, directly affected
  call-chain tests, and public existing consumers of the changed contract. For example, changes to
  `protocol_feedback` must include the existing S4 format-correction tests.
- **Package check:** run the affected call-chain modules and their source,
  permission, persistence, lifecycle, and compatibility boundaries.
- **Formal delivery:** adjacent changes for the same delivery goal first pass
  their necessary targeted checks, then form one frozen stable batch for the
  complete suite and both Ruff checks below. Do not repeat a full run after each
  small internal step. Fast and package checks do not replace this gate.

Prefer native pytest file/node selection and argument files. Parameterized node
instances can be checked with `--collect-only -q`; keep the same assertions,
parameters, and physical timeouts. This batch's example lists and measured
results are recorded in
`C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-test-feedback-speed/entrypoints/`.
For example, from this checkout:

```powershell
uv run --no-sync pytest -q "@C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-test-feedback-speed/entrypoints/dev-fast.txt"
uv run --no-sync pytest -q "@C:/Users/50469/Documents/Codex/2026-11-10/specflow-p3-test-feedback-speed/entrypoints/package-related.txt"
```

Each development check should use a list selected for its actual change; these
example lists are not an automatic test selector. A failed formal gate is kept
as evidence. After repairing its failed and affected tests, decide whether a
new full run is needed from the change risk and unresolved concerns; if it is not
rerun, state exactly which snapshot the completed full run covered and do not
describe the final version as fully green. Documentation, archival, and other
no-code updates on the same verified product snapshot do not mechanically
trigger another full run. Report typical development feedback time separately
from the formal full-suite duration.

Preserve real thread, process, and recovery timeouts according to their
engineering meaning; do not replace them with one blanket ten-second limit.
Budget, UNKNOWN liability, cancellation, recovery, permission, and isolation
from an old executor remain required boundaries at every level.

Optimize the elapsed time from starting a reliable change to satisfying its
delivery gate, not just one test or setup phase. Record cycle start/end, stages,
full-run reasons/counts, rework and incidental failures. Without a matched
change-cycle baseline, report the measured test subsets and do not claim a
whole delivery-cycle improvement. Documentation, formatting and closeout are
validated according to their actual behavior impact, not their file extension.
Reuse a previous green gate only when runtime source, tests and pytest
configuration are verifiably the same recorded snapshot; validate changed
command examples separately. Otherwise the final full gate remains pending.

The 2026-11-10 feedback experiment retained these native selection rules. Its
lazy memory-scenario fixture was rejected and restored after both module-order
comparisons regressed. One ordinary two-process comparison on a fixed 91-node
candidate took 79.31 s versus 96.55 s serial; this is one subset observation,
not a full-suite or delivery-cycle speedup. Timing-sensitive process/TCP tests
remain in a separate serial batch. The evidence directory above records exact
groups, resource audit, all results, and unchanged runtime snapshot checks;
parallel execution is not enabled by default.

```powershell
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
```

## Development process

Read `AGENTS.md`, the frozen baseline, and one active task document before making a
change. Each task must have tests, a completion report, and one focused Git commit.
