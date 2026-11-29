"""Business acceptance and checkpoint commit under one caller-owned transaction."""

import json
from dataclasses import dataclass

from specflow.contract_review.common import ReviewError, canonical, digest, identity
from specflow.contract_review.sources import strict_json
from specflow.planning.protocol import ACTION, Plan, ReviewResult, action_adapter


@dataclass(frozen=True)
class ValidatedDelta:
    kind: str
    value_json: str


def validate_plan(plan, state):
    value = Plan.model_validate(plan).model_dump()
    available = {
        item["evidence_id"]
        for observation in state["observations"]
        for item in observation["result"].get("evidence", [])
    }
    refs = list(value["evidence_refs"])
    for acceptance in value["acceptance"]:
        refs.extend(acceptance["evidence_refs"])
    for work in value["work_items"]:
        refs.extend(work["evidence_refs"])
        for acceptance in work["acceptance"]:
            refs.extend(acceptance["evidence_refs"])
    if not set(refs) <= available:
        raise ReviewError("PLAN_EVIDENCE_INVALID", "方案引用不来自实际接受的工具结果。", 422)
    if not any(
        x["result"].get("tool") == "read_file" and x["result"].get("evidence")
        for x in state["observations"]
    ):
        raise ReviewError("PLAN_EVIDENCE_INVALID", "完整方案需要至少一次实际正文读取。", 422)
    return value


