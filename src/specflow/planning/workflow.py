"""S2 business actions and bounded loop on the existing physical execution ledger."""

import json
import time

from specflow.business_sql import sql_for
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.contract_review.sources import strict_json
from specflow.planning.action_sources import reconcile_plan
from specflow.planning.cli_delivery import (
    acceptance_statement_hash,
    cli_acceptance_requirements,
    cli_publication_correction,
    unresolved_cli_acceptance,
)
from specflow.planning.knowledge import originals
from specflow.planning.protocol import GeneralPlan, ReviewResult, action_adapter
from specflow.planning.questions import (
    applicable_answers,
    apply_todos,
    check_refs,
    ready_todos,
    unresolved,
    validate_graph,
)
from specflow.planning.runner import PlanningRunner
from specflow.planning.search_feedback import (
    repeat_search_feedback,
    schema_feedback,
    search_progress,
)
from specflow.planning.service import ToolPreflightError


def current_search_progress(service, conn, context, state):
    arguments = {}
    for observation in state["observations"]:
        if observation["result"].get("tool") != "search":
            continue
        row = service.store.row(
            conn,
            (
                "SELECT c.body FROM contract_review_calls c JOIN "
                "contract_review_jobs j ON j.id=c.job_id WHERE "
                "c.id=:id AND j.review_id=:review AND "
                "j.input_id=:input"
            ),
            id=observation["call_id"],
            review=context["review_id"],
            input=context["input_id"],
        )
        if row:
            arguments[observation["call_id"]] = json.loads(row["body"])["projection"]["payload"][
                "arguments"
            ]
    blockers = unresolved(state, blocking_only=True)
    return search_progress(
        state["observations"],
        arguments,
        todos=state["todos"].values(),
        unanswered_blockers=[state["questions"][key] for key in sorted(blockers)],
    )


# Only model-authored format/reference/business mistakes may use the existing
# single correction. Infrastructure, permission, budget and unknown errors stop.
CORRECTABLE_ACCEPTANCE_CODES = frozenset(
    {
        "ACTION_SCHEMA_INVALID",
        "ACTION_NOT_ALLOWED",
        "DEPENDENCY_INVALID",
        "PLAN_READINESS_INVALID",
        "PLAN_REVIEW_INVALID",
        "PLAN_EVIDENCE_INVALID",
        "PLAN_NOT_READY",
        "PLAN_ACTION_SOURCE_UNCLEAR",
        "CLI_DELIVERY_FAILED",
        "CLI_DELIVERY_UNKNOWN",
        "CANCELLED_ITEM_REVIVED",
        "INHERITANCE_INCOMPLETE",
        "INHERITANCE_INVALID",
        "NO_PROGRESS",
        "QUESTION_REVISION_LIMIT",
        "KNOWLEDGE_NOT_RETRIEVED",
        "KNOWLEDGE_CURRENT_SOURCE_REQUIRED",
        "KNOWLEDGE_PROVENANCE_INVALID",
        "KNOWLEDGE_IDEMPOTENCY_CONFLICT",
        "CONFLICT_FOLLOWUP_KIND_INVALID",
        "CONFLICT_FOLLOWUP_INVALID",
        "CONFLICT_SCOPE_DISJOINT",
        "CONFLICT_SOURCE_STALE",
        "CONFLICT_ID_REUSED",
    }
)


def delivery_feedback(state, plan, delivery):
    """Describe actual unresolved obligations without deciding their completion."""
    gaps = {
        "pending_todo_ids": sorted(
            key for key, item in state["todos"].items() if item["status"] == "pending"
        ),
        "pending_inheritance_item_ids": sorted(
            key
            for key, item in state["inheritance"].items()
            if item["outcome"] in ("pending", "clarify")
        ),
        "unanswered_blocking_question_ids": sorted(unresolved(state, blocking_only=True)),
        "blocked_work_item_ids": [
            item["id"]
            for item in plan.get("work_items", [])
            if item.get("readiness") != "ready" or item.get("blockers")
        ],
        "plan_blocker_ids": plan.get("blockers", []),
        "uncovered_blocking_question_ids": sorted(
            unresolved(state, blocking_only=True) - set(plan.get("blockers", []))
        ),
    }
    return {
        "code": "PLAN_NOT_READY",
        "delivery": delivery,
        "reason": "部分方案必须明确剩余范围并覆盖当前关键未答问题。"
        if delivery == "partial"
        else "完整方案仍有未完成调查、继承复核或政策阻塞。",
        **{key: items[:20] for key, items in gaps.items()},
        "remaining_scope_count": len(plan.get("remaining_scope", [])),
        "missing_remaining_scope": delivery == "partial" and not plan.get("remaining_scope"),
        "truncation": {key: len(items) > 20 for key, items in gaps.items()},
        "guidance": (
            "补充真实remaining_scope，将未覆盖的关键未答问题列入blockers；"
            "保留尚未解决的义务，不得伪造解除阻塞或完整交付。"
            if delivery == "partial"
            else "先解决列出的真实缺口；调查实际完成后用record_progress记录done和有依据的结论，"
            "继承项明确复核去向，再提交完整候选。未解决时保留阻塞，不得伪造完成。"
        ),
    }


