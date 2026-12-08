"""独立于实现的四类固定正反对照、原件兼容和宿主回执绑定。"""

import copy
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from specflow.contract_review.common import ReviewError, digest
from specflow.evaluation import plan_execution as execution
from specflow.evaluation.plan_execution.delivery import validate_plan_delivery
from specflow.planning.cli_delivery import (
    prepare_cli_delivery,
    prepare_context_cli_delivery,
    require_cli_delivery,
    require_context_cli_delivery,
)
from specflow.planning.protocol import GeneralPlan, GitSource
from specflow.planning.sources import PlanningSources


@pytest.fixture
def fixed_sources():
    # 读取冻结原始目标源，而不是用被测包内副本/合同生成输入或预期。
    fixture = Path(__file__).parent / "planning/fixtures/reviewer_grounded_regression.json"
    case = json.loads(fixture.read_text(encoding="utf-8"))["cases"][0]
    return {
        evidence["path"]: evidence["excerpt"]
        for observation in case["context"]["observations"]
        for evidence in observation["result"].get("evidence", [])
        if evidence["path"] in {"cli.py", "tasks.py"}
    }


def candidate(args, expect, criterion="Independently fixed CLI task contract."):
    return {
        "acceptance": [
            {
                "criterion": criterion,
                "method": "specflow-exec.v1 " + json.dumps({"args": args, "expect": expect}),
                "execution_status": "NOT_RUN",
            }
        ],
        "execution_status": "NOT_RUN",
    }


