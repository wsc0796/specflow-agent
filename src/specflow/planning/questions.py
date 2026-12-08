"""Versioned question/answer authority and bounded investigation-state validation."""

import json

from specflow.contract_review.common import ReviewError, canonical, now


def s2_state(parent=None):
    return {
        "schema_version": "planning-checkpoint.s2.v1",
        "parent_checkpoint_id": parent,
        "observations": [],
        "pending_tool": None,
        "candidate_id": None,
        "review_id": None,
        "candidate_count": 0,
        "review_count": 0,
        "revisions": 0,
        "questions": {},
        "answers": {},
        "todos": {},
        "conclusions": {},
        "delivery_items": {},
        "inheritance": {},
        "last_action_hash": None,
        "no_progress_count": 0,
    }


def unresolved(state, *, blocking_only=False):
    return {
        key
        for key, question in state["questions"].items()
        if question["status"] == "open"
        and (not blocking_only or question["blocking"])
        and state["answers"].get(key, {}).get("question_revision") != question["revision"]
    }


def ready_todos(state):
    unknown = unresolved(state)
    return [
        key
        for key, todo in state["todos"].items()
        if todo["status"] == "pending"
        and not set(todo["question_ids"]) & unknown
        and all(state["todos"][ref]["status"] == "done" for ref in todo["depends_on"])
    ]


def validate_graph(items, field="depends_on"):
    visited, visiting = set(), set()

    def visit(key):
        if key not in items or key in visiting:
            raise ReviewError("DEPENDENCY_INVALID", "依赖悬空或存在环。", 422)
        if key in visited:
            return
        visiting.add(key)
        for dependency in items[key][field]:
            visit(dependency)
        visiting.remove(key)
        visited.add(key)

    for key in items:
        visit(key)


def applicable_answers(state):
    return [
        answer
        for key, answer in state["answers"].items()
        if key in state["questions"]
        and state["questions"][key]["status"] == "open"
        and answer["question_revision"] == state["questions"][key]["revision"]
    ]


def allowed_refs(context, state):
    return {
        context["input_id"],
        *[answer["answer_id"] for answer in applicable_answers(state)],
        *[
            item["evidence_id"]
            for observation in state["observations"]
            if context.get("frozen", {}).get("execution_profile", {}).get("engine_version")
            != "planning-engine.s3"
            or observation["result"].get("tool") in ("read_file", "read_document")
            for item in observation["result"].get("evidence", [])
        ],
    }


def check_refs(values, context, state):
    if not set(values) <= allowed_refs(context, state):
        raise ReviewError(
            "PLAN_EVIDENCE_INVALID", "引用不属于当前需求、适用答案或已接受证据。", 422
        )


def apply_todos(state, todos):
    for item in todos:
        existing = state["todos"].get(item["id"])
        if existing and existing["status"] == "cancelled" and item["status"] != "cancelled":
            raise ReviewError(
                "CANCELLED_ITEM_REVIVED", "已取消调查项不能复活，需显式建立新项。", 422
            )
        state["todos"][item["id"]] = item
    validate_graph(state["todos"])
    for item in state["todos"].values():
        if not set(item["question_ids"]) <= set(state["questions"]):
            raise ReviewError("DEPENDENCY_INVALID", "调查项引用未知问题。", 422)
    if any(
        len(state[key]) > limit
        for key, limit in (
            ("todos", 100),
            ("questions", 100),
            ("conclusions", 100),
            ("inheritance", 300),
        )
    ):
        raise ReviewError(
            "CHECKPOINT_CAPACITY_EXCEEDED", "必要状态超出容量，未静默丢弃未决项。", 503
        )


class QuestionService:
    def __init__(self, service):
        self.service, self.store = service, service.store

    def upsert_in_tx(self, conn, context, state, question):
        check_refs(question["evidence_refs"], context, state)
        previous = self.store.row(
            conn,
            (
                "SELECT revision,body FROM planning_questions "
                "WHERE review_id=:review AND question_id=:id "
                "ORDER BY revision DESC LIMIT 1"
            ),
            review=context["review_id"],
            id=question["id"],
        )
        if previous and json.loads(previous["body"]) == question:
            revision = previous["revision"]
        else:
            revision = previous["revision"] + 1 if previous else 1
            if revision > 100:
                raise ReviewError("QUESTION_REVISION_LIMIT", "问题修订达到上限。", 422)
            body = canonical(question)
            self.store.reserve_records(conn, len(body.encode()), context["job_id"])
            self.store.execute(
                conn,
                (
                    "INSERT INTO planning_questions (review_id,"
                    "question_id,revision,input_id,body,created_at) "
                    "VALUES (:review,:id,:revision,:input,:body,:at)"
                ),
                review=context["review_id"],
                id=question["id"],
                revision=revision,
                input=context["input_id"],
                body=body,
                at=now(),
            )
        state["questions"][question["id"]] = {**question, "revision": revision}

    def list(self, review_id):
        with self.store.read() as conn:
            self.service.inputs.require_s2(conn, review_id)
            cp, state = self.service.checkpoint(conn, review_id)
            planning = self.service.require(conn, review_id)
            items = []
            for key, reference in state["questions"].items():
                row = self.store.row(
                    conn,
                    (
                        "SELECT * FROM planning_questions WHERE "
                        "review_id=:review AND question_id=:id AND "
                        "revision=:revision"
                    ),
                    review=review_id,
                    id=key,
                    revision=reference["revision"],
                )
                if row is None:
                    raise ReviewError("CHECKPOINT_REFERENCE_MISSING", "问题权威原文缺失。")
                answer = state["answers"].get(key)
                items.append(
                    {
                        **json.loads(row["body"]),
                        "revision": row["revision"],
                        "created_input_id": row["input_id"],
                        "applicability": "withdrawn"
                        if reference["status"] == "withdrawn"
                        else "open"
                        if key in unresolved(state)
                        else "answered",
                        "answer": answer,
                        "answer_applicability": "current"
                        if answer in applicable_answers(state)
                        else "historical"
                        if answer
                        else "none",
                    }
                )
            return {
                "input_id": cp["input_id"],
                "control_version": planning["control_version"],
                "phase": planning["phase"],
                "items": items,
            }