def resumed_delivery_feedback(service, conn, context, sequence, state):
    """Read the latest failed attempt only; never adopt or replay its result."""
    prior = service.store.row(
        conn,
        (
            "SELECT `id`,`review_id`,`input_id`,`attempt_no`,"
            "`status`,`owner_boot_id`,`attempt_token`,"
            "`started_at`,`deadline`,`finished_at`,`body`,"
            "`error_code`,`created_at`,`record_bytes` FROM "
            "contract_review_jobs WHERE review_id=:review "
            "AND id!=:job ORDER BY attempt_no DESC LIMIT 1"
        ),
        review=context["review_id"],
        job=context["job_id"],
    )
    if (
        prior is None
        or prior["input_id"] != context["input_id"]
        or prior["status"] != "failed"
        or prior["error_code"] != "PLAN_NOT_READY"
    ):
        return None
    call = service.store.row(
        conn,
        (
            "SELECT c.`id`,c.`job_id`,c.`step_id`,"
            "c.`physical_retry_no`,c.`status`,c.`body`,"
            "c.`version`,s.role FROM contract_review_calls c "
            "JOIN contract_review_steps s ON s.id=c.step_id "
            "WHERE c.job_id=:job ORDER BY s.step_seq DESC,"
            "c.physical_retry_no DESC LIMIT 1"
        ),
        job=prior["id"],
    )
    if call is None or call["status"] != "rejected" or call["role"] != "analysis":
        return None
    body = json.loads(call["body"])
    if (
        body.get("review_id") != context["review_id"]
        or body.get("input_id") != context["input_id"]
        or body.get("kind") != "model"
        or body.get("local_io_state") != "quiesced"
        or body.get("remote_outcome") != "known"
        or body.get("was_unknown")
        or body.get("acceptance", {}).get("accepted") is not False
        or body["acceptance"].get("reason") != "PLAN_NOT_READY"
        or body.get("projection", {}).get("role") != "analysis"
        or body.get("usage_reserved") != {"input_tokens": 0, "output_tokens": 0}
        or any(
            type(body.get("usage", {}).get(key)) is not int
            for key in ("input_tokens", "output_tokens")
        )
    ):
        return None
    projected = json.loads(body["projection"]["payload"]["messages"][1]["content"])
    if (
        projected.get("input_id") != context["input_id"]
        or projected.get("checkpoint_sequence") != sequence
    ):
        return None
    action = strict_json(body["result"]["content"])
    if action.get("action") != "propose_plan":
        return None
    return {
        **delivery_feedback(state, action["plan"], action["delivery"]),
        "source_call_id": call["id"],
        "checkpoint_sequence": sequence,
    }


def validate_general_plan(value, state, context, delivery):
    plan = GeneralPlan.model_validate(value).model_dump()
    refs = list(plan["evidence_refs"])
    items = {item["id"]: item for item in plan["work_items"]}
    if len(items) != len(plan["work_items"]):
        raise ReviewError("DEPENDENCY_INVALID", "重复实施任务ID。", 422)
    validate_graph(items)
    unknown = unresolved(state)
    if not set(plan["blockers"]) <= unknown:
        raise ReviewError("PLAN_READINESS_INVALID", "方案阻塞引用未知或已解答问题。", 422)
    for item in items.values():
        if not set(item["blockers"]) <= unknown or item["readiness"] != (
            "blocked" if item["blockers"] else "ready"
        ):
            raise ReviewError("PLAN_READINESS_INVALID", "任务信息就绪状态与未答问题不符。", 422)
        refs.extend(item["evidence_refs"])
        for acceptance in item["acceptance"]:
            refs.extend(acceptance["evidence_refs"])
    for acceptance in plan["acceptance"]:
        refs.extend(acceptance["evidence_refs"])
    check_refs(refs, context, state)
    if not any(
        item["result"].get("tool") in ("read_file", "read_document")
        and item["result"].get("evidence")
        for item in state["observations"]
    ):
        raise ReviewError("PLAN_EVIDENCE_INVALID", "方案需要实际接受的正文读取。", 422)
    if delivery == "complete":
        if any(item["readiness"] != "ready" or item["blockers"] for item in items.values()):
            raise ReviewError("PLAN_NOT_READY", "实施任务仍有信息阻塞，不能完整交付。", 422)
        if (
            unresolved(state, blocking_only=True)
            or plan["blockers"]
            or plan["remaining_scope"]
            or any(
                item["outcome"] in ("pending", "clarify") for item in state["inheritance"].values()
            )
            or any(item["status"] == "pending" for item in state["todos"].values())
        ):
            raise ReviewError(
                "PLAN_NOT_READY", "未答政策、调查或整体复核未完成，不能完整交付。", 422
            )
        for item in state["inheritance"].values():
            if item["kind"] == "work_item":
                retained = item["source_id"] in items
                if retained and item["outcome"] == "cancelled":
                    raise ReviewError(
                        "CANCELLED_ITEM_REVIVED", "已取消任务不能恢复为活跃任务。", 422
                    )
                if retained != (item["outcome"] != "cancelled"):
                    raise ReviewError("INHERITANCE_INCOMPLETE", "旧实施任务未按复核去向交代。", 422)
    elif not plan["remaining_scope"] or not unresolved(state, blocking_only=True) <= set(
        plan["blockers"]
    ):
        raise ReviewError("PLAN_NOT_READY", "partial必须明确剩余范围及关键未答阻塞。", 422)
    for key in items:
        inherited = state["inheritance"].get("work_item:" + key)
        if inherited and inherited["outcome"] == "cancelled":
            raise ReviewError("CANCELLED_ITEM_REVIVED", "已取消实施任务不能重新变为当前任务。", 422)
    return plan


