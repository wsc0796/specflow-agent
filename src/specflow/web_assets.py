"""Serve only a fixed shell and hashed build-manifest assets; never a broad SPA fallback."""

import json
import re
from pathlib import Path, PurePosixPath

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse


def web_files(directory):
    if directory is None:
        return {}
    root = Path(directory).resolve(strict=True)
    index = (root / "index.html").resolve(strict=True)
    if not index.is_relative_to(root) or not index.is_file():
        raise ValueError("Invalid web shell")
    manifest_path = root / ".vite" / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("A frozen Vite manifest is required")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = {"/app": index, "/app/": index}
    for entry in manifest.values():
        names = [entry["file"], *entry.get("css", []), *entry.get("assets", [])]
        for name in names:
            path = PurePosixPath(name)
            if (
                path.is_absolute()
                or "\\" in name
                or ":" in name
                or ".." in path.parts
                or not name.startswith("assets/")
                or not re.search(r"-[A-Za-z0-9_-]{8,}\.", path.name)
            ):
                raise ValueError("Only hashed manifest assets may be public")
            target = (root / name).resolve(strict=True)
            if not target.is_relative_to(root) or not target.is_file():
                raise ValueError("Manifest asset escapes the fixed build")
            files["/app/" + name] = target
    return files


def install_web(application, files):
    if not files:
        return

    @application.api_route("/app", methods=["GET", "HEAD"], include_in_schema=False)
    @application.api_route(
        "/app/{asset_path:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    def asset(request: Request, asset_path: str = ""):
        path = files.get(request.url.path)
        if path is None:
            raise HTTPException(404, "Build asset not found")
        return FileResponse(
            path, headers={"Cache-Control": "no-store" if not asset_path else "public"}
        )
