"""Host path/role policy, independent of candidate labels and rationale."""

import re
from pathlib import PurePosixPath

from specflow.contract_review.common import ReviewError
from specflow.contract_review.schemas import repo_path

RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
DENIED_PARTS = {
    ".git",
    ".github",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    "tests",
    "test",
    "src",
    "implementation",
    "permissions",
    "credentials",
}
DENIED_NAMES = {
    "agents.md",
    "agents.override.md",
    "skill.md",
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "package-lock.json",
    "requirements.txt",
    "poetry.lock",
    ".env",
    "acl.json",
    "permissions.json",
    "settings.json",
    "config.json",
}


def safe_path(value):
    try:
        repo_path(value)
    except ValueError as error:
        raise ReviewError("CHANGE_SCOPE_FORBIDDEN", "文件路径不在允许范围。", 403) from error
    parts = value.split("/")
    if any(
        part.endswith((" ", "."))
        or part.split(".")[0].lower() in RESERVED
        or re.search(r'[<>"|?*]', part)
        for part in parts
    ):
        raise ReviewError("CHANGE_SCOPE_FORBIDDEN", "文件路径存在平台别名或保留名。", 403)
    return value


def allowed_role(path, policy):
    safe_path(path)
    lowered = path.lower()
    parts = lowered.split("/")
    if any(part in DENIED_PARTS or part.startswith(".git") for part in parts):
        return None
    if parts[-1] in DENIED_NAMES or any(part.startswith(".") for part in parts):
        return None
    extension = PurePosixPath(path).suffix.lower()
    if (
        path in policy.documentation_names
        or any(path.startswith(prefix) for prefix in policy.documentation_prefixes)
    ) and extension in policy.documentation_extensions:
        return "documentation"
    if any(path.startswith(prefix) for prefix in policy.example_prefixes) and (
        extension in policy.example_extensions
    ):
        if extension == ".json" and any(
            word in parts[-1] for word in ("permission", "secret", "auth")
        ):
            return None
        return "example"
    return None


def require_target(path, roles, policy):
    role = allowed_role(path, policy)
    # Planning catalog roles are host-derived from safe locations, never from the model.
    if role is None or not roles or set(roles) - {"documentation", "example"}:
        raise ReviewError("CHANGE_SCOPE_FORBIDDEN", "仅允许宿主认可的文档或受控示例。", 403)
    if role not in roles:
        raise ReviewError("CHANGE_SCOPE_FORBIDDEN", "来源角色与写入策略不一致。", 403)
    return role
