"""Authenticated planning routes with explicit S1/S2/S3 profile boundaries."""

from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from specflow.contract_review.api import query_fields
from specflow.contract_review.common import ReviewError
from specflow.planning.applicability import ApplicabilityConfirmationCommand
from specflow.planning.governance_protocol import (
    KnowledgeReviewCommand,
    KnowledgeRevisionCommand,
    MemoryExtractionCommand,
)
from specflow.planning.plans import markdown
from specflow.planning.protocol import (
    AnswerBatch,
    Control,
    CreatePlanning,
    Directory,
    Refresh,
    RetireKnowledge,
    Retrieve,
    Revision,
)
from specflow.planning.rules import RuleCommand
from specflow.preparation import run_preparation

router = APIRouter(prefix="/api/v1/planning-requests", tags=["planning"])
project_router = APIRouter(prefix="/api/v1/projects", tags=["planning-knowledge"])


@router.get("/{planning_id}/knowledge/{entry_id}/applicability-confirmations")
def applicability_confirmations(planning_id: str, entry_id: str, request: Request):
    query_fields(request, set())
    return service(request).applicability.view(planning_id, entry_id)


@router.post("/{planning_id}/knowledge/{entry_id}/applicability-confirmations")
def confirm_applicability(
    planning_id: str,
    entry_id: str,
    body: ApplicabilityConfirmationCommand,
    request: Request,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
):
    query_fields(request, set())
    status, result = service(request).applicability.command(
        planning_id, entry_id, body, idempotency_key
    )
    return JSONResponse(status_code=status, content=result)


def service(request):
    base = getattr(request.app.state, "contract_reviews", None)
    if base is None:
        raise ReviewError("DEPENDENCY_UNAVAILABLE", "尚未配置运行底座。", 503)
    return base.planning