def grounded_candidate(conn, service, context, state, raw_plan, delivery):
    """Read-only current-source normalization shared by preflight and acceptance."""
    plan = GeneralPlan.model_validate(raw_plan).model_dump()
    source_basis = None
    if context["frozen"]["execution_profile"].get("governance_version"):
        entries, source_basis = service.knowledge.plan_sources_in_tx(conn, context, state)
        plan = reconcile_plan(
            plan,
            entries,
            [context["frozen"]["request"], *[item["text"] for item in applicable_answers(state)]],
            [item["excerpt"] for item in originals(state).values()],
        )
    return validate_general_plan(plan, state, context, delivery), source_basis


def _cli_clarification_drafts(conn, service, context):
    drafts = service.store.rows(
        conn,
        "SELECT body FROM planning_candidates WHERE review_id=:review AND input_id=:input "
        "ORDER BY basis_sequence DESC",
        review=context["review_id"],
        input=context["input_id"],
    )
    for draft in drafts:
        body = json.loads(draft["body"])
        if unresolved_cli_acceptance(body.get("cli_delivery_receipt"), body["plan"]):
            yield body


def validate_cli_clarification_complete(conn, service, context, plan, receipt, *, proposing=False):
    """An unchecked business requirement stays in force for the entire input."""
    pending = {}
    for draft in _cli_clarification_drafts(conn, service, context):
        locations = unresolved_cli_acceptance(draft["cli_delivery_receipt"], draft["plan"])
        pending.update(cli_acceptance_requirements(draft["plan"], locations))
    if not pending:
        return
    report = receipt["report"] if receipt else {}
    supported = {
        check["location"] for check in report.get("checks", []) if check["outcome"] == "PASS"
    }
    if proposing:
        supported.update(unresolved_cli_acceptance(receipt, plan))
    remaining = pending.keys() - cli_acceptance_requirements(plan, supported).keys()
    if remaining:
        raise ReviewError(
            "CLI_DELIVERY_UNKNOWN",
            "同一输入的待核验收缺少同一要求的独立证明。",
            locations=sorted({pending[key] for key in remaining}),
            guidance="保留原验收要求并补充独立证据，或用 ask_questions 取得用户回答生成新输入。",
        )


def _verified_clarification_work(draft, state, new_proof=None):
    receipt, plan = draft["cli_delivery_receipt"], draft["plan"]
    report = receipt["report"]
    outcomes = {check["location"]: check["outcome"] for check in report["checks"]}
    unavailable = set(report["unverified_locations"])
    unavailable.update(location for location, outcome in outcomes.items() if outcome != "PASS")
    sources = set(originals(state))
    unknown = set(unresolved_cli_acceptance(receipt, plan))
    proved_later = set()
    if new_proof:
        for index, item in enumerate(plan["work_items"]):
            statements = new_proof.get(_clarification_work_signature(item), set())
            for check, row in enumerate(item["acceptance"]):
                location = f"work_items[{index}].acceptance[{check}]"
                if (
                    location in unknown
                    and outcomes.get(location, "UNKNOWN") == "UNKNOWN"
                    and acceptance_statement_hash(row) in statements
                ):
                    proved_later.add(location)
        unavailable.difference_update(proved_later)
    unassigned = {
        row["method"]
        for index, row in enumerate(plan["acceptance"])
        if f"acceptance[{index}]" in unknown
    } - {
        row["method"]
        for index, item in enumerate(plan["work_items"])
        for check, row in enumerate(item["acceptance"])
        if f"work_items[{index}].acceptance[{check}]" in unknown
    }
    eligible = {}
    for index, item in enumerate(plan["work_items"]):
        path = f"work_items[{index}]"
        prefix = f"{path}.acceptance["
        verified_text = {
            row["criterion"]
            for check, row in enumerate(item["acceptance"])
            if (location := f"{prefix}{check}]") in proved_later or outcomes.get(location) == "PASS"
        }
        if (
            item["readiness"] == "ready"
            and sources.intersection(item["evidence_refs"])
            and not any(location.startswith(prefix) for location in unavailable)
            and (not unassigned or verified_text)
            and all(
                f"plan.{path}.{field}" not in unavailable or item[field] in verified_text
                for field in ("title", "purpose")
            )
        ):
            eligible[item["id"]] = item
    return _dependency_closed_work(eligible)


def _dependency_closed_work(items):
    # An unverified ancestor keeps its downstream work out of the partial.
    ready = {}
    while True:
        newly_ready = {
            key: item
            for key, item in items.items()
            if key not in ready and set(item["depends_on"]) <= ready.keys()
        }
        if not newly_ready:
            return ready
        ready.update(newly_ready)


def _cli_partial_scope(conn, service, context, state):
    drafts = _cli_clarification_drafts(conn, service, context)
    latest = next(drafts, None)
    if latest is None:
        return None, {}
    independent = _verified_clarification_work(latest, state)
    passed = {
        check["location"]
        for check in latest["cli_delivery_receipt"]["report"]["checks"]
        if check["outcome"] == "PASS"
    }
    # Only the latest independently verified version of the same work can clear older missing proof.
    new_proof = {
        _clarification_work_signature(item): {
            acceptance_statement_hash(row)
            for check, row in enumerate(item["acceptance"])
            if f"work_items[{index}].acceptance[{check}]" in passed
        }
        for index, item in enumerate(latest["plan"]["work_items"])
        if item["id"] in independent
    }
    for draft in drafts:
        earlier = _verified_clarification_work(draft, state, new_proof)
        independent = _merge_clarification_dependencies(
            independent, earlier, draft["plan"]["work_items"], latest["plan"]["work_items"]
        )
    return latest, _dependency_closed_work(independent)


