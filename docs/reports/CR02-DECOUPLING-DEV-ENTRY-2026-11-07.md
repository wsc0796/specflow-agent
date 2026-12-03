# CR02 开发入口与第一批依赖解耦

2026-11-07，Asia/Shanghai。唯一 checkout：`C:/Users/50469/specflow-h04-f03-20261023`。
按[冻结任务](../tasks/CR02-DECOUPLING-DEV-ENTRY.md)执行，保护原有 WIP，不提交、不推送。

工程完成：唯一最终全库 **1994 passed、3 skipped、3 warnings**，pytest 803.08 秒，
运行器墙钟 804.422 秒，退出0；Ruff、格式、收尾差异检查及离线干净 wheel smoke 均通过。

## 实际变更

README 将 CR02 当前状态、阅读顺序、已有离线 demo、定向检查与最终全库门禁放在前部；
原 v1.x 功能与 CLI 说明保留并标为历史。CURRENT 记录本批状态，旧记录保留。

原 `main.py` 的应用装配整体移至 `app_factory.py`，仅有一份装配和 lifespan。
`main.app` 与 `main.create_app` 默认继续装配 Run API，并在启动时恢复旧中断 Run。
CR02 正式脚本通过 `review_runtime` 显式选择 `include_run_api=False`，省略旧路由及旧恢复。
认证、配置校验、Project、共享数据库、CR02 API/Worker、迁移和资源清理仍在同一生命周期内。

LLM 两个包仅延迟导入 `OpenAICompatibleLLMClient`；配置和异常仍使用原定义，
`__all__` 保持，显式旧客户端导入仍返回同一个实现类。没有修改 Provider、重试或预算。
shutdown 测试仅将 Database 的 monkeypatch 位置改到实际工厂，原释放断言未放宽。

## 干净子进程的实际导入

日志/基线根：[cr02-decoupling-dev-entry](C:/Users/50469/Documents/Codex/2026-11-07/cr02-decoupling-dev-entry)。
[完整前后对照](C:/Users/50469/Documents/Codex/2026-11-07/cr02-decoupling-dev-entry/import-comparison.json)
保留逐阶段模块名，原始文件为 `import-before-*.json`、`import-after-*.json`。

| 受支持入口/阶段 | 修改前 SpecFlow 模块 / 目标旧模块 | 修改后 |
|---|---:|---:|
| 配置模块、LLM 包公共配置、providers 包公共配置（三个独立进程） | 各 44 / 29 | 各 7 / 0 |
| CR02 runtime 仅导入 | 166 / 46 | 40 / 0 |
| CR02 runtime 完成装配 | 167 / 46 | 41 / 0 |
| CR02 runtime 启动及关闭 | 各 168 / 46 | 各 42 / 0 |
| 新应用工厂导入→装配→启动/关闭 | 原先不存在 | 40→41→42 / 全阶段 0 |

目标旧模块按名称核查 `main`、`runs`、`runner`、`runner_multi`、`agents`、`coordinator`、
`plan`、`policy`、`prompts` 及旧 Provider 实现，并检查它们的子模块。前后均实际启动/关闭
Worker、读取已有 Project，并阻断真实 Provider HTTP。旧 runtime 暴露 Run API，且把临时 DB
中旧 `running` 记录改成 `failed_runtime`；新 runtime/工厂均不暴露旧路由，原记录保持 `running`。
这只证明 CR02 路径不再装配旧功能；默认入口仍由旧 Run 回归与 wheel smoke 验证其恢复/路由兼容。
模块数量是依赖事实，不作为性能提升证据。

## 验证记录

每个命令的原文、子进程墙钟耗时和退出码见日志根同名 `.meta.json`、`.log`、`.exit`。
pytest 内部报告的耗时与运行器墙钟分别列明，不将两者混用。

