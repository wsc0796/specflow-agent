"""LLM client public API."""

from specflow.llm.client import LLMClient
from specflow.llm.exceptions import (
    LLMConfigurationError,
    LLMError,
    LLMResponseError,
    LLMTimeoutError,
)
from specflow.llm.mock import MockLLMClient
from specflow.llm.models import LLMMessage, LLMRequest, LLMResponse, LLMUsage
from specflow.llm.providers import OpenAICompatibleConfig

__all__ = [
    "LLMClient",
    "LLMConfigurationError",
    "LLMError",
    "LLMMessage",
    "LLMRequest",
    "LLMResponse",
    "LLMResponseError",
    "LLMTimeoutError",
    "LLMUsage",
    "MockLLMClient",
    "OpenAICompatibleConfig",
    "OpenAICompatibleLLMClient",
]


def __getattr__(name: str):
    if name == "OpenAICompatibleLLMClient":
        from specflow.llm.providers import OpenAICompatibleLLMClient

        globals()[name] = OpenAICompatibleLLMClient
        return OpenAICompatibleLLMClient
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
