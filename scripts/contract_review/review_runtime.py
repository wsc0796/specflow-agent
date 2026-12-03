"""Shared application assembly for checkout-local CR02 commands."""

from pathlib import Path

from f01_trial_guard import GuardedFlashAdapter

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.schemas import ExecutionProfile


def build_review_app(*, root, profiles, adapter, allowed_roots, api_key, mode, adapter_owned=True):
    """Validate explicit configuration and leave lifecycle ownership to the app."""
    if mode not in ("offline", "live"):
        raise ValueError("Expected offline or live review mode")
    execution_mode = "test" if mode == "offline" else "live"
    if getattr(adapter, "execution_mode", None) != execution_mode:
        raise ValueError("Review mode and adapter execution mode must match")
    if mode == "live" and not isinstance(adapter, GuardedFlashAdapter):
        raise ValueError("Live review assembly requires GuardedFlashAdapter")
    if not callable(getattr(adapter, "complete", None)):
        raise ValueError("Review adapter must implement complete")

    security = ApiSecurity(api_key=api_key, allowed_repository_roots=allowed_roots)
    security.validate_configuration()
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("At least one explicit review profile is required")
    validated_profiles = {}
    for name, value in profiles.items():
        try:
            profile = ExecutionProfile.model_validate(value)
            if name != profile.profile_id or profile.execution_mode != execution_mode:
                raise ValueError("Review profile identity or execution mode mismatch")
            frozen = profile.frozen()
            if frozen.get("provider_binding") != getattr(adapter, "binding", None):
                raise ValueError("Review profile and adapter binding must match")
        except ValueError:
            raise ValueError("Invalid review profile for the selected runtime") from None
        validated_profiles[name] = frozen

    root = Path(root).resolve()
    return create_app(
        database_url=f"sqlite:///{(root / 'reviews.sqlite').as_posix()}",
        artifact_root=root / "artifacts",
        security=security,
        contract_review_profiles=validated_profiles,
        contract_review_adapter=adapter,
        include_run_api=False,
        contract_review_adapter_owned=adapter_owned,
    )
