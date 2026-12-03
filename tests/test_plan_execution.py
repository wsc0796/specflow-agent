"""真实 CLI 验收、反馈重试与受信执行边界；不请求模型或网络。"""

import copy
import json
import re
import subprocess
from pathlib import Path

import pytest

from specflow.evaluation import plan_execution as execution
from specflow.planning.protocol import GeneralPlan


def method(args, expect):
    return execution.METHOD_PREFIX + json.dumps(
        {"args": args, "expect": expect}, ensure_ascii=False
    )


def plan_for(args, expect):
    return {"acceptance": [{"method": method(args, expect)}]}


def historical_plan():
    # 真值输入取自仓内已经固定的原生坏例，不用被测代码生成方案语法。
    source = Path(__file__).parent / "planning/fixtures/reviewer_grounded_regression.json"
    cases = json.loads(source.read_text(encoding="utf-8"))["cases"]
    return copy.deepcopy(
        next(c["candidate_plan"] for c in cases if c["case_id"] == "cli_wrong_layer")
    )


def native_cli_slice():
    # 仅把历史坏例的目标 method 改为显式 CLI 声明，其余原生段落全部保留。
    plan = historical_plan()
    cli = plan["acceptance"][-1]
    assert "CLI 子进程 list --status bogus 断言 ValueError" in cli["method"]
    cli["method"] = method(["tiny-tasks", "list", "--status", "bogus"], {"returncode": 2})
    # 原生模型可保存这个字符串声明；没有扩充生产 schema。
    GeneralPlan.model_validate(plan)
    return plan


def test_plan_acceptance_retry(monkeypatch):
    """第一次真实失败的反馈决定第二次期望，且只调用两次真实子进程。"""

    class SimulatedAgent:
        def __init__(self):
            self.feedbacks = []

        def generate_plan(self, feedback=None):
            self.feedbacks.append(feedback)
            expected = {"exception": "ValueError"}
            if feedback is not None:
                # 修正由收到的实际观测驱动，不能忽略反馈、预先塞入成功方案。
                assert "ValueError" in feedback and "exception=None" in feedback
                observed = re.search(r"实际 returncode=(\d+)", feedback)
                assert observed is not None
                expected = {
                    "returncode": int(observed.group(1)),
                    "stdout": "",
                    "stderr_contains": "invalid choice",
                }
            plan = native_cli_slice()
            plan["acceptance"][-1]["method"] = method(
                ["tiny-tasks", "list", "--status", "bogus"], expected
            )
            return plan

    observed_calls = []
    real_run = subprocess.run

    def observe_run(*args, **kwargs):
        result = real_run(*args, **kwargs)
        observed_calls.append((args[0][-3:], result.returncode))
        return result

    monkeypatch.setattr(execution.subprocess, "run", observe_run)
    agent = SimulatedAgent()
    first = agent.generate_plan()
    with pytest.raises(execution.PlanAcceptanceError) as failure:
        execution.validate_plan_execution(first)
    assert failure.value.actual.returncode == 2
    assert failure.value.actual.exception is None
    assert failure.value.actual.stdout == ""
    assert "invalid choice" in failure.value.actual.stderr

    second = agent.generate_plan(str(failure.value))
    assert execution.validate_plan_execution(second) is True
    assert agent.feedbacks == [None, str(failure.value)]
    assert observed_calls == [(["list", "--status", "bogus"], 2)] * 2
    assert first["execution_status"] == second["execution_status"] == "NOT_RUN"


