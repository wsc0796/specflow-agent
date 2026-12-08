"""显式方案声明的离线验收；仅执行随包发布的受信 Tiny Tasks。"""

import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from specflow.contract_review.sources import strict_json

METHOD_PREFIX = "specflow-exec.v1 "
_RUNNER = Path(__file__).parent / "_tiny_tasks" / "runner.py"
_TIMEOUT_SECONDS = 5
_MAX_CHECKS = 20
_MAX_WORK_ITEMS = 30
_TEXT_LIMIT = 1024


class PlanExecutionInputError(ValueError):
    """声明缺失、含糊或超出受信命令范围；不会启动子进程。"""


class PlanExecutionError(RuntimeError):
    """执行基础设施失败，不能据此判断业务验收通过或失败。"""


@dataclass(frozen=True)
class ExecutionResult:
    """进程的原始输出及独立通道观测的未捕获异常类型。"""

    returncode: int
    stdout: str
    stderr: str
    exception: str | None


class PlanAcceptanceError(AssertionError):
    """业务结果不符；str(error) 可直接作为下一轮 Agent 的反馈。"""

    def __init__(self, location: str, expected: dict, actual: ExecutionResult):
        self.location = location
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"{location} 验收失败：预期 {expected!r}；"
            f"实际 returncode={actual.returncode}, exception={actual.exception!r}, "
            f"stdout={actual.stdout!r}, stderr={actual.stderr!r}"
        )


@dataclass(frozen=True)
class _Check:
    location: str
    args: tuple[str, ...]
    expect: dict


def _invalid(location: str, message: str):
    raise PlanExecutionInputError(f"{location}：{message}")


def _trusted_args(args: object, location: str) -> tuple[str, ...]:
    # 计划只能选择逻辑命令名和下列语法，不能提供解释器、脚本或文件位置。
    # status 故意允许 bogus 等非法业务值，以真实检验 argparse 的错误边界。
    if (
        not isinstance(args, list)
        or not 2 <= len(args) <= 4
        or any(not isinstance(arg, str) for arg in args)
        or args[0] != "tiny-tasks"
    ):
        _invalid(location, "args 必须是受信 tiny-tasks 的参数数组")
    tail = args[1:]
    if tail == ["list"]:
        return tuple(args)
    if (
        len(tail) == 3
        and tail[:2] == ["list", "--status"]
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", tail[2])
    ):
        return tuple(args)
    if len(tail) == 2 and tail[0] == "add":
        title = tail[1]
        if len(title) <= 200 and all(c.isprintable() for c in title) and not title.startswith("-"):
            return tuple(args)
    if (
        len(tail) == 2
        and tail[0] == "complete"
        and not tail[1].startswith("-")
        and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tail[1])
    ):
        return tuple(args)
    _invalid(location, "参数超出受信语法；禁止脚本、路径、--file 和额外选项")


def _parse_check(method: object, location: str) -> _Check:
    if not isinstance(method, str) or not method.startswith(METHOD_PREFIX) or len(method) > 8192:
        _invalid(location, f"method 必须采用 {METHOD_PREFIX!r} + JSON；自然语言未执行")
    try:
        declaration = strict_json(method[len(METHOD_PREFIX) :])
    except (ValueError, RecursionError) as error:
        raise PlanExecutionInputError(f"{location}：method JSON 无效") from error
    if not isinstance(declaration, dict) or set(declaration) != {"args", "expect"}:
        _invalid(location, "声明必须且只能包含 args 和 expect")
    args = _trusted_args(declaration["args"], location)
    expect = declaration["expect"]
    allowed = {"returncode", "exception", "stdout", "stderr", "stdout_contains", "stderr_contains"}
    if not isinstance(expect, dict) or set(expect) - allowed:
        _invalid(location, "expect 必须是对象且只能包含退出码、异常类型或输出断言")
    if ("returncode" in expect) == ("exception" in expect):
        _invalid(location, "expect 必须恰好指定 returncode 或 exception 之一")
    if "returncode" in expect:
        # bool 是 int 的子类，必须排除，不能把 True 偷换成退出码 1。
        code = expect["returncode"]
        if type(code) is not int or not 0 <= code <= 255:
            _invalid(location, "returncode 必须是 0～255 的整数，不能是布尔值")
    elif not isinstance(expect["exception"], str) or expect["exception"] not in {
        "ValueError",
        "KeyError",
    }:
        _invalid(location, "exception 仅支持此受信夹具的未捕获 ValueError/KeyError")
    for key in set(expect) - {"returncode", "exception"}:
        value = expect[key]
        if not isinstance(value, str) or len(value) > _TEXT_LIMIT:
            _invalid(location, f"{key} 必须是至多 {_TEXT_LIMIT} 字符的文本")
        if key.endswith("_contains") and not value:
            _invalid(location, f"{key} 不能是空子串")
    return _Check(location, args, expect)