def _clarification_work_signature(item):
    return (
        item["title"],
        item["purpose"],
        tuple(sorted(set(item["locations"]))),
        tuple(sorted({acceptance_statement_hash(row) for row in item["acceptance"]})),
    )


def _merge_clarification_dependencies(independent, earlier_ready, earlier_items, current_items):
    earlier_signatures = {item["id"]: _clarification_work_signature(item) for item in earlier_items}
    current_signatures = {item["id"]: _clarification_work_signature(item) for item in current_items}
    aliases = {
        old_id: [key for key, signature in current_signatures.items() if signature == old_signature]
        for old_id, old_signature in earlier_signatures.items()
    }
    retained = {}
    for key, item in independent.items():
        prior_ids = [old_id for old_id, names in aliases.items() if old_id == key or key in names]
        if any(old_id not in earlier_ready for old_id in prior_ids):
            continue
        dependencies = dict.fromkeys(item["depends_on"])
        for old_id in prior_ids:
            for dependency in earlier_ready[old_id]["depends_on"]:
                # Prefer the same ID, then a unique body match. An ambiguous match stays blocked.
                if dependency in current_signatures:
                    dependencies[dependency] = None
                elif len(aliases[dependency]) == 1:
                    dependencies[aliases[dependency][0]] = None
                else:
                    dependencies[dependency] = None
        retained[key] = {**item, "depends_on": list(dependencies)}
    return retained


def validate_cli_clarification_partial(conn, service, context, state, plan, receipt):
    """Keep active work separate when this input has a draft with unverified CLI acceptance."""
    draft, independent = _cli_partial_scope(conn, service, context, state)
    if draft is None:
        return
    if not unresolved(state, blocking_only=True):
        raise ReviewError(
            "CLI_DELIVERY_UNKNOWN",
            "发布关键 CLI 验收的 partial 前需要登记待答澄清问题。",
            guidance="用 ask_questions 登记尚缺的业务决定。",
        )
    items = plan["work_items"]
    titles = {item["title"] for item in items}
    unverified = receipt["report"]["unverified_locations"] if receipt else []
    blocked_ids = {item["id"] for item in items if item["readiness"] != "ready"}
    if any(
        item["readiness"] == "ready" and blocked_ids.intersection(item["depends_on"])
        for item in items
    ):
        raise ReviewError("PLAN_READINESS_INVALID", "就绪任务依赖尚未就绪的任务。", 422)
    if (
        not items
        or blocked_ids
        or any(item != independent.get(item["id"]) for item in items)
        or not set(plan["steps"]) <= titles
        or ("plan.recommendation" in unverified and plan["recommendation"] not in titles)
    ):
        raise ReviewError(
            "CLI_DELIVERY_UNKNOWN",
            "partial 需要有源码依据的独立就绪任务，操作步骤只能对应这些任务。",
            guidance="将待澄清、依赖待澄清的任务移入 remaining_scope，保留问题 blocker。",
        )


def current_candidate_can_revise(conn, service, context, state):
    row = service.store.row(
        conn,
        "SELECT r.body AS verdict,c.body,c.basis_sequence FROM planning_reviews r "
        "JOIN planning_candidates c ON c.id=r.candidate_id "
        "WHERE r.id=:review AND c.id=:candidate",
        review=state["review_id"],
        candidate=state["candidate_id"],
    )
    if row is None:
        return False
    outcome = json.loads(row["verdict"])["outcome"]
    if outcome != "accept":
        return outcome == "revise"
    body = json.loads(row["body"])
    return (
        cli_publication_correction(
            body.get("cli_delivery_receipt"), context, body["plan"], row["basis_sequence"]
        )
        is not None
    )