@pytest.mark.parametrize(
    "args,expected",
    [
        (["tiny-tasks", "list"], {"returncode": 0, "stdout": "[]\n", "stderr": ""}),
        (["tiny-tasks", "list", "--status", "open"], {"returncode": 0}),
        (["tiny-tasks", "list", "--status", "done"], {"returncode": 0}),
        (
            ["tiny-tasks", "list", "--status", "bad"],
            {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice"},
        ),
        (
            ["tiny-tasks", "add", "中文任务"],
            {"returncode": 0, "stdout_contains": '"title": "中文任务"', "stderr": ""},
        ),
        (
            ["tiny-tasks", "add", ""],
            {"exception": "ValueError", "stderr_contains": "Title is required"},
        ),
        (
            ["tiny-tasks", "complete", "missing"],
            {"exception": "KeyError", "stderr_contains": "missing"},
        ),
    ],
)
def test_real_cli_expected_outcomes(args, expected):
    assert execution.validate_plan_execution(plan_for(args, expected)) is True


@pytest.mark.parametrize(
    "expected",
    [
        {"returncode": 2},
        {"returncode": 0, "stdout": "wrong"},
        {"returncode": 0, "stdout_contains": "missing"},
        {"returncode": 0, "stderr": "wrong"},
        {"returncode": 0, "stderr_contains": "missing"},
        {"exception": "ValueError"},
    ],
)
def test_actual_outputs_and_outcome_are_compared(expected):
    with pytest.raises(execution.PlanAcceptanceError) as failure:
        execution.validate_plan_execution(plan_for(["tiny-tasks", "list"], expected))
    error = failure.value
    assert error.expected == expected
    assert (error.actual.returncode, error.actual.stdout, error.actual.stderr) == (0, "[]\n", "")
    assert "returncode=0" in str(error) and "stdout=" in str(error) and "stderr=" in str(error)


def test_stderr_exception_name_is_not_exception_evidence():
    # argparse 错误文本含有字符串 ValueError，仍没有真的未捕获 ValueError。
    with pytest.raises(execution.PlanAcceptanceError) as failure:
        execution.validate_plan_execution(
            plan_for(["tiny-tasks", "list", "--status", "ValueError"], {"exception": "ValueError"})
        )
    assert "ValueError" in failure.value.actual.stderr
    assert failure.value.actual.exception is None
    assert failure.value.actual.returncode == 2


@pytest.mark.parametrize("bad_location", [None, "plan", "work_item"])
def test_native_plan_json_roundtrip_and_all_acceptance_scopes(tmp_path, bad_location):
    plan = native_cli_slice()
    target = plan["acceptance"][-1]
    expected_location = f"acceptance[{len(plan['acceptance']) - 1}]"
    if bad_location == "work_item":
        target = plan["work_items"][1]["acceptance"][0]
        expected_location = "work_items[1].acceptance[0]"
    # 顶层与工作项各有显式检查，其余人工说明仍按原文保留。
    plan["work_items"][0]["acceptance"][0]["method"] = method(
        ["tiny-tasks", "list"], {"returncode": 0, "stdout": "[]\n"}
    )
    plan["work_items"][1]["acceptance"][0]["method"] = method(
        ["tiny-tasks", "list", "--status", "bogus"], {"returncode": 2}
    )
    if bad_location is not None:
        target["method"] = method(["tiny-tasks", "list", "--status", "bogus"], {"returncode": 0})
    saved = tmp_path / "native-plan.json"
    saved.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    loaded = json.loads(saved.read_text(encoding="utf-8"))
    GeneralPlan.model_validate(loaded)
    before = copy.deepcopy(loaded)
    if bad_location is None:
        assert execution.validate_plan_execution(loaded) is True
    else:
        with pytest.raises(execution.PlanAcceptanceError) as failure:
            execution.validate_plan_execution(loaded)
        assert failure.value.location == expected_location
    assert loaded == before
    assert loaded["execution_status"] == "NOT_RUN"
    assert all(item["execution_authorized"] is False for item in loaded["work_items"])


@pytest.mark.parametrize(
    "args",
    [
        "tiny-tasks list",
        ["python", "-c", "print(1)"],
        ["cmd", "/c", "dir"],
        ["/tmp/cli.py", "list"],
        ["tiny-tasks", "--file", "outside.json", "list"],
        ["tiny-tasks", "list", "--file", "outside.json"],
        ["tiny-tasks", "list", "--status", "../../tmp"],
        ["tiny-tasks", "list", "--status", "all;pwd"],
        ["tiny-tasks", "list", "--status", "all", "--help"],
        ["tiny-tasks", "add", "--file"],
        ["tiny-tasks", "add", "x\x00y"],
        ["tiny-tasks", "add", "x" * 201],
        ["tiny-tasks", "complete", "../tasks.json"],
        ["tiny-tasks", "complete", "-h"],
        ["tiny-tasks", "complete", "--help"],
        ["tiny-tasks", "unknown"],
        ["tiny-tasks", 1],
    ],
)
def test_untrusted_args_rejected_before_process(monkeypatch, args):
    def forbidden(*args, **kwargs):
        pytest.fail("不可信输入启动了子进程")

    monkeypatch.setattr(execution.subprocess, "run", forbidden)
    with pytest.raises(execution.PlanExecutionInputError):
        execution.validate_plan_execution(plan_for(args, {"returncode": 0}))


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        [],
        {},
        {"acceptance": []},
        {"acceptance": "invalid"},
        {"acceptance": [None]},
        {"acceptance": [{"method": "CLI 子进程 list --status bogus 断言 ValueError"}]},
        {"acceptance": [{"method": execution.METHOD_PREFIX + "{"}]},
        {"acceptance": [{"method": execution.METHOD_PREFIX + "{}"}]},
        {"work_items": {}},
        {"work_items": [None]},
        {"work_items": [{"acceptance": "invalid"}]},
        {"work_items": [{}] * 31},
        {"acceptance": [{"method": execution.METHOD_PREFIX + "x" * 8193}]},
    ],
)
def test_invalid_or_empty_plan_cannot_pass(monkeypatch, invalid):
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    with pytest.raises(execution.PlanExecutionInputError):
        execution.validate_plan_execution(invalid)


