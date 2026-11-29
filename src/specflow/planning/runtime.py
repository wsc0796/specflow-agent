"""Explicit planning assembly on the original SQLite and single shared Worker."""

from pathlib import Path

from specflow.api_security import ApiSecurity
from specflow.planning.protocol import registered_profile
from specflow.planning.trial_guard import GuardedPlanningAdapter


def validate_provider_profiles(profiles, adapter):
    for key, raw in (profiles or {}).items():
        profile = registered_profile(raw)
        if profile["profile_id"] != key:
            raise ValueError("Planning profile registration identity mismatch")
        if "provider_binding" in profile:
            if not isinstance(adapter, GuardedPlanningAdapter):
                raise ValueError(
                    "Explicit planning provider profiles require their guarded adapter"
                )
            adapter.check_profile(profile)


def build_planning_app(*, root, profiles, adapter, allowed_roots, api_key, mode="offline"):
    from specflow.app_factory import create_app
    from specflow.planning.live_guard import LiveGuardedPlanningAdapter

    if (
        mode not in ("offline", "live")
        or (mode == "live" and not isinstance(adapter, LiveGuardedPlanningAdapter))
        or (mode == "offline" and isinstance(adapter, LiveGuardedPlanningAdapter))
    ):
        raise ValueError("PLANNING_REMOTE_AUTHORIZATION_REQUIRED")
    if not profiles or not isinstance(adapter, GuardedPlanningAdapter):
        raise ValueError("Explicit guarded planning configuration required")
    validate_provider_profiles(profiles, adapter)
    root = Path(root).resolve()
    if adapter.ledger.worker_database != root / "planning.sqlite":
        raise ValueError("Planning trial and Worker database identity mismatch")
    security = ApiSecurity(api_key=api_key, allowed_repository_roots=allowed_roots)
    security.validate_configuration()
    return create_app(
        database_url=f"sqlite:///{(root / 'planning.sqlite').as_posix()}",
        artifact_root=root / "artifacts",
        security=security,
        planning_profiles=profiles,
        contract_review_adapter=adapter,
        contract_review_adapter_owned=True,
        include_run_api=False,
    )
