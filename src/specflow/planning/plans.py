"""Candidate-bound publication and one persisted JSON/Markdown read model."""

import json

from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.planning.acceptance import validate_plan


def publish_plan_in_tx(
    conn,
    service,
    ledger,
    context,
    publication_id,
    candidate_ref,
    review_receipt_ref,
    expected_checkpoint_seq,
    elapsed,
):
    if context["frozen"].get("protocol_version") == "planning.s2.v1":
        return publish_general_in_tx(
            conn,
            service,
            ledger,
            context,
            publication_id,
            candidate_ref,
            review_receipt_ref,
            expected_checkpoint_seq,
            elapsed,
        )
    store = service.store
    service.require(conn, context["review_id"])
    publication_hash = digest(
        {
            "review_id": context["review_id"],
            "input_id": context["input_id"],
            "candidate": candidate_ref,
            "review": review_receipt_ref,
        }
    )
    prior = store.row(
        conn, "SELECT * FROM planning_plans WHERE publication_id=:id", id=publication_id
    )
    if prior:
        if prior["publication_hash"] != publication_hash:
            raise ReviewError("PUBLICATION_ID_REUSED", "同一发布身份指向不同内容。")
        return {**json.loads(prior["body"]), "duplicate": True}
    job = ledger.fence(conn, context)
    cp, state = service.checkpoint(conn, context["review_id"])
    if cp["sequence"] != expected_checkpoint_seq or cp["input_id"] != context["input_id"]:
        raise ReviewError("CHECKPOINT_CONFLICT", "发布时检查点已变化。")
    candidate = store.row(conn, "SELECT * FROM planning_candidates WHERE id=:id", id=candidate_ref)
    review = store.row(conn, "SELECT * FROM planning_reviews WHERE id=:id", id=review_receipt_ref)
    if (
        candidate is None
        or review is None
        or state["pending_tool"] is not None
        or state["candidate_id"] != candidate_ref
        or state["review_id"] != review_receipt_ref
        or candidate["review_id"] != context["review_id"]
        or candidate["input_id"] != context["input_id"]
        or candidate["rules_version"] != context["runtime"].rules_version
        or review["candidate_id"] != candidate_ref
    ):
        raise ReviewError("PLAN_PUBLICATION_INVALID", "候选/复核/input/规则绑定不一致。")
    verdict = json.loads(review["body"])
    if (
        verdict["outcome"] != "accept"
        or verdict["candidate_hash"] != candidate["content_hash"]
        or verdict["input_id"] != candidate["input_id"]
        or verdict["rules_version"] != candidate["rules_version"]
        or verdict["basis_sequence"] != candidate["basis_sequence"]
    ):
        raise ReviewError("PLAN_REVIEW_FAILED", "完整方案缺少对应的有效复核。")
    plan = validate_plan(json.loads(candidate["body"]), state)
    if digest(plan) != candidate["content_hash"]:
        raise ReviewError("PLAN_PUBLICATION_INVALID", "候选内容标识不符。")
    revision = (
        store.row(
            conn,
            "SELECT count(*) AS n FROM planning_plans WHERE review_id=:id",
            id=context["review_id"],
        )["n"]
        + 1
    )
    plan_id = identity("plan")
    envelope = {
        "plan_id": plan_id,
        "planning_id": context["review_id"],
        "input_id": context["input_id"],
        "revision": revision,
        "candidate_id": candidate_ref,
        "candidate_hash": candidate["content_hash"],
        "review_receipt_id": review_receipt_ref,
        "rules_version": candidate["rules_version"],
        "candidate_basis_sequence": candidate["basis_sequence"],
        "created_at": now(),
        "publication_id": publication_id,
        "status": "complete",
        "payload": plan,
        "evidence": [
            item
            for observation in state["observations"]
            for item in observation["result"].get("evidence", [])
        ],
    }
    store.reserve_records(conn, len(canonical(envelope).encode()), context["job_id"])
    store.execute(
        conn,
        (
            "INSERT INTO planning_plans (id,review_id,"
            "input_id,revision,publication_id,"
            "publication_hash,body) VALUES (:id,:review,"
            ":input,:revision,:publication,:hash,:body)"
        ),
        id=plan_id,
        review=context["review_id"],
        input=context["input_id"],
        revision=revision,
        publication=publication_id,
        hash=publication_hash,
        body=canonical(envelope),
    )
    state["published_plan_id"] = plan_id
    checkpoint_id = service.append_checkpoint(conn, context, expected_checkpoint_seq + 1, state)
    store.execute(
        conn,
        ("UPDATE planning_requests SET current_plan_id=:plan WHERE review_id=:id"),
        id=context["review_id"],
        plan=plan_id,
    )
    store.execute(
        conn,
        ("UPDATE contract_review_jobs SET status='completed',finished_at=:at WHERE id=:id"),
        id=context["job_id"],
        at=now(),
    )
    store.execute(
        conn,
        (
            "UPDATE contract_reviews SET status='completed',"
            "version=version+1,updated_at=:at WHERE id=:id"
        ),
        id=context["review_id"],
        at=now(),
    )
    ledger.settle_time(conn, job, elapsed)
    store.event(
        conn,
        context["review_id"],
        context["input_id"],
        context["job_id"],
        "planning_published",
        {"plan_id": plan_id, "checkpoint_id": checkpoint_id, "publication_id": publication_id},
    )
    return {**envelope, "duplicate": False}


