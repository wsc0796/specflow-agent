"""Host-owned activity gate and input-scoped supplemental confirmations."""

import json
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator, model_validator
from sqlalchemy import text

from specflow.business_sql import sql_for
from specflow.contract_review.common import ReviewError, digest, identity, now
from specflow.contract_review.schemas import StrictModel

Activity = Literal["investigate", "plan_configuration_change"]


class TaskActivities(StrictModel):
    version: Literal["task-activities.v1"]
    activities: Annotated[list[Activity], Field(min_length=1, max_length=10)]

    @field_validator("activities")
    @classmethod
    def normalize(cls, value):
        return sorted(set(value))


class ApplicabilityGuard(StrictModel):
    version: Literal["activity-guard.v1"]
    scope: Literal["required", "universal"]
    required_activities: Annotated[list[Activity], Field(max_length=10)] = Field(
        default_factory=list
    )
    remaining_conditions: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list)

    @field_validator("required_activities")
    @classmethod
    def normalize(cls, value):
        return sorted(set(value))

    @field_validator("remaining_conditions")
    @classmethod
    def nonempty_conditions(cls, value):
        if any(not item.strip() or len(item) > 4000 for item in value):
            raise ValueError("Remaining conditions require nonempty bounded text")
        return value

    @model_validator(mode="after")
    def coherent_scope(self):
        if self.scope == "required" and not self.required_activities:
            raise ValueError("Required scope must declare activities")
        if self.scope == "universal" and self.required_activities:
            raise ValueError("Universal scope cannot declare required activities")
        return self


def activity_confirmation(activities, source, *, inherited_from=None):
    return {
        "receipt_id": identity("activity"),
        "version": "task-activities.v1",
        "activities_hash": digest(activities),
        "source": source,
        "inherited_from_input_id": inherited_from,
        "actor_verified": False,
    }


def valid_guard(body):
    try:
        return ApplicabilityGuard.model_validate(body.get("applicability_guard")).model_dump()
    except (ValidationError, TypeError):
        return None


def guard_confirmation(body):
    return {
        "guard_hash": digest(body["applicability_guard"]),
        "original_text_hash": digest(
            {
                "text": body["text"],
                "applicability": body["applicability"],
                "source_refs": body["source_refs"],
            }
        ),
    }


def confirmed_guard(body, receipt):
    if valid_guard(body) is None or not receipt:
        return False
    confirmation = receipt.get("applicability_confirmation", {})
    return all(confirmation.get(k) == v for k, v in guard_confirmation(body).items()) and (
        body["applicability_guard"]["scope"] != "universal"
        or confirmation.get("universal_confirmed") is True
    )


def evaluate(frozen, body, receipt=None, supplement=None):
    """No model claim or project permission participates in this decision."""
    guard = valid_guard(body)
    gaps = []
    if guard is None:
        raw = body.get("applicability_guard")
        if raw is None:
            gaps.append("guard_missing")
        elif not isinstance(raw, dict):
            gaps.append("guard_structure_invalid")
        elif raw.get("version") != "activity-guard.v1":
            gaps.append("guard_version_unknown")
        elif raw.get("scope") == "required" and not raw.get("required_activities"):
            gaps.append("required_activities_empty")
        else:
            gaps.append("guard_structure_invalid")
    try:
        activities = TaskActivities.model_validate(frozen.get("task_activities")).model_dump()
    except (ValidationError, TypeError):
        activities = None
    control = frozen.get("task_activity_confirmation") or {}
    if activities is None or control.get("activities_hash") != digest(activities):
        gaps.append("task_activities_unconfirmed")
        activities = None
    reviewed = confirmed_guard(body, receipt)
    if guard is not None and activities is not None and reviewed:
        missing = sorted(set(guard["required_activities"]) - set(activities["activities"]))
        if missing:
            return {
                "status": "mismatch",
                "gaps": ["required_activity_missing"],
                "missing_activities": missing,
                "supplement_eligible": False,
            }
    if not reviewed:
        gaps.append("guard_review_unconfirmed")
    structurally_ready = not gaps
    if guard and guard["remaining_conditions"] and not supplement:
        gaps.append("remaining_conditions_unconfirmed")
    return {
        "status": "unknown" if gaps else "match",
        "gaps": gaps,
        "missing_activities": [],
        "supplement_eligible": structurally_ready and bool(guard["remaining_conditions"]),
        "supplement_receipt_id": supplement.get("confirmation_id") if supplement else None,
    }


