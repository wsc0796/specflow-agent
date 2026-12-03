# 离线方案执行验收 · 2026-12-02

已新增 `specflow.evaluation.plan_execution.validate_plan_execution(plan: dict) -> bool`。
它真实运行包内固定 Tiny Tasks，对比显式声明与进程结果；错误预期抛出
`PlanAcceptanceError`，错误对象同时提供 expected、actual 和可交给 Agent 的中文反馈。
本次只增加离线入口，没有接入生产规划流程。

## 已交付行为

- 读取 plan.acceptance 与 work_items[*].acceptance.method 中的
  `specflow-exec.v1 ` + JSON 声明；未知版本、损坏声明、重复 JSON 键、空声明集均拒绝。
  合同合法的其它人工验收保留且不执行。所有声明先完整验证，再启动第一个进程。
- 固定命令名 tiny-tasks；只接受 list、list --status VALUE、add TITLE、complete ID。
  status 允许 bogus/bad，供错误边界测试；禁止解释器、shell、脚本、文件覆盖、额外选项
  及选项形式的标题/ID。最多 20 个执行声明，与原生最多 30 个 work_items 分开计数。
- 固定可信解释器与包内 runner，shell=False、stdin=DEVNULL，捕获 returncode/stdout/stderr。
  每项在独立空临时目录执行，结束清理；标题/ID/输出断言长度及 5 秒执行时间有上限。
  构造最小 env，不复制调用者的 PYTHON*、密钥或代理；使用 -P -s -B -X utf8。
  宿主安装的系统/venv site 初始化属于受信环境，测试离线防护正常继承。
- runner 的独立文件记录真正未捕获的 ValueError/KeyError，并调用原 sys.excepthook；
  argparse 的 SystemExit(2) 不会被伪装成 ValueError。stderr 仅含异常名字不能证明抛出。
  expect 必须恰好选择 returncode 或 exception；可附加 stdout/stderr 精确或子串断言。
- 输入问题抛 PlanExecutionInputError；超时、启动/观测通道失败抛 PlanExecutionError；
  只有实际结果不匹配才抛 PlanAcceptanceError，包含位置、预期、退出码、异常及双流输出。

## 重放真实 Bad Case

历史原文的混合段落是 `CLI 子进程 list --status bogus 断言 ValueError`，同段还包含
TaskStore 直接调用。直接调用 store.list("bogus") 的 ValueError，不能推出 CLI 也如此。
测试从 `tests/planning/fixtures/reviewer_grounded_regression.json` 的 cli_wrong_layer
取真实原生方案，只替换目标 method，保留 criterion 与其它原始段落，并经过保存/读回。

在已有 native-plan.json 中找到目标验收项后，可用下列显式声明重放：

```python
import json
from pathlib import Path

from specflow.evaluation.plan_execution import (
    METHOD_PREFIX,
    PlanAcceptanceError,
    validate_plan_execution,
)

plan = json.loads(Path("native-plan.json").read_text(encoding="utf-8"))
target = plan["acceptance"][-1]  # 此历史夹具的目标项；实际调用须定位对应验收项。
target["method"] = METHOD_PREFIX + json.dumps(
    {
        "args": ["tiny-tasks", "list", "--status", "bogus"],
        "expect": {"exception": "ValueError"},
    }
)
try:
    validate_plan_execution(plan)
except PlanAcceptanceError as error:
    feedback = str(error)  # 交给 Agent，要求它据真实观测重新生成方案。
    print(feedback)
```

反馈摘录：`acceptance[5] 验收失败：预期 {'exception': 'ValueError'}；实际 returncode=2,
exception=None, stdout='', stderr=...invalid choice...`。
正确声明采用 `"expect": {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice"}`。
`test_plan_acceptance_retry()` 的模拟 Agent 从第一次反馈解析实际 returncode，
重新生成同一命令的正确期望；实测恰好两个真实子进程，第二次通过，无网络或真实模型。

