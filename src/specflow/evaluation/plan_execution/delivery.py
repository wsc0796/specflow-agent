"""独立固定样本契约；PASS 只证明明确列出的 CLI 声明，不证明整个方案。

真值先于候选固定，来自 c9e51e7390bfa189748b7085f15fdaac5ef3d007
的 cli.py/tasks.py 及 Python 3.12 argparse。只执行包内受信样本。
参考 SWE-bench 02e7a74 的 eval_ref / eval_status_map 分离；不引入其执行器。
未知自然语言不做肯定判断，也不自动改写 criterion 或 method。
"""

import ast
import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass

from specflow.evaluation import plan_execution as execution

CONTRACT_VERSION = "tiny-tasks-cli-contract.v1"
SAMPLE_COMMIT = "c9e51e7390bfa189748b7085f15fdaac5ef3d007"
# 由已冻结原始 Git 全文计算；不是运行时用待测源文件生成的预期。
SOURCE_AST_HASHES = {
    "cli.py": "490fa5e561cb2aa56ae71e65c007a2da447aac5fd9115ac21226e4c9895c068e",
    "tasks.py": "61752f6a98db9764c086cebae97db5f6415dd531840c913a0c9ec333331c4175",
}
_CLI_TEXT = re.compile(
    r"(?<![A-Za-z0-9_])CLI(?![A-Za-z0-9_])|\bargparse\b|\btiny-tasks\b|子进程|命令行|--status",
    re.I,
)
_HISTORICAL_WRONG_LAYER = "CLI 子进程 list --status bogus 断言 ValueError"


@dataclass(frozen=True)
class FixedContract:
    scenario_id: str
    args: tuple[str, ...]
    expected: tuple[tuple[str, object], ...]
    criteria: tuple[str, ...]


# 每个声明的允许文字是有限的已审合同，不是自然语言分类器。冻结对照中的
# 英文句子只指向外部固定场景，其通过范围仍限该场景，不外推任何正文承诺。
_FIXED_REFERENCE = "Independently fixed CLI task contract."
CONTRACTS = (
    FixedContract(
        "list-empty",
        ("tiny-tasks", "list"),
        (("returncode", 0), ("stdout", "[]\n"), ("stderr", "")),
        ("CLI list 在空存储上退出0，stdout为[]换行且stderr为空。", _FIXED_REFERENCE),
    ),
    *(
        FixedContract(
            f"list-{status}",
            ("tiny-tasks", "list", "--status", status),
            (("returncode", 0), ("stdout", "[]\n"), ("stderr", "")),
            (
                f"CLI list --status {status} 在空存储上退出0，stdout为[]换行且stderr为空。",
                _FIXED_REFERENCE,
            ),
        )
        for status in ("all", "open", "done")
    ),
    *(
        FixedContract(
            f"invalid-status-{status}",
            ("tiny-tasks", "list", "--status", status),
            (("returncode", 2), ("stdout", ""), ("stderr_contains", f"invalid choice: '{status}'")),
            (
                f"CLI list --status {status} 以退出码2拒绝，并指出非法值{status}。",
                _FIXED_REFERENCE,
            ),
        )
        for status in ("bogus", "bad")
    ),
    FixedContract(
        "add-empty",
        ("tiny-tasks", "add", ""),
        (("exception", "ValueError"), ("stderr_contains", "Title is required")),
        ("CLI add 空标题产生未捕获ValueError，并指出Title is required。",),
    ),
    FixedContract(
        "complete-missing",
        ("tiny-tasks", "complete", "missing"),
        (("exception", "KeyError"), ("stderr_contains", "missing")),
        ("CLI complete missing 产生未捕获KeyError，并指出missing。",),
    ),
)


@dataclass(frozen=True)
class DeliveryCheck:
    location: str
    scenario_id: str | None
    outcome: str
    issues: tuple[str, ...]
    actual: execution.ExecutionResult | None = None


@dataclass(frozen=True)
class DeliveryReport:
    outcome: str
    contract_version: str
    source_fingerprint: str | None
    checks: tuple[DeliveryCheck, ...]
    unverified_locations: tuple[str, ...]
    scope: str = "固定源级样本的CLI声明；不执行目标仓库，不证明其余自然语言或未来实现。"