def markdown(envelope):
    plan = envelope["payload"]
    if plan["schema_version"] == "planning-plan.s2.v1":
        return general_markdown(envelope)
    lines = [
        "# 配置方案",
        "",
        f"版本：{envelope['plan_id']} / {envelope['revision']}",
        "",
        plan["summary"],
        "",
        "## 设置入口",
        "",
        plan["settings_entry"],
        "",
        "## 权限前提",
        "",
    ]
    lines += ["- " + item for item in plan["permission_prerequisites"]]
    lines += ["", "## 操作步骤", ""] + [f"{n}. {text}" for n, text in enumerate(plan["steps"], 1)]
    lines += [
        "",
        "## Web/API 边界",
        "",
        plan["web_api_boundary"],
        "",
        "## 文档对象权限边界",
        "",
        plan["document_permissions_boundary"],
        "",
        "## 方案级验收",
        "",
    ]
    lines += [
        f"- {item['criterion']}；方法：{item['method']}；NOT_RUN" for item in plan["acceptance"]
    ]
    lines += ["", f"开发任务：{len(plan['work_items'])}", "", "## 限制", ""]
    lines += ["- " + item for item in plan["limitations"]]
    lines += ["", "## 已接受的证据", ""]
    for item in envelope["evidence"]:
        lines += [
            f"- {item['evidence_id']} — {item['path']}:{item['start_line']}-{item['end_line']}"
        ]
    return "\n".join(lines) + "\n"


