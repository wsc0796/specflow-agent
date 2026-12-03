"""Deterministic project/path rules in the existing immutable decision ledger."""

import json
from typing import Annotated, Literal

from pydantic import Field, model_validator

from specflow.business_sql import ensure_row
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.contract_review.schemas import StrictModel, repo_path


class RuleScope(StrictModel):
    scope_kind: Literal["project", "path_prefix"]
    path_prefix: Annotated[str, Field(max_length=1024)] = ""
    source_version: Annotated[str, Field(min_length=1, max_length=128)] | None = None

    @model_validator(mode="after")
    def valid_scope(self):
        if (
            self.scope_kind == "project"
            and self.path_prefix
            or self.scope_kind == "path_prefix"
            and not self.path_prefix
        ):
            raise ValueError("Scope kind and path prefix disagree")
        if self.path_prefix:
            repo_path(self.path_prefix.rstrip("/"))
        return self


class RuleEffect(StrictModel):
    project_decision_id: str
    effective_scope: RuleScope


class RuleCommand(StrictModel):
    expected_ruleset_version: Annotated[int, Field(ge=0, le=2**63 - 2)]
    operation: Literal["confirm", "supersede", "withdraw"]
    text: Annotated[str, Field(min_length=1, max_length=16000)]
    scope: RuleScope
    effects: Annotated[list[RuleEffect], Field(max_length=20)] = Field(default_factory=list)
    reason: Annotated[str, Field(min_length=1, max_length=4000)]

    @model_validator(mode="after")
    def operation_effects(self):
        if (self.operation == "confirm") != (not self.effects):
            raise ValueError("Confirm has no effects; supersede/withdraw require effects")
        return self


def subset(part, whole):
    if whole.get("source_version") and part.get("source_version") != whole["source_version"]:
        return False
    if whole["scope_kind"] == "project":
        return True
    return part["scope_kind"] == "path_prefix" and contains(
        whole["path_prefix"], part["path_prefix"]
    )


def contains(prefix, path):
    return path == prefix.rstrip("/") or path.startswith(prefix.rstrip("/") + "/")


def intersects(first, second):
    if (
        first.get("source_version")
        and second.get("source_version")
        and first["source_version"] != second["source_version"]
    ):
        return False
    return (
        first["scope_kind"] == "project"
        or second["scope_kind"] == "project"
        or contains(first["path_prefix"], second["path_prefix"])
        or contains(second["path_prefix"], first["path_prefix"])
    )


class Rules:
    def __init__(self, service):
        self.service, self.store = service, service.store
        self.decisions = service.base.decisions

    def publish(self, project_id, command, key):
        if self.service.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "当前构建拒绝规则写入。")
        payload = command.model_dump()
        scope, key_hash, payload_hash = (
            "planning:rules:" + project_id,
            self.service.base.key_hash(key),
            digest(payload),
        )
        with self.store.transaction() as conn:
            self.decisions.require_project(conn, project_id)
            prior = self.service.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            current = self.decisions.current_version(conn, project_id)
            if current != command.expected_ruleset_version:
                raise ReviewError("RULESET_VERSION_CONFLICT", "正式规则集版本已变化。")
            records = {
                item["project_decision_id"]: item
                for item in self.decisions.views(self.decisions.records(conn, project_id, current))
            }
            effects, seen = [], {}
            decision_id = identity("pd")
            for effect in payload["effects"]:
                base = records.get(effect["project_decision_id"])
                if base is None:
                    raise ReviewError("RESOURCE_NOT_FOUND", "被替代规则不属于本项目。", 404)
                if base.get("schema_version") != "project-rule.v2":
                    raise ReviewError("RULE_FORMAT_CONFLICT", "拒绝跨格式直接替代/撤回规则。", 409)
                removed = seen.setdefault(
                    base["project_decision_id"],
                    list(base.get("effective_scope_expression", {}).get("removal_slices", [])),
                )
                part = effect["effective_scope"]
                if (
                    base["operation"] == "withdraw"
                    or not subset(part, base["scope"])
                    or not subset(part, payload["scope"])
                    or any(intersects(part, old) for old in removed)
                ):
                    raise ReviewError("DECISION_SCOPE_CONFLICT", "规则效力切片越界或已被移除。")
                removed.append(part)
                effects.append(
                    {
                        **effect,
                        "effect_relation_id": identity("effect"),
                        "record_id": decision_id,
                        "operation": command.operation,
                    }
                )
            record = {
                "schema_version": "project-rule.v2",
                "project_decision_id": decision_id,
                "project_id": project_id,
                "operation": command.operation,
                "scope": payload["scope"],
                "text": command.text,
                "reason": command.reason,
                "effect_relations": effects,
                "introduced_ruleset_version": current + 1,
                "created_at": now(),
                "provenance": {"kind": "declared", "text": command.reason},
                "actor_subject": None,
            }
            self.store.reserve_records(conn, len(canonical(record).encode()))
            ensure_row(
                conn,
                "project_contract_rulesets",
                {"project_id": project_id, "version": 0},
                {"project_id": project_id},
            )
            self.store.execute(
                conn,
                ("UPDATE project_contract_rulesets SET version=:version WHERE project_id=:id"),
                id=project_id,
                version=current + 1,
            )
            self.store.execute(
                conn,
                (
                    "INSERT INTO project_contract_decisions (id,"
                    "project_id,introduced_version,body,created_at) "
                    "VALUES (:id,:project,:version,:body,:at)"
                ),
                id=decision_id,
                project=project_id,
                version=current + 1,
                body=canonical(record),
                at=record["created_at"],
            )
            return self.service.base.remember(
                conn, scope, key_hash, payload_hash, 201, {**record, "ruleset_version": current + 1}
            )

    def list(self, project_id):
        with self.store.read() as conn:
            self.decisions.require_project(conn, project_id)
            version = self.decisions.current_version(conn, project_id)
            return {
                "ruleset_version": version,
                "items": self.decisions.views(self.decisions.records(conn, project_id, version)),
            }

    def freeze(self, conn, project_id, commit):
        version = self.decisions.current_version(conn, project_id)
        records = self.decisions.views(self.decisions.records(conn, project_id, version))
        active, unresolved = [], []
        for record in records:
            if record["operation"] == "withdraw":
                continue
            if record.get("schema_version") != "project-rule.v2":
                unresolved.append(
                    {
                        "rule_id": record["project_decision_id"],
                        "reason": "legacy_api_scope_unresolved",
                    }
                )
                continue
            declared = record["scope"]
            if declared.get("source_version") and declared["source_version"] != commit:
                continue
            if any(
                subset(declared, removal)
                for removal in record["effective_scope_expression"]["removal_slices"]
            ):
                continue
            active.append(record)
        return {"ruleset_version": version, "active": active, "unresolved": unresolved}

    def outdated(self, conn, review_id, frozen=None):
        review = self.service.base.require_review(conn, review_id)
        if frozen is None:
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=review["current_input_id"],
                )["body"]
            )
        if "rules_basis" not in frozen:
            return False
        return frozen["rules_basis"]["ruleset_version"] != self.decisions.current_version(
            conn, review["project_id"]
        )

    def fence(self, conn, review_id, frozen):
        if self.outdated(conn, review_id, frozen):
            raise ReviewError("BASIS_OUTDATED", "正式规则依据已变化；请显式继续并整体复核。")
