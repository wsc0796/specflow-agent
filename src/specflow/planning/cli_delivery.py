"""宿主拥有的CLI回执：慢I/O在接受事务外，候选/发布只做纯绑定重验。

回执不是模型字段或执行授权。UNKNOWN/NOT_IMPLEMENTED仍是未验证的规划；
PASS仅说明report.scope。此桥从固定Git快照读取全文，不执行目标仓库代码。
"""

import json
import re
from dataclasses import asdict

from specflow.contract_review.common import ReviewError, digest
from specflow.evaluation.plan_execution import METHOD_PREFIX
from specflow.evaluation.plan_execution.delivery import (
    CONTRACT_VERSION,
    has_cli_claims,
    validate_plan_delivery,
)

RECEIPT_VERSION = "planning-cli-delivery.v1"
_OUTCOMES = {"PASS", "FAIL", "UNKNOWN", "NOT_IMPLEMENTED", "NOT_APPLICABLE", "ENVIRONMENT_ERROR"}


def _binding(
    plan, *, input_id, request, source_commit, rules_version, basis_sequence, catalog_hash
):
    return {
        "plan_hash": digest(plan),
        "input_id": input_id,
        "request_hash": digest(request),
        "commit_sha": source_commit,
        "rules_version": rules_version,
        "basis_sequence": basis_sequence,
        "catalog_hash": catalog_hash,
    }


def prepare_cli_delivery(
    plan,
    *,
    input_id,
    request,
    source_commit,
    rules_version,
    basis_sequence,
    source_files,
    catalog_hash="",
    implementation_pending=False,
):
    """执行一次固定合同检查并绑定完整候选；不修正文案、不声称全方案通过。"""
    if not has_cli_claims(plan):
        return None
    report = validate_plan_delivery(
        plan, source_files=source_files, implementation_pending=implementation_pending
    )
    body = {
        "schema_version": RECEIPT_VERSION,
        "binding": _binding(
            plan,
            input_id=input_id,
            request=request,
            source_commit=source_commit,
            rules_version=rules_version,
            basis_sequence=basis_sequence,
            catalog_hash=catalog_hash,
        ),
        "report": asdict(report),
    }
    # 与数据库保存/恢复的JSON表示一致；tuple不会造成重放hash漂移。
    body = json.loads(json.dumps(body, ensure_ascii=False))
    return {**body, "receipt_hash": digest(body)}


def require_cli_delivery(
    receipt,
    plan,
    *,
    input_id,
    request,
    source_commit,
    rules_version,
    basis_sequence,
    catalog_hash="",
):
    """纯重验，不启动进程/读文件。返回局部结果；失败不得借Reviewer放行。

    UNKNOWN/NOT_IMPLEMENTED 不等于PASS，可保存为明确未执行的拟验收；调用方
    如需已验证交付，必须另要求返回值为PASS。回执只能来自宿主prepare入口，
    digest是内容绑定，不是面向外部提交者的签名或授权机制。
    """
    if receipt is None and not has_cli_claims(plan):
        return "NOT_APPLICABLE"
    expected = _binding(
        plan,
        input_id=input_id,
        request=request,
        source_commit=source_commit,
        rules_version=rules_version,
        basis_sequence=basis_sequence,
        catalog_hash=catalog_hash,
    )
    if not isinstance(receipt, dict) or set(receipt) != {
        "schema_version",
        "binding",
        "report",
        "receipt_hash",
    }:
        raise ReviewError("CLI_DELIVERY_RECEIPT_INVALID", "CLI回执缺失或结构不符。")
    body = {key: value for key, value in receipt.items() if key != "receipt_hash"}
    report = receipt["report"]
    if (
        receipt["schema_version"] != RECEIPT_VERSION
        or receipt["binding"] != expected
        or receipt["receipt_hash"] != digest(body)
        or not isinstance(report, dict)
        or report.get("contract_version") != CONTRACT_VERSION
        or report.get("outcome") not in _OUTCOMES
    ):
        raise ReviewError("CLI_DELIVERY_RECEIPT_INVALID", "旧CLI回执不能批准当前候选或来源。")
    outcome = report["outcome"]
    if outcome == "FAIL":
        raise ReviewError(
            "CLI_DELIVERY_FAILED",
            "CLI正文、方法或真实返回与独立固定合同不一致。",
            locations=[
                check["location"] for check in report["checks"] if check["outcome"] == "FAIL"
            ],
            diagnostics=[
                {
                    "location": check["location"],
                    "scenario_id": check["scenario_id"],
                    "issues": check["issues"],
                    # 只回传受信夹具的有界观测；不回传源文件或整包固定标准答案。
                    "actual": {
                        key: value[:512] if isinstance(value, str) else value
                        for key, value in (check.get("actual") or {}).items()
                    },
                }
                for check in report["checks"]
                if check["outcome"] == "FAIL"
            ],
        )
    if outcome == "ENVIRONMENT_ERROR":
        raise ReviewError("CLI_DELIVERY_ENVIRONMENT_ERROR", "CLI可信执行环境未完成验收。", 503)
    return outcome