class ApplicabilityConfirmationCommand(StrictModel):
    expected_input_id: Annotated[str, Field(min_length=1, max_length=128)]
    expected_control_version: Annotated[int, Field(ge=1)]
    expected_input_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    expected_revision: Annotated[int, Field(ge=1)]
    candidate_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    review_receipt_id: Annotated[str, Field(min_length=1, max_length=128)]
    operation: Literal["confirm", "withdraw"]
    reason: Annotated[str, Field(min_length=1, max_length=4000)]


class ApplicabilityService:
    def __init__(self, planning):
        self.planning, self.store = planning, planning.store

    def binding(self, frozen, row, review):
        return {
            "input_id": frozen["input_revision_id"],
            "input_hash": frozen["input_hash"],
            "task_activities": frozen.get("task_activities"),
            "entry_id": row["id"],
            "entry_revision": row["revision"],
            "candidate_hash": self.planning.governance.fingerprints(row)[0],
            "review_receipt_id": (review.get("review_receipt") or {}).get("review_receipt_id"),
        }

    def history(self, conn, review_id, entry_id):
        return [
            json.loads(row["body"])
            for row in conn.execute(
                text(
                    sql_for(
                        conn,
                        (
                            "SELECT body FROM planning_governance_records "
                            "WHERE review_id=:p0 AND "
                            "kind='applicability_confirmation' AND "
                            "json_extract(body,'$.entry_id')=:p1 ORDER BY "
                            "rowid"
                        ),
                        (
                            "SELECT body FROM planning_governance_records "
                            "WHERE review_id=:p0 AND "
                            "kind='applicability_confirmation' AND CASE WHEN "
                            "JSON_TYPE(JSON_EXTRACT(body,"
                            "'$.entry_id'))=BINARY 'STRING' THEN "
                            "JSON_UNQUOTE(JSON_EXTRACT(body,'$.entry_id')) "
                            "END COLLATE utf8mb4_0900_bin=:p1 ORDER BY "
                            "record_order"
                        ),
                    )
                ),
                {"p0": review_id, "p1": entry_id},
            ).mappings()
        ]

    def assessment(self, conn, frozen, row):
        review = self.planning.governance.review_view(conn, row)
        binding = self.binding(frozen, row, review)
        owner = self.store.row(
            conn,
            "SELECT review_id FROM contract_review_inputs WHERE id=:id",
            id=frozen["input_revision_id"],
        )
        latest = next(
            (
                item
                for item in reversed(
                    self.history(
                        conn, owner["review_id"] if owner else row["origin_request"], row["id"]
                    )
                )
                if all(item.get(k) == v for k, v in binding.items())
            ),
            None,
        )
        supplement = latest if latest and latest["operation"] == "confirm" else None
        return {
            **evaluate(
                frozen,
                json.loads(row["body"]),
                review["review_receipt"] if review["approval_valid"] else None,
                supplement,
            ),
            **binding,
        }

    def current(self, conn, review_id, entry_id):
        planning = self.planning.require(conn, review_id)
        review = self.planning.base.require_review(conn, review_id)
        frozen = json.loads(
            self.store.row(
                conn,
                ("SELECT body FROM contract_review_inputs WHERE id=:id AND review_id=:review"),
                id=review["current_input_id"],
                review=review_id,
            )["body"]
        )
        row = dict(self.planning.governance.entry(conn, review["project_id"], entry_id))
        row["context_review_id"] = review_id
        return planning, frozen, row

    def view(self, review_id, entry_id):
        with self.store.read() as conn:
            planning, frozen, row = self.current(conn, review_id, entry_id)
            assessment = self.assessment(conn, frozen, row)
            writable = not self.planning.read_only and not self.planning.base.business_read_only
            return {
                **self.binding(frozen, row, self.planning.governance.review_view(conn, row)),
                "control_version": planning["control_version"],
                "items": self.history(conn, review_id, entry_id),
                "applicability_assessment": assessment,
                "allowed_actions": {
                    "knowledge.applicability.confirm": {
                        "enabled": writable and assessment["supplement_eligible"],
                        "reason": None
                        if writable and assessment["supplement_eligible"]
                        else "KNOWLEDGE_APPLICABILITY_CONFIRMATION_INVALID",
                    },
                    "knowledge.applicability.withdraw": {
                        "enabled": writable and bool(assessment.get("supplement_receipt_id")),
                        "reason": None
                        if writable and assessment.get("supplement_receipt_id")
                        else "KNOWLEDGE_APPLICABILITY_CONFIRMATION_INVALID",
                    },
                },
            }

    def command(self, review_id, entry_id, command, key):
        if self.planning.read_only or self.planning.base.business_read_only:
            raise ReviewError("PLANNING_READ_ONLY", "当前构建拒绝适用性确认写入。")
        scope = "planning:applicability:" + review_id + ":" + entry_id
        key_hash = self.planning.base.key_hash(key)
        payload_hash = digest(command.model_dump())
        with self.store.transaction() as conn:
            planning, frozen, row = self.current(conn, review_id, entry_id)
            prior = self.planning.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            assessment = self.assessment(conn, frozen, row)
            if (
                command.expected_input_id != frozen["input_revision_id"]
                or command.expected_input_hash != frozen["input_hash"]
                or command.expected_control_version != planning["control_version"]
            ):
                raise ReviewError("INPUT_REVISION_CONFLICT", "输入或控制版本已变化。")
            if (
                command.expected_revision != row["revision"]
                or command.candidate_hash != assessment["candidate_hash"]
                or command.review_receipt_id != assessment["review_receipt_id"]
            ):
                raise ReviewError("KNOWLEDGE_REVISION_CONFLICT", "候选或最新审批已变化。")
            if command.operation == "confirm" and not assessment["supplement_eligible"]:
                raise ReviewError(
                    "KNOWLEDGE_APPLICABILITY_CONFIRMATION_INVALID",
                    "只能补充确认有效活动条件之外的剩余前提。",
                    422,
                )
            if command.operation == "withdraw" and not assessment.get("supplement_receipt_id"):
                raise ReviewError(
                    "KNOWLEDGE_APPLICABILITY_CONFIRMATION_INVALID",
                    "当前输入与审批绑定没有可撤回的补充确认。",
                    422,
                )
            receipt = {
                **{k: assessment[k] for k in self.binding(frozen, row, {})},
                "confirmation_id": identity("appconfirm"),
                "operation": command.operation,
                "reason": command.reason,
                "actor_verified": False,
                "created_at": now(),
            }
            self.planning.experiences.insert(
                conn,
                receipt["confirmation_id"],
                {
                    "project_id": row["project_id"],
                    "review_id": review_id,
                    "input_id": frozen["input_revision_id"],
                },
                "applicability_confirmation",
                command.operation,
                scope + ":" + key_hash,
                receipt,
            )
            self.store.event(
                conn,
                review_id,
                frozen["input_revision_id"],
                None,
                "knowledge_applicability_confirmation",
                receipt,
            )
            result = {**receipt, "applicability_assessment": self.assessment(conn, frozen, row)}
            return self.planning.base.remember(conn, scope, key_hash, payload_hash, 201, result)