True 仅证明当前 plan 中所有显式 CLI 声明通过。原样历史自由文本如果没有声明会被拒绝，
不会自动解析其 CLI 子句，也不证明 due_at 新功能、其余自然语言验收或整份方案通过。
NOT_RUN 和 execution_authorized=False 不被修改；调用的是固定基线，不是方案仓库代码。

## 验证证据

开工前：原 Tiny Tasks subprocess 中 list --status bogus 返回 2、stdout 为空、stderr
为 argparse invalid choice；add 空标题返回 1，含真正未捕获 ValueError。
旧方案纯校验 `tests/planning/test_general_plan_validation.py` 为 8 passed（0.62s）。

干净 checkout 可运行的标准定向命令（新增 82 例、原有方案校验 8 例）：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_plan_execution.py tests/planning/test_general_plan_validation.py -q --tb=short
.\.venv\Scripts\ruff.exe check src/specflow/evaluation/plan_execution tests/test_plan_execution.py
.\.venv\Scripts\ruff.exe format --check src/specflow/evaluation/plan_execution tests/test_plan_execution.py
```

可交付快照复验：从 HEAD `497b19f21b0ffa16842099a6f0682c4e30a79e45` 以 git archive
导出，只叠加本次 8 文件，未复制其他 WIP；同一现有项目解释器实际导入临时
snapshot/src/specflow/__init__.py 后运行标准测试，90 passed in 26.73s。
该快照 Ruff：All checks passed；5 files already formatted。
原始命令、stdout/stderr 和退出码保留在本机临时证据目录
`C:\Users\50469\AppData\Local\Temp\specflow-plan-release-ls4fwg34\logs`：
`snapshot.json`、`pytest-clean.*`、`ruff-check.*`、`ruff-format.*` 和 `results.json`。
本地额外验证：93 passed in 19.86s，包含上述 90 例及当前工作区
`tests/test_regression_inference_guard.py` 的 3 例。该防护文件属于他人未跟踪 WIP，
不包含在本次交付，也不是标准复现命令的前置条件。
本地 Ruff：All checks passed；5 files already formatted。
覆盖真实反馈重试、成功/错误退出、真实异常、错误输出、异常名文本误导、JSON 保存/读回、
两个声明层级、原生 30 工作项、输入/参数/重复键/递归拒绝、执行前完整验证、实际超时、
实际启动失败、部分输出、观测通道、临时数据及父环境隔离；原有离线防护自测不修改。

分发检查：`uv build --wheel --offline` 成功；把 wheel 用
`uv pip install --offline --no-deps --target` 安装到临时目录，在 checkout 外、使用现有
项目解释器及其已安装依赖导入安装包，确认来自安装目录；错预期观察到 returncode=2 /
exception=None，修正后通过。包内 cli.py/tasks.py 与原样本的 AST 等价（排除模块说明）。
这证明夹具随 wheel 可用，不依赖个人工作目录或 tests 路径；没有声称在全新操作系统上安装依赖。
该分发检查亦在上述 HEAD + 8 文件快照中完成，构建、安装、安装包 smoke 全部退出 0；
原始输出位于同一临时证据目录的 `wheel-build.*`、`wheel-install.*` 和 `wheel-smoke.*`。

保留的失败记录：首轮 20 failed / 58 passed，原因是 -I/-S 与既有测试离线防护冲突，
随后按宿主可信解释器契约改用 -P/-s，未改或禁用防护。扩展校验时 92 passed / 1 failed，
原因是测试假定 2000 层 JSON 必然触发 decoder 递归错误，实际在当前 pytest 中先被 schema
拒绝；改为确定性模拟 RecursionError 来检查错误分类，没有放宽业务断言。

没有运行全仓测试：本次没有修改共享生产链路，仅增加离线模块，按项目影响分级做局部门禁。
参考资料与适配依据见 [任务规格](../tasks/PLAN-EXECUTION-ACCEPTANCE.md)。
实际复用了标准库 subprocess/sys.excepthook、项目 strict_json 和 pytest；没有新依赖，
没有做真实模型接入或基线/Agent 的同条件质量对照。
