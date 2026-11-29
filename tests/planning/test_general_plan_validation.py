"""Pure S3 plan-rule checks with hand-written inputs and literal expectations."""

import builtins
import copy
import io
import os
import socket
import sqlite3
import subprocess
import threading
from pathlib import Path

import httpx
import pytest
from sqlalchemy.engine import Engine

from specflow.contract_review.common import ReviewError
from specflow.planning.workflow import validate_general_plan


def baseline():
    acceptance = {
        "criterion": "配置结果符合用户目标",
        "method": "由用户在隔离环境核对",
        "evidence_refs": ["body-current"],
        "execution_status": "NOT_RUN",
    }
    plan = {
        "schema_version": "planning-plan.s2.v1",
        "goal": "使用已有配置完成当前用户目标",
        "constraints": ["仅规划当前输入范围"],
        "existing_behavior": ["已读取当前配置实现"],
        "recommendation": "按现有入口完成配置交接",
        "scope": ["当前用户的配置"],
        "tradeoffs": [],
        "failure_and_rollback": ["记录现值以供恢复"],
        "steps": ["核对现值后按计划验证"],
        "work_items": [
            {
                "id": "configure",
                "title": "核对配置",
                "purpose": "满足当前用户目标",
                "locations": ["settings.py"],
                "depends_on": [],
                "blockers": [],
                "readiness": "ready",
                "evidence_refs": ["body-current"],
                "acceptance": [copy.deepcopy(acceptance)],
                "execution_authorized": False,
            }
        ],
        "blockers": [],
        "remaining_scope": [],
        "changes": ["首次配置交接"],
        "evidence_refs": ["body-current"],
        "acceptance": [copy.deepcopy(acceptance)],
        "limitations": ["实际执行留待用户确认"],
        "execution_status": "NOT_RUN",
    }
    state = {
        "observations": [
            {
                "result": {
                    "tool": "read_file",
                    "evidence": [
                        {
                            "evidence_id": "body-current",
                            "path": "settings.py",
                            "start_line": 1,
                            "end_line": 2,
                            "excerpt": "current_setting = True\n",
                        }
                    ],
                }
            }
        ],
        "questions": {},
        "answers": {},
        "todos": {},
        "inheritance": {},
    }
    context = {
        "input_id": "input-current",
        "frozen": {"execution_profile": {"engine_version": "planning-engine.s3"}},
    }
    return plan, state, context


def forbidden_io(*args, **kwargs):
    pytest.fail("Plan-rule validation attempted external I/O")


@pytest.mark.parametrize(
    "case,delivery,expected_code",
    [
        ("valid_complete", "complete", None),
        ("no_body_even_with_valid_input_refs", "complete", "PLAN_EVIDENCE_INVALID"),
        ("pending_todo", "complete", "PLAN_NOT_READY"),
        ("foreign_evidence_reference", "complete", "PLAN_EVIDENCE_INVALID"),
        ("duplicate_work_item", "complete", "DEPENDENCY_INVALID"),
        ("cyclic_dependency", "complete", "DEPENDENCY_INVALID"),
        ("unanswered_blocking_question", "complete", "PLAN_NOT_READY"),
        ("partial_missing_remaining_scope", "partial", "PLAN_NOT_READY"),
    ],
    ids=[
        "valid_complete",
        "no_body_even_with_valid_input_refs",
        "pending_todo",
        "foreign_evidence_reference",
        "duplicate_work_item",
        "cyclic_dependency",
        "unanswered_blocking_question",
        "partial_missing_remaining_scope",
    ],
)
def test_general_plan_rules_are_pure(monkeypatch, case, delivery, expected_code):
    plan, state, context = copy.deepcopy(baseline())
    if case == "no_body_even_with_valid_input_refs":
        state["observations"] = [{"result": {"tool": "list_tree", "evidence": []}}]
        plan["evidence_refs"] = ["input-current"]
        for item in plan["work_items"]:
            item["evidence_refs"] = ["input-current"]
            for acceptance in item["acceptance"]:
                acceptance["evidence_refs"] = ["input-current"]
        for acceptance in plan["acceptance"]:
            acceptance["evidence_refs"] = ["input-current"]
    elif case == "pending_todo":
        state["todos"] = {
            "investigate": {
                "id": "investigate",
                "objective": "补齐一个源码依据",
                "finish_condition": "核对当前正文",
                "depends_on": [],
                "question_ids": [],
                "status": "pending",
            }
        }
    elif case == "foreign_evidence_reference":
        plan["evidence_refs"] = ["foreign-evidence"]
    elif case == "duplicate_work_item":
        plan["work_items"].append(copy.deepcopy(plan["work_items"][0]))
    elif case == "cyclic_dependency":
        plan["work_items"][0]["depends_on"] = ["configure"]
    elif case == "unanswered_blocking_question":
        state["questions"] = {
            "policy": {
                "id": "policy",
                "prompt": "是否扩大操作范围？",
                "consequences": "决定适用对象",
                "options": ["扩大", "维持"],
                "status": "open",
                "blocking": True,
                "revision": 1,
            }
        }
    before = copy.deepcopy((plan, state, context))
    result, actual_code = None, None
    with monkeypatch.context() as guard:
        for target, attribute in (
            (builtins, "open"),
            (io, "open"),
            (Path, "open"),
            (os, "open"),
            (sqlite3, "connect"),
            (sqlite3.dbapi2, "connect"),
            (Engine, "connect"),
            (socket, "socket"),
            (socket, "getaddrinfo"),
            (socket, "gethostbyname"),
            (socket, "gethostbyname_ex"),
            (subprocess, "run"),
            (subprocess, "Popen"),
            (threading.Thread, "start"),
            (httpx.Client, "send"),
            (httpx.AsyncClient, "send"),
        ):
            guard.setattr(target, attribute, forbidden_io)
        try:
            result = validate_general_plan(plan, state, context, delivery)
        except ReviewError as error:
            actual_code = error.code
    assert actual_code == expected_code
    assert (plan, state, context) == before
    if case == "valid_complete":
        assert result["goal"] == "使用已有配置完成当前用户目标"
        assert result["execution_status"] == "NOT_RUN"
        assert result["work_items"][0]["execution_authorized"] is False