@pytest.mark.parametrize(
    "expected",
    [
        None,
        {},
        {"stdout": "[]\n"},
        {"returncode": True},
        {"returncode": "2"},
        {"returncode": -1},
        {"returncode": 256},
        {"returncode": 0, "exception": "ValueError"},
        {"exception": "SystemExit"},
        {"exception": []},
        {"returncode": 0, "unknown": True},
        {"returncode": 0, "stdout": []},
        {"returncode": 0, "stderr": "x" * 1025},
        {"returncode": 0, "stdout_contains": ""},
        {"returncode": 0, "stderr_contains": ""},
    ],
)
def test_invalid_expectations_rejected_before_process(monkeypatch, expected):
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    with pytest.raises(execution.PlanExecutionInputError):
        execution.validate_plan_execution(plan_for(["tiny-tasks", "list"], expected))


def test_no_execution_until_all_plan_and_work_item_declarations_are_valid(monkeypatch):
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    plan = plan_for(["tiny-tasks", "list"], {"returncode": 0})
    plan["work_items"] = [{"acceptance": [{"method": "specflow-exec.v2 {}"}]}]
    with pytest.raises(execution.PlanExecutionInputError, match=r"work_items\[0\]"):
        execution.validate_plan_execution(plan)


def test_original_mixed_natural_language_is_explicitly_rejected(monkeypatch):
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    with pytest.raises(execution.PlanExecutionInputError, match="没有可执行验收声明"):
        execution.validate_plan_execution(historical_plan())


def test_native_maximum_work_items_can_keep_human_acceptances():
    plan = native_cli_slice()
    original = plan["work_items"][0]
    plan["work_items"] = [copy.deepcopy(original) for _ in range(30)]
    for index, item in enumerate(plan["work_items"]):
        item["id"] = f"human-check-{index}"
        item["depends_on"] = []
    GeneralPlan.model_validate(plan)
    assert execution.validate_plan_execution(plan) is True


@pytest.mark.parametrize(
    "broken",
    ["specflow-exec.v2 {}", "specflow-exec.v1{}", "specflow-exec.v1 {", "文字 specflow-exec.v1 {}"],
)
def test_malformed_or_unknown_explicit_declaration_cannot_be_skipped(monkeypatch, broken):
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    plan = native_cli_slice()
    plan["work_items"][0]["acceptance"][0]["method"] = broken
    with pytest.raises(execution.PlanExecutionInputError):
        execution.validate_plan_execution(plan)


def test_extra_declaration_settings_and_too_many_checks_are_rejected(monkeypatch):
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    declaration = {"args": ["tiny-tasks", "list"], "expect": {"returncode": 0}, "env": {}}
    with pytest.raises(execution.PlanExecutionInputError):
        execution.validate_plan_execution(
            {"acceptance": [{"method": execution.METHOD_PREFIX + json.dumps(declaration)}]}
        )
    plan = plan_for(["tiny-tasks", "list"], {"returncode": 0})
    plan["acceptance"] *= 21
    with pytest.raises(execution.PlanExecutionInputError):
        execution.validate_plan_execution(plan)


@pytest.mark.parametrize(
    "body",
    [
        '{"args":["tiny-tasks","list"],"expect":{"returncode":2,"returncode":0}}',
        '{"args":["tiny-tasks","list"],"expect":{"exception":"ValueError"},'
        '"expect":{"returncode":0}}',
        '{"args":["python","-c","pass"],"args":["tiny-tasks","list"],"expect":{"returncode":0}}',
        '{"args":["tiny-tasks","list"],"expect":{"returncode":NaN}}',
    ],
    ids=["duplicate-returncode", "duplicate-expect", "duplicate-args", "nonfinite-number"],
)
def test_duplicate_keys_and_nonfinite_numbers_rejected(monkeypatch, body):
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    plan = {"acceptance": [{"method": execution.METHOD_PREFIX + body}]}
    with pytest.raises(execution.PlanExecutionInputError, match="JSON 无效"):
        execution.validate_plan_execution(plan)


