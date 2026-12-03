# CR02 F01 必读对照材料离线修复

2026-11-07，Asia/Shanghai。按[冻结任务](../tasks/CR02-F01-REQUIRED-EVIDENCE-OFFLINE.md)实施，唯一 checkout 为 `C:/Users/50469/specflow-h04-f03-20261023`，起点 HEAD `d2d5a65226ba661ea152c960e37c4c82552d90d4`。

工程交付已完成：本轮唯一最终全库 **1989 passed、3 skipped、3 warnings，779.74秒，退出0**。31个新增回归实例均通过；Ruff check、format --check 和差异检查通过。实际链路产物和本轮独立差异已保存，交架构窗口验收。真实模型语义仍为 NOT_RUN。

## 变更与归属

只改任务列明的4个实现文件及4个测试文件。Check 的 `required_source_selectors` 缺省 None，显式1～20项，拒绝 null、空列表和重复项。冻结阶段把当前已选快照的引用写入 `required_source_refs`，实现来源可作为必读对照，未成为规则依据或第三整改目标。

`checked` 必须提供覆盖所要求范围的 source_refs，并继续满足实际正文投影和来源完整性校验。显式非 target 对照文件及覆盖其路径的目录不能进入修改类 include，artifact_role 不改变该限制；`obtain_evidence`、`resolve_rule` 仍可取证，执行授权保持 false。

F01 `prepare_case` 为原文档/示例检查加入契约、实现、各自目标的 full 要求，公开任务明确实现对照、仅整改文档/示例、证据不足和非排他兼容边界。四份材料逐字节核对不变；没有在任务中预置实现正确、漂移数量、oracle 或人工结果。

| 实现文件 | 对应测试文件 | 本轮职责 |
|---|---|---|
| `src/specflow/contract_review/schemas.py` | `tests/contract_review/test_intake.py` | 可选字段、数量/重复/路径校验、旧序列化与幂等。 |
| `src/specflow/contract_review/inputs.py` | `tests/contract_review/test_checkpoints.py`（另由 intake 覆盖） | 当前快照必读引用冻结、修订身份、旧输入保留。 |
| `src/specflow/contract_review/report_validation.py` | `tests/contract_review/test_contract_classification.py` | checked引用覆盖、实际投影、对照路径修改限制和诚实不足。 |
| `scripts/contract_review/run_f01_pilot.py` | `tests/contract_review/test_f01_pilot.py` | 公开任务、两目标必读集合及实际API/Worker离线链路。 |

本轮前8文件等价基线保存在日志根 `baseline/`，首次编辑前另保存 `preexisting.diff`。[本轮独立差异](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/work/this-round.diff) 不把 checkout 的其他既有 WIP 归入本次成果。未改计划外核心模块、profile、guard、正式判据、canonical 预算账本或03归档；未暂存、提交、推送。

## 证据入口

日志根：`C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/work`。

实际链路：[产物入口](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/README.md) · [身份与正文索引](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/evidence-index.json)。每个场景包含 `required-evidence-archive.json`、冻结请求/输入、捕获的模型 payload、持久化 request_projections、实际 SnapshotTools 观察和原材料副本；成功保存的场景另含 API 返回的 report.json/report.md。

测试调用实际 `prepare_case` → API 提交 → Worker → SnapshotTools → 后续分析/固定复核 → API 查询归档。MockTransport 只提供合成模型响应。断言捕获的模型请求等于相应持久化模型投影，input_hash 与冻结输入一致，正文/片段哈希与材料对应。工具完成但尚未投影时的引用确实被拒绝，没有手造 read_refs 替代实际链路。

| 场景与归档 | 实际终态 | Mock模型请求 / 快照读取 | 证据意义 |
|---|---|---|---|
| [complete](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/complete/required-evidence-archive.json) | completed | 5 / 3 | 加自动契约正文；固定复核可见四份正文与全部检查项引用。 |
| [corrected](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/corrected/required-evidence-archive.json) | completed | 6 / 3 | 漏读导致字段级协议反馈，后续读取实现再提交；复用现有有限纠错。 |
| [honest_gap](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/honest_gap/required-evidence-archive.json) | completed_degraded | 4 / 2 | 缺少实现，evidence_missing＋partial 如实保存。 |
| [directory_only](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/directory_only/required-evidence-archive.json) | failed / ACTION_PROTOCOL_ERROR | 4 / 2 | 实现仅在目录中，重复强报 checked 被停止。 |
| [partial](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/partial/required-evidence-archive.json) | failed / ACTION_PROTOCOL_ERROR | 5 / 3 | 只读实现首行不能覆盖 full 要求。 |
| [omitted_citation](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/outputs/omitted_citation/required-evidence-archive.json) | failed / ACTION_PROTOCOL_ERROR | 5 / 3 | 已送达实现正文但检查项遗漏引用，仍被拒绝。 |