def _context_binding(context, basis_sequence):
    frozen = context["frozen"]
    return {
        "input_id": context["input_id"],
        "request": frozen["request"],
        "source_commit": frozen["commit_sha"],
        "rules_version": context["runtime"].rules_version,
        "basis_sequence": basis_sequence,
        "catalog_hash": frozen["catalog_hash"],
    }


def prepare_context_cli_delivery(service, context, plan, basis_sequence):
    """runner在accept事务外调用；复用已授权快照reader校验完整blob。

    普通请求无需提供oracle映射。源级匹配只支持根目录的固定cli.py/tasks.py，
    有其它Python模块、缺全文、换版或超范围时不执行，回执保持UNKNOWN。
    此读取不伪造已接受的调查观察，不改变候选evidence_refs或NOT_RUN。
    """
    if not has_cli_claims(plan):
        return None
    binding = _context_binding(context, basis_sequence)
    # Only the frozen task can defer a check. A candidate cannot excuse its own error.
    cli_clauses = [
        clause
        for clause in re.split(r"[。！？；;\n]", binding["request"])
        if re.search(r"CLI|命令行|tiny-tasks|--status", clause, re.IGNORECASE)
    ]
    if cli_clauses and all(
        re.search(r"待实施|尚未实现|待实现|实现后再验", clause)
        and not re.search(r"不要|不得|无需|不应|不属于", clause)
        for clause in cli_clauses
    ):
        return prepare_cli_delivery(plan, **binding, source_files=None, implementation_pending=True)
    with service.store.read() as conn:
        row = service.store.row(
            conn,
            "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
            id=context["runtime"].source_bundle_ref,
        )
        catalog = json.loads(row["manifest"]) if row else None
    sources = None
    if (
        catalog is not None
        and digest(catalog) == binding["catalog_hash"]
        and catalog.get("commit_sha") == binding["source_commit"]
        and catalog.get("catalog_complete") is True
        and {item["path"] for item in catalog["files"] if item["path"].endswith(".py")}
        == {"cli.py", "tasks.py"}
    ):
        sources = {}
        for path in ("cli.py", "tasks.py"):
            result = service.sources.execute(
                catalog, {"tool": "read_file", "path": path, "start_line": 1, "end_line": 200}
            )
            evidence = result.get("evidence", [])
            item = next(entry for entry in catalog["files"] if entry["path"] == path)
            if (
                result.get("truncated") is not False
                or len(evidence) != 1
                or evidence[0]["path"] != path
                or evidence[0]["start_line"] != 1
                or evidence[0]["end_line"] != result.get("total_lines")
                or evidence[0]["blob_oid"] != item["oid"]
            ):
                sources = None
                break
            sources[path] = evidence[0]["excerpt"]
    return prepare_cli_delivery(plan, **binding, source_files=sources)


def require_context_cli_delivery(receipt, context, plan, basis_sequence):
    return require_cli_delivery(receipt, plan, **_context_binding(context, basis_sequence))


def _acceptance_locations(plan):
    groups = [("acceptance", None, plan["acceptance"])]
    groups.extend(
        (f"work_items[{index}].acceptance", item["id"], item["acceptance"])
        for index, item in enumerate(plan["work_items"])
    )
    for prefix, item_id, checks in groups:
        for index, check in enumerate(checks):
            if check["method"].startswith(METHOD_PREFIX):
                yield f"{prefix}[{index}]", item_id, check


def unresolved_cli_acceptance(receipt, plan):
    """Locate explicit, non-deferred checks the trusted harness could not verify."""
    report = receipt["report"] if receipt else {}
    if report.get("outcome") == "NOT_IMPLEMENTED":
        return []
    unverified = set(report.get("unverified_locations", []))
    return [location for location, _, _ in _acceptance_locations(plan) if location in unverified]


def acceptance_statement_hash(check):
    method = check["method"]
    if method.startswith(METHOD_PREFIX):
        method = json.loads(method[len(METHOD_PREFIX) :])
    return digest({"criterion": check["criterion"], "method": method})


def cli_acceptance_requirements(plan, locations):
    """The same check keeps its criterion, scoped work item, command and expected result."""
    return {
        (item_id, acceptance_statement_hash(check)): location
        for location, item_id, check in _acceptance_locations(plan)
        if location in locations
    }


def require_context_cli_publication(receipt, context, plan, basis_sequence):
    outcome = require_context_cli_delivery(receipt, context, plan, basis_sequence)
    locations = unresolved_cli_acceptance(receipt, plan)
    if locations:
        raise ReviewError(
            "CLI_DELIVERY_UNKNOWN",
            "显式 CLI 验收缺少独立证据。",
            locations=locations,
            guidance=(
                "先核对现有仓库和已接受证据。仍缺必要业务决定时用 ask_questions 提问；"
                "已由独立合同核实的工作可继续提交 partial。"
                "partial 只收录有源码依据的就绪任务，steps 为空或逐项对应这些任务的标题；"
                "需澄清内容放入 remaining_scope 与对应的问题 blocker。"
            ),
        )
    return outcome


def cli_publication_correction(receipt, context, plan, basis_sequence):
    try:
        require_context_cli_publication(receipt, context, plan, basis_sequence)
    except ReviewError as error:
        if error.code in {"CLI_DELIVERY_FAILED", "CLI_DELIVERY_UNKNOWN"}:
            return error
        raise
    return None