def _collect_checks(plan: dict) -> list[_Check]:
    if not isinstance(plan, dict):
        _invalid("plan", "必须是字典")
    groups = [("acceptance", plan.get("acceptance", []))]
    items = plan.get("work_items", [])
    if not isinstance(items, list) or len(items) > _MAX_WORK_ITEMS:
        _invalid("work_items", f"必须是至多 {_MAX_WORK_ITEMS} 项的数组")
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            _invalid(f"work_items[{index}]", "必须是对象")
        groups.append((f"work_items[{index}].acceptance", item.get("acceptance", [])))
    checks = []
    for location, acceptances in groups:
        if not isinstance(acceptances, list) or len(acceptances) > _MAX_CHECKS:
            _invalid(location, f"必须是至多 {_MAX_CHECKS} 项的数组")
        for index, acceptance in enumerate(acceptances):
            current = f"{location}[{index}]"
            if not isinstance(acceptance, dict):
                _invalid(current, "验收项必须是对象")
            method = acceptance.get("method")
            if not isinstance(method, str) or not method.strip():
                _invalid(current, "method 必须是非空字符串")
            # 原生方案保留其它人工/业务验收；本入口只证明显式 CLI 声明。
            # 一旦出现声明标记，就必须严格解析，未知版本或混入文字均不可静默跳过。
            if "specflow-exec" not in method:
                continue
            checks.append(_parse_check(method, current))
            if len(checks) > _MAX_CHECKS:
                _invalid("plan", f"总验收数不能超过 {_MAX_CHECKS}")
    if not checks:
        _invalid("plan", "没有可执行验收声明，不能视为通过")
    return checks


def _isolated_env(directory: Path) -> dict[str, str]:
    # 不复制父环境：密钥、PYTHONPATH、代理与用户配置均不会传给夹具。
    # Windows 解释器可能依赖 SystemRoot；其他路径全部由宿主指向临时目录。
    env = {name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ}
    env.update({name: str(directory) for name in ("HOME", "USERPROFILE", "TEMP", "TMP")})
    env["PATH"] = ""
    return env


def _partial_text(value: str | bytes | None) -> str:
    # TimeoutExpired 在 text=True 时仍可能携带 bytes；反馈保留已收到的输出。
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


def _execute(check: _Check) -> ExecutionResult:
    try:
        # 每项验收从空数据开始。固定 CLI 只在此 cwd 写 tasks.json；执行完自动清理。
        with tempfile.TemporaryDirectory(prefix="specflow-plan-") as temporary:
            directory = Path(temporary)
            observation = directory / "exception.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-P",  # 不把当前目录或脚本目录加入不安全搜索路径。
                    "-s",  # 禁用用户 site；宿主安装的系统/venv site 属于受信环境。
                    "-B",
                    "-X",
                    "utf8",
                    str(_RUNNER),
                    str(observation),
                    *check.args[1:],
                ],
                cwd=directory,
                env=_isolated_env(directory),  # 不接受计划/调用者注入的 PYTHON*。
                stdin=subprocess.DEVNULL,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=_TIMEOUT_SECONDS,
                check=False,  # 非零退出是待比较的业务观测，不提前改成 CalledProcessError。
            )
            try:
                record = strict_json(observation.read_text(encoding="utf-8"))
                if (
                    not isinstance(record, dict)
                    or set(record) != {"exception"}
                    or record["exception"] not in (None, "ValueError", "KeyError")
                ):
                    raise ValueError("无效的异常观测")
            except (OSError, ValueError, RecursionError) as error:
                raise PlanExecutionError(
                    f"{check.location} 子进程异常观测通道失败；"
                    f"returncode={completed.returncode}, stdout={completed.stdout!r}, "
                    f"stderr={completed.stderr!r}"
                ) from error
            return ExecutionResult(
                completed.returncode, completed.stdout, completed.stderr, record["exception"]
            )
    except subprocess.TimeoutExpired as error:
        raise PlanExecutionError(
            f"{check.location} 执行超时（{_TIMEOUT_SECONDS}s），未完成业务验收；"
            f"returncode=None, stdout={_partial_text(error.stdout)!r}, "
            f"stderr={_partial_text(error.stderr)!r}"
        ) from error
    except OSError as error:
        raise PlanExecutionError(
            f"{check.location} 沙盒启动或文件操作失败：{error}；"
            "returncode=None, stdout='', stderr=''"
        ) from error


def _matches(expected: dict, actual: ExecutionResult) -> bool:
    if "returncode" in expected and actual.returncode != expected["returncode"]:
        return False
    if "exception" in expected and (
        actual.exception != expected["exception"] or actual.returncode == 0
    ):
        return False
    for stream in ("stdout", "stderr"):
        value = getattr(actual, stream)
        if stream in expected and value != expected[stream]:
            return False
        contains = f"{stream}_contains"
        if contains in expected and expected[contains] not in value:
            return False
    return True


def validate_plan_execution(plan: dict) -> bool:
    """执行显式离线验收，全部匹配时返回 True，否则抛出带反馈的异常。

    method 格式为 ``specflow-exec.v1 {"args": ["tiny-tasks", "list"],
    "expect": {"returncode": 0, "stdout": "[]\\n"}}``。
    收集 plan.acceptance 与 work_items[*].acceptance 中的显式声明。
    其它自然语言验收保留且不执行；零声明、损坏或未知版本的显式声明均拒绝。
    先完整解析所有声明，防止执行一半才发现越权命令。

    此函数仅验包内固定基线，每项使用独立空临时目录；不执行方案仓库代码，
    不授权 work_items、不修改 plan 的 NOT_RUN 状态，也不证明其余自然语言需求通过。
    异常分为输入拒绝、基础设施失败和业务验收失败，调用者可只对后者触发修正。
    """
    checks = _collect_checks(plan)
    for check in checks:
        actual = _execute(check)
        if not _matches(check.expect, actual):
            raise PlanAcceptanceError(check.location, check.expect, actual)
    return True


__all__ = [
    "METHOD_PREFIX",
    "ExecutionResult",
    "PlanAcceptanceError",
    "PlanExecutionError",
    "PlanExecutionInputError",
    "validate_plan_execution",
]
