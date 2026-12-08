"""Full fixed Git catalog with bounded, offline object reads and literal search."""

import hashlib
import json
import math
import os
import subprocess
import threading
from pathlib import Path

from specflow.business_sql import insert_full_value
from specflow.contract_review.common import ReviewError, digest, identity

MAX_FILES = 30000
MAX_FILE_BYTES = 512 * 1024
MAX_PAGE_BYTES = 64 * 1024
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".zip", ".woff2", ".ico"}


class GitObjects:
    def __init__(self, repository, validate_path, *, before_dispatch=None, timeout_seconds=None):
        self.before_dispatch = before_dispatch
        self.timeout_seconds = timeout_seconds
        try:
            self.root = Path(repository).resolve(strict=True)
            validate_path(self.root)
            for option in ("--git-dir", "--git-common-dir"):
                location = self.git(["rev-parse", "--path-format=absolute", option], 4096)
                metadata = Path(os.fsdecode(location).strip()).resolve(strict=True)
                validate_path(metadata)
            objects = (metadata / "objects").resolve(strict=True)
            validate_path(objects)
            info = (objects / "info").resolve()
            validate_path(info)
            if os.path.lexists(info / "alternates"):
                raise ReviewError("UNSUPPORTED_SOURCE", "不支持替代对象库。", 422)
        except (OSError, ValueError) as error:
            raise ReviewError("INVALID_SOURCE", "固定仓库不可读取。", 422) from error

    def git(self, arguments, cap, *, timeout_seconds=None):
        limits = [15.0]
        for value in (
            self.timeout_seconds,
            timeout_seconds,
            self.before_dispatch() if self.before_dispatch is not None else None,
        ):
            if value is not None:
                value = float(value)
                if not math.isfinite(value) or value <= 0:
                    raise ReviewError("SOURCE_TIMEOUT", "Git派发前期限已到，未启动新进程。", 503)
                limits.append(value)
        wait_seconds = min(limits)
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        try:
            process = subprocess.Popen(
                [
                    "git",
                    "--no-replace-objects",
                    "--no-lazy-fetch",
                    "--literal-pathspecs",
                    "-c",
                    "protocol.allow=never",
                    "-C",
                    str(self.root),
                    *arguments,
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as error:
            raise ReviewError("DEPENDENCY_UNAVAILABLE", "Git 读取不可用。", 503) from error
        chunks, oversized = [], threading.Event()

        def drain():
            size = 0
            while block := process.stdout.read(65536):
                size += len(block)
                if size > cap:
                    oversized.set()
                    process.kill()
                    break
                chunks.append(block)

        reader = threading.Thread(target=drain)
        reader.start()
        try:
            process.wait(timeout=wait_seconds)
        except subprocess.TimeoutExpired as error:
            process.kill()
            raise ReviewError("SOURCE_TIMEOUT", "Git 读取超时。", 503) from error
        finally:
            process.wait()
            reader.join()
            process.stdout.close()
        if oversized.is_set():
            raise ReviewError("SOURCE_TOO_LARGE", "Git 输出超过读取上限。", 413)
        if process.returncode:
            raise ReviewError("INVALID_SOURCE", "固定 Git 对象不可离线读取。", 422)
        return b"".join(chunks)


class PlanningSources:
    def __init__(self, validate_path, store=None):
        self.validate_path = validate_path
        self.store = store

    def prepare(self, repository, source):
        snapshot_id = identity("psnap")
        objects = GitObjects(repository, self.validate_path)
        if objects.git(["cat-file", "-t", source.commit_sha], 32) != b"commit\n":
            raise ReviewError("INVALID_SOURCE", "来源必须是固定 commit。", 422)
        output = objects.git(["ls-tree", "-r", "-l", "-z", source.commit_sha], 16 * 1024**2)
        files = []
        for entry in output.rstrip(b"\x00").split(b"\x00") if output else []:
            metadata, raw_path = entry.split(b"\t", 1)
            mode, kind, oid, size = metadata.decode("ascii").split()
            try:
                path = raw_path.decode("utf-8")
            except UnicodeError as error:
                raise ReviewError("UNSUPPORTED_SOURCE", "目录路径不是 UTF-8。", 422) from error
            size = int(size) if size != "-" else 0
            status = "uninspected"
            if mode not in ("100644", "100755") or kind != "blob":
                status = "unsupported_type"
            elif size > MAX_FILE_BYTES:
                status = "oversized"
            elif len(path) > 1024 or any(ord(char) < 32 for char in path):
                status = "unsupported_path"
            elif Path(path).suffix.lower() in BINARY_SUFFIXES:
                status = "binary_type"
            files.append(
                {
                    "path": path,
                    "oid": oid,
                    "bytes": size,
                    "mode": mode,
                    "status": status,
                    "source_id": "psrc_" + digest({"snapshot": snapshot_id, "path": path}),
                }
            )
            if len(files) > MAX_FILES:
                raise ReviewError(
                    "SOURCE_TOO_LARGE", "完整目录超过 30000 项，未受理截断来源。", 413
                )
        if not files:
            raise ReviewError("INVALID_SOURCE", "固定 Git 树为空。", 422)
        return {
            "snapshot_id": snapshot_id,
            "commit_sha": source.commit_sha,
            "repository": str(objects.root),
            "files": sorted(files, key=lambda x: x["path"]),
            "catalog_complete": True,
            "byte_count": 0,
        }

    def execute(self, catalog, arguments):
        files = catalog["files"]
        tool = arguments["tool"]
        if tool == "list_tree":
            cursor, limit = arguments["cursor"], arguments["limit"]
            page = files[cursor : cursor + limit]
            end = cursor + len(page)
            return {
                "tool": tool,
                "entries": page,
                "total": len(files),
                "catalog_complete": True,
                "next_cursor": end if end < len(files) else None,
                "truncated": end < len(files),
                "evidence": [],
            }
        objects = None

        def read(item):
            nonlocal objects
            if item["status"] != "uninspected":
                return None, item["status"]
            cached = None
            if self.store is not None:
                with self.store.read() as conn:
                    cached = self.store.row(
                        conn,
                        (
                            "SELECT `id`,`snapshot_id`,`path`,`roles`,"
                            "`raw_bytes`,`body_hash` FROM "
                            "contract_review_source_blobs WHERE id=:id AND "
                            "snapshot_id=:snapshot"
                        ),
                        id=item["source_id"],
                        snapshot=catalog["snapshot_id"],
                    )
            if cached is not None:
                raw = cached["raw_bytes"]
                if digest(raw) != cached["body_hash"]:
                    raise ReviewError("SOURCE_INTEGRITY_INVALID", "已保存正文校验失败。")
            else:
                if objects is None:
                    objects = GitObjects(catalog["repository"], self.validate_path)
                raw = objects.git(["cat-file", "blob", item["oid"]], MAX_FILE_BYTES)
            if len(raw) != item["bytes"]:
                raise ReviewError("INVALID_SOURCE", "Git 对象大小与固定目录不符。", 422)
            oid = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\x00" + raw).hexdigest()
            if oid != item["oid"]:
                raise ReviewError("SOURCE_INTEGRITY_INVALID", "固定 Git blob 内容标识不符。")
            try:
                text = raw.decode("utf-8")
            except UnicodeError:
                return None, "not_utf8"
            if "\x00" in text or text.startswith("version https://git-lfs.github.com/spec/v1"):
                return None, "binary_or_lfs"
            if cached is None and self.store is not None:
                with self.store.transaction() as conn:
                    existing = self.store.row(
                        conn,
                        "SELECT id FROM contract_review_source_blobs WHERE id=:id",
                        id=item["source_id"],
                    )
                    if existing is None:
                        reserved = self.store.execute(
                            conn,
                            (
                                "UPDATE contract_review_capacity SET "
                                "snapshot_bytes=snapshot_bytes+:size WHERE id=1 "
                                "AND snapshot_bytes+:size<=:capacity"
                            ),
                            size=len(raw),
                            capacity=self.store.snapshot_capacity,
                        )
                        if reserved.rowcount != 1:
                            raise ReviewError(
                                "STORAGE_CAPACITY_EXCEEDED", "按需正文保存容量不足。", 503
                            )
                        insert_full_value(
                            conn,
                            "contract_review_source_blobs",
                            {
                                "id": item["source_id"],
                                "snapshot_id": catalog["snapshot_id"],
                                "path": item["path"],
                                "roles": json.dumps(["planning_git", "utf-8"]),
                                "raw_bytes": raw,
                                "body_hash": digest(raw),
                            },
                            execute=self.store.execute,
                        )
                        self.store.execute(
                            conn,
                            (
                                "UPDATE contract_review_snapshots SET "
                                "byte_count=byte_count+:size WHERE id=:id"
                            ),
                            id=catalog["snapshot_id"],
                            size=len(raw),
                        )
            return text, "readable"

        def evidence(item, start, end, excerpt):
            value = {
                "path": item["path"],
                "start_line": start,
                "end_line": end,
                "excerpt": excerpt,
                "excerpt_hash": digest(excerpt.encode()),
                "blob_oid": item["oid"],
                "source_id": item["source_id"],
            }
            value["evidence_id"] = "pe_" + digest(value)
            return value

        if tool == "read_file":
            item = next((x for x in files if x["path"] == arguments["path"]), None)
            if item is None:
                raise ReviewError("SOURCE_OUT_OF_SCOPE", "路径不在固定授权目录。", 422)
            text, status = read(item)
            if text is None:
                return {"tool": tool, "path": item["path"], "status": status, "evidence": []}
            lines = text.splitlines(keepends=True)
            start, end = arguments["start_line"], min(arguments["end_line"], len(lines))
            if start > len(lines) or not lines:
                return {"tool": tool, "status": "range_empty", "path": item["path"], "evidence": []}
            excerpt = "".join(lines[start - 1 : end])
            if len(excerpt.encode()) > MAX_PAGE_BYTES:
                raise ReviewError("SOURCE_TOO_LARGE", "正文片段超过 64 KiB；请缩小行范围。", 413)
            return {
                "tool": tool,
                "status": status,
                "total_lines": len(lines),
                "truncated": start > 1 or end < len(lines),
                "evidence": [evidence(item, start, end, excerpt)],
            }
        cursor, limit, query = arguments["cursor"], arguments["limit"], arguments["query"]
        authorized_total = len(files)
        path_filter = arguments.get("path_contains", "")
        files = [item for item in files if path_filter in item["path"]]
        results, unreadable, covered, total_bytes = [], [], 0, 0
        end, reason = cursor, None
        remainders = []
        for item in files[cursor : cursor + limit]:
            if total_bytes + item["bytes"] > 2 * 1024**2 and covered:
                reason = "scan_byte_limit"
                break
            text, status = read(item)
            total_bytes += item["bytes"] if text is not None else 0
            end += 1
            covered += 1
            if text is None:
                unreadable.append({"path": item["path"], "reason": status})
                continue
            for number, line in enumerate(text.splitlines(keepends=True), 1):
                if query in line:
                    if len(line.encode()) > 4000:
                        unreadable.append(
                            {"path": item["path"], "reason": "matching_line_too_long"}
                        )
                        continue
                    results.append(evidence(item, number, number, line))
                    if len(results) >= 20:
                        reason = "match_limit_file_remainder_not_searched"
                        break
            if reason:
                # Continue with the next file; expose the omitted suffix for an
                # explicit read_file request instead of returning the same page forever.
                remainders.append(
                    {
                        "path": item["path"],
                        "start_line": number + 1,
                        "reason": "match_limit",
                        "continuation_tool": "read_file",
                    }
                )
                break
        return {
            "tool": tool,
            "query": query,
            "coverage_start": cursor,
            "coverage_end": end,
            "path_matches": [x["path"] for x in files if query in x["path"]][:40],
            "path_match_coverage": "complete_catalog_first_40_matches",
            "total_files": len(files),
            "authorized_catalog_total": authorized_total,
            "path_filter": path_filter,
            "scanned_files": covered,
            "scanned_bytes": total_bytes,
            "unreadable": unreadable,
            "unsearched_file_remainders": remainders,
            "evidence": results,
            "next_cursor": end if end < len(files) else None,
            "truncated": end < len(files) or bool(remainders),
            "stop_reason": reason,
        }