def publish_general_in_tx(
    conn, service, ledger, context, publication_id, candidate_ref, review_ref, sequence, elapsed
):
    from specflow.planning.cli_delivery import require_context_cli_publication
    from specflow.planning.questions import ready_todos, unresolved
    from specflow.planning.workflow import (
        validate_cli_clarification_complete,
        validate_cli_clarification_partial,
        validate_general_plan,
    )

    store = service.store
    service.inputs.require_s2(conn, context["review_id"])
    fingerprint = digest(
        {
            "review": context["review_id"],
            "input": context["input_id"],
            "candidate": candidate_ref,
            "review_receipt": review_ref,
        }
    )
    prior = store.row(
        conn, "SELECT * FROM planning_plans WHERE publication_id=:id", id=publication_id
    )
    if prior:
        if prior["publication_hash"] != fingerprint:
            raise ReviewError("PUBLICATION_ID_REUSED", "发布身份与内容不一致。")
        return {**json.loads(prior["body"]), "duplicate": True}
    job = ledger.fence(conn, context)
    cp, state = service.checkpoint(conn, context["review_id"])
    candidate = store.row(conn, "SELECT * FROM planning_candidates WHERE id=:id", id=candidate_ref)
    if (
        cp["sequence"] != sequence
        or cp["input_id"] != context["input_id"]
        or candidate is None
        or state["candidate_id"] != candidate_ref
        or candidate["review_id"] != context["review_id"]
        or candidate["input_id"] != context["input_id"]
        or candidate["rules_version"] != context["runtime"].rules_version
    ):
        raise ReviewError("PLAN_PUBLICATION_INVALID", "发布的input/候选/规则/检查点不匹配。")
    body = json.loads(candidate["body"])
    if digest(body) != candidate["content_hash"]:
        raise ReviewError("PLAN_PUBLICATION_INVALID", "候选正文摘要不符。")
    plan = validate_general_plan(body["plan"], state, context, body["delivery"])
    cli_receipt = body.get("cli_delivery_receipt")
    cli_outcome = require_context_cli_publication(
        cli_receipt, context, plan, candidate["basis_sequence"]
    )
    if body["delivery"] == "partial":
        validate_cli_clarification_partial(conn, service, context, state, plan, cli_receipt)
    else:
        validate_cli_clarification_complete(conn, service, context, plan, cli_receipt)
    if context["frozen"]["execution_profile"].get("governance_version"):
        from specflow.planning.action_sources import reconcile_plan
        from specflow.planning.knowledge import originals
        from specflow.planning.questions import applicable_answers

        entries, source_basis = service.knowledge.plan_sources_in_tx(conn, context, state)
        if (
            (source_basis or body.get("source_basis")) and source_basis != body.get("source_basis")
        ) or reconcile_plan(
            plan,
            entries,
            [
                context["frozen"]["request"],
                *[item["text"] for item in applicable_answers(state)],
            ],
            [item["excerpt"] for item in originals(state).values()],
        ) != plan:
            raise ReviewError(
                "PLAN_ACTION_SOURCE_UNCLEAR", "候选接受后经验审批或当前依据已变化。", 422
            )
    complete = body["delivery"] == "complete"
    if complete:
        review = store.row(conn, "SELECT * FROM planning_reviews WHERE id=:id", id=review_ref)
        if (
            review is None
            or state["review_id"] != review_ref
            or review["candidate_id"] != candidate_ref
        ):
            raise ReviewError("PLAN_REVIEW_INVALID", "完整方案缺少当前候选复核。")
        verdict = json.loads(review["body"])
        if (
            verdict["outcome"] != "accept"
            or verdict["candidate_hash"] != candidate["content_hash"]
            or verdict["input_id"] != context["input_id"]
            or verdict["rules_version"] != candidate["rules_version"]
            or verdict["basis_sequence"] != candidate["basis_sequence"]
        ):
            raise ReviewError("PLAN_REVIEW_INVALID", "旧复核不能批准新候选。")
    elif review_ref is not None:
        raise ReviewError("PLAN_REVIEW_INVALID", "partial不借用其他候选的复核。")
    phase = (
        "delivered"
        if complete
        else "investigating"
        if ready_todos(state)
        else "waiting_user"
        if unresolved(state, blocking_only=True)
        else "blocked_runtime"
    )
    finished = phase != "investigating"
    revision = store.row(
        conn,
        "SELECT count(*)+1 AS n FROM planning_plans WHERE review_id=:id",
        id=context["review_id"],
    )["n"]
    plan_id = identity("plan")
    envelope = {
        "plan_id": plan_id,
        "planning_id": context["review_id"],
        "input_id": context["input_id"],
        "revision": revision,
        "candidate_id": candidate_ref,
        "candidate_hash": candidate["content_hash"],
        "candidate_basis_sequence": candidate["basis_sequence"],
        "rules_version": candidate["rules_version"],
        "review_receipt_id": review_ref,
        "publication_id": publication_id,
        "created_at": now(),
        "status": body["delivery"],
        "job_finished": finished,
        "payload": plan,
        "evidence": [
            item
            for observation in state["observations"]
            for item in observation["result"].get("evidence", [])
        ],
    }
    if cli_receipt is not None:
        envelope["cli_delivery"] = {
            "outcome": cli_outcome,
            "scope": cli_receipt["report"]["scope"],
            "unverified_locations": cli_receipt["report"]["unverified_locations"],
            "receipt_hash": cli_receipt["receipt_hash"],
        }
    store.reserve_records(conn, len(canonical(envelope).encode()), context["job_id"])
    store.execute(
        conn,
        (
            "INSERT INTO planning_plans (id,review_id,"
            "input_id,revision,publication_id,"
            "publication_hash,body) VALUES (:id,:review,"
            ":input,:revision,:publication,:hash,:body)"
        ),
        id=plan_id,
        review=context["review_id"],
        input=context["input_id"],
        revision=revision,
        publication=publication_id,
        hash=fingerprint,
        body=canonical(envelope),
    )
    state.update(
        candidate_id=None,
        review_id=None,
        last_plan_id=plan_id,
        parent_checkpoint_id=cp["id"],
    )
    checkpoint_id = service.append_checkpoint(conn, context, sequence + 1, state)
    store.execute(
        conn,
        (
            "UPDATE planning_requests SET "
            "current_plan_id=:plan,phase=:phase,"
            "reason=:reason WHERE review_id=:id"
        ),
        id=context["review_id"],
        plan=plan_id,
        phase=phase,
        reason=""
        if complete
        else "remaining_independent_work"
        if not finished
        else "partial_remaining_scope",
    )
    if finished:
        store.execute(
            conn,
            ("UPDATE contract_review_jobs SET status='completed',finished_at=:at WHERE id=:id"),
            id=job["id"],
            at=now(),
        )
        store.execute(
            conn,
            ("UPDATE contract_reviews SET status=:phase,version=version+1 WHERE id=:id"),
            id=context["review_id"],
            phase=phase,
        )
        ledger.settle_time(conn, job, elapsed)
    publication_event = store.event(
        conn,
        context["review_id"],
        context["input_id"],
        context["job_id"],
        "planning_published",
        {
            "plan_id": plan_id,
            "checkpoint_id": checkpoint_id,
            "delivery": body["delivery"],
            "job_finished": finished,
            "publication_id": publication_id,
        },
    )
    if complete and context["frozen"]["execution_profile"].get("governance_version"):
        service.experiences.automatic_in_tx(
            conn,
            context["review_id"],
            {"kind": "plan_review", "receipt_id": plan_id},
            trigger=publication_event["event_id"],
        )
    return {**envelope, "duplicate": False}