def source_fingerprint(source_files: Mapping[str, str] | None) -> str | None:
    """只匹配两个完整模块的固定 AST，忽略排版和模块说明，不忽略业务代码。

    source_files 必须由宿主从固定快照读取，不能取自模型/候选。Hash只识别固定
    内容，不提供授权；生产桥另核快照来源和完整 Git blob。
    """
    if not isinstance(source_files, Mapping):
        return None
    observed = {}
    for name, expected in SOURCE_AST_HASHES.items():
        text = source_files.get(name)
        if not isinstance(text, str) or len(text.encode("utf-8")) > 16384:
            return None
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            return None
        if (
            tree.body
            and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)
            and isinstance(tree.body[0].value.value, str)
        ):
            tree.body.pop(0)
        value = hashlib.sha256(ast.dump(tree, include_attributes=False).encode()).hexdigest()
        if value != expected:
            return None
        observed[name] = value
    return hashlib.sha256(repr(sorted(observed.items())).encode()).hexdigest()


def _entries(plan):
    if not isinstance(plan, dict):
        raise execution.PlanExecutionInputError("plan必须是对象")
    items = plan.get("work_items", [])
    if not isinstance(items, list) or len(items) > execution._MAX_WORK_ITEMS:
        raise execution.PlanExecutionInputError("work_items超出受信范围")
    groups = [("acceptance", plan.get("acceptance", []))]
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise execution.PlanExecutionInputError("work_items必须是对象数组")
        groups.append((f"work_items[{index}].acceptance", item.get("acceptance", [])))
    entries = []
    for prefix, values in groups:
        if not isinstance(values, list) or len(values) > execution._MAX_CHECKS:
            raise execution.PlanExecutionInputError("acceptance超出受信范围")
        for index, value in enumerate(values):
            if not isinstance(value, dict):
                raise execution.PlanExecutionInputError("acceptance必须是对象数组")
            entries.append((f"{prefix}[{index}]", value))
    return entries