| 检查 | 真实结果 | 耗时 / 退出码 |
|---|---|---|
| 导入边界红灯 `import-red` | 5 failed：三种配置导入加载旧编排、旧 runtime 仍有 Run API、新工厂不存在 | pytest 4.22 秒 / 1 |
| 首轮 `import-green-first` | 44 passed，含真实生命周期、认证、默认路由、资源释放与离线 demo | pytest 12.38 秒；墙钟 14.688 秒 / 0 |
| `focused-related` | 342 passed、1 skipped、1 warning | pytest 86.06 秒；墙钟 109.265 秒 / 0 |
| `build-wheel` | 离线构建当前 wheel | 墙钟 2.750 秒 / 0 |
| `wheel-smoke` | 干净非 editable 安装；新工厂与 LLM 导出、旧默认/legacy/multi-agent CLI、提示资源、默认 API mock Run 与产物读取全部 PASS | 墙钟 31.985 秒 / 0 |
| 唯一最终 `full-pytest-final` | 1994 passed、3 skipped、3 warnings，session 36630 已结束 | pytest 803.08 秒；墙钟 804.422 秒 / 0 |
| 首次 `ruff-check-final` | 一处导入排序 I001；只调整该排序，原失败保留 | 墙钟 0.110 秒 / 1 |
| `ruff-check-recheck` | 全库通过 | 墙钟 0.078 秒 / 0 |
| `ruff-format-recheck` | 322 文件格式通过 | 墙钟 0.079 秒 / 0 |
| `diff-check-final` / `diff-check-closeout` | 通过；最终交付差异检查另留同名日志 | 退出均0，耗时见 metadata |

相关回归命令覆盖 `test_cr02_import_boundary`、CR02 `test_review_runtime`、`test_f01_pilot`、
`test_f01_end_to_end`、`test_lifecycle_and_queue`、`test_contract_classification`，以及旧认证、
Run、Project、两种 CLI、LLM、Provider 和发布元数据测试。已有 F01 完整/纠错/诚实缺证及
目录、片段、漏引用六场景、预算/UNKNOWN 和引用归属断言保持，不调用真实模型。

测试运行器复用前轮隔离方式：`uv run --offline --no-sync pytest -v -p no:cacheprovider`，
只在测试子进程按名称移除四项 `SPECFLOW_LLM_*` Provider 配置，禁用外部 pytest 插件和 bytecode，
使用默认短临时目录，保留 conftest 的真实 HTTP 阻断。没有读取或打印凭据。
最终静态命令为 `uv run --offline --no-sync ruff check .`、
`uv run --offline --no-sync ruff format --check .` 和 `git diff --check`。

wheel smoke 复用 `scripts/smoke_installed_wheel.py`，仅增加 CR02 安装后工厂/导出检查。
checkout 外 `run-smoke-offline.py` 将既有安装步骤交给 `uv pip install --offline` 使用缓存，
按原锁定 requirements/hash 安装进全新 venv，再 `--no-deps` 安装 wheel；其余原有检查完整运行。
没有新增安装平台、依赖、全局安装或真实 Provider 请求。此次未另验 sdist；涉及的新工厂已在 wheel 内验证。
三项 skip 均为已有 Windows 符号链接权限场景；三条 warning 为 Starlette 弃用及两个既有测试类收集提示。
没有运行中测试或模型请求，代码未在全库后追加行为修改，未重复运行已通过的全库。

## 独立补丁与变化量

编辑前逐文件副本在日志根 `baseline/`，`preexisting.diff` 和 `preexisting-status.txt` 保存原 WIP。
[本轮独立 patch](C:/Users/50469/Documents/Codex/2026-11-07/cr02-decoupling-dev-entry/this-round.diff)
按这些编辑前副本生成，包含原先未跟踪的 runtime 的增量，不把早先 F01/冲刺实现算入本轮。
逐文件统计见同目录 `this-round-stats.json`。

产品源码 4 文件净 **+28 行**（main、app_factory、LLM 两个包）；脚本 2 文件净 **+71 行**
（runtime +1、已有 wheel smoke +70）；测试 2 文件净 **+165 行**（新隔离回归 +165、释放测试净0）。
代码合计净 **+264 行**。文档共4文件，净 +187 行。保留单一装配的同时增加了可执行隔离/兼容证据，
实际加载依赖减少；没有用净删行数代替收益。

## 剩余边界

这是第一批入口和装配解耦。旧 legacy、六 Agent、Run API 仍保留；不宣称完成旧系统退役。
数据库模型、表结构、历史迁移及 checksum 未修改，共享 Database/Project 继续存在。
不修改核心 CR02 服务、模型协议、F01 四份材料、正式判据、真实归档或 canonical 预算账本。
真实语义仍为 **NOT_RUN**，原真实试次整体业务未通过保持；本轮 Provider API 费用 **CNY0**。
不自动继续旧系统退役或付费验证，不提交、不推送、不新建 worktree。