def general_markdown(envelope):
    plan = envelope["payload"]
    lines = [
        "# 需求与实施方案",
        "",
        f"版本：{envelope['plan_id']} / {envelope['revision']}",
        "",
        f"状态：{envelope['status']}；执行验证：NOT_RUN",
        "",
        plan["goal"],
        "",
    ]
    if envelope.get("cli_delivery"):
        report = envelope["cli_delivery"]
        lines += [
            "## CLI 局部核验",
            "",
            "结果：" + report["outcome"],
            "范围：" + report["scope"],
            "未验证位置：" + ", ".join(report["unverified_locations"]),
            "",
        ]
    for heading, key in (
        ("约束", "constraints"),
        ("现有行为", "existing_behavior"),
        ("操作范围", "scope"),
        ("取舍", "tradeoffs"),
        ("失败与回退", "failure_and_rollback"),
        ("操作步骤", "steps"),
        ("相对前版变化", "changes"),
        ("剩余范围", "remaining_scope"),
        ("限制", "limitations"),
    ):
        lines += ["## " + heading, "", *["- " + item for item in plan[key]], ""]
    lines += ["## 推荐路径", "", plan["recommendation"], "", "## 实施任务", ""]
    for item in plan["work_items"]:
        lines += [
            f"- {item['id']}：{item['title']}；{item['readiness']}；execution_authorized=false",
            "  目的：" + item["purpose"],
            "  位置：" + ", ".join(item["locations"]),
            "  依赖：" + ", ".join(item["depends_on"]),
            "  阻塞：" + ", ".join(item["blockers"]),
        ]
        lines += [
            "  验收：" + row["criterion"] + "；" + row["method"] + "；NOT_RUN"
            for row in item["acceptance"]
        ]
    lines += [
        "",
        "## 方案级验收",
        "",
        *[
            "- " + item["criterion"] + "；" + item["method"] + "；NOT_RUN"
            for item in plan["acceptance"]
        ],
        "",
        "## 证据",
        "",
    ]
    lines += [
        f"- {item['evidence_id']} — {item['path']}:{item['start_line']}-{item['end_line']}"
        for item in envelope["evidence"]
    ]
    return "\n".join(lines) + "\n"
