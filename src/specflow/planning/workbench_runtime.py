"""Explicit local live assembly; preflight/startup never dispatch a model request."""

import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import ReviewError
from specflow.contract_review.provider import ProviderFailure
from specflow.llm.providers.config import OpenAICompatibleConfig
from specflow.planning.protocol import registered_profile
from specflow.planning.workbench_guard import (
    PRICE_SOURCE,
    WorkbenchAdapter,
    WorkbenchLedger,
    WorkbenchPolicy,
)

PROFILE_ID = "workbench-deepseek-flash"


def load_policy(path):
    path = Path(path)
    if path.is_file():
        return WorkbenchPolicy(**json.loads(path.read_text(encoding="utf-8")))
    return WorkbenchPolicy(
        authorization="workbench-staging-not-authorized",
        not_before="2020-01-01T00:00:00Z",
        expires="2100-01-01T00:00:00Z",
        max_cost_micro_usd=0,
        call_limit=0,
    )


def provider_config(environment=None):
    source = dict(os.environ if environment is None else environment)
    # The shared planning profile allows up to 45s per model call.
    source["SPECFLOW_LLM_TIMEOUT_SECONDS"] = "45"
    config = OpenAICompatibleConfig.from_env(source)
    if config.base_url != "https://api.deepseek.com" or config.model != "deepseek-flash":
        raise ValueError("WORKBENCH_UNSUPPORTED_PROVIDER_OR_MODEL")
    return config


def preflight(workspace, repository_roots, policy_path, *, environment=None):
    config = provider_config(environment)
    policy = load_policy(policy_path)
    roots = [Path(p).resolve(strict=True) for p in repository_roots]
    if not roots or any(not p.is_dir() for p in roots):
        raise ValueError("WORKBENCH_REPOSITORY_ROOT_REQUIRED")
    reason = None
    try:
        policy.require_window()
    except ProviderFailure as error:
        reason = error.code
    return {
        "execution_mode": "live",
        "provider_host": urlsplit(config.base_url).hostname,
        "model": config.model,
        "provider_configured": True,
        "dispatch_enabled": reason is None,
        "blocked_reason": reason,
        "workspace": str(Path(workspace).resolve()),
        "allowed_repository_roots": [str(p) for p in roots],
        "authorization": policy.authorization,
        "expires": policy.expires,
        "price_source": PRICE_SOURCE,
        "network_requests": 0,
    }


def local_access_key(workspace):
    path = Path(workspace) / "local-api-key.txt"
    if not path.is_file():
        with path.open("x", encoding="ascii") as stream:
            stream.write(secrets.token_urlsafe(32))
    key = path.read_text(encoding="ascii").strip()
    if not key or not key.isascii():
        raise ValueError("WORKBENCH_LOCAL_ACCESS_KEY_INVALID")
    return key


def workbench_app(
    workspace,
    *,
    repository_roots,
    policy_path=None,
    web_directory=None,
    environment=None,
    transport=None,
    api_key=None,
):
    workspace = Path(workspace).resolve()
    policy_path = Path(policy_path) if policy_path else workspace / "authorization.json"
    preflight(workspace, repository_roots, policy_path, environment=environment)
    workspace.mkdir(parents=True, exist_ok=True)
    policy = load_policy(policy_path)
    ledger = WorkbenchLedger(
        workspace / "budget.sqlite",
        policy,
        workspace / "planning.sqlite",
        repository_roots=repository_roots,
    )
    config = provider_config(environment)
    adapter = WorkbenchAdapter(config, ledger, transport=transport)
    profile = registered_profile(
        {
            "profile_id": PROFILE_ID,
            "engine_version": "planning-engine.s3",
            "execution_mode": "live",
            "model": policy.model,
            "provider_binding": adapter.binding,
            "policy_binding": policy.binding,
            "model_timeout_seconds": config.timeout_seconds,
            "context_characters": 40000,
            "attempt_seconds": 300.0,
        }
    )
    security = ApiSecurity(
        api_key=api_key or local_access_key(workspace),
        allowed_repository_roots=tuple(str(Path(p).resolve()) for p in repository_roots),
    )
    security.validate_configuration()
    app = create_app(
        database_url=f"sqlite:///{(workspace / 'planning.sqlite').as_posix()}",
        artifact_root=workspace / "artifacts",
        security=security,
        planning_profiles={PROFILE_ID: profile},
        contract_review_adapter=adapter,
        contract_review_adapter_owned=True,
        include_run_api=False,
        web_directory=web_directory,
    )

    def status():
        reason = None
        try:
            ledger.require_dispatch()
        except ProviderFailure as error:
            reason = error.code
        return {
            "provider_host": "api.deepseek.com",
            "model": policy.model,
            "provider_configured": True,
            "dispatch_enabled": reason is None,
            "blocked_reason": reason,
            "authorization": policy.authorization,
            "expires": policy.expires,
            "budget": ledger.summary(),
            "price_source": PRICE_SOURCE,
            "accounting": "按高峰费率估算美元上界；不是供应商实际扣款账单",
            "features": {
                "analysis": True,
                "clarification": True,
                "citations": True,
                "reviewer": True,
                "plan": True,
                "write_execution": False,
                "rsi": False,
                "automatic_experience": False,
            },
        }

    app.state.workbench_status = status
    app.state.workbench_ledger = ledger
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def guarded_lifespan(application):
        async with original_lifespan(application):
            ledger.recover_pending()
            yield

    app.router.lifespan_context = guarded_lifespan

    @app.middleware("http")
    async def workbench_boundary(request, call_next):
        path = request.url.path
        if request.method == "POST":
            # Scope remains analysis and plans; deny every unassembled write feature.
            forbidden = any(
                part in path
                for part in (
                    "/memory-extractions",
                    "/summaries",
                    "/improvements",
                    "/changes",
                    "/knowledge",
                    "/project-rules",
                    "/contract-reviews",
                    "/contract-impact-discoveries",
                )
            )
            starts_work = path == "/api/v1/planning-requests" or path.rsplit("/", 1)[-1] in (
                "resume",
                "restart",
                "answers",
                "revisions",
                "refresh",
            )
            if forbidden or starts_work:
                try:
                    security.require_request(request)
                except HTTPException as error:
                    return JSONResponse({"detail": error.detail}, status_code=error.status_code)
                try:
                    if forbidden:
                        raise ReviewError(
                            "WORKBENCH_FEATURE_DISABLED", "本工作台仅开放分析、澄清和方案。"
                        )
                    ledger.require_dispatch()
                    adapter.dispatch_armed = True
                except ReviewError as error:
                    return JSONResponse(error.envelope(), status_code=error.status)
        return await call_next(request)

    return app
