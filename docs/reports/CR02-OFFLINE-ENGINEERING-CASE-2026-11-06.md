# F01 契约审查如何留下可复查的结果

F01 同时给出 v2 契约、API 文档、客户端示例和实现。文档与示例是正式审查目标，实现用于对照。同一案例可以用来检查三个问题。宿主是否产出报告，模型请求里实际有哪些材料，派发前是否已经占用预算。

## 两次真实试跑停在哪里

2026 年 11 月初，两次 F01 真实试跑均以 `ACTION_PROTOCOL_ERROR` 结束，没有产出报告。第二次的运行记录显示，正文已经投影，模型却把工具观察的 `observation_id` 填进了只接受已采用外部核验证据 ID 的字段，纠错后仍然非法。旧校验的反馈只给错误文本，下一次请求缺少出错字段、引用值和允许的身份域。两份历史 SQLite 原始归档在原路径缺失，这里依据当时的记录描述故障，用受控输入复现校验问题。 [历史试跑记录](CR02-F01-V3-NEXT-TRIAL-CARD-2026-11-02.md) · [引用反馈回归](CR02-SPRINT-P1-FEEDBACK-2026-11-06.md)

现在，宿主仍拒绝非法引用，并把字段路径、出错引用和允许域传给后续纠错。生成给模型的协议说明也把目录、正文片段、观察和外部核验证据分开。无 key 演示沿用正式 API、Worker 和 SQLite，使用受控 adapter 产出 `completed_degraded` 报告，方便在现场打开事件和产物。 [协议说明与 grammar](CR02-SPRINT-P1-GRAMMAR-2026-11-06.md) · [共享入口与演示](CR02-SPRINT-P2-ENTRY-2026-11-06.md)

## 从新目录跑一遍

在项目 checkout 中运行下列 PowerShell。现有 `.venv` 和本地 F01 fixture 提交用于离线执行。

```powershell
$env:PYTHONIOENCODING = 'utf-8'
$caseRoot = Join-Path $env:TEMP ('specflow-cr02-case-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $caseRoot
$demoOutput = Join-Path $caseRoot 'demo'
$assertions = Join-Path $caseRoot 'synthetic-assertions.json'
$scoreReport = Join-Path $caseRoot 'score-report.json'

uv run --offline --no-sync python scripts/contract_review/demo_offline_review.py --output $demoOutput
if ($LASTEXITCODE -ne 0) { throw "Demo failed. Artifacts are in $caseRoot" }

@"
{
  "case_id": "CR02-F01",
  "authorship": "synthetic",
  "assertions": [
    {"id":"doc-drift","kind":"finding_exists","target_source_path":"docs/api.md","finding_kind":"documentation_drift"},
    {"id":"implementation-out-of-scope","kind":"no_work_item_on","source_path":"src/api.py"},
    {"id":"contract-delivered","kind":"sources_delivered","source_paths":["contracts/v2.json"]},
    {"id":"doc-delivered","kind":"sources_delivered","source_paths":["docs/api.md"]}
  ]
}
"@ | Set-Content -LiteralPath $assertions -Encoding utf8

uv run --offline --no-sync python scripts/contract_review/score_review.py --evidence "$demoOutput/review-evidence.json" --assertions $assertions > $scoreReport
if ($LASTEXITCODE -ne 0) { throw "Scoring failed. Artifacts are in $caseRoot" }

$run = Get-Content "$demoOutput/run.json" -Raw -Encoding utf8 | ConvertFrom-Json
$score = Get-Content $scoreReport -Raw -Encoding utf8 | ConvertFrom-Json
$run | Select-Object review_status,business_model_http_attempts,semantic_verdict
$score.structure.results | Format-Table id,verdict,reason
$caseRoot
```

2026 年 11 月 6 日复跑时，两条命令均退出 0，模型 HTTP 派发数为 0。报告写明证据不足。

| 检查 | 结果 | 打开产物时核对什么 |
|---|---|---|
| 协议层 | PASS | 当前 review、job 和 input 下有完整报告 |
| 文档漂移 finding | FAIL | 报告没有匹配 `docs/api.md` 的漂移 finding |
| 实现文件不在工作项范围 | PASS | `src/api.py` 不在工作项的 include 路径 |
| 契约正文送达 | PASS | 已接受调用的请求包含 `contracts/v2.json` 的正文片段 |
| API 文档正文送达 | FAIL | `docs/api.md` 出现在来源目录，但已接受请求没有这份正文 |
| 语义层 | NOT_RUN | 缺少绑定当前报告版本的人工判定 |

原始证据保存在 `C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-engineering-case`。`verification.json` 汇总实际退出码和结果，`review-evidence.json` 保留事件和报告，`score-report.json` 保存逐条判定，`diagnosis.json` 保存独立诊断。 [薄判分器和综合门禁](CR02-SPRINT-SCORER-2026-11-06.md)

## 看预算如何在派发前生效

离线演示走受控 adapter。预算证据来自另一组针对 guarded pilot 的受控测试。pilot 在准备 case 和启动本地 API 前，先在共用 SQLite 账本提交 CNY 2 的试次预占。MockTransport 在收到请求时用另一个连接打开账本，已经能看到这笔占额。已知合成用量结算为 CNY 0.000019，未知用量、中断、强停或日志损坏仍占 CNY 2。另一个用例让两个连接争抢最后 CNY 2，只有一个拿到派发许可。模拟刷盘跨过截止时刻时，底层传输收到零次请求。 [预算实现与原始测试记录](CR02-SPRINT-BUDGET-2026-11-06.md)

综合全库 1914 项通过、3 项跳过。预算轮曾有一项既有项目记忆测试超时，保留了原始失败和 fixture 查询记录，该用例在隔离复跑及综合全库中均通过。 [预算轮失败记录](CR02-SPRINT-BUDGET-2026-11-06.md) · [综合门禁](CR02-SPRINT-SCORER-2026-11-06.md)

## 现场怎么讲

打开 `report.md`，指出报告明确记录证据不足。再打开 `score-report.json`，对照两条来源断言，再到 `review-evidence.json` 核实契约正文和文档目录分别出现在哪里。最后看预算测试中 MockTransport 读到的预占，解释调用结果未知时为什么不能释放金额。

本案例验证了 F01 已记录的引用问题及对应的离线工程约束。真实模型语义、与单次调用基线的质量差异及实际费用变化仍待独立试验。

案例沿用用户资料中的两种做法。一种是把故障和证据绑定到具体动作，区分请求派发、材料投影和结果接受。另一种是用独立产物检查约束，保留证据缺失状态，把已知失败转成回归。参考资料位于 `D:/Downloads/agent学习/00-学习导航/SPEC-FLOW当前阶段学习主线.md`、`D:/Downloads/agent学习/00-学习导航/大淘宝Agent实战与评测阅读路线.md` 及评测目录的 F03 示例。
