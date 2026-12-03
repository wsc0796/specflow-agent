"""Authorized original evidence reads from accepted immutable call results only."""

import json

from sqlalchemy import text

from specflow.business_sql import sql_for
from specflow.contract_review.common import ReviewError, digest


def accepted_evidence(service, planning_id, evidence_id=None):
    with service.store.read() as conn:
        service.require(conn, planning_id)
        review = service.base.require_review(conn, planning_id)
        project = service.store.row(
            conn, "SELECT repository_path FROM projects WHERE id=:id", id=review["project_id"]
        )
        service.sources.validate_path(project["repository_path"])
        items = {}
        for row in conn.execute(
            text(
                sql_for(
                    conn,
                    (
                        "SELECT c.id,j.input_id,c.body FROM "
                        "contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id JOIN "
                        "planning_acceptances a ON a.call_id=c.id WHERE "
                        "j.review_id=:p0 ORDER BY j.attempt_no,c.rowid"
                    ),
                    (
                        "SELECT c.id,j.input_id,c.body FROM "
                        "contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id JOIN "
                        "planning_acceptances a ON a.call_id=c.id WHERE "
                        "j.review_id=:p0 ORDER BY j.attempt_no,"
                        "c.record_order"
                    ),
                )
            ),
            {"p0": planning_id},
        ).mappings():
            body = json.loads(row["body"])
            result = body.get("result", {})
            if result.get("tool") not in ("read_file", "read_document"):
                continue
            for ref in result.get("evidence", []):
                if evidence_id is not None and ref["evidence_id"] != evidence_id:
                    continue
                if digest(ref["excerpt"].encode()) != ref["excerpt_hash"]:
                    raise ReviewError("SOURCE_INTEGRITY_FAILED", "已接受原文完整性校验失败。")
                if ref.get("source_kind") == "local_document":
                    frozen = json.loads(
                        service.store.row(
                            conn,
                            "SELECT body FROM contract_review_inputs WHERE id=:id",
                            id=row["input_id"],
                        )["body"]
                    )
                    document = next(
                        (
                            item
                            for item in frozen.get("source_bundle", [])
                            if item["document_key"] == ref["path"]
                            and item["source_version"] == ref["source_version"]
                        ),
                        None,
                    )
                    if document is None:
                        raise ReviewError("SOURCE_INTEGRITY_FAILED", "已接受文档来源缺失。")
                    service.documents.require(conn, review["project_id"], document)
                items[ref["evidence_id"]] = {
                    **ref,
                    "input_id": row["input_id"],
                    "call_id": row["id"],
                    "applicability": "current"
                    if row["input_id"] == review["current_input_id"]
                    else "historical",
                }
        if evidence_id is not None:
            if evidence_id not in items:
                raise ReviewError("RESOURCE_NOT_FOUND", "原文证据未被本任务实际接受。", 404)
            return items[evidence_id]
        return {"items": list(items.values())}
