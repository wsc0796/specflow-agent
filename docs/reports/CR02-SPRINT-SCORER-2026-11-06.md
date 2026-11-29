# CR02 Task 2.4 薄判分器

日期为 2026-11-06，Asia/Shanghai。唯一 checkout 为
`C:/Users/50469/specflow-h04-f03-20261023`。本切片使用既有 F01 无 key 演示归档和
合成断言，正式判据复核与冻结仍由用户负责。专项测试和最终综合全库门禁已通过。

## 输入与输出

`scripts/contract_review/score_review.py` 读取一个 F01 单试次的 `review-evidence.json`
和一份断言包。断言包须显式填写 `authorship` 为 `synthetic` 或 `assistant_draft`。
归档中没有 `case_id`，输出把断言包里的用例身份标记为调用者声明。

- 协议层校对受理、状态和报告的 review/job/input 归属、当前报告版本、终态及
  报告正文 schema。可核对的终止失败保留错误码，归属或产物缺失返回 NOT_RUN。
- 结构层逐条判定。finding 断言绑定目标路径与报告标签，标签命中但报告声明证据不足时
  为 NOT_RUN。工作项断言检查明确的 include 路径。来源断言验证正文片段的全文与片段
  散列、实际请求中对应来源和 selector 的正文，以及同一物理调用的后续接受记录及结果
  散列。目录、派发启动、仅工具执行和无对应请求的留存清单均不足以证明送达。早期明确
  拒绝的调用不会抹去后续接受调用已经证明的正文。
- 语义层读取可选的独立 JSON 文件，要求其报告版本匹配，并提供判定人、判据版本、
  判定和理由。输出标为 supplied_manual。缺失或无法绑定报告时为 NOT_RUN。

来源断言证明已归档的模型请求包含对应来源的片段，以及宿主随后接受了该调用结果。
它不计完整文件覆盖，也不提供 Provider 收据。CLI 退出 0 表示已产生判分报告，
具体断言成败见各层 verdict。本轮真实模型语义仍为 NOT_RUN。

## 采用的参考机制

采用用户资料《Verifier 与 Scorer》的独立评测分层。判分从运行结束后的导出读取
报告、调用投影和接受记录，分别验证协议结果、结构约束和人工结论。缺少证据时保留
NOT_RUN。用 F03 示例的做法把可复现失败转为定向回归，具体结果见下方日志。

- `D:/Downloads/agent学习/06-测试与评测/01-智能体评测/05-verifier-and-scorer.md`
- `D:/Downloads/agent学习/06-测试与评测/01-智能体评测/01-示例说明/F03-从失败记录到评测用例/README.md`

## 可复现示例

在 checkout 中运行，`$demoEvidence` 指向第一批无 key 演示归档，`$draftPack`
指向本轮生成的 `synthetic-assertions.json`。

```powershell
$demoEvidence = 'C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-offline-demo/review-evidence.json'
$scoreEvidence = 'C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-thin-scorer'
$draftPack = Join-Path $scoreEvidence 'synthetic-assertions.json'
uv run --offline --no-sync python scripts/contract_review/score_review.py --evidence $demoEvidence --assertions $draftPack
```

`score-report-verified.json` 为审查修正后实际生成的报告，CLI 退出 0。
协议层 PASS，语义层 NOT_RUN。

| 合成断言 | 结果 | 归档可核对的事实 |
|---|---|---|
| 文档漂移 finding | FAIL | 报告没有匹配目标和标签的 finding |
| 实现文件不在工作项范围 | PASS | 工作项没有把 `src/api.py` 放入 include |
| 契约正文送达 | PASS | `contracts/v2.json` 在已接受请求中有正文 |
| API 文档正文送达 | FAIL | `docs/api.md` 只出现在来源目录 |

首轮产物 `score-report-initial.json` 保留。该轮 CLI 退出 0，但把正文片段的 UTF-8
散列按 JSON 字符串散列重算，导致来源断言错误输出 NOT_RUN。修正后分别校对目录
全文散列、片段散列与请求中实际可读值。

## 测试证据

日志目录为 `C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-thin-scorer`。
隔离 Provider 环境的方法同预算报告，只在测试子进程移除四项已知配置变量，
保持仓库 conftest 的 HTTP 阻断。

| 验证 | 日志 | 结果 |
|---|---|---|
| 首轮合成回归 | `scorer-tests-first-tool-capture.log`、`scorer-tests-first.exit` | 退出 1，18 通过、1 失败，复现正文散列口径错误 |
| 修正散列后的定向 | `scorer-tests-final.log` | 退出 0，22 通过 |
| 绑定请求正文后的定向 | `scorer-tests-wire-binding.log` | 退出 0，24 通过 |
| 首次组合回归 | `combined-initial.log` | 退出 0，118 通过，61.89 秒，包含预算上次失败的项目记忆用例 |
| 审查修正后定向 | `scorer-evidence-tests-pytest.log` | 退出 0，49 通过 |
| 最终静态检查 | `ruff-check.log`、`ruff-format.log`、`diff-check.log` | 三项退出 0，317 文件格式通过 |
| 最终全库 | `uv run --offline --no-sync pytest -v -p no:cacheprovider`，`full-pytest.log`、`full-pytest.exit` | 退出 0，1914 通过、3 跳过、3 条警告，829.71 秒 |

独立审查复现了空报告与非终态的错误通过、来源散列缺失、已拒绝调用遮蔽后续有效
调用和标签命中但 finding 明确标为证据不足。架构侧复查补充了 Python/JSON inspect
投影的精确绑定及缺接受结果正文或散列的用例。对应测试覆盖正常形态与反例。

预算轮曾超时的项目记忆用例在综合全库中通过。三项跳过为 Windows 符号链接权限；
警告来自 Starlette 的 httpx 弃用提示和两项旧 pytest 收集提示。