def test_json_recursion_failure_is_input_error(monkeypatch):
    def too_deep(*args, **kwargs):
        raise RecursionError("decoder recursion exhausted")

    monkeypatch.setattr(execution, "strict_json", too_deep)
    monkeypatch.setattr(execution.subprocess, "run", lambda *a, **kw: pytest.fail("启动了子进程"))
    with pytest.raises(execution.PlanExecutionInputError, match="JSON 无效") as failure:
        execution.validate_plan_execution(plan_for(["tiny-tasks", "list"], {"returncode": 0}))
    assert isinstance(failure.value.__cause__, RecursionError)


def test_real_execution_isolated_from_parent_environment_and_data(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tasks.json").write_text("invalid parent data", encoding="utf-8")
    monkeypatch.setenv("PLAN_TEST_SECRET", "not-for-child")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    # 当前目录中同名模块也不能劫持受信夹具的导入。
    (tmp_path / "tasks.py").write_text("raise RuntimeError('untrusted import')", encoding="utf-8")
    seen = []
    real_run = subprocess.run

    def inspect_run(args, **kwargs):
        assert kwargs["shell"] is False
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["capture_output"] is True
        assert kwargs["check"] is False
        assert "PLAN_TEST_SECRET" not in kwargs["env"] and "PYTHONPATH" not in kwargs["env"]
        assert kwargs["timeout"] == 5
        assert args[1:4] == ["-P", "-s", "-B"]
        seen.append(kwargs["cwd"])
        return real_run(args, **kwargs)

    monkeypatch.setattr(execution.subprocess, "run", inspect_run)
    plan = plan_for(["tiny-tasks", "add", "temporary"], {"returncode": 0})
    plan["acceptance"].extend(
        plan_for(["tiny-tasks", "list"], {"returncode": 0, "stdout": "[]\n"})["acceptance"]
    )
    assert execution.validate_plan_execution(plan) is True
    assert len(seen) == 2 and seen[0] != seen[1]
    assert all(not cwd.exists() for cwd in seen)
    assert (tmp_path / "tasks.json").read_text(encoding="utf-8") == "invalid parent data"


def test_real_timeout_is_infrastructure_failure(monkeypatch):
    # 将固定可信进程的启动预算缩到不可完成，实测 run 的超时及清理路径。
    monkeypatch.setattr(execution, "_TIMEOUT_SECONDS", 0.000001)
    with pytest.raises(execution.PlanExecutionError, match="执行超时") as failure:
        execution.validate_plan_execution(plan_for(["tiny-tasks", "list"], {"returncode": 0}))
    assert isinstance(failure.value.__cause__, subprocess.TimeoutExpired)
    assert "returncode=None" in str(failure.value)


def test_timeout_preserves_partial_output(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 5, output=b"partial-out", stderr=b"partial-err")

    monkeypatch.setattr(execution.subprocess, "run", timeout)
    with pytest.raises(execution.PlanExecutionError) as failure:
        execution.validate_plan_execution(plan_for(["tiny-tasks", "list"], {"returncode": 0}))
    assert "partial-out" in str(failure.value) and "partial-err" in str(failure.value)


def test_real_process_start_failure_is_not_business_outcome(monkeypatch, tmp_path):
    monkeypatch.setattr(execution.sys, "executable", str(tmp_path / "missing-python"))
    with pytest.raises(execution.PlanExecutionError, match="启动或文件操作失败") as failure:
        execution.validate_plan_execution(plan_for(["tiny-tasks", "list"], {"returncode": 2}))
    assert isinstance(failure.value.__cause__, OSError)


def test_missing_exception_channel_is_infrastructure_failure(monkeypatch):
    # 不能仅凭退出码/stderr 通过异常检查，固定 runner 的证据通道必须存在。
    monkeypatch.setattr(
        execution.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "ValueError: fake"),
    )
    with pytest.raises(execution.PlanExecutionError, match="观测通道失败"):
        execution.validate_plan_execution(
            plan_for(["tiny-tasks", "add", ""], {"exception": "ValueError"})
        )
