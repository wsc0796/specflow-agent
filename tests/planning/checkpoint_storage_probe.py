"""Experiment-only checkpoint codec for accepted, frozen Git read_file observations."""

import json
from collections import Counter
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path

from specflow.contract_review.common import ReviewError, canonical, digest
from specflow.planning.inputs import InputService
from specflow.planning.service import PlanningService
from specflow.planning.sources import PlanningSources

MARKER = "storage_probe_codec"
VERSION = "planning-storage-probe.git-read.v1"
MISSING = "CHECKPOINT_REFERENCE_MISSING"
INTEGRITY = "SOURCE_INTEGRITY_INVALID"
INVALID_VERSION = "PLANNING_CONTEXT_INVALID"
REVOKED = "REPOSITORY_PATH_FORBIDDEN"
SCOPE = "SOURCE_OUT_OF_SCOPE"
EVIDENCE_METADATA = {
    "evidence_id",
    "source_id",
    "blob_oid",
    "path",
    "start_line",
    "end_line",
    "excerpt_hash",
}
SCHEMA = "planning-checkpoint.s2.v1"


def _readable_results(state):
    for observation in state.get("observations", []):
        result = observation["result"]
        if result.get("tool") == "read_file" and result.get("status") == "readable":
            yield observation, result.get("evidence", [])


def _inline_candidates(state):
    for observation, references in _readable_results(state):
        if (
            isinstance(references, list)
            and len(references) == 1
            and isinstance(references[0], dict)
            and references[0].keys() == EVIDENCE_METADATA | {"excerpt"}
            and isinstance(references[0]["source_id"], str)
            and references[0]["source_id"].startswith("psrc_")
        ):
            yield observation, references[0]


def _stored_references(state):
    # Check every readable Git result before accessing any original. A valid
    # reference must not mask an incomplete one later in the same State.
    for observation, references in _readable_results(state):
        if not isinstance(references, list) or not references:
            raise ReviewError(INTEGRITY, "检查点缺少可读 Git 结果的证据。")
        for reference in references:
            if isinstance(reference, dict) and isinstance(reference.get("excerpt"), str):
                continue
            if (
                MARKER not in state
                or len(references) != 1
                or not isinstance(reference, dict)
                or reference.keys() != EVIDENCE_METADATA
                or not isinstance(reference["source_id"], str)
                or not reference["source_id"].startswith("psrc_")
            ):
                raise ReviewError(INTEGRITY, "检查点引用缺少正文或必要的 Git 证据字段。")
            yield observation, reference


class _CheckpointSourceStore:
    """Give the product text reader a cache-only view of the caller's connection."""

    def __init__(self, connection, read_source_row):
        self.connection = connection
        self.read_source_row = read_source_row

    def read(self):
        return nullcontext(self.connection)

    def row(self, conn, sql, **params):
        value = self.read_source_row(conn, sql, **params)
        if value is None:
            raise ReviewError(MISSING, "检查点原文缺失。")
        return value