def apply_action_in_tx(conn, service, ledger, context, state, action, sequence):
    before = digest(state)
    kind = action["action"]
    if kind in ("ask_questions", "record_progress") and state["candidate_id"]:
        if not current_candidate_can_revise(conn, service, context, state):
            raise ReviewError("ACTION_NOT_ALLOWED", "候选复核期间不能改变业务依据。")
        state["candidate_id"], state["review_id"] = None, None
    if kind == "read_tool":
        if state["pending_tool"]:
            raise ReviewError("ACTION_NOT_ALLOWED", "存在未完成工具意图。")
        if state["candidate_id"] and state["review_id"] is None:
            raise ReviewError("ACTION_NOT_ALLOWED", "完整候选需先复核。")
        job_row = ledger.fence(conn, context)
        job, account = json.loads(job_row["body"]), ledger.account(conn, context["review_id"])
        if (
            job["tool_actions"] >= context["frozen"]["execution_profile"]["tool_action_limit"]
            or account["tool_actions"] >= account["grant"]["tool_actions"]
        ):
            raise ReviewError("BUDGET_EXHAUSTED", "资料动作预算耗尽。")
        service.preflight_tool_in_tx(conn, context, action["arguments"])
        if (
            context["frozen"]["execution_profile"]["engine_version"] == "planning-engine.s3"
            and action["arguments"]["tool"] == "search"
        ):
            feedback = repeat_search_feedback(
                action["arguments"], current_search_progress(service, conn, context, state)
            )
            if feedback:
                raise ToolPreflightError(
                    "NO_PROGRESS", "同一固定输入的精确搜索页没有新增覆盖。", 422, **feedback
                )
        job["tool_actions"] += 1
        account["tool_actions"] += 1
        ledger.save_account(conn, context["review_id"], account)
        service.store.execute(
            conn,
            "UPDATE contract_review_jobs SET body=:body WHERE id=:id",
            id=context["job_id"],
            body=canonical(job),
        )
        state["pending_tool"] = {
            "intent_call_id": context["accepting_call_id"],
            "arguments": action["arguments"],
        }
        service.store.execute(
            conn,
            (
                "INSERT INTO contract_review_budget_entries (id,"
                "review_id,job_id,call_id,body) VALUES (:id,"
                ":review,:job,:call,:body)"
            ),
            id=context["accepting_call_id"] + ":tool_action",
            review=context["review_id"],
            job=context["job_id"],
            call=context["accepting_call_id"],
            body=canonical({"tool_actions": 1}),
        )
        state["candidate_id"], state["review_id"] = None, None
    elif kind == "ask_questions":
        for question in action["questions"]:
            inherited = state["inheritance"].get("question:" + question["id"])
            if (
                inherited
                and inherited["outcome"] == "cancelled"
                and question["status"] != "withdrawn"
            ):
                raise ReviewError("CANCELLED_ITEM_REVIVED", "已取消问题不能复活。", 422)
            service.questions.upsert_in_tx(conn, context, state, question)
        apply_todos(state, action["todos"])
        if context["frozen"]["execution_profile"].get("governance_version"):
            service.governance.conflicts_in_tx(
                conn, context, state, action.get("conflict_proposals", [])
            )
    elif kind == "record_progress":
        if context["frozen"]["execution_profile"]["engine_version"] == "planning-engine.s3":
            service.knowledge.propose_in_tx(
                conn, context, state, action.get("memory_proposals", [])
            )
            service.knowledge.use_in_tx(conn, context, state, action.get("memory_uses", []))
        for conclusion in action["conclusions"]:
            check_refs(conclusion["evidence_refs"], context, state)
            inherited = state["inheritance"].get("conclusion:" + conclusion["id"])
            if inherited and inherited["outcome"] == "cancelled":
                raise ReviewError("CANCELLED_ITEM_REVIVED", "已取消结论不能复活。", 422)
            state["conclusions"][conclusion["id"]] = conclusion
        apply_todos(state, action["todos"])
        for supplied in action["dispositions"]:
            item = state["inheritance"].get(supplied["item_id"])
            if (
                item is None
                or item["outcome"] == "cancelled"
                and supplied["outcome"] != "cancelled"
            ):
                raise ReviewError("INHERITANCE_INVALID", "复核引用未知条目或复活取消项。", 422)
            item.update(outcome=supplied["outcome"], reason=supplied["reason"])
            if supplied["outcome"] == "cancelled":
                key = item["source_id"]
                if item["kind"] == "question":
                    state["questions"][key]["status"] = "withdrawn"
                elif item["kind"] == "todo":
                    state["todos"][key]["status"] = "cancelled"
                else:
                    state["conclusions" if item["kind"] == "conclusion" else "delivery_items"].pop(
                        key, None
                    )
        if context["frozen"]["execution_profile"].get("governance_version"):
            service.governance.conflicts_in_tx(
                conn, context, state, action.get("conflict_proposals", [])
            )
    else:
        plan, source_basis = grounded_candidate(
            conn, service, context, state, action["plan"], action["delivery"]
        )
        cli_receipt = context.get("cli_delivery_receipt")
        cli_blocker = cli_publication_correction(cli_receipt, context, plan, sequence)
        if action["delivery"] == "complete":
            validate_cli_clarification_complete(
                conn, service, context, plan, cli_receipt, proposing=True
            )
            if state["candidate_count"] >= 2:
                raise ReviewError("PLAN_REVIEW_EXHAUSTED", "最多一次完整候选修订。")
            if state["candidate_id"] and not current_candidate_can_revise(
                conn, service, context, state
            ):
                raise ReviewError("ACTION_NOT_ALLOWED", "未得到返工依据不能替换完整候选。")
            state["revisions"] = int(state["candidate_count"] > 0)
            state["candidate_count"] += 1
        else:
            validate_cli_clarification_partial(conn, service, context, state, plan, cli_receipt)
            if cli_blocker:
                raise cli_blocker
        candidate_id = identity("pcandidate")
        body = {"delivery": action["delivery"], "plan": plan}
        if source_basis:
            body["source_basis"] = source_basis
        if cli_receipt is not None:
            body["cli_delivery_receipt"] = cli_receipt
        # A draft with a known host blocker goes to Reviewer without adding unverified work
        # to the inherited responsibilities. Accepted work still persists across inputs.
        for item in plan["work_items"] if cli_blocker is None else []:
            state["delivery_items"][item["id"]] = item
            item_id = "work_item:" + item["id"]
            state["inheritance"].setdefault(
                item_id,
                {
                    "item_id": item_id,
                    "origin_input_id": context["input_id"],
                    "kind": "work_item",
                    "source_id": item["id"],
                    "outcome": "kept",
                    "reason": "当前输入已接受的候选任务；省略不代表取消。",
                },
            )
        service.store.execute(
            conn,
            (
                "INSERT INTO planning_candidates (id,review_id,"
                "input_id,content_hash,rules_version,"
                "basis_sequence,body) VALUES (:id,:review,:input,"
                ":hash,:rules,:basis,:body)"
            ),
            id=candidate_id,
            review=context["review_id"],
            input=context["input_id"],
            hash=digest(body),
            rules=context["runtime"].rules_version,
            basis=sequence,
            body=canonical(body),
        )
        state["candidate_id"], state["review_id"] = candidate_id, None
    if digest(state) == before:
        raise ReviewError("NO_PROGRESS", "空更新或重复内容没有新增进度。", 422)


