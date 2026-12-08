# CR02-SPRINT-P1：协议说明与纠错反馈修复

日期：2026-11-06。设计：冲刺设计第 4.1 节。计划：冲刺计划阶段 1。

本轮执行记录：用户后续授权的 30 分钟工程切片已实现引用错误的结构化反馈及 19 项受控测试，详见 `docs/reports/CR02-SPRINT-P1-FEEDBACK-2026-11-06.md`。四份真实归档响应回放及本任务其余验收尚未完成；不把局部交付标成整个 P1 完成，也不记作用户独立编写成果。

2026-11-06 20:30–20:55 接续：Task 1.7/1.8 的 grammar 引用说明与关闭委派时的父动作 schema 收窄已完成，宿主拒绝逻辑保持。215 项定向回归通过；隔离 Provider 环境后的全库为 1839 passed / 3 skipped / 3 warnings，Ruff 通过。完整命令、并行工作区范围及兼容限制见 `docs/reports/CR02-SPRINT-P1-GRAMMAR-2026-11-06.md`。未调用真实模型、未提交或推送；其余 P1 验收仍分别判断。

## 范围
允许修改：`protocol.py`、`report_validation.py`、`dynamic_runner.py`、`actions.py`、`profiles.py`、
`scripts/contract_review/f01_trial_guard.py`、`scripts/contract_review/run_f01_pilot.py`；
新增 `scripts/contract_review/sprint_budget.py` 与计划列出的测试和夹具。

## 验收
1. 4 份归档被拒响应仍被拒绝，拒绝原因与归档一致。
2. 纠错反馈 `issues` 带字段路径、出错值与允许的引用类型。
3. 运行层：非法动作后的合法动作被接受并继续执行。
4. 委派关闭时 grammar 不暴露 DelegateAction 与 child_result_reviews。
5. guard 时间窗口与累计预算参数化，真实模式缺参数时在派发前停止。
6. 全库 pytest、Ruff check、format --check 通过。
7. 真实 F01 3 次，全部结果写入阶段报告。

## 禁止
不改字段名与报告 schema 版本；不改表结构与迁移；不放宽 `require_test_runtime()`；
不重写校验器其他分支；不读取或打印凭据。
