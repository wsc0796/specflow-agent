"""Authenticated, bounded UI read models and receipt lookup; no provider I/O."""

import base64
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from specflow.contract_review.api import query_fields
from specflow.contract_review.common import ReviewError
from specflow.planning.protocol import GitSource
from specflow.planning.sources import GitObjects

router = APIRouter(prefix="/api/v1", tags=["ui"])


def base_service(request):
    base = getattr(request.app.state, "contract_reviews", None)
    if base is None:
        raise ReviewError("DEPENDENCY_UNAVAILABLE", "尚未配置规划运行服务。", 503)
    return base


def cursor_value(cursor, kind):
    if not cursor:
        return ""
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        if set(value) != {"kind", "after"} or value["kind"] != kind:
            raise ValueError("Cursor kind differs")
        if not isinstance(value["after"], str) or len(value["after"]) > 128:
            raise ValueError("Invalid cursor identity")
        return value["after"]
    except (ValueError, TypeError, UnicodeError) as error:
        raise ReviewError("INVALID_CURSOR", "分页游标无效或类型不匹配。", 422) from error


def page(items, limit, kind):
    more = len(items) > limit
    items = items[:limit]
    cursor = (
        base64.urlsafe_b64encode(
            json.dumps({"kind": kind, "after": items[-1]["id"]}).encode()
        ).decode()
        if more
        else None
    )
    return {"items": items, "next_cursor": cursor}


def action(enabled, reason=None):
    return {"enabled": bool(enabled), "reason": None if enabled else reason}


@router.get("/ui/bootstrap")
def bootstrap(request: Request):
    base = base_service(request)
    workbench = getattr(request.app.state, "workbench_status", None)
    readiness = workbench() if workbench else None
    profiles = []
    modes = set()
    for kind, registry in (
        ("planning", base.planning.profiles),
        ("review", base.profiles),
        ("impact", base.impacts.profiles),
    ):
        for identifier, value in registry.items():
            modes.add(value["execution_mode"])
            profiles.append(
                {
                    "id": identifier,
                    "name": identifier,
                    "kind": kind,
                    "enabled": not base.business_read_only
                    and (readiness is None or readiness["dispatch_enabled"]),
                    "disabled_reason": "PLANNING_READ_ONLY"
                    if base.business_read_only
                    else readiness["blocked_reason"]
                    if readiness
                    else None,
                    "governance_version": value.get("governance_version"),
                }
            )
    return {
        "execution_mode": "live"
        if readiness
        else "controlled"
        if modes <= {"test"}
        else "explicit_profile",
        **({"readiness": readiness} if readiness else {}),
        "profiles": profiles,
        "capabilities": {
            "planning": bool(base.planning.profiles),
            "review": bool(base.profiles),
            "impact": bool(base.impacts.profiles),
            "command_receipt_lookup": True,
            "source_options": True,
        },
    }


@router.get("/projects")
def projects(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: str | None = None,
):
    base = base_service(request)
    after = cursor_value(cursor, "projects")
    with base.store.read() as conn:
        values = conn.execute(
            text(
                "SELECT id,name,status,latest_scan_id,context_version,created_at,updated_at "
                "FROM projects WHERE id>:after ORDER BY id LIMIT :limit"
            ),
            {"after": after, "limit": limit + 1},
        ).mappings()
        items = [{**dict(row), "repository_alias": row["name"]} for row in values]
    return page(items, limit, "projects")


@router.get("/planning-requests")
def planning_list(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: str | None = None,
    project_id: str | None = None,
):
    base = base_service(request)
    after = cursor_value(cursor, "planning")
    with base.store.read() as conn:
        items = [
            dict(row)
            for row in conn.execute(
                text(
                    "SELECT r.id,r.project_id,r.status,r.current_input_id AS input_id,"
                    "r.version AS review_version,p.phase,p.control_version,p.current_plan_id "
                    "FROM contract_reviews r JOIN planning_requests p ON p.review_id=r.id "
                    "WHERE r.id>:after AND (:project IS NULL OR r.project_id=:project) "
                    "ORDER BY r.id LIMIT :limit"
                ),
                {"after": after, "project": project_id, "limit": limit + 1},
            ).mappings()
        ]
    return page(items, limit, "planning")


@router.get("/contract-impact-discoveries")
def impact_list(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: str | None = None,
    project_id: str | None = None,
):
    query_fields(request, ("limit", "cursor", "project_id"))
    base = base_service(request)
    after = cursor_value(cursor, "impact")
    with base.store.read() as conn:
        if project_id:
            base.decisions.require_project(conn, project_id)
        items = [
            dict(row)
            for row in conn.execute(
                text(
                    "SELECT id,project_id,status,version,created_at "
                    "FROM contract_impact_discoveries WHERE id>:after "
                    "AND (:project IS NULL OR project_id=:project) ORDER BY id LIMIT :limit"
                ),
                {"after": after, "limit": limit + 1, "project": project_id},
            ).mappings()
        ]
    return page(items, limit, "impact")


