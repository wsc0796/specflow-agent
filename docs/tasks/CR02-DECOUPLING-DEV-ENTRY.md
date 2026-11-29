# CR02 开发入口与第一批依赖解耦

2026-11-07（Asia/Shanghai）。本任务已由指导聊天授权直接实施。

目标：缩短 CR02 当前阅读/开发入口，并使受支持 CR02 工厂、脚本及 Provider
配置的导入和完整生命周期不加载旧 Run/runner/六 Agent 编排。保留单一应用装配和
lifespan；`specflow.main:app`、`main.create_app`、旧 Run API、两种 CLI 和公共 LLM
导出保持兼容。Database/Project、认证、配置校验、迁移及旧 DB 读取继续保留。

实现范围：`main.py`、新 `app_factory.py`、`review_runtime.py`、LLM 两个
`__init__.py`；直接相关测试与已有 wheel smoke；README、CR02-CURRENT、本任务及完成报告。
测试公开边界为应用工厂/脚本生命周期、Provider 配置与公共导出、默认 API/CLI。
不修改数据库、模型协议、核心 CR02 服务、旧架构调度、F01 计划/真实归档或 canonical 账本。
不新增依赖、通用平台、服务、工厂/lifespan 副本或 wrapper；不退役旧功能。

先保存 checkout 外逐文件基线及既有 diff；先红灯证明耦合，再实施最小补丁。
验收记录干净子进程实际模块列表（配置、工厂/脚本导入、启动、关闭），验证不执行旧 Run
恢复；保留真实 API/Worker、F01 六场景、预算/UNKNOWN、引用归属、旧 API/CLI 和迁移回归。
复用已有 wheel smoke 与缓存依赖，干净离线安装验证。合成凭据/MockTransport/ScriptedAdapter，
阻断真实 Provider HTTP。候选冻结后仅一次最终 pytest、ruff check、ruff format --check、
git diff --check；有新修改或失败才补跑。

日志/基线：`C:/Users/50469/Documents/Codex/2026-11-07/cr02-decoupling-dev-entry`。
不提交、不推送、不建 worktree；保护全部既有 WIP。Provider API 费用 CNY0，真实语义
NOT_RUN。报告给出本轮独立 patch、实际前后导入、净变化、命令/耗时/退出码与剩余边界。
