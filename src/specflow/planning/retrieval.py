"""Bounded derived index, BM25 and local multilingual vectors fused by rank."""

import json
import math
import re
import threading
import time
from collections import Counter

from sqlalchemy import text

from specflow.business_sql import ensure_row
from specflow.contract_review.common import ReviewError, canonical, digest
from specflow.planning.chunking import CHUNKING_VERSION, ChunkingError, iter_chunks
from specflow.planning.source_scope import matches_scope

STOPWORDS = set(
    (
        "a an the this that to of in on for and or is are be by with from when how who which "
        "may can as at it its then if each every after before than into does do not no any"
    ).split()
)


def tokens(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).casefold()
    values = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text)
    result = []
    for word in values:
        if "\u3400" <= word[0] <= "\u9fff":
            result.extend(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        elif word not in STOPWORDS:
            result.append(word)
    return result


def rank(units, query, mode, query_vector=None):
    """Identical candidate universe/filters in all modes; no query-dependent indexing."""
    tie = {unit["id"]: (unit["path"], unit["start_line"]) for unit in units}
    literal = [
        (unit["id"], 1.0)
        for unit in units
        if query.casefold() in (unit["path"] + "\n" + unit["text"]).casefold()
    ]
    if mode == "literal":
        return literal
    documents = [Counter(tokens(unit["path"] + " " + unit["text"])) for unit in units]
    lengths = [sum(item.values()) for item in documents]
    average = sum(lengths) / max(1, len(units)) or 1
    query_terms = set(tokens(query))
    frequencies = {term: sum(term in document for document in documents) for term in query_terms}
    keyword = []
    for unit, document, length in zip(units, documents, lengths, strict=True):
        score = sum(
            math.log(1 + (len(units) - frequencies[term] + 0.5) / (frequencies[term] + 0.5))
            * document[term]
            * 2.5
            / (document[term] + 1.5 * (0.25 + 0.75 * length / average))
            for term in query_terms
            if document[term]
        )
        if score > 0:
            keyword.append((unit["id"], score))
    keyword.sort(key=lambda item: (-item[1], tie[item[0]]))
    if mode == "keyword":
        return keyword
    dense = [
        (
            unit["id"],
            sum(left * right for left, right in zip(unit["vector"], query_vector, strict=True)),
        )
        for unit in units
    ]
    dense.sort(key=lambda item: (-item[1], tie[item[0]]))
    fused = Counter()
    for branch in (keyword[:20], dense[:20]):
        for position, (identifier, _) in enumerate(branch, 1):
            fused[identifier] += 1 / (60 + position)
    # A symbol/path query is an exact-mode request; prose does not get a lexical override.
    exact = (
        {key for key, _ in literal}
        if re.fullmatch(r"[A-Za-z0-9_./:-]+", query)
        and ("_" in query or "/" in query or "." in query)
        else set()
    )
    return sorted(fused.items(), key=lambda item: (item[0] not in exact, -item[1], tie[item[0]]))


class Retrieval:
    def __init__(self, service):
        self.service, self.store = service, service.store
        self._encoder = None
        self._token_budget = None
        self._lock = threading.Lock()
        self._encoder_lock = threading.Lock()

    def encode(self, texts, *, documents=False):
        # No second queue or abandonment: the actual physical caller owns this
        # lock until ORT returns, even if its HTTP/Worker waiter is cancelled.
        if not self._encoder_lock.acquire(blocking=False):
            raise ReviewError("LOCAL_ENCODER_BUSY", "本地编码器正在执行；未排队或隐式重试。", 429)
        try:
            return self.encoder.encode_documents(texts) if documents else self.encoder.encode(texts)
        except ReviewError:
            raise
        except Exception as error:
            raise ReviewError(
                "LOCAL_EMBEDDING_FAILED", "本地编码失败；未隐式重试。", 503
            ) from error
        finally:
            self._encoder_lock.release()

    @property
    def token_budget(self):
        # Preview only needs a tokenizer, even when ONNX is unavailable.
        # Test encoders must explicitly provide their own budget contract.
        if self._encoder is not None:
            return self._encoder.token_budget
        if self._token_budget is None:
            if self.service.embedding_directory is None:
                raise ReviewError(
                    "LOCAL_MODEL_UNAVAILABLE", "需显式配置固定本地分词器；不使用字符估算。", 503
                )
            from specflow.planning.embeddings import LocalTokenBudget

            self._token_budget = LocalTokenBudget(self.service.embedding_directory)
        return self._token_budget

    @property
    def encoder(self):
        if self._encoder is None:
            if self.service.embedding_directory is None:
                raise ReviewError(
                    "LOCAL_MODEL_UNAVAILABLE", "需显式配置固定本地embedding目录；不自动下载。", 503
                )
            from specflow.planning.embeddings import LocalEncoder

            self._encoder = LocalEncoder(self.service.embedding_directory)
        return self._encoder

    def context(self, conn, review_id):
        review = self.service.base.require_review(conn, review_id)
        frozen = json.loads(
            self.store.row(
                conn,
                "SELECT body FROM contract_review_inputs WHERE id=:id",
                id=review["current_input_id"],
            )["body"]
        )
        if frozen["execution_profile"]["engine_version"] != "planning-engine.s3":
            raise ReviewError("PLANNING_OPERATION_UNSUPPORTED", "检索需显式S3 profile。", 422)
        self.service.rules.fence(conn, review_id, frozen)
        snapshot = self.store.row(
            conn,
            "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
            id=frozen["snapshot_id"],
        )
        if snapshot is None:
            raise ReviewError("CHECKPOINT_REFERENCE_MISSING", "固定Git目录快照缺失。")
        catalog = json.loads(snapshot["manifest"])
        if digest(catalog) != frozen["catalog_hash"]:
            raise ReviewError("SOURCE_INTEGRITY_INVALID", "固定Git目录版本或内容已损坏。")
        # Cached text/vectors do not retain a grant revoked by current policy.
        self.service.sources.validate_path(catalog["repository"])
        for document in frozen["source_bundle"]:
            self.service.documents.require(conn, review["project_id"], document)
        return dict(review), frozen

    def knowledge_fingerprint(self, conn, review, frozen):
        return digest(
            [
                {
                    key: entry.get(key)
                    for key in ("id", "revision", "logical_path", "source_version")
                }
                for entry in self.service.knowledge.available(conn, review, frozen)
            ]
        )

    def status(self, conn, review, frozen, row):
        if row is None:
            return "missing"
        if row["status"] != "ready":
            return row["status"]
        body = json.loads(row["body"])
        if body.get("chunking_version") != CHUNKING_VERSION or body.get(
            "knowledge_fingerprint"
        ) != self.knowledge_fingerprint(conn, review, frozen):
            return "stale"
        return "ready"

    def build(self, review_id, preview=False, rebuild=False):
        if self.service.read_only and not preview:
            raise ReviewError("PLANNING_READ_ONLY", "只读构建不能创建或重建索引。")
        # Per-service serialization is bounded by the existing preparation/tool admission.
        with self._lock:
            with self.store.read() as conn:
                review, frozen = self.context(conn, review_id)
                existing = self.store.row(
                    conn,
                    "SELECT * FROM planning_retrieval_indexes WHERE input_id=:id",
                    id=review["current_input_id"],
                )
                if existing and not preview and not rebuild:
                    return {
                        **json.loads(existing["body"]),
                        "status": self.status(conn, review, frozen, existing),
                    }
                catalog = json.loads(
                    self.store.row(
                        conn,
                        "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                        id=frozen["snapshot_id"],
                    )["manifest"]
                )
            if rebuild and not preview:
                with self.store.transaction() as conn:
                    self.context(conn, review_id)
                    self.store.execute(
                        conn,
                        "DELETE FROM planning_retrieval_units WHERE input_id=:id",
                        id=review["current_input_id"],
                    )
                    self.store.execute(
                        conn,
                        "DELETE FROM planning_retrieval_indexes WHERE input_id=:id",
                        id=review["current_input_id"],
                    )
                    self.store.event(
                        conn,
                        review_id,
                        review["current_input_id"],
                        None,
                        "retrieval_index_rebuild_requested",
                        {"previous_index": json.loads(existing["body"]) if existing else None},
                    )
            started = time.monotonic()
            deadline = started + 20
            units, missing, scanned_bytes, scanned_files = [], [], 0, 0

            def chunks(path, source_text, origin, *, already_scanned=False):
                nonlocal scanned_bytes, scanned_files
                if not already_scanned:
                    size = len(source_text.encode())
                    if scanned_files >= 2000 or scanned_bytes + size > 8 * 1024**2:
                        missing.append({"path": path, "reason": "index_bound_not_scanned"})
                        return
                    scanned_files += 1
                    scanned_bytes += size
                try:
                    for chunk in iter_chunks(
                        source_text,
                        path,
                        budget,
                        max_units=10000 - len(units),
                        deadline=deadline,
                    ):
                        unit = {
                            "path": path,
                            "start_line": chunk.start_line,
                            "end_line": chunk.end_line,
                            "start_offset": chunk.start_offset,
                            "end_offset": chunk.end_offset,
                            "token_count": chunk.token_count,
                            "text": chunk.text,
                            "project_id": review["project_id"],
                            "input_id": review["current_input_id"],
                            "status": "current",
                            **origin,
                        }
                        unit["kind"] = {"local_document": "knowledge_document"}.get(
                            origin["source_kind"], origin["source_kind"]
                        )
                        unit["id"] = "pu_" + digest(unit)
                        units.append(unit)
                except ChunkingError as error:
                    if str(error) == "chunk_unit_limit_exceeded":
                        raise ReviewError(
                            "RETRIEVAL_INDEX_TOO_LARGE", "索引单元超过10000；未提交部分索引。", 413
                        ) from error
                    if str(error) == "chunk_deadline_exceeded":
                        raise ReviewError(
                            "RETRIEVAL_INDEX_TIMEOUT", "切块超过共同期限；未提交部分索引。", 503
                        ) from error
                    raise ReviewError(
                        "RETRIEVAL_CHUNK_INVALID", "无法生成满足固定预算的原文块。", 422
                    ) from error

            def read_file(item):
                """Read consecutive bounded pages; discard the file on a gap."""
                nonlocal scanned_bytes
                pages, start, total = [], 1, None
                while total is None or start <= total:
                    if time.monotonic() >= deadline:
                        missing.append(
                            {
                                "path": item["path"],
                                "reason": "file_not_indexed_deadline",
                                "unindexed_scope": "whole_file",
                                "start_line": start,
                            }
                        )
                        return None
                    width = min(200, total - start + 1) if total is not None else 200
                    while True:
                        if time.monotonic() >= deadline:
                            raise ReviewError("RETRIEVAL_INDEX_TIMEOUT", "读取超过共同期限。", 503)
                        try:
                            result = self.service.sources.execute(
                                catalog,
                                {
                                    "tool": "read_file",
                                    "path": item["path"],
                                    "start_line": start,
                                    "end_line": start + width - 1,
                                },
                            )
                            break
                        except ReviewError as error:
                            if error.code != "SOURCE_TOO_LARGE":
                                raise
                            if width == 1:
                                missing.append(
                                    {
                                        "path": item["path"],
                                        "reason": "source_line_exceeds_64kib",
                                        "unindexed_scope": "whole_file",
                                        "start_line": start,
                                    }
                                )
                                return None
                            width = max(1, width // 2)
                    if not result.get("evidence"):
                        missing.append(
                            {
                                "path": item["path"],
                                "reason": result.get("status", "unreadable"),
                                "unindexed_scope": "whole_file",
                                "start_line": start,
                            }
                        )
                        return None
                    excerpt = result["evidence"][0]
                    if excerpt["start_line"] != start:
                        raise ReviewError("SOURCE_INTEGRITY_INVALID", "正文页不是连续原文。")
                    value = excerpt["excerpt"]
                    scanned_bytes += len(value.encode())
                    if scanned_bytes > 8 * 1024**2:
                        missing.append(
                            {
                                "path": item["path"],
                                "reason": "file_not_indexed_byte_bound",
                                "unindexed_scope": "whole_file",
                            }
                        )
                        return None
                    pages.append(value)
                    total = result["total_lines"]
                    next_start = excerpt["end_line"] + 1
                    if next_start <= start:
                        raise ReviewError("SOURCE_INTEGRITY_INVALID", "正文读取未前进。")
                    start = next_start
                return "".join(pages)

            try:
                budget = self.token_budget
                for item in catalog["files"]:
                    if (
                        scanned_files >= 2000
                        or scanned_bytes + item["bytes"] > 8 * 1024**2
                        or time.monotonic() >= deadline
                    ):
                        missing.append({"path": item["path"], "reason": "index_bound_not_scanned"})
                        continue
                    scanned_files += 1
                    # Same immutable object/cache reader as product read_file, without acceptance.
                    source_text = read_file(item)
                    if source_text is None:
                        continue
                    chunks(
                        item["path"],
                        source_text,
                        {
                            "source_kind": "git_file",
                            "source_id": item["source_id"],
                            "source_version": catalog["commit_sha"],
                            "blob_oid": item["oid"],
                        },
                        already_scanned=True,
                    )
                with self.store.read() as conn:
                    knowledge_fingerprint = self.knowledge_fingerprint(conn, review, frozen)
                    for document in frozen["source_bundle"]:
                        raw = self.service.documents.require(conn, review["project_id"], document)[
                            "raw_bytes"
                        ]
                        chunks(
                            document["document_key"],
                            raw.decode("utf-8"),
                            {
                                "source_kind": "local_document",
                                "source_id": document["id"],
                                "source_version": document["source_version"],
                            },
                        )
                    for entry in self.service.knowledge.available(conn, review, frozen):
                        chunks(
                            entry.get("logical_path") or "memory/" + entry["id"],
                            entry["text"],
                            {
                                "source_kind": "candidate_memory",
                                "source_id": entry["id"],
                                "source_version": entry["source_version"],
                                "source_refs": entry["source_refs"],
                            },
                        )
                if preview:
                    return {
                        "status": "preview_not_encoded",
                        "input_id": review["current_input_id"],
                        "physical_unit_count": len(units),
                        "units": units,
                        "missing": missing,
                        "encoder_called": False,
                        "chunking_version": CHUNKING_VERSION,
                    }
                vectors = self.encode([unit["text"] for unit in units], documents=True)
                metadata = {
                    "input_id": review["current_input_id"],
                    "catalog_hash": frozen["catalog_hash"],
                    "rules_version": frozen["rules_version"],
                    "knowledge_fingerprint": knowledge_fingerprint,
                    "encoder": self.encoder.identity,
                    "chunking_version": CHUNKING_VERSION,
                    "offset_unit": "unicode_code_points",
                    "offset_base": "complete_source_text",
                    "unit_count": len(units),
                    "missing": missing,
                    "coverage_complete": not missing,
                    "elapsed_seconds": time.monotonic() - started,
                    "summary_version": digest(
                        {"catalog": frozen["catalog_hash"], "documents": frozen["source_bundle"]}
                    ),
                    "summary_kind": "deterministic_source_directory_not_evidence",
                }
                with self.store.transaction() as conn:
                    current, _ = self.context(conn, review_id)
                    if current["current_input_id"] != review["current_input_id"]:
                        raise ReviewError("BASIS_OUTDATED", "构建期间输入已变化。")
                    if self.knowledge_fingerprint(conn, review, frozen) != knowledge_fingerprint:
                        raise ReviewError("RETRIEVAL_INDEX_STALE", "构建期间候选变化；请显式重建。")
                    for unit, vector in zip(units, vectors, strict=True):
                        self.store.reserve_records(
                            conn, len(canonical(unit).encode()) + len(canonical(vector).encode())
                        )
                        self.store.execute(
                            conn,
                            (
                                "INSERT INTO planning_retrieval_units (id,"
                                "input_id,project_id,body,vector) VALUES (:id,"
                                ":input,:project,:body,:vector)"
                            ),
                            id=unit["id"],
                            input=review["current_input_id"],
                            project=review["project_id"],
                            body=canonical(unit),
                            vector=canonical(vector),
                        )
                    self.store.execute(
                        conn,
                        (
                            "INSERT INTO planning_retrieval_indexes "
                            "(input_id,status,body) VALUES (:input,'ready',"
                            ":body)"
                        ),
                        input=review["current_input_id"],
                        body=canonical(metadata),
                    )
                return {"status": "ready", **metadata}
            except Exception as error:
                if preview:
                    raise
                metadata = {
                    "input_id": review["current_input_id"],
                    "error_code": getattr(error, "code", "INDEX_BUILD_FAILED"),
                    "unit_count": 0,
                    "coverage_complete": False,
                }
                with self.store.transaction() as conn:
                    ensure_row(
                        conn,
                        "planning_retrieval_indexes",
                        {
                            "input_id": review["current_input_id"],
                            "status": "failed",
                            "body": canonical(metadata),
                        },
                        {"input_id": review["current_input_id"]},
                    )
                raise

    def search(self, review_id, arguments):
        if self.service.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "只读构建不写检索使用事件。")
        with self.store.read() as conn:
            review, frozen = self.context(conn, review_id)
            index = self.store.row(
                conn,
                "SELECT * FROM planning_retrieval_indexes WHERE input_id=:id",
                id=review["current_input_id"],
            )
            if self.status(conn, review, frozen, index) != "ready":
                raise ReviewError(
                    "RETRIEVAL_INDEX_UNAVAILABLE",
                    "当前输入索引未就绪；需显式构建，不隐式重试。",
                    409,
                )
            units = []
            memory_ids = {
                entry["id"] for entry in self.service.knowledge.available(conn, review, frozen)
            }
            for row in conn.execute(
                text(
                    "SELECT body,vector FROM "
                    "planning_retrieval_units WHERE input_id=:p0 AND "
                    "project_id=:p1 ORDER BY id"
                ),
                {"p0": review["current_input_id"], "p1": review["project_id"]},
            ):
                unit = json.loads(row[0])
                if unit["status"] != "current" or not matches_scope(unit["path"], arguments):
                    continue
                if (
                    unit["source_kind"] == "candidate_memory"
                    and unit["source_id"] not in memory_ids
                ):
                    continue
                unit["vector"] = json.loads(row[1])
                units.append(unit)
        vector = self.encode([arguments["query"]])[0] if arguments["mode"] == "hybrid" else None
        results = rank(units, arguments["query"], arguments["mode"], vector)[: arguments["limit"]]
        mapping = {unit["id"]: unit for unit in units}
        candidates = [
            {
                **{
                    key: value
                    for key, value in mapping[key].items()
                    if key not in ("vector", "text")
                },
                "snippet": mapping[key]["text"][:360],
                "rank_score": score,
                "usage": "candidate_requires_current_original_read",
            }
            for key, score in results
        ]
        with self.store.transaction() as conn:
            current, current_frozen = self.context(conn, review_id)
            if current["current_input_id"] != review["current_input_id"]:
                raise ReviewError("BASIS_OUTDATED", "查询期间输入变化，未返回旧候选。")
            current_index = self.store.row(
                conn,
                ("SELECT status,body FROM planning_retrieval_indexes WHERE input_id=:id"),
                id=current["current_input_id"],
            )
            if (
                self.status(conn, current, current_frozen, index) != "ready"
                or current_index is None
                or current_index["status"] != "ready"
                or current_index["body"] != index["body"]
            ):
                raise ReviewError(
                    "RETRIEVAL_INDEX_UNAVAILABLE",
                    "查询期间候选或索引版本变化；未返回旧候选，请显式重建。",
                    409,
                )
            self.store.event(
                conn,
                review_id,
                review["current_input_id"],
                None,
                "retrieved",
                {
                    "query": arguments["query"],
                    "mode": arguments["mode"],
                    "candidates": candidates,
                    "automatic_adoption": False,
                },
            )
        return {
            "tool": "retrieve",
            "candidates": candidates,
            "evidence": [],
            "answer_status": "not_determined",
            "automatic_adoption": False,
            "index": json.loads(index["body"]),
        }

    def directory(self, review_id, arguments):
        with self.store.read() as conn:
            review, frozen = self.context(conn, review_id)
            index = self.store.row(
                conn,
                ("SELECT status,body FROM planning_retrieval_indexes WHERE input_id=:id"),
                id=review["current_input_id"],
            )
            catalog = json.loads(
                self.store.row(
                    conn,
                    "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                    id=frozen["snapshot_id"],
                )["manifest"]
            )
            paths = [item["path"] for item in catalog["files"]] + [
                item["document_key"] for item in frozen["source_bundle"]
            ]
            paths += [
                entry.get("logical_path") or "memory/" + entry["id"]
                for entry in self.service.knowledge.available(conn, review, frozen)
            ]
            paths = [path for path in paths if matches_scope(path, arguments)]
            level = arguments["level"]
            summaries, summary_offsets = {}, {}
            if self.status(conn, review, frozen, index) == "ready":
                for row in conn.execute(
                    text(
                        "SELECT body FROM planning_retrieval_units WHERE "
                        "input_id=:p0 AND project_id=:p1 ORDER BY id"
                    ),
                    {"p0": review["current_input_id"], "p1": review["project_id"]},
                ):
                    unit = json.loads(row[0])
                    if unit["start_line"] == 1 and (
                        unit["path"] not in summary_offsets
                        or unit["start_offset"] < summary_offsets[unit["path"]]
                    ):
                        # Several token-bounded chunks can share the first line.
                        # Keep its earliest retained slice, independent of ID order.
                        summary_offsets[unit["path"]] = unit["start_offset"]
                        summaries[unit["path"]] = {
                            "overview": unit["text"][:240],
                            "source_version": unit["source_version"],
                            "source_kind": unit["source_kind"],
                            "source_refs": unit.get("source_refs", []),
                            "summary_version": digest(unit),
                        }
            return {
                "tool": "directory",
                "level": level,
                "source_version": frozen["catalog_hash"],
                "summary_status": self.status(conn, review, frozen, index),
                "summary_is_evidence": False,
                "entries": sorted({path.split("/")[0] for path in paths})
                if level == "L0"
                else [
                    {
                        "path": path,
                        **summaries.get(
                            path, {"overview": None, "summary_status": "missing_or_stale"}
                        ),
                        "read_tools": ["read_file", "read_document"],
                    }
                    for path in paths[:100]
                ],
                "total": len(paths),
                "truncated": level != "L0" and len(paths) > 100,
                "evidence": [],
            }