class ReferenceCodec:
    """Use existing source and acceptance rows within the caller's transaction."""

    def __init__(self):
        self.lookups = Counter()

    def install(self, monkeypatch):
        append = PlanningService.append_checkpoint
        checkpoint = PlanningService.checkpoint
        verify = InputService.verify_checkpoint

        def append_reference(domain, conn, context, sequence, state):
            encoded = self.encode(domain, conn, context, state)
            return append(domain, conn, context, sequence, encoded)

        def open_reference(domain, conn, review_id):
            row, state = checkpoint(domain, conn, review_id)
            # The decoded Python copy is the State consumed at runtime.
            return row, self.decode(domain, conn, review_id, row["input_id"], state)

        def verify_reference(inputs, conn, row, state):
            # The claim loads raw JSON without going through PlanningService.checkpoint.
            review_id = row.get("review_id")
            return verify(
                inputs,
                conn,
                row,
                self.decode(inputs.service, conn, review_id, row["input_id"], state),
            )

        monkeypatch.setattr(PlanningService, "append_checkpoint", append_reference)
        monkeypatch.setattr(PlanningService, "checkpoint", open_reference)
        monkeypatch.setattr(InputService, "verify_checkpoint", verify_reference)

    def row(self, domain, conn, category, sql, **params):
        self.lookups[category] += 1
        return domain.store.row(conn, sql, **params)

    def encode(self, domain, conn, context, state):
        if state.get("schema_version") != SCHEMA:
            return state
        encoded = deepcopy(state)
        catalog = None
        for observation, reference in _inline_candidates(encoded):
            # The new accepted call is written before append_checkpoint in the same
            # transaction. Its receipt is inserted after the checkpoint before COMMIT.
            accepted = self.row(
                domain,
                conn,
                "write_call_binding",
                "SELECT c.body FROM contract_review_calls c "
                "JOIN contract_review_jobs j ON j.id=c.job_id "
                "WHERE c.id=:call AND j.review_id=:review AND j.input_id=:input "
                "AND c.status='accepted'",
                call=observation["call_id"],
                review=context["review_id"],
                input=context["input_id"],
            )
            if accepted and json.loads(accepted["body"])["result"] == observation["result"]:
                if catalog is None:
                    catalog = self._catalog(
                        domain,
                        conn,
                        context["frozen"],
                        context["runtime"].project_id,
                        "write_frozen_catalog",
                    )
                    by_path = {entry["path"]: entry for entry in catalog["files"]}
                metadata = {key: reference[key] for key in EVIDENCE_METADATA}
                restored = self._read_original(
                    domain,
                    conn,
                    catalog,
                    by_path,
                    metadata,
                    "write_source_blob",
                )
                if restored != observation["result"]:
                    raise ReviewError(INTEGRITY, "检查点待写证据与固定 Git 原文不一致。")
                del reference["excerpt"]
                encoded[MARKER] = VERSION
        return encoded

    def decode(self, domain, conn, review_id, input_id, state):
        if MARKER not in state:
            if state.get("schema_version") == SCHEMA:
                list(_stored_references(state))
            return state
        if state[MARKER] != VERSION or state.get("schema_version") != SCHEMA:
            raise ReviewError(INVALID_VERSION, "实验快照引用版本不兼容。")
        state = deepcopy(state)
        candidates = list(_stored_references(state))
        del state[MARKER]
        if not candidates:
            raise ReviewError(INTEGRITY, "实验快照引用结构无效。")
        fixed = self.row(
            domain,
            conn,
            "read_input_scope",
            "SELECT i.body AS input_body,r.project_id,r.current_input_id,p.repository_path "
            "FROM contract_review_inputs i JOIN contract_reviews r ON r.id=i.review_id "
            "JOIN projects p ON p.id=r.project_id WHERE i.id=:input AND r.id=:review",
            input=input_id,
            review=review_id,
        )
        if not fixed or fixed["current_input_id"] != input_id:
            raise ReviewError(SCOPE, "检查点引用超出当前任务输入。")
        catalog = self._catalog(
            domain,
            conn,
            json.loads(fixed["input_body"]),
            fixed["project_id"],
            "read_frozen_catalog",
        )
        try:
            repository = domain.sources.validate_path(fixed["repository_path"])
        except (ReviewError, OSError, ValueError) as error:
            raise ReviewError(REVOKED, "检查点 Git 来源授权已不可用。", 403) from error
        if Path(repository) != Path(catalog["repository"]):
            raise ReviewError(REVOKED, "当前授权仓库与检查点来源不一致。", 403)
        by_path = {entry["path"]: entry for entry in catalog["files"]}
        for observation, reference in candidates:
            restored = self._read_original(
                domain,
                conn,
                catalog,
                by_path,
                reference,
                "read_source_blob",
            )
            reference["excerpt"] = restored["evidence"][0]["excerpt"]
            self._verify_receipt(domain, conn, review_id, input_id, observation, restored)
        return state

    def _catalog(self, domain, conn, frozen, project_id, category):
        snapshot = self.row(
            domain,
            conn,
            category,
            "SELECT manifest FROM contract_review_snapshots WHERE id=:id AND project_id=:project",
            id=frozen["snapshot_id"],
            project=project_id,
        )
        if not snapshot:
            raise ReviewError(MISSING, "检查点冻结目录缺失。")
        catalog = json.loads(snapshot["manifest"])
        if (
            digest(catalog) != frozen["catalog_hash"]
            or catalog["commit_sha"] != frozen["commit_sha"]
        ):
            raise ReviewError(INTEGRITY, "检查点冻结目录或 Git 版本校验失败。")
        return catalog

    def _read_original(self, domain, conn, catalog, by_path, reference, category):
        entry = by_path.get(reference["path"])
        if (
            entry is None
            or entry["status"] != "uninspected"
            or entry["source_id"] != reference["source_id"]
            or entry["oid"] != reference["blob_oid"]
        ):
            raise ReviewError(SCOPE, "检查点证据未绑定冻结 Git 目录。")
        start, end = reference["start_line"], reference["end_line"]
        if not (type(start) is int and type(end) is int and 1 <= start <= end):
            raise ReviewError(INTEGRITY, "检查点原文行范围无效。")

        def read_source_row(connection, sql, **params):
            row = self.row(domain, connection, category, sql, **params)
            if row and row["path"] != reference["path"]:
                raise ReviewError(INTEGRITY, "检查点原文路径不一致。")
            return row

        reader = PlanningSources(
            domain.sources.validate_path, _CheckpointSourceStore(conn, read_source_row)
        )
        restored = reader.execute(
            catalog,
            {
                "tool": "read_file",
                "path": reference["path"],
                "start_line": start,
                "end_line": end,
            },
        )
        evidence = restored.get("evidence", [])
        if (
            len(evidence) != 1
            or {k: v for k, v in evidence[0].items() if k != "excerpt"} != reference
        ):
            raise ReviewError(INTEGRITY, "检查点片段或证据标识校验失败。")
        return restored

    def _verify_receipt(self, domain, conn, review_id, input_id, observation, restored):
        accepted = self.row(
            domain,
            conn,
            "read_accepted_call",
            "SELECT c.body,a.result_hash FROM contract_review_calls c "
            "JOIN contract_review_jobs j ON j.id=c.job_id "
            "JOIN planning_acceptances a ON a.call_id=c.id "
            "WHERE c.id=:call AND c.status='accepted' AND j.review_id=:review "
            "AND j.input_id=:input "
            "AND a.review_id=j.review_id AND a.input_id=j.input_id",
            call=observation["call_id"],
            review=review_id,
            input=input_id,
        )
        if not accepted:
            raise ReviewError(MISSING, "检查点未找到本输入的已接受原件。")
        body = json.loads(accepted["body"])
        result = observation["result"]
        if (
            restored != result
            or body["result"] != result
            or body["review_id"] != review_id
            or body["input_id"] != input_id
            or body["projection"]["payload"]["intent_call_id"] != observation["intent_call_id"]
            or body["acceptance"]["result_hash"] != digest(result)
            or accepted["result_hash"]
            != digest({"result": result, "kind": "tool", "value": canonical(result)})
        ):
            raise ReviewError(INTEGRITY, "检查点原文与接受回执不一致。")