class S2Runner(PlanningRunner):
    def capture(self, call_id, result):
        # Original-call persistence survives a newer business input. It never
        # touches its checkpoint, phase or accepted marker.
        with self.store.transaction() as conn:
            self.ledger.owner(conn)
            row = self.store.row(
                conn,
                (
                    "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                    "c.`physical_retry_no`,c.`status`,c.`body`,"
                    "c.`version`,j.attempt_token,j.input_id FROM "
                    "contract_review_calls c JOIN "
                    "contract_review_jobs j ON j.id=c.job_id WHERE "
                    "c.id=:id AND c.job_id=:job"
                ),
                id=call_id,
                job=self.context["job_id"],
            )
            if row is None or row["attempt_token"] != self.context["attempt_token"]:
                raise ReviewError("STALE_EXECUTION", "原调用身份不匹配。")
            body = json.loads(row["body"])
            if (
                body["owner_boot_id"] != self.ledger.boot_id
                or body["local_io_state"] != "quiesced"
                or body["acceptance"] is not None
                or row["input_id"] != self.context["input_id"]
            ):
                raise ReviewError("STALE_EXECUTION", "原调用尚不可持久保存。")
            if body["result"] == result:
                return
            if body["result"] is not None and body["result"] != result:
                raise ReviewError("ACCEPTANCE_ID_REUSED", "原调用已有其他正文。")
            body["result"] = result
            body["was_unknown"] = body.get("was_unknown", False) or row["status"] == "UNKNOWN"
            self.store.reserve_records(
                conn, len(canonical(result).encode()), self.context["job_id"]
            )
            self.store.execute(
                conn,
                (
                    "UPDATE contract_review_calls SET "
                    "status='response_recorded',body=:body,"
                    "version=version+1 WHERE id=:id"
                ),
                id=call_id,
                body=canonical(body),
            )

            self.store.event(
                conn,
                self.context["review_id"],
                self.context["input_id"],
                self.context["job_id"],
                "planning_raw_response_recorded",
                {"previous_status": row["status"], "result_hash": digest(result)},
                call_id=call_id,
            )

    def recover_model_response(self, sequence):
        with self.store.read() as conn:
            unknown = self.store.row(
                conn,
                (
                    "SELECT c.id FROM contract_review_calls c JOIN "
                    "contract_review_jobs j ON j.id=c.job_id WHERE "
                    "j.review_id=:review AND j.input_id=:input AND "
                    "c.status='UNKNOWN' LIMIT 1"
                ),
                review=self.context["review_id"],
                input=self.context["input_id"],
            )
            if unknown:
                raise ReviewError("CALL_RESULT_UNKNOWN", "同输入UNKNOWN不得自动重派。")
            prior = self.store.row(
                conn,
                sql_for(
                    conn,
                    (
                        "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                        "c.`physical_retry_no`,c.`status`,c.`body`,"
                        "c.`version`,s.role FROM contract_review_calls c "
                        "JOIN contract_review_jobs j ON j.id=c.job_id "
                        "JOIN contract_review_steps s ON s.id=c.step_id "
                        "WHERE j.review_id=:review AND j.input_id=:input "
                        "AND c.status='response_recorded' AND "
                        "json_extract(c.body,'$.kind')='model' ORDER BY "
                        "j.attempt_no,s.step_seq LIMIT 1"
                    ),
                    (
                        "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                        "c.`physical_retry_no`,c.`status`,c.`body`,"
                        "c.`version`,s.role FROM contract_review_calls c "
                        "JOIN contract_review_jobs j ON j.id=c.job_id "
                        "JOIN contract_review_steps s ON s.id=c.step_id "
                        "WHERE j.review_id=:review AND j.input_id=:input "
                        "AND c.status='response_recorded' AND CASE WHEN "
                        "JSON_TYPE(JSON_EXTRACT(c.body,'$.kind'))=BINARY "
                        "'STRING' THEN JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                        "'$.kind')) END COLLATE utf8mb4_0900_bin='model' "
                        "ORDER BY j.attempt_no,s.step_seq LIMIT 1"
                    ),
                ),
                review=self.context["review_id"],
                input=self.context["input_id"],
            )
        if prior is None:
            return False
        body = json.loads(prior["body"])
        kind = prior["role"] if prior["role"] in ("review", "summary") else "action"
        raw = strict_json(body["result"]["content"])
        if kind == "summary":
            from specflow.planning.governance_protocol import SummaryResult

            value = SummaryResult.model_validate(raw).model_dump()
        else:
            value = (
                ReviewResult.model_validate(raw).model_dump()
                if kind == "review"
                else action_adapter(self.context["frozen"]).validate_python(raw).model_dump()
            )
        self.accept(prior["id"], body["result"], kind, value, sequence)
        return True

    def finish(self, phase, reason):
        with self.store.transaction() as conn:
            job = self.ledger.fence(conn, self.context)
            self.store.execute(
                conn,
                ("UPDATE planning_requests SET phase=:phase,reason=:reason WHERE review_id=:id"),
                id=self.context["review_id"],
                phase=phase,
                reason=reason,
            )
            self.store.execute(
                conn,
                ("UPDATE contract_review_jobs SET status='completed',finished_at=:at WHERE id=:id"),
                id=job["id"],
                at=now(),
            )
            self.store.execute(
                conn,
                ("UPDATE contract_reviews SET status=:phase,version=version+1 WHERE id=:id"),
                id=self.context["review_id"],
                phase=phase,
            )
            self.ledger.settle_time(conn, job, time.monotonic() - self.context["started_monotonic"])
            self.store.event(
                conn,
                self.context["review_id"],
                self.context["input_id"],
                job["id"],
                "planning_" + phase,
                {"reason": reason},
            )

    def settle_stopped(self):
        with self.store.transaction() as conn:
            self.ledger.owner(conn)
            job = self.store.row(
                conn,
                (
                    "SELECT `id`,`review_id`,`input_id`,`attempt_no`,"
                    "`status`,`owner_boot_id`,`attempt_token`,"
                    "`started_at`,`deadline`,`finished_at`,`body`,"
                    "`error_code`,`created_at`,`record_bytes` FROM "
                    "contract_review_jobs WHERE id=:id"
                ),
                id=self.context["job_id"],
            )
            self.ledger.owner(conn)
            if job["status"] in ("completed", "interrupted", "failed") and self.ledger.job_quiesced(
                conn, job["id"]
            ):
                body = json.loads(job["body"])
                if "time_reserved" in body:
                    self.ledger.settle_time(
                        conn, job, time.monotonic() - self.context["started_monotonic"]
                    )

    def run(self):
        from specflow.planning.plans import publish_plan_in_tx

        context = self.context
        context["started_monotonic"] = time.monotonic()
        correction, feedback = 0, None
        schema_details = None
        resume_feedback_loaded = False
        try:
            while True:
                if self.worker.stop_event.is_set():
                    raise ReviewError("INTERRUPTED", "宿主关闭。")
                with self.store.read() as conn:
                    self.ledger.fence(conn, context)
                    cp, state = self.service.checkpoint(conn, context["review_id"])
                    if not resume_feedback_loaded:
                        job = self.ledger.fence(conn, context)
                        if json.loads(job["body"]).get("resume"):
                            feedback = resumed_delivery_feedback(
                                self.service, conn, context, cp["sequence"], state
                            )
                        resume_feedback_loaded = True
                    candidate = (
                        self.store.row(
                            conn,
                            "SELECT * FROM planning_candidates WHERE id=:id",
                            id=state["candidate_id"],
                        )
                        if state["candidate_id"]
                        else None
                    )
                    review = (
                        self.store.row(
                            conn,
                            "SELECT * FROM planning_reviews WHERE id=:id",
                            id=state["review_id"],
                        )
                        if state["review_id"]
                        else None
                    )
                sequence = cp["sequence"]
                if self.recover_model_response(sequence):
                    correction, feedback, schema_details = 0, None, None
                    continue
                if state["pending_tool"]:
                    self.tool(state["pending_tool"], sequence)
                    continue
                cli_blocker = None
                if candidate:
                    body = json.loads(candidate["body"])
                    verdict = json.loads(review["body"]) if review else None
                    accepted = verdict and verdict["outcome"] == "accept"
                    if accepted:
                        cli_blocker = cli_publication_correction(
                            body.get("cli_delivery_receipt"),
                            context,
                            body["plan"],
                            candidate["basis_sequence"],
                        )
                        if (
                            cli_blocker
                            and cli_blocker.code == "CLI_DELIVERY_FAILED"
                            and state["revisions"] >= 1
                        ):
                            raise cli_blocker
                    if body["delivery"] == "partial" or accepted and cli_blocker is None:
                        with self.store.transaction() as conn:
                            result = publish_plan_in_tx(
                                conn,
                                self.service,
                                self.ledger,
                                context,
                                "publish:" + candidate["id"],
                                candidate["id"],
                                review["id"] if review else None,
                                sequence,
                                time.monotonic() - context["started_monotonic"],
                            )
                        if result["job_finished"]:
                            return
                        continue
                    if verdict and (
                        verdict["outcome"] == "reject"
                        or verdict["outcome"] == "revise"
                        and state["revisions"] >= 1
                    ):
                        raise ReviewError(
                            "PLAN_REVIEW_FAILED", "review_unresolved：有界复核未通过。"
                        )
                if (
                    candidate is None
                    and unresolved(state, blocking_only=True)
                    and not ready_todos(state)
                    and not any(
                        item["outcome"] == "pending" for item in state["inheritance"].values()
                    )
                ):
                    with self.store.read() as conn:
                        draft, independent = _cli_partial_scope(conn, self.service, context, state)
                    if state.get("last_plan_id") or not independent:
                        self.finish("waiting_user", "only_unanswered_policy_dependencies")
                        return
                    if feedback is None:
                        feedback = {
                            "code": "CLI_DELIVERY_UNKNOWN",
                            "locations": unresolved_cli_acceptance(
                                draft["cli_delivery_receipt"], draft["plan"]
                            ),
                            "independent_work_items": list(independent.values()),
                            "guidance": "澄清问题已登记。仅将列出的独立任务原样交为 partial。",
                        }
                data = {
                    "input_id": context["input_id"],
                    "request": context["frozen"]["request"],
                    "task_activities": context["frozen"].get("task_activities"),
                    "task_activity_confirmation": context["frozen"].get(
                        "task_activity_confirmation"
                    ),
                    "rules_version": context["runtime"].rules_version,
                    "rules_basis": context["frozen"].get("rules_basis"),
                    "memory_proposals": state.get("memory_proposal_refs", []),
                    "memory_uses": state.get("memory_use_refs", []),
                    "source_bundle": context["frozen"].get("source_bundle", []),
                    "checkpoint_sequence": sequence,
                    "observations": json.loads(canonical(state["observations"])),
                    "questions": list(state["questions"].values()),
                    "answers": applicable_answers(state),
                    "historical_answers": [
                        answer
                        for answer in state["answers"].values()
                        if answer not in applicable_answers(state)
                    ],
                    "todos": list(state["todos"].values()),
                    "conclusions": list(state["conclusions"].values()),
                    "inheritance": list(state["inheritance"].values()),
                    "published_plan_id": state.get("last_plan_id"),
                    "delivery_items": list(state["delivery_items"].values()),
                    "ready_todo_ids": ready_todos(state),
                    "protocol_feedback": feedback,
                    "source": {"commit_sha": context["frozen"]["commit_sha"], "entry": "list_tree"},
                }
                if context["frozen"]["execution_profile"].get("governance_version"):
                    data["profile_id"] = context["frozen"]["execution_profile"]["profile_id"]
                    data["conflict_proposals"] = list(state.get("conflict_proposals", {}).values())
                    data["historical_conflict_proposals"] = state.get(
                        "historical_conflict_proposals", []
                    )
                if context["frozen"]["execution_profile"]["engine_version"] == "planning-engine.s3":
                    if schema_details is not None:
                        data["schema_feedback"] = schema_details
                    data["tool_availability"] = self.service.tool_availability(context["review_id"])
                    with self.store.read() as conn:
                        job = json.loads(self.ledger.fence(conn, context)["body"])
                        account = self.ledger.account(conn, context["review_id"])
                        data["search_progress"] = current_search_progress(
                            self.service, conn, context, state
                        )
                        self.service.knowledge.refresh_assessments(conn, context, data)
                    profile = context["frozen"]["execution_profile"]
                    data["remaining_budget"] = {
                        "model_calls_including_this_request": min(
                            profile["model_call_limit"] - job["model_calls"],
                            account["grant"]["model_calls"] - account["model_calls"],
                        ),
                        "tool_actions": min(
                            profile["tool_action_limit"] - job["tool_actions"],
                            account["grant"]["tool_actions"] - account["tool_actions"],
                        ),
                        "review_requires_model_call": True,
                    }
                role, kind = "analysis", "action"
                if candidate:
                    data.update(
                        candidate_id=candidate["id"],
                        candidate_hash=candidate["content_hash"],
                        candidate_plan=json.loads(candidate["body"])["plan"],
                        basis_sequence=candidate["basis_sequence"],
                    )
                    if review:
                        data["revision_feedback"] = json.loads(review["body"])["issues"]
                        if cli_blocker is not None and data["protocol_feedback"] is None:
                            data["protocol_feedback"] = {
                                "code": cli_blocker.code,
                                "reason": cli_blocker.message,
                                **cli_blocker.details,
                            }
                    else:
                        role, kind = "review", "review"
                if role == "analysis" and self.service.summaries.maybe_run(
                    self, sequence, state, data
                ):
                    continue
                if role == "review" and context["frozen"]["execution_profile"].get(
                    "governance_version"
                ):
                    with self.store.read() as conn:
                        summary = self.service.summaries.active(conn, context, state)
                    if summary:
                        data["summary_context"] = summary
                call_id, result = self.worker.model_call(context, role, data, [])
                self.capture(call_id, result)
                try:
                    raw = strict_json(result["content"])
                    value = (
                        ReviewResult.model_validate(raw).model_dump()
                        if kind == "review"
                        else action_adapter(context["frozen"]).validate_python(raw).model_dump()
                    )
                    self.accept(call_id, result, kind, value, sequence)
                    correction, feedback = 0, None
                    schema_details = None
                except (ValueError, ReviewError) as error:
                    code = error.code if isinstance(error, ReviewError) else "ACTION_SCHEMA_INVALID"
                    tool_correction = isinstance(error, ToolPreflightError) and code in {
                        "TOOL_NOT_READY",
                        "TOOL_ARGUMENT_INVALID",
                        "NO_PROGRESS",
                    }
                    if code not in CORRECTABLE_ACCEPTANCE_CODES and not tool_correction:
                        raise
                    self.ledger.record_result(context, call_id, result, accepted=False, reason=code)
                    if kind == "review" or correction >= 1:
                        raise ReviewError(
                            code, "一次明确纠正后仍未通过结构/引用/状态校验。"
                        ) from error
                    correction += 1
                    feedback = (
                        {
                            **delivery_feedback(state, raw["plan"], raw["delivery"]),
                            "source_call_id": call_id,
                            "checkpoint_sequence": sequence,
                        }
                        if code == "PLAN_NOT_READY"
                        else {"code": code, "reason": error.message, **error.details}
                        if tool_correction
                        or code
                        in {
                            "CLI_DELIVERY_FAILED",
                            "CLI_DELIVERY_UNKNOWN",
                            "PLAN_ACTION_SOURCE_UNCLEAR",
                        }
                        else code
                    )
                    schema_details = (
                        schema_feedback(error) if code == "ACTION_SCHEMA_INVALID" else None
                    )
        except ReviewError as error:
            self.ledger.fail(context, error.code, time.monotonic() - context["started_monotonic"])
        finally:
            self.settle_stopped()
