"""Compatible default HTTP entry point, including the historical Run API."""

from specflow.app_factory import create_app

__all__ = ["app", "create_app"]

app = create_app()
