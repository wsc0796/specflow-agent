"""Explicit local text grants and immutable, separately typed document snapshots."""

import os
from pathlib import Path

from specflow.contract_review.common import ReviewError, canonical, digest, identity, now


class Documents:
    def __init__(self, service):
        self.service, self.store = service, service.store

    def prepare(self, project_id, selections):
        documents = []
        for selection in selections:
            supplied = Path(selection.path)
            try:
                # Resolve only after rejecting links/junctions on every component.
                absolute = supplied.absolute()
                if not supplied.is_absolute() or any(
                    part.is_symlink() or part.is_junction()
                    for part in (absolute, *absolute.parents)
                ):
                    raise ReviewError(
                        "DOCUMENT_PATH_FORBIDDEN", "文档必须是明确授权的普通本地文件。", 403
                    )
                path = supplied.resolve(strict=True)
                self.service.sources.validate_path(path)
                if path.suffix.lower() not in (".md", ".markdown", ".txt") or not path.is_file():
                    raise ReviewError(
                        "UNSUPPORTED_DOCUMENT", "仅支持本地Markdown/TXT普通文件。", 422
                    )
                with path.open("rb") as stream:
                    before = os.fstat(stream.fileno())
                    raw = stream.read(512 * 1024 + 1)
                    after = os.fstat(stream.fileno())
                if len(raw) > 512 * 1024:
                    raise ReviewError("DOCUMENT_TOO_LARGE", "单份文档超过512KiB。", 413)
                if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                    after.st_ino,
                    after.st_size,
                    after.st_mtime_ns,
                ):
                    raise ReviewError("DOCUMENT_CHANGED", "导入期间文档变化，未受理。", 409)
                text = raw.decode("utf-8")
                if not text.strip() or "\x00" in text:
                    raise ValueError("Empty or binary text")
                if any(
                    part.is_symlink() or part.is_junction()
                    for part in (absolute, *absolute.parents)
                ):
                    raise ReviewError("DOCUMENT_PATH_FORBIDDEN", "导入期间路径变为链接。", 403)
            except (OSError, ValueError) as error:
                raise ReviewError(
                    "DOCUMENT_UNREADABLE", "授权文档不可读取为UTF-8正文。", 422
                ) from error
            documents.append(
                {
                    "id": identity("pdoc"),
                    "project_id": project_id,
                    "document_key": selection.document_key,
                    "path": selection.document_key,
                    "source_kind": "local_document",
                    "source_version": digest(raw),
                    "body_hash": digest(raw),
                    "raw": raw,
                    "bytes": len(raw),
                    "grant_path": str(path),
                    "authorization_scope": "explicit_local_file",
                }
            )
        if sum(item["bytes"] for item in documents) > 2 * 1024**2:
            raise ReviewError("DOCUMENT_TOO_LARGE", "本次文档总量超过2MiB。", 413)
        return documents

    def save_in_tx(self, conn, documents):
        references = []
        for item in documents:
            self.store.reserve_records(
                conn, len(canonical({k: v for k, v in item.items() if k != "raw"}).encode())
            )
            changed = self.store.execute(
                conn,
                (
                    "UPDATE contract_review_capacity SET "
                    "snapshot_bytes=snapshot_bytes+:size WHERE id=1 "
                    "AND snapshot_bytes+:size<=:capacity"
                ),
                size=item["bytes"],
                capacity=self.store.snapshot_capacity,
            )
            if changed.rowcount != 1:
                raise ReviewError("STORAGE_CAPACITY_EXCEEDED", "文档快照容量不足。", 503)
            metadata = {
                key: value for key, value in item.items() if key not in ("raw", "grant_path")
            }
            self.store.execute(
                conn,
                (
                    "INSERT INTO planning_document_snapshots (id,"
                    "project_id,document_key,source_version,"
                    "grant_path,raw_bytes,body,created_at) VALUES "
                    "(:id,:project,:key,:version,:grant,:raw,:body,"
                    ":at)"
                ),
                id=item["id"],
                project=item["project_id"],
                key=item["document_key"],
                version=item["source_version"],
                grant=item["grant_path"],
                raw=item["raw"],
                body=canonical(metadata),
                at=now(),
            )
            references.append(metadata)
        return references

    def require(self, conn, project_id, reference):
        row = self.store.row(
            conn,
            ("SELECT * FROM planning_document_snapshots WHERE id=:id AND project_id=:project"),
            id=reference["id"],
            project=project_id,
        )
        if row is None:
            raise ReviewError("CHECKPOINT_REFERENCE_MISSING", "所需文档原文快照缺失。")
        self.service.sources.validate_path(row["grant_path"])
        if (
            digest(row["raw_bytes"]) != reference["body_hash"]
            or row["source_version"] != reference["source_version"]
        ):
            raise ReviewError("SOURCE_INTEGRITY_INVALID", "文档快照正文或版本损坏。")
        return row

    def read(self, conn, project_id, reference, start, end):
        row = self.require(conn, project_id, reference)
        lines = row["raw_bytes"].decode("utf-8").splitlines(keepends=True)
        excerpt = "".join(lines[start - 1 : end])
        if len(excerpt.encode()) > 64 * 1024:
            raise ReviewError("SOURCE_TOO_LARGE", "请缩小正文读取行范围。", 413)
        evidence = {
            "source_kind": "local_document",
            "document_snapshot_id": row["id"],
            "source_id": row["id"],
            "path": reference["document_key"],
            "source_version": row["source_version"],
            "start_line": start,
            "end_line": min(end, len(lines)),
            "excerpt": excerpt,
            "excerpt_hash": digest(excerpt.encode()),
        }
        evidence["evidence_id"] = "pe_" + digest(evidence)
        return {
            "tool": "read_document",
            "status": "readable" if excerpt else "range_empty",
            "evidence": [evidence] if excerpt else [],
            "total_lines": len(lines),
        }