def accept_result_in_tx(
    conn, service, ledger, context, result_envelope, expected_checkpoint_seq, validated_delta
):
    """Never owns/commits a transaction. Returns a receipt before the caller commits."""
    store = service.store
    service.require(conn, context["review_id"])
    call_id, result = result_envelope["call_id"], result_envelope["result"]
    result_hash = digest(
        {"result": result, "kind": validated_delta.kind, "value": validated_delta.value_json}
    )
    prior = store.row(conn, "SELECT * FROM planning_acceptances WHERE call_id=:id", id=call_id)
    if prior:
        if prior["review_id"] != context["review_id"] or prior["result_hash"] != result_hash:
            raise ReviewError("ACCEPTANCE_ID_REUSED", "同一接受身份已用于其他内容。")
        receipt = json.loads(prior["receipt"])
        review = service.base.require_review(conn, context["review_id"])
        return {
            **receipt,
            "duplicate": True,
            "historical": review["current_input_id"] != prior["input_id"],
        }
    ledger.fence(conn, context)
    runtime = context["runtime"]
    frozen = context["frozen"]
    if (
        runtime.rules_version != frozen["rules_version"]
        or runtime.profile_hash != frozen["profile_hash"]
    ):
        raise ReviewError("PLANNING_CONTEXT_INVALID", "接受依据版本不一致。")
    cp, state = service.checkpoint(conn, context["review_id"])
    if cp["input_id"] != context["input_id"] or cp["sequence"] != expected_checkpoint_seq:
        raise ReviewError("CHECKPOINT_CONFLICT", "接受时检查点已变化。")
    call = store.row(
        conn,
        (
            "SELECT c.`id`,c.`job_id`,c.`step_id`,"
            "c.`physical_retry_no`,c.`status`,c.`body`,"
            "c.`version` FROM contract_review_calls c JOIN "
            "contract_review_jobs j ON j.id=c.job_id WHERE "
            "c.id=:id AND j.review_id=:review AND "
            "j.input_id=:input"
        ),
        id=call_id,
        review=context["review_id"],
        input=context["input_id"],
    )
    if call is None:
        raise ReviewError("STALE_EXECUTION", "调用不属于当前作业。")
    body = json.loads(call["body"])
    if body["input_id"] != context["input_id"] or body["local_io_state"] != "quiesced":
        raise ReviewError("CALL_RESULT_UNKNOWN", "调用尚未可靠收尾。")
    if (
        call["status"] != "response_recorded"
        or body["acceptance"] is not None
        or body["result"] != result
    ):
        raise ReviewError("CALL_RESULT_UNKNOWN", "未知、失败或已采用调用不能重新接受。")
    value = json.loads(validated_delta.value_json)
    kind = validated_delta.kind
    s2 = frozen.get("protocol_version") == "planning.s2.v1"
    if kind == "action" and s2:
        from specflow.planning.workflow import apply_action_in_tx

        projected = json.loads(body["projection"]["payload"]["messages"][1]["content"])
        action = action_adapter(frozen).validate_python(strict_json(result["content"])).model_dump()
        if (
            projected["checkpoint_sequence"] != expected_checkpoint_seq
            or action != value
            or body.get("kind") != "model"
        ):
            raise ReviewError("ACTION_SCHEMA_INVALID", "S2行动原文或检查点依据不符。", 422)
        if state["pending_tool"]:
            raise ReviewError("ACTION_NOT_ALLOWED", "尚有未完成工具意图。")
        apply_action_in_tx(
            conn,
            service,
            ledger,
            {**context, "accepting_call_id": call_id},
            state,
            action,
            expected_checkpoint_seq,
        )
        if frozen["execution_profile"]["engine_version"] == "planning-engine.s3":
            service.knowledge.projected_in_tx(
                conn, {**context, "accepting_call_id": call_id}, projected
            )
        store.execute(
            conn,
            (
                "INSERT INTO contract_review_actions (id,job_id,"
                "call_id,status,body) VALUES (:id,:job,:call,"
                "'accepted',:body)"
            ),
            id=call_id + ":action",
            job=context["job_id"],
            call=call_id,
            body=canonical(action),
        )
    elif kind == "action":
        projected = json.loads(body["projection"]["payload"]["messages"][1]["content"])
        if projected["checkpoint_sequence"] != expected_checkpoint_seq:
            raise ReviewError("CHECKPOINT_CONFLICT", "模型动作不对应当前检查点。")
        action = ACTION.validate_python(strict_json(result["content"])).model_dump()
        if action != value or body.get("kind") != "model":
            raise ReviewError("ACTION_SCHEMA_INVALID", "接受增量与模型原文不符。", 422)
        if state["pending_tool"] is not None:
            raise ReviewError("ACTION_NOT_ALLOWED", "尚有未完成资料动作。")
        if action["action"] == "read_tool":
            if state["candidate_id"]:
                previous = store.row(
                    conn, "SELECT body FROM planning_reviews WHERE id=:id", id=state["review_id"]
                )
                if previous is None or json.loads(previous["body"])["outcome"] != "revise":
                    raise ReviewError("ACTION_NOT_ALLOWED", "只有明确返工时可补充调查。")
            if state["candidate_count"] >= 2:
                raise ReviewError("PLAN_REVIEW_EXHAUSTED", "一次修订已用完。")
            account = ledger.account(conn, context["review_id"])
            job = ledger.fence(conn, context)
            job_body = json.loads(job["body"])
            profile = frozen["execution_profile"]
            if (
                account["tool_actions"] >= account["grant"]["tool_actions"]
                or job_body["tool_actions"] >= profile["tool_action_limit"]
            ):
                raise ReviewError("BUDGET_EXHAUSTED", "资料动作预算耗尽。")
            account["tool_actions"] += 1
            job_body["tool_actions"] += 1
            ledger.save_account(conn, context["review_id"], account)
            store.execute(
                conn,
                "UPDATE contract_review_jobs SET body=:body WHERE id=:id",
                id=context["job_id"],
                body=canonical(job_body),
            )
            store.execute(
                conn,
                (
                    "INSERT INTO contract_review_budget_entries (id,"
                    "review_id,job_id,call_id,body) VALUES (:id,"
                    ":review,:job,:call,:body)"
                ),
                id=call_id + ":tool_action",
                review=context["review_id"],
                job=context["job_id"],
                call=call_id,
                body=canonical({"tool_actions": 1}),
            )
            state["pending_tool"] = {"intent_call_id": call_id, "arguments": action["arguments"]}
            state["candidate_id"], state["review_id"] = None, None
        else:
            plan = validate_plan(action["plan"], state)
            if state["candidate_count"] >= 2:
                raise ReviewError("PLAN_REVIEW_EXHAUSTED", "最多提交原候选及一次修订。")
            if state["candidate_id"] is not None:
                previous = store.row(
                    conn, "SELECT body FROM planning_reviews WHERE id=:id", id=state["review_id"]
                )
                if previous is None or json.loads(previous["body"])["outcome"] != "revise":
                    raise ReviewError("ACTION_NOT_ALLOWED", "候选只能按明确复核意见修订。")
                if state["revisions"] >= 1:
                    raise ReviewError("PLAN_REVIEW_EXHAUSTED", "最多允许一次方案修订。")
            state["revisions"] = int(state["candidate_count"] > 0)
            state["candidate_count"] += 1
            candidate_id = identity("pcandidate")
            store.execute(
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
                hash=digest(plan),
                rules=frozen["rules_version"],
                basis=expected_checkpoint_seq,
                body=canonical(plan),
            )
            state["candidate_id"], state["review_id"] = candidate_id, None
        store.execute(
            conn,
            (
                "INSERT INTO contract_review_actions (id,job_id,"
                "call_id,status,body) VALUES (:id,:job,:call,"
                "'accepted',:body)"
            ),
            id=call_id + ":action",
            job=context["job_id"],
            call=call_id,
            body=canonical(action),
        )
    elif kind == "tool":
        if body.get("kind") != "tool" or value != result or state["pending_tool"] is None:
            raise ReviewError("ACTION_SCHEMA_INVALID", "资料结果不对应当前工具意图。", 422)
        pending = state["pending_tool"]
        if body["projection"]["payload"] != pending:
            raise ReviewError("ACTION_SCHEMA_INVALID", "工具调用与持久意图不一致。", 422)
        if s2:
            previous = state["observations"][-1]["result"] if state["observations"] else None
            state["no_progress_count"] = (
                state.get("no_progress_count", 0) + 1 if previous == value else 0
            )
            if state["no_progress_count"] >= 2:
                raise ReviewError("NO_PROGRESS", "重复资料读取没有提供新信息。", 422)
        state["observations"].append(
            {"call_id": call_id, "intent_call_id": pending["intent_call_id"], "result": value}
        )
        state["pending_tool"] = None
    elif kind == "summary" and s2 and frozen["execution_profile"].get("governance_version"):
        service.summaries.accept_in_tx(conn, context, state, call, body, value)
    elif kind == "review":
        if state["review_count"] >= 2:
            raise ReviewError("PLAN_REVIEW_EXHAUSTED", "最多两次内部复核。")
        verdict = ReviewResult.model_validate(strict_json(result["content"])).model_dump()
        if verdict != value or body.get("kind") != "model" or state["review_id"] is not None:
            raise ReviewError("PLAN_REVIEW_INVALID", "复核原文或当前状态无效。")
        candidate = store.row(
            conn, "SELECT * FROM planning_candidates WHERE id=:id", id=state["candidate_id"]
        )
        if candidate is None or any(
            verdict[key] != candidate[column]
            for key, column in (
                ("candidate_id", "id"),
                ("candidate_hash", "content_hash"),
                ("input_id", "input_id"),
                ("rules_version", "rules_version"),
                ("basis_sequence", "basis_sequence"),
            )
        ):
            raise ReviewError("PLAN_REVIEW_INVALID", "复核未绑定当前候选及依据。")
        review_id = identity("preview")
        store.execute(
            conn,
            (
                "INSERT INTO planning_reviews (id,candidate_id,"
                "call_id,body) VALUES (:id,:candidate,:call,"
                ":body)"
            ),
            id=review_id,
            candidate=candidate["id"],
            call=call_id,
            body=canonical(verdict),
        )
        state["review_id"] = review_id
        state["review_count"] += 1
    else:
        raise ReviewError("ACTION_NOT_ALLOWED", "S1 不支持此接受类型。", 422)
    accepted_id = call_id + ":accepted"
    body.update(
        result=result,
        remote_outcome="not_applicable" if kind == "tool" else "known",
        acceptance={"accepted": True, "result_hash": digest(result), "acceptance_id": accepted_id},
    )
    store.reserve_records(
        conn,
        len(canonical(result).encode()) + len(validated_delta.value_json.encode()),
        context["job_id"],
    )
    store.execute(
        conn,
        (
            "UPDATE contract_review_calls SET "
            "status='accepted',body=:body,version=version+1 "
            "WHERE id=:id"
        ),
        id=call_id,
        body=canonical(body),
    )
    store.execute(
        conn,
        "UPDATE contract_review_steps SET body=:body WHERE id=:id",
        id=call["step_id"],
        body=canonical({"accepted": True, "kind": kind, "result": result}),
    )
    if s2:
        state["parent_checkpoint_id"] = cp["id"]
    checkpoint_id = service.append_checkpoint(conn, context, expected_checkpoint_seq + 1, state)
    event = store.event(
        conn,
        context["review_id"],
        context["input_id"],
        context["job_id"],
        "planning_result_accepted",
        {"acceptance_id": accepted_id, "checkpoint_id": checkpoint_id, "kind": kind},
        call_id=call_id,
    )
    receipt = {
        "acceptance_id": accepted_id,
        "input_id": context["input_id"],
        "checkpoint_id": checkpoint_id,
        "checkpoint_sequence": expected_checkpoint_seq + 1,
        "event_seq": event["event_seq"],
        "duplicate": False,
        "historical": False,
    }
    store.execute(
        conn,
        (
            "INSERT INTO planning_acceptances (id,review_id,"
            "input_id,call_id,result_hash,receipt) VALUES "
            "(:id,:review,:input,:call,:hash,:receipt)"
        ),
        id=accepted_id,
        review=context["review_id"],
        input=context["input_id"],
        call=call_id,
        hash=result_hash,
        receipt=canonical(receipt),
    )
    return receipt
