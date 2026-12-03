# PE-01～03：离线方案执行验收

用户已授权实现业务验收沙盒。本任务只增加独立的
`specflow.evaluation.plan_execution`、包内固定 Tiny Tasks 夹具、pytest 和本任务文档。
不接入生产 planning，不改变 Plan/GeneralPlan、CLI/HTTP 或全局配置。
其他工作区改动归其原所有者；主代理负责按已有授权交付。

## 问题与验收

真实历史方案把 `CLI 子进程 list --status bogus` 预期写成 `ValueError`。
2026-12-02 对原样本的 subprocess 基线：该命令返回 2，stdout 为空，stderr
包含 argparse `invalid choice`；`add ""` 返回 1，确实存在未捕获的 ValueError。
原生方案的 acceptance.method 目前是文本，纯方案校验没有真实执行能力。
开工前 `tests/planning/test_general_plan_validation.py` 为 8 passed（0.62s）。

1. 提供 `validate_plan_execution(plan: dict) -> bool`，先完整验证所有声明，再启动进程。
2. 收齐 plan 级及 work_items 级 acceptance.method 中的所有显式声明；
   其余自然语言保留且不执行。零声明拒绝；损坏或未知版本声明不能静默跳过。
3. 只运行包内审核过的 Tiny Tasks，固定解释器/入口/argv 语法、临时空数据、隔离环境、超时。
4. 捕获 returncode/stdout/stderr，并通过固定 runner 的独立通道观测未捕获异常；
   argparse 的 SystemExit(2) 不等同于 ValueError。
5. 业务不匹配抛专用异常，含预期和实际反馈；基础设施失败与业务结果分开。
6. `test_plan_acceptance_retry()` 用真实 subprocess，第一次反馈驱动模拟 Agent
   修正同一命令，第二次通过；严格两次，无网络或模型。
7. 覆盖原生历史方案保存/读回、两个验收层级、输出断言、执行前拒绝、超时/启动失败。
   运行直接受影响旧测试、新测试及新增 Python 的 Ruff 检查。

## 参考与适配

- [Python 3.12 subprocess.run](https://docs.python.org/3.12/library/subprocess.html#subprocess.run)
  与 [CPython v3.12.10 subprocess.py](https://github.com/python/cpython/blob/v3.12.10/Lib/subprocess.py)：
  直接复用 args 数组、shell=False、capture_output、returncode/stdout/stderr 和 timeout；
  计划只声明 args/expect，不能选择解释器、脚本、cwd、env 或 timeout。
- [Python 3.12 ArgumentParser.error](https://docs.python.org/3.12/library/argparse.html#argparse.ArgumentParser.error)
  与 [v3.12.10 argparse.py](https://github.com/python/cpython/blob/v3.12.10/Lib/argparse.py)：
  复用原 CLI 的 choices/退出行为，不重写业务解析器。
- [sys.excepthook](https://docs.python.org/3.12/library/sys.html#sys.excepthook)：
  固定子进程 runner 记录未捕获异常类型，再调用原 hook；不把 stderr 文本充当异常证据。
- [pytest 8.4.2 assert 文档](https://github.com/pytest-dev/pytest/blob/8.4.2/doc/en/how-to/assert.rst)：
  复用 pytest.raises 核对错误内容，再把反馈交给本地模拟 Agent。
- Tiny Tasks 为用户自有样本，固定来源 commit
  `c9e51e7390bfa189748b7085f15fdaac5ef3d007` 的 cli.py/tasks.py；仅做 PEP8 排版。
  本地来源为 `live-onboarding/sample-repo`，交付代码不依赖该个人路径。

标准库没有本项目的受信 CLI 注册与原生 method 文本适配，因此仅补这两处小边界。
新增离线声明采用 `specflow-exec.v1 ` 前缀和 JSON，字段 `args`、`expect` 直接对应
subprocess 的调用参数和 CompletedProcess 结果；`exception` 对应实际 hook 的类型名。
现有 production Acceptance 不变，method 仍可按原协议保存为字符串。
直接复用项目 `specflow.contract_review.sources.strict_json` 纯函数，拒绝重复 JSON
键与非有限数；过深 JSON 归为输入错误，不增加运行时对象依赖。

宿主解释器使用 `-P -s -B -X utf8`，不加载当前目录/用户 site，也不从调用者环境
复制 PYTHON*。宿主已安装的系统/venv site 初始化属于受信环境；测试的受信离线策略
可照常被注入并继承。没有修改或绕过现有 regression inference guard。

## 六项变更核对

- 原因：已复现 argparse 退出与业务异常的混淆；最小验收为错预期失败、修正后成功。
- 效果：声明与观测不一致时阻断，返回 True 仅证明提交的显式声明全部通过。
- 消费者：新增函数只有本任务离线调用者和测试；原 producer/consumer 不调用它。
  不改变 NOT_RUN 或 execution_authorized，删除新增模块即撤回本能力。
- 架构：留在 src 布局的 evaluation 层，不让生产规划校验依赖运行时或评测执行器。
- 耦合：固定夹具仅服务本离线契约，不复制生产协议、不执行仓库证据或模型代码。
- 测试：真实原 CLI 和原生历史 plan 提供独立输入；保留旧断言并对比开工前 8 例基线。

## 任务归属

PE-01 基线与规格、PE-02 实现、PE-03 验证与报告均由 Sol
`gpt-6.1-sol` / `xhigh` 执行；理由为受信执行和失败语义需要真实运行核验。
Astra 已完成只读规划，最终由主代理安排 Astra 独立审查。
