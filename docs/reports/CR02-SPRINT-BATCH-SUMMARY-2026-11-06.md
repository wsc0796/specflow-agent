# CR02 Task 2.5 离线批次汇总

日期为 2026-11-06，Asia/Shanghai。唯一 checkout 为
`C:/Users/50469/specflow-h04-f03-20261023`。本切片用已有判分报告生成批次汇总，
最终全库门禁已通过。

`summarize_eval_batch.py` 接受一组 `cr02-draft-score.v1` JSON。按 job ID 拒绝重复计数，
并核对用例身份来源、断言作者类型、三层结果及结构断言身份。JSON 与 Markdown 从
同一份汇总生成。两份文件在输出父目录的临时目录内写完，再发布到 checkout 外
的新目录。现有输出目录会拒绝重用。

协议、按种类统计的结构断言和语义分别保留 PASS、FAIL 和 NOT_RUN。每个 job 的
review/job/input、用例身份来源和合成断言来源保留在 JSON。Markdown 提供逐 job
和各层计数。协议失败码单独统计。已判定的人工语义须绑定同一当前报告、判定人、判据版本和理由，绑定字段保留在 JSON。没有评分记录的任务不进入本批分母，身份不全的
记录会拒绝汇总。

## 实际命令与产物

输入为 [F01 工程案例](CR02-OFFLINE-ENGINEERING-CASE-2026-11-06.md) 与
[F02 B1 单步归档接线](CR02-SPRINT-B1-SCORER-2026-11-06.md) 的实际判分产物。

```powershell
$f01 = 'C:/Users/50469/Documents/Codex/2026-11-06/r/outputs/cr02-engineering-case/score-report.json'
$f02 = 'C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-b1-scorer/f02-score-report.json'
$output = Join-Path $env:TEMP ('cr02-batch-summary-' + [guid]::NewGuid().ToString('N'))
uv run --offline --no-sync python scripts/contract_review/summarize_eval_batch.py --score $f01 --score $f02 --output $output
```

本轮 CLI 退出 0，原始文件位于
`C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-batch-summary/f01-f02-verified`。

| 判分项 | PASS | FAIL | NOT_RUN |
|---|---:|---:|---:|
| 协议 | 2 | 0 | 0 |
| finding_exists | 0 | 2 | 0 |
| no_work_item_on | 2 | 0 | 0 |
| sources_delivered | 2 | 2 | 0 |
| 语义 | 0 | 0 | 2 |

两份输入都使用合成断言。这些计数用于核对汇总和证据传递，正式判据冻结和人工语义
仍由用户处理。采用用户资料《Verifier 与 Scorer》的多维计数做法，分别保留输出合同、
结构约束和人工结论。

## 验证

日志位于 `C:/Users/50469/Documents/Codex/2026-11-06/r/work/cr02-batch-summary`。

| 检查 | 产物 | 结果 |
|---|---|---|
| 定向回归 | `batch-summary-tests-pytest.log`、`batch-summary-tests-exit-codes.json` | 退出 0，20 通过 |
| 实际双产物 | `summary-cli.log`、`f01-f02/summary.json`、`f01-f02/summary.md` | 退出 0，两个 job |
| 重复 job | `duplicate-cli.log` | 退出 3，`DUPLICATE_JOB_ID`，未生成目录 |
| 已存在输出 | `existing-output-cli.log` | 退出 3，`OUTPUT_ALREADY_EXISTS`，原 JSON 散列一致 |
| 静态门禁 | `ruff-check.log`、`ruff-format.log`、`diff-check.log` | 三项退出 0，319 文件格式通过 |
| 首次全库 | `full-pytest.log`、`full-pytest.exit` | 退出 0，1948 通过、3 跳过、3 条警告，990.44 秒 |
| 人工语义来源反例 | `semantic-provenance-probe-red.log` | 退出 1，证实缺人工来源的合成 PASS 被错误计入 |
| 修正后的判分与汇总回归 | `targeted-provenance-final.log` | 退出 0，89 通过 |
| 修正后的真实产物 | `summary-cli-final.log`、`summary-cli-final-compare.log` | 退出 0，两个文件与先前有效输入生成的文件字节一致 |
| 修正后静态门禁 | `ruff-check-final.log`、`ruff-format-final.log`、`diff-check-final.log` | 三项退出 0 |
| 最终全库 | `uv run --offline --no-sync pytest -v -p no:cacheprovider`，`full-pytest-final.log`、`full-pytest-final.exit` | 退出 0，1954 通过、3 跳过、3 条警告，799.21 秒 |

测试子进程沿用四项 Provider 配置隔离与仓库 HTTP 阻断。汇总命令仅读取已有评分文件。

本切片完成 Task 2.5 的离线归档汇总。单步统一执行入口仍为待架构检查候选，
真实批次和用户冻结判据是后续事项。