## 验证记录

| 检查 | 结果与日志 |
|---|---|
| 旧实现新增回归 | 8 failed、33 deselected、1.91秒、退出1；`required-red.log/.exit`。1项拒绝新字段，7项旧实现未拒绝违规。 |
| 首轮最小修复 | 41 passed、7.98秒、退出0；`required-green-first.log/.exit`。 |
| 中间链路测试 | `required-chain-first`、`required-chain-fix`、`required-chain-projection` 原失败保留。问题在新增测试的返回字段、模型/工具投影筛选和规则范围夹具；未为适配测试更改现有归档格式。 |
| 定向及直接相关回归 | 306 passed / 1 failed、266.04秒、退出1；`focused-related.log/.exit`，session 36007已结束。唯一失败是新增测试查询快照表误用body列，修正为manifest后单项复验通过，`focused-failure-recheck.log/.exit` 退出0。 |
| 本轮唯一最终全库 | 1989 passed、3 skipped、3 warnings，779.74秒，退出0，session 91563已结束。[日志](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/work/full-pytest-final.log) · [退出码](C:/Users/50469/Documents/Codex/2026-11-07/cr02-required-evidence/work/full-pytest-final.exit)。 |
| Ruff check / format --check | 均退出0，320文件格式通过；`ruff-check-final`、`ruff-format-final` 日志及退出码。 |
| Git diff --check | 退出0；`diff-check-final.log/.exit`。 |

运行器复用前轮隔离方式：`uv run --offline --no-sync pytest`，禁止外部 pytest 插件及 bytecode，仅在测试子进程移除四项 Provider 配置，保留 conftest 真实 HTTP 阻断，使用默认临时目录。每轮保存日志、session 和退出码；原始失败不覆盖。

最终命令为 `uv run --offline --no-sync pytest -v -p no:cacheprovider`、`uv run --offline --no-sync ruff check .`、`uv run --offline --no-sync ruff format --check .`、`git diff --check`，均显式从唯一 checkout 执行。三项 skip 为已有 Windows symlink 权限场景；三条 warning 为 Starlette 弃用提示及两个既有测试类收集提示。完成报告更新后再做收尾差异检查，不重跑已通过全库。

## 结论边界

| 类别 | 结论 |
|---|---|
| 任务表达 | 已验证。分析和固定复核收到同一公开请求、冻结必读清单、整改范围与非排他兼容边界；没有预置业务答案。 |
| 正文覆盖 | 已验证。完整/纠错场景经实际读取与投影，固定复核可见四份正文；漏读、片段不足、漏引用不能强报 checked；诚实缺证保留 completed_degraded。 |
| 协议与归属 | 已验证。旧请求 canonical/hash/幂等不变，新引用绑定当前快照且不新增权威采用；非法输入原子拒绝，修订只换相关 check 身份并保留旧输入/报告。既有跨input引用、重放hash及有限纠错回归通过。修改范围限制只针对显式必读的非target对照路径。 |
| 真实语义 | NOT_RUN。结构完整及合成报告不代表真实模型理解或业务通过。 |

真实模型语义：**NOT_RUN**。合成示例允许 job_id 与兼容 id 共存，只证明示例与任务传递，不证明真实模型判断正确。原 TR02-F01-COMMON-03 整体业务未通过保持；没有真实模型请求、新 trial 或真实复验，离线 Provider API 费用 CNY0，Codex 用量另计。离线交付不自动授权未来真实复验。

本执行窗口的测试 session 均已结束，无本轮遗留测试进程。未提交、未推送；HEAD 保持起点。报告、CURRENT、工程接续和 checkout 外产物已同步，本轮工程到此停止。
