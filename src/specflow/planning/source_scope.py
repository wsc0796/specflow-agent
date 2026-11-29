"""One deterministic directory union shared by navigation and every retrieval mode."""

from typing import Annotated

from pydantic import Field, model_validator

from specflow.contract_review.schemas import StrictModel, repo_path


class SourceScope(StrictModel):
    path_prefix: Annotated[str, Field(max_length=1024)] = ""
    path_prefixes: Annotated[list[str], Field(max_length=8)] = Field(default_factory=list)

    @model_validator(mode="after")
    def normalized_scope(self):
        if self.path_prefix and self.path_prefixes:
            raise ValueError("Use either path_prefix or path_prefixes, not both")
        values = [self.path_prefix] if self.path_prefix else self.path_prefixes
        normalized = []
        for value in values:
            if not isinstance(value, str) or not value or len(value) > 1024:
                raise ValueError("Invalid directory prefix")
            prefix = repo_path(value.rstrip("/"))
            if prefix not in normalized:
                normalized.append(prefix)
        if self.path_prefix:
            self.path_prefix = normalized[0]
        else:
            self.path_prefixes = normalized
        return self


def matches_scope(path, arguments):
    prefixes = arguments.get("path_prefixes", []) or (
        [arguments["path_prefix"]] if arguments.get("path_prefix") else []
    )
    return not prefixes or any(
        path == prefix.rstrip("/") or path.startswith(prefix.rstrip("/") + "/")
        for prefix in prefixes
    )