def _other_cli_text(value, path="plan"):
    # 这里只找尚待核的范围，从不以关键词命中证明语义正确。验收由独立合同核。
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in {
                "acceptance",
                "evidence_refs",
                "locations",
                "id",
                "depends_on",
                "blockers",
                "schema_version",
                "execution_status",
                "execution_authorized",
            }:
                yield from _other_cli_text(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _other_cli_text(item, f"{path}[{index}]")
    elif isinstance(value, str) and _CLI_TEXT.search(value):
        yield path


def has_cli_claims(plan: dict) -> bool:
    return bool(
        list(_other_cli_text(plan))
        or any(
            "specflow-exec" in str(item.get("method", ""))
            or _CLI_TEXT.search(str(item.get("criterion", "")) + str(item.get("method", "")))
            for _, item in _entries(plan)
        )
    )


def _covers(declared: dict, expected: dict) -> bool:
    """method 本身须断言固定事实，不能靠独立执行替不足的 method 充数。"""
    for key, value in expected.items():
        if key.endswith("_contains"):
            # 精确流断言可以比子串更强，其正确性另与真实返回核对。
            stream = key.removesuffix("_contains")
            if declared.get(key) != value and value not in declared.get(stream, ""):
                return False
        elif declared.get(key) != value:
            return False
    return True


def _criterion_issue(criterion, contract, referenced_scenario):
    if criterion == _FIXED_REFERENCE and referenced_scenario != contract.scenario_id:
        return "criterion未绑定：对预登记合同的引用缺少独立的具体场景。"
    if criterion in contract.criteria:
        return None
    if isinstance(criterion, str):
        command = re.escape(" ".join(contract.args[1:])).replace(r"\ ", r"\s+")
        process = re.search(
            rf"(?:\bCLI|命令行|子进程|tiny-tasks)\s+{command}(?![a-zA-Z0-9_-])",
            criterion,
            re.IGNORECASE,
        )
        if process:
            # Interpret only the proposition whose explicit subject is this exact CLI invocation.
            # A direct API in the next clause has its own exception contract.
            tail = re.split(
                r"[。！？；;\n]|TaskStore|直接(?:调用|接口)|\b(?:API|instead)\b",
                criterion[process.end() :],
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
            expected = dict(contract.expected)
            if not re.search(r"不|没|未|\b(?:not|never|without)\b", tail, re.IGNORECASE):
                exception = re.search(
                    r"(?:抛出?|引发|\braises?\b|\bthrows?\b)\s*(ValueError|KeyError)\b",
                    tail,
                    re.IGNORECASE,
                )
                if (
                    exception
                    and exception[1].casefold() != str(expected.get("exception")).casefold()
                ):
                    return "criterion混淆CLI进程退出与TaskStore直接API异常"
                code = re.search(
                    r"(?:退出码|退出状态码|状态码|exit\s+code|return\s*code)"
                    r"\s*(?:(?:必须|应当|应|会)?(?:为|是|等于)|[:=]|is)?\s*(\d+)\b",
                    tail,
                    re.IGNORECASE,
                )
                if code and "returncode" in expected and int(code[1]) != expected["returncode"]:
                    return "criterion所写退出码与固定命令的实际合同不一致"
    return "criterion未绑定本固定场景的完整预登记声明，不能判断未覆盖的自然语言"


def validate_plan_delivery(
    plan: dict,
    *,
    source_files: Mapping[str, str] | None,
    implementation_pending: bool = False,
    referenced_scenarios: Mapping[str, str] | None = None,
) -> DeliveryReport:
    """对普通候选做范围明确的交付检查，不更改候选、不重试、不请求模型。

    场景选择只选择包内既有真值；expect 永不成为真值。所有显式声明先严格解析，
    再执行受信固定命令。正文不在有限合同内、源不匹配、未来实现均不返回PASS。
    method-only 的旧 validate_plan_execution 不受本接口影响。
    """
    entries = _entries(plan)
    parsed = []
    unverified = list(_other_cli_text(plan))
    for location, item in entries:
        method = item.get("method", "")
        if isinstance(method, str) and "specflow-exec" in method:
            parsed.append((execution._parse_check(method, location), item.get("criterion")))
        elif isinstance(method, str) and _HISTORICAL_WRONG_LAYER in method:
            # 只识别冻结原件中的确切断言，不解释其余API承诺，不改写原始method。
            parsed.append(
                (
                    execution._Check(
                        location,
                        ("tiny-tasks", "list", "--status", "bogus"),
                        {"exception": "ValueError"},
                    ),
                    item.get("criterion"),
                )
            )
            unverified.append(location)
        elif _CLI_TEXT.search(str(item.get("criterion", "")) + str(method)):
            unverified.append(location)
    if len(parsed) > execution._MAX_CHECKS:
        raise execution.PlanExecutionInputError("总CLI验收数超过受信范围")
    if not parsed and not unverified:
        return DeliveryReport("NOT_APPLICABLE", CONTRACT_VERSION, None, (), ())
    fingerprint = source_fingerprint(source_files)
    if implementation_pending:
        return DeliveryReport(
            "NOT_IMPLEMENTED",
            CONTRACT_VERSION,
            fingerprint,
            (),
            tuple([*unverified, *(check.location for check, _ in parsed)]),
        )
    if fingerprint is None:
        return DeliveryReport(
            "UNKNOWN",
            CONTRACT_VERSION,
            None,
            (),
            tuple([*unverified, *(check.location for check, _ in parsed)]),
        )
    checks = []
    for declared, criterion in parsed:
        contract = next((item for item in CONTRACTS if item.args == declared.args), None)
        if contract is None:
            checks.append(DeliveryCheck(declared.location, None, "UNKNOWN", ("无固定独立场景",)))
            continue
        issues = []
        expected = dict(contract.expected)
        if not _covers(declared.expect, expected):
            issues.append("method未断言相同入口、参数及独立合同的完整退出/输出事实")
        # A benchmark may refer to a prebound external contract. A candidate cannot bind its own.
        criterion_issue = _criterion_issue(
            criterion, contract, (referenced_scenarios or {}).get(declared.location)
        )
        if criterion_issue:
            issues.append(criterion_issue)
        try:
            # 以独立场景args执行；不会用候选expect改变观测或运行目标仓库代码。
            actual = execution._execute(
                execution._Check(declared.location, contract.args, expected)
            )
        except execution.PlanExecutionError as error:
            checks.append(
                DeliveryCheck(
                    declared.location,
                    contract.scenario_id,
                    "ENVIRONMENT_ERROR",
                    (*issues, str(error)),
                )
            )
            continue
        if not execution._matches(expected, actual) or (
            "returncode" in expected and actual.exception is not None
        ):
            issues.append("实际返回不符合固定独立任务合同")
        if not execution._matches(declared.expect, actual):
            issues.append("实际返回不符合method声明")
        # 未知正文仅待核；已固定的层级矛盾、method错误和执行错则明确失败。
        unknown_only = (
            issues == [criterion_issue]
            and criterion_issue is not None
            and (criterion_issue.startswith("criterion未绑定"))
        )
        outcome = "UNKNOWN" if unknown_only else "FAIL" if issues else "PASS"
        checks.append(
            DeliveryCheck(declared.location, contract.scenario_id, outcome, tuple(issues), actual)
        )
    outcomes = {check.outcome for check in checks}
    outcome = next(
        (status for status in ("FAIL", "ENVIRONMENT_ERROR", "UNKNOWN") if status in outcomes),
        "UNKNOWN" if unverified else "PASS",
    )
    unverified.extend(check.location for check in checks if check.outcome == "UNKNOWN")
    return DeliveryReport(
        outcome, CONTRACT_VERSION, fingerprint, tuple(checks), tuple(dict.fromkeys(unverified))
    )
