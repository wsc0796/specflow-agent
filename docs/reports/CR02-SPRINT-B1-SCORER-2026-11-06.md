# CR02 Task 2.5 单步 B1 归档接线

日期为 2026-11-06，Asia/Shanghai。唯一 checkout 为
`C:/Users/50469/specflow-h04-f03-20261023`。本切片接通已有 `ReviewEvidence`
采集格式和三层判分器，复用既有公开 F02 离线归档。真实批次运行是后续步骤。

## 归档选择

对 `cr02-b1-evidence.v1` 归档，CLI 要求显式提供 `--job-id`。它先校对断言包
和归档的 `case_id`，再核对受理、唯一 job 及该 job 的状态对应同一 review 和
input revision。报告从状态指向的当前报告版本读取，内层报告仍由现有协议层核对
身份和结构。缺失或冲突报告为 NOT_RUN。事件索引、采集缺口或事件归属有问题时，
依赖事件的断言保留 NOT_RUN。

现阶段接受单 job 的 B1 归档。多个 job、多个状态或多个报告会拒绝进入单步判分。
F01 单试次格式继续走原入口。旧 F01 归档的用例身份由断言包声明，B1 归档的用例身份
可与断言包核对。

## 实际复跑

在 checkout 中执行。下面的断言包是本轮合成示例。

```powershell
$archive = 'D:/Downloads/agent学习/AI_HANDOFF/2026-11-04-B1-离线验证产物/CR02-F02.json'
$evidenceDir = 'C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-b1-scorer'
$draftPack = Join-Path $evidenceDir 'f02-synthetic-assertions.json'
$selectedJob = (Get-Content -LiteralPath $archive -Raw -Encoding utf8 | ConvertFrom-Json).accepted.job_id
uv run --offline --no-sync python scripts/contract_review/score_review.py --evidence $archive --assertions $draftPack --job-id $selectedJob
```

| 实际产物 | 结果 |
|---|---|
| `f02-score-report.json` | 退出 0。协议 PASS，结构 FAIL/PASS/PASS/FAIL，语义 NOT_RUN |
| `f02-no-job.json` | 同一归档省略 job 参数，退出 3，`B1_JOB_ID_REQUIRED` |
| `f01-score-regression.json` | 退出 0，和既有工程案例的 F01 判分产物字节一致 |

F02 是文档已与契约一致的负控制，合成探针特意查找文档漂移标签，用 FAIL 表示标签缺席。两条来源断言分别看到契约正文和只有目录的 API 文档。现有归档由此前受控
API/Worker 工作流生成，本轮只离线读取和判分。合成断言的结果用于验证接线，
正式判据冻结和人工语义仍由用户处理。

## 验证

日志目录为 `C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-b1-scorer`。
定向测试覆盖归档/断言用例身份、显式 job、跨输入或多 job、旧报告、事件索引和
采集缺口，以及既有人工语义绑定。

| 检查 | 日志 | 结果 |
|---|---|---|
| 判分器定向 | `pytest-b1-archive-tests.log` | 退出 0，63 通过 |
| 静态检查 | `ruff-check.log`、`ruff-format.log`、`diff-check.log` | 三项退出 0，317 文件格式通过 |
| 全库 | `uv run --offline --no-sync pytest -v -p no:cacheprovider`，`full-pytest.log`、`full-pytest.exit` | 退出 0，1928 通过、3 跳过、3 条警告，800.11 秒 |

参考用户资料《Verifier 与 Scorer》里按独立产物校验事实的做法。本轮验证的是旧采集
格式与判分器之间的身份和证据接线。 [公开 F02 原运行报告](CR02-PREP-B1-offline-readiness.md) · [判分器范围](CR02-SPRINT-SCORER-2026-11-06.md)
