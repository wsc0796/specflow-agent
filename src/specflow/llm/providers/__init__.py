"""OpenAI-compatible Provider public API."""

from specflow.llm.providers.config import OpenAICompatibleConfig

__all__ = ["OpenAICompatibleConfig", "OpenAICompatibleLLMClient"]


def __getattr__(name: str):
    if name == "OpenAICompatibleLLMClient":
        from specflow.llm.providers.openai_compatible import OpenAICompatibleLLMClient

        globals()[name] = OpenAICompatibleLLMClient
        return OpenAICompatibleLLMClient
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
