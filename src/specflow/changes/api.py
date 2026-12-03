"""Same authenticated write contracts for explicit Report and Plan origins."""

from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from specflow.changes.protocol import (
    ApprovalRequest,
    ExecutionRequest,
    PlanProposalRequest,
    ReconcileRequest,
    ReportProposalRequest,
)
from specflow.contract_review.api import query_fields
from specflow.contract_review.common import ReviewError

review_router = APIRouter(prefix="/api/v1/contract-reviews", tags=["changes"])
planning_router = APIRouter(prefix="/api/v1/planning-requests", tags=["changes"])
artifact_router = APIRouter(prefix="/api/v1/change-artifacts", tags=["changes"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


def service(request):
    query_fields(request)
    value = getattr(request.app.state, "changes", None)
    if value is None:
        raise ReviewError("WRITE_CAPABILITY_DISABLED", "尚未配置写入能力。", 403)
    return value


def origin(request):
    return (
        "planning_plan"
        if request.url.path.startswith("/api/v1/planning-requests/")
        else "contract_report"
    )


@review_router.post("/{review_id}/change-proposals", status_code=201)
async def report_proposal(
    review_id: str, body: ReportProposalRequest, request: Request, idempotency_key: Key
):
    status, response = await run_in_threadpool(
        service(request).propose, review_id, "contract_report", body, idempotency_key
    )
    return JSONResponse(response, status_code=status)


@planning_router.post("/{review_id}/change-proposals", status_code=201)
async def plan_proposal(
    review_id: str, body: PlanProposalRequest, request: Request, idempotency_key: Key
):
    status, response = await run_in_threadpool(
        service(request).propose, review_id, "planning_plan", body, idempotency_key
    )
    return JSONResponse(response, status_code=status)


@review_router.get("/{review_id}/change-proposals")
@planning_router.get("/{review_id}/change-proposals")
def proposable(review_id: str, request: Request):
    return service(request).list_proposable(review_id, origin(request))


@review_router.get("/{review_id}/change-proposals/{proposal_id}")
@planning_router.get("/{review_id}/change-proposals/{proposal_id}")
def proposal(review_id: str, proposal_id: str, request: Request):
    return service(request).get_proposal(review_id, origin(request), proposal_id)


@review_router.get("/{review_id}/change-sources/{source_id}")
@planning_router.get("/{review_id}/change-sources/{source_id}")
def source(review_id: str, source_id: str, request: Request):
    return service(request).source(review_id, origin(request), source_id)


@review_router.post("/{review_id}/change-proposals/{proposal_id}/approvals", status_code=201)
@planning_router.post("/{review_id}/change-proposals/{proposal_id}/approvals", status_code=201)
async def approval(
    review_id: str, proposal_id: str, body: ApprovalRequest, request: Request, idempotency_key: Key
):
    status, response = await run_in_threadpool(
        service(request).approve, review_id, origin(request), proposal_id, body, idempotency_key
    )
    return JSONResponse(response, status_code=status)


@review_router.post("/{review_id}/change-executions", status_code=202)
@planning_router.post("/{review_id}/change-executions", status_code=202)
async def execution(review_id: str, body: ExecutionRequest, request: Request, idempotency_key: Key):
    status, response = await run_in_threadpool(
        service(request).execute, review_id, origin(request), body, idempotency_key
    )
    return JSONResponse(response, status_code=status)


@review_router.get("/{review_id}/change-executions/{execution_id}")
@planning_router.get("/{review_id}/change-executions/{execution_id}")
def execution_status(review_id: str, execution_id: str, request: Request):
    return service(request).get_execution(review_id, origin(request), execution_id)


@review_router.post("/{review_id}/change-executions/{execution_id}/reconcile")
@planning_router.post("/{review_id}/change-executions/{execution_id}/reconcile")
async def reconcile(
    review_id: str,
    execution_id: str,
    body: ReconcileRequest,
    request: Request,
    idempotency_key: Key,
):
    status, response = await run_in_threadpool(
        service(request).reconcile, review_id, origin(request), execution_id, body, idempotency_key
    )
    return JSONResponse(response, status_code=status)


@artifact_router.get("/{artifact_id}")
def artifact(artifact_id: str, request: Request):
    data, receipt = service(request).artifact(artifact_id)
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{receipt["artifact_id"]}.zip"',
            "Cache-Control": "no-store",
        },
    )