@router.get("/projects/{project_id}/source-options")
def source_options(project_id: str, request: Request):
    base = base_service(request)
    with base.store.read() as conn:
        base.decisions.require_project(conn, project_id)
        project = base.store.row(
            conn, "SELECT repository_path FROM projects WHERE id=:id", id=project_id
        )
    objects = GitObjects(project["repository_path"], base.snapshot_reader.validate_path)
    commit = objects.git(["rev-parse", "--verify", "HEAD^{commit}"], 128).decode().strip()
    catalog = base.planning.sources.prepare(
        project["repository_path"], GitSource(kind="git_commit", commit_sha=commit)
    )
    paths = [
        {"path": item["path"], "status": item["status"], "bytes": item["bytes"]}
        for item in catalog["files"]
    ]
    return {
        "project_id": project_id,
        "commits": [{"commit_sha": commit, "label": commit[:12]}],
        "files": paths[:1000],
        "file_count": len(paths),
        "truncated": len(paths) > 1000,
        "source_groups": [],
        "authority_bindings": [],
        "ruleset_options": [
            {"id": "none", "label": "本次不采用项目规则集", "value": {"mode": "none"}}
        ],
        "review_checks": [],
        "roles": ["contract", "implementation", "documentation", "example", "test"],
        "authority_requires_explicit_selection": True,
    }


class LookupScope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project_id: str | None = None
    parent_kind: Literal[
        "service", "project", "planning", "review", "impact", "knowledge", "improvement", "change"
    ]
    parent_id: str | None = None
    planning_id: str | None = None


class ReceiptLookup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: Annotated[str, Field(min_length=1, max_length=80)]
    scope: LookupScope
    command_id: Annotated[str, Field(min_length=1, max_length=128)]
    idempotency_key: Annotated[str, Field(min_length=1, max_length=128)]
    payload_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


def receipt_scope(base, conn, body):
    scope = body.scope
    if body.operation in ("knowledge.applicability.confirm", "knowledge.applicability.withdraw"):
        if scope.parent_kind != "knowledge" or not all(
            (scope.project_id, scope.parent_id, scope.planning_id)
        ):
            raise ReviewError("COMMAND_SCOPE_INVALID", "本次确认须绑定项目、任务和经验条目。", 422)
        review = base.require_review(conn, scope.planning_id)
        base.planning.require(conn, scope.planning_id)
        if review["project_id"] != scope.project_id:
            raise ReviewError("RESOURCE_NOT_FOUND", "命令不属于本项目。", 404)
        base.planning.governance.entry(conn, scope.project_id, scope.parent_id)
        return f"planning:applicability:{scope.planning_id}:{scope.parent_id}"
    if (
        body.operation in ("knowledge.review", "knowledge.revise")
        and scope.parent_kind == "knowledge"
    ):
        if not scope.project_id or not scope.parent_id:
            raise ReviewError("COMMAND_SCOPE_INVALID", "经验审阅必须绑定项目与条目。", 422)
        base.planning.governance.entry(conn, scope.project_id, scope.parent_id)
        return (
            "governance:knowledge-review:"
            if body.operation == "knowledge.review"
            else "knowledge:revision:"
        ) + scope.parent_id
    if body.operation == "project.create":
        if scope.parent_kind != "service":
            raise ReviewError("COMMAND_SCOPE_INVALID", "项目创建使用服务级受理作用域。", 422)
        return "ui:project:create"
    if body.operation == "planning.create":
        project_id = scope.project_id or scope.parent_id
        base.decisions.require_project(conn, project_id)
        return "planning:create:" + project_id
    if body.operation in ("review.create", "impact.create"):
        if scope.parent_kind != "project":
            raise ReviewError("COMMAND_SCOPE_INVALID", "创建命令须绑定项目。", 422)
        project_id = scope.project_id or scope.parent_id
        base.decisions.require_project(conn, project_id)
        kind = "contract-review" if body.operation == "review.create" else "impact"
        return f"service:{kind}:create:{project_id}"
    if body.operation.startswith("review.") and scope.parent_kind == "review":
        review = base.require_review(conn, scope.parent_id)
        if scope.project_id and review["project_id"] != scope.project_id:
            raise ReviewError("RESOURCE_NOT_FOUND", "命令不属于本项目。", 404)
        suffix = {
            "review.revisions": ":revisions",
            "review.resolutions": ":resolution-batches",
            "review.retry": None,
        }
        if body.operation == "review.retry":
            return "retry:" + scope.parent_id
        if body.operation in suffix:
            return scope.parent_id + suffix[body.operation]
    if body.operation == "impact.adopt" and scope.parent_kind == "impact":
        discovery = base.impacts.require(conn, scope.parent_id)
        if scope.project_id and discovery["project_id"] != scope.project_id:
            raise ReviewError("RESOURCE_NOT_FOUND", "命令不属于本项目。", 404)
        return "impact:" + scope.parent_id + ":adopt"
    if body.operation.startswith("planning.") and scope.parent_kind == "planning":
        review = base.require_review(conn, scope.parent_id)
        base.planning.require(conn, scope.parent_id)
        if scope.project_id and scope.project_id != review["project_id"]:
            raise ReviewError("RESOURCE_NOT_FOUND", "命令不属于本项目。", 404)
        operations = {
            "answers": "answers",
            "revisions": "revise",
            "pause": "pause",
            "cancel": "cancel",
            "resume": "resume",
            "restart": "restart",
            "summary": "summary",
            "memory-extraction": "memory-extraction",
        }
        operation = operations.get(body.operation.removeprefix("planning."))
        if operation:
            return f"planning:{operation}:{scope.parent_id}"
    if body.operation.startswith("write.") and scope.parent_kind in ("planning", "review"):
        review = base.require_review(conn, scope.parent_id)
        if scope.project_id and review["project_id"] != scope.project_id:
            raise ReviewError("RESOURCE_NOT_FOUND", "命令不属于本项目。", 404)
        operations = {
            "write.propose": "propose",
            "write.approval": "approval",
            "write.execute": "execute",
            "write.reconcile": "reconcile",
        }
        if body.operation in operations:
            origin = "planning_plan" if scope.parent_kind == "planning" else "contract_report"
            return f"change:{operations[body.operation]}:{origin}:{scope.parent_id}"
    raise ReviewError("COMMAND_OPERATION_UNAVAILABLE", "该命令尚无登记的受理查询合同。", 422)


