"""Single application assembly shared by CR02 and the compatible default API."""

import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from specflow import __version__
from specflow.api_security import ApiSecurity
from specflow.contract_review.api import BodyLimitMiddleware, decisions_router
from specflow.contract_review.api import router as contract_reviews_router
from specflow.contract_review.common import ReviewError
from specflow.contract_review.impact_api import router as contract_impacts_router
from specflow.contract_review.instance_lock import InstanceLock
from specflow.contract_review.service import ReviewService
from specflow.contract_review.sources import GitSnapshotReader
from specflow.contract_review.store import ReviewStore
from specflow.contract_review.worker import ReviewWorker
from specflow.db import Database, default_url
from specflow.planning.api import project_router as planning_project_router
from specflow.planning.api import router as planning_router
from specflow.planning.service import PlanningService
from specflow.planning.ui import router as ui_router
from specflow.preparation import PreparationGate, PreparationLimits
from specflow.projects import router as projects_router


def create_app(
    database_url: str | None = None,
    artifact_root: Path | None = None,
    security: ApiSecurity | None = None,
    contract_review_profiles: dict | None = None,
    contract_review_adapter=None,
    contract_impact_profiles: dict | None = None,
    *,
    include_run_api: bool = True,
    planning_profiles: dict | None = None,
    planning_read_only: bool = False,
    planning_embedding_directory: Path | None = None,
    preparation_limits: PreparationLimits | None = None,
    contract_review_adapter_owned: bool = False,
    change_configuration=None,
    web_directory: Path | None = None,
    host_applied_assets: list[dict] | None = None,
    host_regression_binding: dict | None = None,
    mysql_test_registration: dict | None = None,
) -> FastAPI:
    """Build the shared API; CR02 entry points explicitly omit the historical Run API."""
    if include_run_api:
        from specflow.runs import recover_interrupted_runs
        from specflow.runs import router as runs_router

    database = (
        Database(database_url or default_url())
        if mysql_test_registration is None
        else Database(
            database_url or default_url(), mysql_test_registration=mysql_test_registration
        )
    )
    run_artifact_root = artifact_root or Path("data/runs")
    security = security or ApiSecurity.from_env()
    from specflow.planning.runtime_assets import RuntimeAssets

    runtime_assets = RuntimeAssets(host_applied_assets, host_regression_binding)
    from specflow.web_assets import web_files

    public_web_files = web_files(web_directory)
    reviews_enabled = (
        contract_review_profiles is not None
        or contract_impact_profiles is not None
        or planning_profiles is not None
        or planning_read_only
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        security.validate_configuration()
        application.state.database = database
        application.state.artifact_root = run_artifact_root
        application.state.security = security
        run_artifact_root.mkdir(parents=True, exist_ok=True)
        review_lock = None
        review_worker = None
        preparations = PreparationGate(preparation_limits)
        application.state.preparations = preparations
        application.state.shutdown_phase = "open"
        try:
            # Explicit configuration is required. The legacy application never
            # selects a real provider or a fake profile on behalf of a caller.
            if reviews_enabled:
                from specflow.planning.runtime import validate_provider_profiles

                validate_provider_profiles(planning_profiles, contract_review_adapter)
            if database.is_mysql:
                if (
                    contract_review_adapter is not None
                    and getattr(contract_review_adapter, "execution_mode", None) != "test"
                ):
                    raise RuntimeError(
                        "MySQL runtime requires an explicit controlled synthetic adapter"
                    )
                guarded_ledger = getattr(contract_review_adapter, "ledger", None)
                if guarded_ledger is not None:
                    bind_database = getattr(guarded_ledger, "bind_worker_database", None)
                    if bind_database is None:
                        raise RuntimeError("MySQL guard must support an explicit backend binding")
                    bind_database(database)
                # All applications, including reviews-disabled legacy Runs, use
                # the same admission/boot. Startup performs no schema DDL.
                database.start_mysql_runtime()
            if reviews_enabled and not database.is_mysql:
                db_path = database.engine.url.database
                if not db_path or db_path == ":memory:":
                    raise RuntimeError("Contract reviews require a file-backed SQLite database")
                review_lock = InstanceLock(db_path)
                review_lock.acquire()
            database.create_schema()
            if include_run_api:
                recover_interrupted_runs(database)
            if reviews_enabled:
                store = ReviewStore(database)
                store.migrate()

                def validate_review_path(path):
                    try:
                        return security.validate_repository_path(str(path))
                    except HTTPException as error:
                        raise ReviewError(
                            "REPOSITORY_PATH_FORBIDDEN", "仓库或 Git 元数据超出允许范围。", 403
                        ) from error

                application.state.contract_reviews = ReviewService(
                    store,
                    GitSnapshotReader(validate_review_path),
                    contract_review_profiles,
                    impact_profiles=contract_impact_profiles,
                    runtime_assets=runtime_assets,
                )
                application.state.contract_reviews.planning = PlanningService(
                    application.state.contract_reviews,
                    planning_profiles,
                    read_only=planning_read_only,
                    embedding_directory=planning_embedding_directory,
                )
                application.state.contract_reviews.business_read_only = planning_read_only
                if change_configuration is not None:
                    from specflow.changes.service import ChangeService

                    application.state.changes = ChangeService(
                        application.state.contract_reviews, change_configuration
                    )
                    application.state.contract_reviews.changes = application.state.changes
                if contract_review_adapter is not None:
                    review_worker = ReviewWorker(
                        application.state.contract_reviews, contract_review_adapter
                    )
                    application.state.contract_reviews.worker = review_worker
                    review_worker.start()
            yield
        finally:
            application.state.shutdown_phase = "draining"
            if review_worker is not None:
                review_worker.stop_event.set()
                review_worker.wake_event.set()

            def finish_resources():
                if review_lock is not None:
                    review_lock.release()
                database.close()
                application.state.shutdown_phase = "closed"

            def release_resources():
                try:
                    if review_worker is not None:
                        review_worker.close()
                    if contract_review_adapter_owned and contract_review_adapter is not None:
                        close = getattr(contract_review_adapter, "close", None)
                        if close is not None:
                            if close() is False:
                                application.state.shutdown_phase = "draining"
                                wait = getattr(contract_review_adapter, "wait_closed", None)
                                if wait is None:
                                    application.state.shutdown_error = "UNSUPPORTED_ADAPTER_DRAIN"
                                    return

                                def finish_adapter_drain():
                                    while wait() is not True:
                                        application.state.shutdown_error = (
                                            "ADAPTER_DRAIN_UNCONFIRMED"
                                        )
                                        threading.Event().wait(0.05)
                                    application.state.shutdown_error = None
                                    finish_resources()

                                drain = threading.Thread(
                                    target=finish_adapter_drain, name="adapter-drain", daemon=True
                                )
                                application.state.adapter_drain = drain
                                drain.start()
                                return
                except BaseException as error:
                    application.state.shutdown_phase = "draining_error"
                    application.state.shutdown_error = type(error).__name__
                    return
                finish_resources()

            if await preparations.close():
                release_resources()
            else:
                # A grace expiry is a fact about waiting, not proof of physical stop.
                # Keep owned resources until the already-admitted sync work has ended.
                application.state.shutdown_phase = "draining"

                def finish_draining():
                    preparations.quiescent.wait()
                    release_resources()

                drain = threading.Thread(
                    target=finish_draining, name="preparation-drain", daemon=True
                )
                application.state.preparation_drain = drain
                drain.start()

    application = FastAPI(title="SpecFlow Agent", version=__version__, lifespan=lifespan)
    application.add_middleware(BodyLimitMiddleware)

    @application.exception_handler(ReviewError)
    async def review_error_handler(request: Request, error: ReviewError):
        return JSONResponse(error.envelope(), status_code=error.status)

    @application.middleware("http")
    async def require_authenticated_route(request: Request, call_next):
        if request.url.path == "/health":
            return await call_next(request)
        if request.method in ("GET", "HEAD") and request.url.path in public_web_files:
            return await call_next(request)
        try:
            security.require_request(request)
        except HTTPException as error:
            return JSONResponse(
                status_code=error.status_code,
                content={"detail": error.detail},
                headers=error.headers,
            )
        if planning_read_only and request.method not in ("GET", "HEAD", "OPTIONS"):
            error = ReviewError("PLANNING_READ_ONLY", "兼容保全模式拒绝业务写入。")
            return JSONResponse(error.envelope(), status_code=error.status)
        return await call_next(request)

    application.include_router(projects_router, dependencies=[Depends(security.require_api_key)])
    application.include_router(ui_router, dependencies=[Depends(security.require_api_key)])
    if include_run_api:
        application.include_router(runs_router, dependencies=[Depends(security.require_api_key)])
    application.include_router(
        contract_reviews_router, dependencies=[Depends(security.require_api_key)]
    )
    application.include_router(decisions_router, dependencies=[Depends(security.require_api_key)])
    application.include_router(
        contract_impacts_router, dependencies=[Depends(security.require_api_key)]
    )
    if change_configuration is not None:
        from specflow.changes.api import artifact_router
        from specflow.changes.api import planning_router as change_planning_router
        from specflow.changes.api import review_router as change_review_router

        for changes_router in (change_review_router, change_planning_router, artifact_router):
            application.include_router(
                changes_router, dependencies=[Depends(security.require_api_key)]
            )
    # The historical planning router ends in a one-segment POST fallback.
    # Register concrete W routes before that fallback can consume them.
    application.include_router(planning_router, dependencies=[Depends(security.require_api_key)])
    application.include_router(
        planning_project_router, dependencies=[Depends(security.require_api_key)]
    )

    @application.get("/health", tags=["system"])
    def health_check() -> dict[str, str]:
        """Return a minimal liveness response for deployment and smoke tests."""
        return {"status": "ok"}

    original_openapi = application.openapi

    def secured_openapi() -> dict:
        schema = original_openapi()
        components = schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})
        security_schemes["ApiKeyAuth"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
        }
        security_schemes["BearerAuth"] = {"type": "http", "scheme": "bearer"}
        schema["security"] = [{"ApiKeyAuth": []}, {"BearerAuth": []}]
        schema["paths"]["/health"]["get"]["security"] = []
        return schema

    application.openapi = secured_openapi
    from specflow.web_assets import install_web

    install_web(application, public_web_files)

    return application