@router.post("", status_code=202)
async def create(
    body: CreatePlanning,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    domain = service(request)
    prior = await run_in_threadpool(domain.preflight_create, body, idempotency_key)
    status, result = prior or await run_preparation(request, domain.create, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@router.get("/{planning_id}")
def get(planning_id: str, request: Request):
    query_fields(request)
    return service(request).get(planning_id)


@router.get("/{planning_id}/plan")
def plan(planning_id: str, request: Request, format: Literal["json", "markdown"] = "json"):
    query_fields(request, ("format",))
    result = service(request).plan(planning_id)
    return (
        Response(markdown(result), media_type="text/markdown") if format == "markdown" else result
    )


@router.get("/{planning_id}/events")
def events(
    planning_id: str,
    request: Request,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    query_fields(request, ("after", "limit"))
    return service(request).events(planning_id, after, limit)


@router.get("/{planning_id}/events/{event_id}")
def event_detail(planning_id: str, event_id: str, request: Request):
    query_fields(request)
    return service(request).event_detail(planning_id, event_id)


@router.post("/{planning_id}/resume")
def resume(
    planning_id: str,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
    body: Control | None = None,
):
    query_fields(request)
    domain = service(request)
    with domain.store.read() as conn:
        protocol = domain.require(conn, planning_id)["protocol_version"]
    if protocol == "planning.s2.v1":
        if body is None:
            raise ReviewError("CONTROL_BODY_REQUIRED", "S2 resume需期望版本与原因。", 422)
        status, result = domain.inputs.control(planning_id, "resume", body, idempotency_key)
    else:
        status, result = domain.resume(planning_id, idempotency_key)
    return JSONResponse(result, status_code=status)


@router.get("/{planning_id}/questions")
def questions(planning_id: str, request: Request):
    query_fields(request)
    return service(request).questions.list(planning_id)


@router.get("/{planning_id}/progress")
def progress(planning_id: str, request: Request):
    query_fields(request)
    return service(request).get(planning_id)


@router.get("/{planning_id}/evidence")
@router.get("/{planning_id}/evidence/{evidence_id}")
def evidence(planning_id: str, request: Request, evidence_id: str | None = None):
    from specflow.planning.evidence import accepted_evidence

    query_fields(request)
    return accepted_evidence(service(request), planning_id, evidence_id)


@router.get("/{planning_id}/summaries")
@router.get("/{planning_id}/summaries/{summary_id}")
def summaries(planning_id: str, request: Request, summary_id: str | None = None):
    query_fields(request)
    return service(request).summaries.list(planning_id, summary_id)


@router.post("/{planning_id}/summaries")
def request_summary(
    planning_id: str,
    body: Control,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).summaries.request(planning_id, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@router.get("/{planning_id}/background-jobs")
def background_jobs(planning_id: str, request: Request):
    import json

    query_fields(request)
    domain = service(request)
    with domain.store.read() as conn:
        domain.require(conn, planning_id)
        result = []
        for row in conn.execute(
            text(
                "SELECT id,input_id,status,error_code,body FROM "
                "contract_review_jobs WHERE review_id=:p0 ORDER "
                "BY attempt_no DESC LIMIT 100"
            ),
            {"p0": planning_id},
        ).mappings():
            job_body = json.loads(row["body"])
            binding = {}
            if job_body.get("purpose") == "memory_extraction":
                binding = domain.experiences.call_binding(
                    conn, domain.experiences.intent(conn, planning_id, job_body["intent_id"])
                )
            unknown = domain.store.row(
                conn,
                (
                    "SELECT id FROM contract_review_calls WHERE "
                    "job_id=:id AND status='UNKNOWN' LIMIT 1"
                ),
                id=row["id"],
            )
            result.append(
                {
                    **{key: value for key, value in row.items() if key != "body"},
                    "purpose": json.loads(row["body"]).get("purpose", "analysis"),
                    "blocked_reason": row["error_code"],
                    "call_remote_outcome": "unknown" if unknown else None,
                    **binding,
                }
            )
        for row in conn.execute(
            text(
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE review_id=:p0 "
                "ORDER BY created_at DESC,id LIMIT 100"
            ),
            {"p0": planning_id},
        ).mappings():
            body = (
                domain.summaries.view(conn, row)
                if row["kind"] == "summary"
                else domain.experiences.view(conn, row)
                if row["kind"] == "memory_extraction"
                else json.loads(row["body"])
            )
            result.append(
                {
                    "id": row["id"],
                    "input_id": row["input_id"],
                    "purpose": row["kind"],
                    "status": body.get("status", row["status"]),
                    "job_id": body.get("job_id"),
                    "call_id": body.get("call_id"),
                    "step_id": body.get("step_id"),
                    "local_execution_status": body.get("local_execution_status", row["status"]),
                    "local_io_state": body.get("local_io_state"),
                    "blocked_reason": body.get("blocked_reason"),
                    "call_remote_outcome": body.get("call_remote_outcome"),
                }
            )
        return {"items": result}


@router.post("/{planning_id}/memory-extractions")
def request_extraction(
    planning_id: str,
    body: MemoryExtractionCommand,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).experiences.request(planning_id, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@router.get("/{planning_id}/memory-extractions")
@router.get("/{planning_id}/memory-extractions/{extraction_id}")
def extraction(planning_id: str, request: Request, extraction_id: str | None = None):
    query_fields(request)
    return service(request).experiences.list(planning_id, extraction_id)


@router.post("/{planning_id}/answers")
def answers(
    planning_id: str,
    body: AnswerBatch,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).inputs.answer(planning_id, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@router.post("/{planning_id}/revisions")
def revise(
    planning_id: str,
    body: Revision,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).inputs.revise(planning_id, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@router.post("/{planning_id}/pause")
@router.post("/{planning_id}/cancel")
@router.post("/{planning_id}/restart")
def control(
    planning_id: str,
    body: Control,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    operation = request.url.path.rsplit("/", 1)[-1]
    status, result = service(request).inputs.control(planning_id, operation, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@router.get("/{planning_id}/plans")
def versions(
    planning_id: str,
    request: Request,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    query_fields(request, ("after", "limit"))
    domain = service(request)
    with domain.store.read() as conn:
        planning = domain.require(conn, planning_id)
        rows = list(
            conn.execute(
                text(
                    "SELECT id,revision,input_id FROM planning_plans "
                    "WHERE review_id=:p0 AND revision>:p1 ORDER BY "
                    "revision LIMIT :p2"
                ),
                {"p0": planning_id, "p1": after, "p2": limit + 1},
            ).mappings()
        )
        return {
            "items": [
                {
                    **dict(row),
                    "applicability": "current"
                    if row["id"] == planning["current_plan_id"]
                    and not domain.rules.outdated(conn, planning_id)
                    else "historical",
                }
                for row in rows[:limit]
            ],
            "next_cursor": rows[limit - 1]["revision"] if len(rows) > limit else None,
        }


@router.get("/{planning_id}/plans/{plan_id}")
def historical(
    planning_id: str, plan_id: str, request: Request, format: Literal["json", "markdown"] = "json"
):
    query_fields(request, ("format",))
    result = service(request).plan(planning_id, plan_id)
    return (
        Response(markdown(result), media_type="text/markdown") if format == "markdown" else result
    )


@router.post("/{planning_id}/refresh")
async def refresh(
    planning_id: str,
    body: Refresh,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = await run_preparation(
        request, service(request).refresh, planning_id, body, idempotency_key
    )
    return JSONResponse(result, status_code=status)


@router.post("/{planning_id}/index")
async def build_index(planning_id: str, request: Request, rebuild: bool = False):
    query_fields(request, ("rebuild",))
    return await run_preparation(
        request, service(request).retrieval.build, planning_id, False, rebuild
    )


@router.post("/{planning_id}/retrieval")
async def retrieval(planning_id: str, body: Retrieve, request: Request):
    query_fields(request)
    return await run_preparation(
        request, service(request).retrieval.search, planning_id, body.model_dump()
    )


@router.post("/{planning_id}/index-preview")
async def index_preview(planning_id: str, request: Request):
    query_fields(request)
    return await run_preparation(request, service(request).retrieval.build, planning_id, True)


@project_router.get("/{project_id}/project-rules")
def rules(project_id: str, request: Request):
    query_fields(request)
    return service(request).rules.list(project_id)


@project_router.post("/{project_id}/project-rules")
def rule(
    project_id: str,
    body: RuleCommand,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).rules.publish(project_id, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@project_router.get("/{project_id}/knowledge")
def knowledge(project_id: str, request: Request):
    query_fields(request)
    return service(request).knowledge.list(project_id)


@project_router.post("/{project_id}/knowledge/{entry_id}/retire")
def retire_knowledge(
    project_id: str,
    entry_id: str,
    body: RetireKnowledge,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).knowledge.retire(project_id, entry_id, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@project_router.get("/{project_id}/knowledge/{entry_id}")
def knowledge_detail(project_id: str, entry_id: str, request: Request):
    query_fields(request)
    return service(request).governance.detail(project_id, entry_id)


@project_router.post("/{project_id}/knowledge/{entry_id}/reviews")
def review_knowledge(
    project_id: str,
    entry_id: str,
    body: KnowledgeReviewCommand,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).governance.review(project_id, entry_id, body, idempotency_key)
    return JSONResponse(result, status_code=status)


@project_router.post("/{project_id}/knowledge/{entry_id}/revisions")
def revise_knowledge(
    project_id: str,
    entry_id: str,
    body: KnowledgeRevisionCommand,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    query_fields(request)
    status, result = service(request).experiences.revision(
        project_id, entry_id, body, idempotency_key
    )
    return JSONResponse(result, status_code=status)


@project_router.get("/{project_id}/knowledge/{entry_id}/revisions/{revision_request_id}")
def knowledge_revision(project_id: str, entry_id: str, revision_request_id: str, request: Request):
    query_fields(request)
    return service(request).experiences.revision_view(project_id, entry_id, revision_request_id)


@router.get("/{planning_id}/directory")
def directory(
    planning_id: str,
    request: Request,
    level: Literal["L0", "L1"] = "L0",
    path_prefix: str = "",
    path_prefixes: Annotated[list[str] | None, Query(max_length=8)] = None,
):
    allowed = {"level", "path_prefix", "path_prefixes"}
    singles = [key for key, _ in request.query_params.multi_items() if key != "path_prefixes"]
    if any(key not in allowed for key in request.query_params) or len(singles) != len(set(singles)):
        raise ReviewError("INVALID_QUERY", "目录含未知或重复的单值参数。", 422)
    try:
        arguments = Directory.model_validate(
            {
                "tool": "directory",
                "level": level,
                "path_prefix": path_prefix,
                "path_prefixes": path_prefixes or [],
            }
        ).model_dump()
    except ValueError as error:
        raise ReviewError("SOURCE_SCOPE_INVALID", "目录作用域参数无效或含歧义。", 422) from error
    return service(request).retrieval.directory(planning_id, arguments)


@router.post("/{planning_id}/{operation}")
def unsupported(planning_id: str, operation: str, request: Request):
    with service(request).store.read() as conn:
        service(request).require(conn, planning_id)
    raise ReviewError("PLANNING_OPERATION_UNSUPPORTED", "S1 仅支持受理、查询及同输入 resume。", 422)