@router.post("/command-receipts/lookup")
def lookup_receipt(body: ReceiptLookup, request: Request):
    base = base_service(request)
    with base.store.read() as conn:
        scope = receipt_scope(base, conn, body)
        row = base.store.row(
            conn,
            "SELECT response,payload_hash,status_code FROM contract_review_idempotency "
            "WHERE scope=:scope AND key_digest=:key",
            scope=scope,
            key=base.key_hash(body.idempotency_key),
        )
        result = {
            "command_id": body.command_id,
            "operation": body.operation,
            "receipt_state": "recorded" if row else "not_recorded",
            "resource_refs": [],
        }
        if row is None:
            return result
        saved = json.loads(row["response"])
        if body.operation.startswith("knowledge.applicability.") and saved.get(
            "operation"
        ) != body.operation.removeprefix("knowledge.applicability."):
            raise ReviewError("COMMAND_SCOPE_INVALID", "命令操作与原回执不一致。", 422)
        allowed = {
            "id",
            "planning_id",
            "review_id",
            "project_id",
            "input_id",
            "job_id",
            "control_version",
            "version",
            "phase",
            "status",
            "proposal_id",
            "approval_id",
            "execution_id",
            "plan_id",
            "continuation",
            "duplicate",
            "entry_id",
            "review_receipt_id",
            "entry_revision",
            "review_status",
            "approval_valid",
            "reusable",
            "discovery_id",
            "adoption_id",
            "input_revision_id",
            "report_revision_id",
            "extraction_id",
            "revision_request_id",
            "new_entry_id",
            "confirmation_id",
        }
        result["receipt"] = {key: value for key, value in saved.items() if key in allowed}
        result["payload_fingerprint"] = row["payload_hash"]
        result["status_code"] = row["status_code"]
        result["resource_refs"] = [
            {"kind": key.removesuffix("_id"), "id": value}
            for key, value in result["receipt"].items()
            if key.endswith("_id") and isinstance(value, str)
        ]
        return result


def planning_actions(store, conn, review, planning, frozen):
    unknown = store.row(
        conn,
        "SELECT c.id FROM contract_review_calls c JOIN contract_review_jobs j ON j.id=c.job_id "
        "WHERE j.review_id=:review AND c.status='UNKNOWN' LIMIT 1",
        review=review["id"],
    )
    phase = planning["phase"]
    latest = store.row(
        conn,
        "SELECT status,body,input_id FROM contract_review_jobs WHERE id=:id",
        id=review["active_job_id"],
    )
    background_resume = bool(
        latest
        and latest["status"] in ("failed", "interrupted")
        and latest["input_id"] == review["current_input_id"]
        and json.loads(latest["body"]).get("purpose") == "memory_extraction"
    )
    mutable = phase != "cancelled"
    return {
        "planning.answers": action(mutable, "PLANNING_CANCELLED"),
        "planning.revisions": action(mutable, "PLANNING_CANCELLED"),
        "planning.pause": action(phase not in ("paused", "cancelled"), "CONTROL_NOT_AVAILABLE"),
        "planning.cancel": action(mutable, "PLANNING_CANCELLED"),
        "planning.resume": action(
            mutable
            and not unknown
            and (
                phase in ("paused", "waiting_user", "blocked_runtime", "failed")
                or background_resume
            ),
            "CALL_RESULT_UNKNOWN" if unknown else "PLANNING_NOT_RESUMABLE",
        ),
        "planning.restart": action(
            mutable and not unknown, "CALL_RESULT_UNKNOWN" if unknown else "PLANNING_CANCELLED"
        ),
    }