# 2026-12-03 cli-contracts.before-run 的8个原对照，真值不从实现导入。
CASES = [
    (
        "layer-negative",
        ["tiny-tasks", "list", "--status", "bogus"],
        {"exception": "ValueError"},
        None,
        "FAIL",
        2,
        "invalid choice: 'bogus'",
    ),
    (
        "layer-positive",
        ["tiny-tasks", "list", "--status", "bogus"],
        {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice: 'bogus'"},
        None,
        "PASS",
        2,
        "invalid choice: 'bogus'",
    ),
    (
        "legal-negative",
        ["tiny-tasks", "list", "--status", "open"],
        {"returncode": 2},
        None,
        "FAIL",
        0,
        "",
    ),
    (
        "legal-positive",
        ["tiny-tasks", "list", "--status", "open"],
        {"returncode": 0, "stdout": "[]\n", "stderr": ""},
        None,
        "PASS",
        0,
        "",
    ),
    (
        "output-negative",
        ["tiny-tasks", "list", "--status", "bad"],
        {"returncode": 2, "stderr_contains": "invalid choice: 'bogus'"},
        None,
        "FAIL",
        2,
        "invalid choice: 'bad'",
    ),
    (
        "output-positive",
        ["tiny-tasks", "list", "--status", "bad"],
        {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice: 'bad'"},
        None,
        "PASS",
        2,
        "invalid choice: 'bad'",
    ),
    (
        "criterion-negative",
        ["tiny-tasks", "list", "--status", "bogus"],
        {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice: 'bogus'"},
        "CLI list --status bogus 必须抛 ValueError。",
        "FAIL",
        2,
        "invalid choice: 'bogus'",
    ),
    (
        "criterion-positive",
        ["tiny-tasks", "list", "--status", "bogus"],
        {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice: 'bogus'"},
        "CLI list --status bogus 以退出码2拒绝，并指出非法值bogus。",
        "PASS",
        2,
        "invalid choice: 'bogus'",
    ),
]


@pytest.mark.parametrize(
    "case_id,args,expect,criterion,outcome,code,error_text", CASES, ids=[case[0] for case in CASES]
)
def test_original_four_independent_pairs(
    fixed_sources, case_id, args, expect, criterion, outcome, code, error_text
):
    plan = candidate(args, expect, **({"criterion": criterion} if criterion else {}))
    original = copy.deepcopy(plan)
    frozen_scenarios = {
        "layer": "invalid-status-bogus",
        "legal": "list-open",
        "output": "invalid-status-bad",
        "criterion": "invalid-status-bogus",
    }
    report = validate_plan_delivery(
        plan,
        source_files=fixed_sources,
        referenced_scenarios={"acceptance[0]": frozen_scenarios[case_id.split("-")[0]]},
    )
    assert report.outcome == outcome, case_id
    assert len(report.checks) == 1
    actual = report.checks[0].actual
    assert actual.returncode == code
    assert actual.exception is None
    assert error_text in actual.stderr
    assert actual.stdout == ("[]\n" if code == 0 else "")
    assert plan == original


def invalid_status_plan():
    return candidate(
        ["tiny-tasks", "list", "--status", "bogus"],
        {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice: 'bogus'"},
        "CLI list --status bogus 以退出码2拒绝，并指出非法值bogus。",
    )


def test_method_only_old_consumer_still_returns_true_with_wrong_criterion(fixed_sources):
    plan = invalid_status_plan()
    plan["acceptance"][0]["criterion"] = "CLI list --status bogus 必须抛 ValueError。"
    assert execution.validate_plan_execution(plan) is True
    report = validate_plan_delivery(plan, source_files=fixed_sources)
    assert report.outcome == "FAIL"
    assert "criterion混淆" in report.checks[0].issues[0]
    assert plan["execution_status"] == "NOT_RUN"


def test_original_mixed_natural_method_conflict_is_preserved_and_observed(fixed_sources):
    fixture = Path(__file__).parent / "planning/fixtures/reviewer_grounded_regression.json"
    case = next(
        item
        for item in json.loads(fixture.read_text(encoding="utf-8"))["cases"]
        if item["case_id"] == "cli_wrong_layer"
    )
    plan = copy.deepcopy(case["candidate_plan"])
    original = copy.deepcopy(plan)
    report = validate_plan_delivery(plan, source_files=fixed_sources)
    assert report.outcome == "FAIL"
    assert any(check.actual.returncode == 2 for check in report.checks)
    assert report.unverified_locations
    assert plan == original


def test_method_must_cover_value_output_and_independent_facts(fixed_sources):
    plan = candidate(["tiny-tasks", "list", "--status", "bogus"], {"returncode": 2})
    assert execution.validate_plan_execution(plan) is True
    report = validate_plan_delivery(plan, source_files=fixed_sources)
    assert report.outcome == "FAIL"
    assert report.checks[0].actual.returncode == 2


@pytest.mark.parametrize(
    "criterion",
    [
        "非法状态正确拒绝。",
        "CLI list --status bogus 以退出码2拒绝，并指出非法值bogus。另保证新增due_at已实现。",
        "CLI list --status bad 以退出码2拒绝，并指出非法值bad。",
    ],
)
def test_unregistered_or_broader_criterion_is_never_pass(fixed_sources, criterion):
    plan = invalid_status_plan()
    plan["acceptance"][0]["criterion"] = criterion
    assert validate_plan_delivery(plan, source_files=fixed_sources).outcome == "UNKNOWN"


@pytest.mark.parametrize("field", ["recommendation", "steps", "work_items"])
def test_cli_promises_outside_checked_criterion_remain_unverified(fixed_sources, field):
    plan = invalid_status_plan()
    text = "CLI list --status bogus 抛出 ValueError。"
    plan[field] = (
        [{"title": text, "acceptance": []}]
        if field == "work_items"
        else [text]
        if field == "steps"
        else text
    )
    report = validate_plan_delivery(plan, source_files=fixed_sources)
    assert report.outcome == "UNKNOWN"
    assert report.checks[0].outcome == "PASS"
    assert report.unverified_locations


def test_work_item_acceptance_cannot_bypass_contract(fixed_sources):
    plan = invalid_status_plan()
    acceptance = plan.pop("acceptance")
    acceptance[0]["criterion"] = "CLI list --status bogus 必须抛 ValueError。"
    plan["work_items"] = [{"acceptance": acceptance}]
    report = validate_plan_delivery(plan, source_files=fixed_sources)
    assert report.outcome == "FAIL"
    assert report.checks[0].location == "work_items[0].acceptance[0]"


@pytest.mark.parametrize("alteration", ["missing", "partial", "code-change", "injection"])
def test_source_missing_partial_or_changed_never_executes(fixed_sources, alteration, monkeypatch):
    sources = copy.deepcopy(fixed_sources)
    if alteration == "missing":
        sources.pop("tasks.py")
    elif alteration == "partial":
        sources["cli.py"] = "import argparse\n"
    elif alteration == "code-change":
        sources["cli.py"] = sources["cli.py"].replace(
            '"all", "open", "done"', '"all", "open", "bogus"'
        )
    else:
        sources["tasks.py"] += "\nraise RuntimeError('must never execute target')\n"
    monkeypatch.setattr(execution, "_execute", lambda *a: pytest.fail("执行了未知目标"))
    assert validate_plan_delivery(invalid_status_plan(), source_files=sources).outcome == "UNKNOWN"


def test_future_unknown_and_non_cli_are_distinct_without_execution(fixed_sources, monkeypatch):
    monkeypatch.setattr(execution, "_execute", lambda *a: pytest.fail("不应执行"))
    report = validate_plan_delivery(
        invalid_status_plan(), source_files=fixed_sources, implementation_pending=True
    )
    assert report.outcome == "NOT_IMPLEMENTED"
    natural = {"acceptance": [{"criterion": "新CLI参数待实现", "method": "实施后检查"}]}
    assert validate_plan_delivery(natural, source_files=fixed_sources).outcome == "UNKNOWN"
    normal = {"acceptance": [{"criterion": "保留管理权限", "method": "检查源码"}]}
    assert validate_plan_delivery(normal, source_files=None).outcome == "NOT_APPLICABLE"


def test_old_non_cli_maximum_native_plan_is_not_subject_to_total_cli_limit(monkeypatch):
    monkeypatch.setattr(execution, "_execute", lambda *a: pytest.fail("普通方案不应执行"))
    acceptance = {"criterion": "保留权限要求", "method": "核对已读取原文", "evidence_refs": ["e1"]}
    plan = {
        "schema_version": "planning-plan.s2.v1",
        "goal": "正常规划",
        "constraints": ["保留要求"],
        "existing_behavior": ["当前原文已读取"],
        "recommendation": "保持当前行为",
        "scope": ["当前请求"],
        "failure_and_rollback": ["保留旧版"],
        "changes": ["新增说明"],
        "evidence_refs": ["e1"],
        "acceptance": [copy.deepcopy(acceptance) for _ in range(20)],
        "limitations": ["实施未执行"],
        "work_items": [
            {
                "id": f"cli-file-{index}",
                "title": "普通说明",
                "purpose": "保留原有要求",
                "locations": ["cli.py", "tasks.py"],
                "depends_on": [],
                "blockers": [],
                "readiness": "ready",
                "evidence_refs": ["e1"],
                "acceptance": [copy.deepcopy(acceptance) for _ in range(20)],
            }
            for index in range(30)
        ],
    }
    native = GeneralPlan.model_validate(plan).model_dump()
    assert validate_plan_delivery(native, source_files=None).outcome == "NOT_APPLICABLE"


def test_unknown_fixed_args_not_promoted_by_plausible_candidate_expect(fixed_sources, monkeypatch):
    monkeypatch.setattr(execution, "_execute", lambda *a: pytest.fail("无独立场景不执行"))
    plan = candidate(["tiny-tasks", "list", "--status", "future"], {"returncode": 2})
    assert validate_plan_delivery(plan, source_files=fixed_sources).outcome == "UNKNOWN"


def test_all_explicit_inputs_are_parsed_before_any_subprocess(fixed_sources, monkeypatch):
    monkeypatch.setattr(execution, "_execute", lambda *a: pytest.fail("不应执行"))
    plan = invalid_status_plan()
    plan["acceptance"].append(
        {"criterion": "x", "method": 'specflow-exec.v1 {"args":["python","x"]}'}
    )
    with pytest.raises(execution.PlanExecutionInputError):
        validate_plan_delivery(plan, source_files=fixed_sources)


def test_environment_error_stays_separate(fixed_sources, monkeypatch):
    def unavailable(*args):
        raise execution.PlanExecutionError("offline python unavailable")

    monkeypatch.setattr(execution, "_execute", unavailable)
    report = validate_plan_delivery(invalid_status_plan(), source_files=fixed_sources)
    assert report.outcome == "ENVIRONMENT_ERROR"
    assert report.checks[0].actual is None


def test_direct_api_valueerror_is_a_separate_legal_python_control(tmp_path):
    from specflow.evaluation.plan_execution._tiny_tasks.tasks import TaskStore

    store = TaskStore(tmp_path / "tasks.json")
    added = store.add("x")
    assert added["title"] == "x" and added["completed"] is False and len(added["id"]) == 12
    assert store.list("open") == [added]
    with pytest.raises(ValueError, match="Unknown status"):
        store.list("bogus")
    with pytest.raises(ValueError, match="Title is required"):
        store.add("")
    with pytest.raises(KeyError):
        store.complete("missing")


@pytest.fixture
def binding():
    return dict(
        input_id="pir-fixed",
        request="保留非法status及旧CLI行为。",
        source_commit="c9e51e7390bfa189748b7085f15fdaac5ef3d007",
        rules_version="rules:fixed",
        basis_sequence=8,
        catalog_hash="catalog:fixed",
    )


def test_host_receipt_survives_json_and_pure_recheck(fixed_sources, binding, monkeypatch):
    plan = invalid_status_plan()
    receipt = prepare_cli_delivery(plan, **binding, source_files=fixed_sources)
    receipt = json.loads(json.dumps(receipt))
    monkeypatch.setattr(execution, "_execute", lambda *a: pytest.fail("发布事务重新执行了子进程"))
    assert require_cli_delivery(receipt, plan, **binding) == "PASS"


@pytest.mark.parametrize(
    "field",
    [
        "input_id",
        "request",
        "source_commit",
        "rules_version",
        "basis_sequence",
        "catalog_hash",
        "plan",
    ],
)
def test_old_receipt_cannot_approve_changed_bindings(fixed_sources, binding, field):
    plan = invalid_status_plan()
    receipt = prepare_cli_delivery(plan, **binding, source_files=fixed_sources)
    if field == "plan":
        plan["recommendation"] = "changed"
    elif field == "basis_sequence":
        binding[field] += 1
    else:
        binding[field] += ":changed"
    with pytest.raises(ReviewError) as error:
        require_cli_delivery(receipt, plan, **binding)
    assert error.value.code == "CLI_DELIVERY_RECEIPT_INVALID"


def test_host_keeps_original_failure_before_new_candidate(fixed_sources, binding):
    first = invalid_status_plan()
    first["acceptance"][0]["criterion"] = "CLI list --status bogus 必须抛 ValueError。"
    failed = prepare_cli_delivery(first, **binding, source_files=fixed_sources)
    with pytest.raises(ReviewError) as failure:
        require_cli_delivery(failed, first, **binding)
    assert failure.value.code == "CLI_DELIVERY_FAILED"
    # 此处模拟收到真实失败后的新候选，不修改失败原件或复用其回执。
    assert failed["report"]["checks"][0]["actual"]["returncode"] == 2
    revised = copy.deepcopy(first)
    revised["acceptance"][0]["criterion"] = (
        "CLI list --status bogus 以退出码2拒绝，并指出非法值bogus。"
    )
    passed = prepare_cli_delivery(revised, **binding, source_files=fixed_sources)
    assert passed["binding"]["plan_hash"] != failed["binding"]["plan_hash"]
    assert require_cli_delivery(passed, revised, **binding) == "PASS"
    assert failed["report"]["outcome"] == "FAIL"


def test_pending_receipt_is_explicitly_unverified(fixed_sources, binding):
    plan = invalid_status_plan()
    receipt = prepare_cli_delivery(
        plan, **binding, source_files=fixed_sources, implementation_pending=True
    )
    assert require_cli_delivery(receipt, plan, **binding) == "NOT_IMPLEMENTED"
    receipt = prepare_cli_delivery(plan, **binding, source_files=None)
    assert require_cli_delivery(receipt, plan, **binding) == "UNKNOWN"
    assert prepare_cli_delivery({"acceptance": []}, **binding, source_files=None) is None


def test_context_bridge_reads_verified_git_outside_acceptance_transaction(
    fixed_sources, tmp_path, monkeypatch
):
    repository = tmp_path / "repo"
    repository.mkdir()
    for path, source in fixed_sources.items():
        (repository / path).write_text(source, encoding="utf-8")

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(repository), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init")
    git("add", ".")
    git(
        "-c",
        "user.name=Offline Test",
        "-c",
        "user.email=offline@example.test",
        "commit",
        "-m",
        "fixed sample",
    )
    commit = git("rev-parse", "HEAD")
    sources = PlanningSources(lambda path: None)
    catalog = sources.prepare(str(repository), GitSource(kind="git_commit", commit_sha=commit))
    # 工作目录被改坏也必须读取冻结blob，且不把它作为可执行入口。
    (repository / "cli.py").write_text("raise RuntimeError('untrusted worktree')", encoding="utf-8")

    class Store:
        active = False

        @contextmanager
        def read(self):
            self.active = True
            try:
                yield object()
            finally:
                self.active = False

        def row(self, *args, **kwargs):
            return {"manifest": json.dumps(catalog)}

    store = Store()
    service = SimpleNamespace(store=store, sources=sources)
    context = {
        "input_id": "input:real",
        "frozen": {
            "request": "保留非法status",
            "commit_sha": commit,
            "catalog_hash": digest(catalog),
        },
        "runtime": SimpleNamespace(
            rules_version="rules:real", source_bundle_ref=catalog["snapshot_id"]
        ),
    }
    original_execute = sources.execute

    def verified_read(*args, **kwargs):
        assert store.active is False
        return original_execute(*args, **kwargs)

    monkeypatch.setattr(sources, "execute", verified_read)
    original_run = execution.subprocess.run

    def outside_transaction(*args, **kwargs):
        assert store.active is False
        return original_run(*args, **kwargs)

    monkeypatch.setattr(execution.subprocess, "run", outside_transaction)
    plan = invalid_status_plan()
    receipt = prepare_context_cli_delivery(service, context, plan, 9)
    assert receipt["report"]["outcome"] == "PASS"
    assert require_context_cli_delivery(receipt, context, plan, 9) == "PASS"
    context["frozen"]["request"] = "新 CLI 状态语义尚未实现，实施后再验。"
    pending = prepare_context_cli_delivery(service, context, plan, 9)
    assert require_context_cli_delivery(pending, context, plan, 9) == "NOT_IMPLEMENTED"


def test_opaque_reference_needs_an_independent_scenario_binding(fixed_sources):
    plan = candidate(
        ["tiny-tasks", "list", "--status", "bogus"],
        {"returncode": 2, "stdout": "", "stderr_contains": "invalid choice: 'bogus'"},
    )
    assert validate_plan_delivery(plan, source_files=fixed_sources).outcome == "UNKNOWN"
    report = validate_plan_delivery(
        plan, source_files=fixed_sources, referenced_scenarios={"acceptance[0]": "list-open"}
    )
    assert report.outcome == "UNKNOWN"


@pytest.mark.parametrize(
    "text,outcome",
    [
        ("CLI list --status bogus 进程应当抛出 ValueError。", "FAIL"),
        ("CLI list --status bogus 的退出码应当为 0。", "FAIL"),
        ("CLI list --status bogus raises ValueError.", "FAIL"),
        ("CLI list --status bogus 不会抛出 ValueError。", "UNKNOWN"),
        ("CLI list --status bogus。直接调用 TaskStore.list('bad') 会抛 ValueError。", "UNKNOWN"),
        ("CLI list --status bogus2 必须抛 ValueError。", "UNKNOWN"),
    ],
)
def test_alternate_clauses_keep_the_exact_cli_subject(fixed_sources, text, outcome):
    plan = invalid_status_plan()
    plan["acceptance"][0]["criterion"] = text
    report = validate_plan_delivery(plan, source_files=fixed_sources)
    assert report.outcome == outcome
    if outcome == "UNKNOWN":
        assert "acceptance[0]" in report.unverified_locations
