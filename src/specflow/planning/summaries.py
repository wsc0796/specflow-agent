"""Durable semantic compression steps inside their existing analysis job."""

import json

from sqlalchemy import text

from specflow.business_sql import insert_full_value, sql_for
from specflow.contract_review.common import ReviewError, canonical, identity, now
from specflow.contract_review.sources import strict_json
from specflow.planning.governance_protocol import SummaryResult, is_governed
from specflow.planning.selection import projection_size, select_context

RECOVERABLE_LOCAL_ERRORS = frozenset(
    {"CALL_RESULT_UNKNOWN", "INTERRUPTED", "DEADLINE_EXCEEDED", "STALE_EXECUTION"}
)
CONTENT_REJECTION_ERRORS = frozenset(
    {
        "SUMMARY_INVALID",
        "SUMMARY_COVERAGE_INVALID",
        "SUMMARY_BINDING_INVALID",
        "ACTION_SCHEMA_INVALID",
    }
)


class Summaries:
    def __init__(self, service):
        self.service, self.store = service, service.store

    def call_binding(self, conn, row):
        source = json.loads(row["body"])
        call = self.store.row(
            conn,
            sql_for(
                conn,
                (
                    "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                    "c.`physical_retry_no`,c.`status`,c.`body`,"
                    "c.`version`,j.status AS parent_job_status FROM "
                    "contract_review_calls c JOIN "
                    "contract_review_steps s ON s.id=c.step_id JOIN "
                    "contract_review_jobs j ON j.id=c.job_id WHERE "
                    "c.job_id=:job AND j.review_id=:review AND "
                    "j.input_id=:input AND s.role='summary' AND "
                    "json_extract(json_extract(c.body,"
                    "'$.projection.payload.messages[1].content'),"
                    "'$.summary_step_id')=:id ORDER BY s.step_seq "
                    "DESC,c.physical_retry_no DESC LIMIT 1"
                ),
                (
                    "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                    "c.`physical_retry_no`,c.`status`,c.`body`,"
                    "c.`version`,j.status AS parent_job_status FROM "
                    "contract_review_calls c JOIN "
                    "contract_review_steps s ON s.id=c.step_id JOIN "
                    "contract_review_jobs j ON j.id=c.job_id WHERE "
                    "c.job_id=:job AND j.review_id=:review AND "
                    "j.input_id=:input AND s.role='summary' AND CASE "
                    "WHEN JSON_TYPE(JSON_EXTRACT(CASE WHEN "
                    "JSON_TYPE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content'))=BIN"
                    "ARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content')) "
                    "END COLLATE utf8mb4_0900_bin,"
                    "'$.summary_step_id'))=BINARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(CASE WHEN "
                    "JSON_TYPE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content'))=BIN"
                    "ARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content')) "
                    "END COLLATE utf8mb4_0900_bin,"
                    "'$.summary_step_id')) END COLLATE "
                    "utf8mb4_0900_bin=:id ORDER BY s.step_seq DESC,"
                    "c.physical_retry_no DESC LIMIT 1"
                ),
            ),
            job=source["job_id"],
            review=row["review_id"],
            input=row["input_id"],
            id=row["id"],
        )
        if call is None:
            return {}
        body = json.loads(call["body"])
        return {
            "call_id": call["id"],
            "step_id": call["step_id"],
            "call_status": call["status"],
            "parent_job_status": call["parent_job_status"],
            "execution_instance_id": body.get("execution_instance_id"),
            "call_remote_outcome": body.get("remote_outcome", "unknown"),
            "local_io_state": body.get("local_io_state"),
        }

    def recover_in_tx(self, conn, ledger):
        ledger.owner(conn)
        for row in conn.execute(
            text(
                sql_for(
                    conn,
                    (
                        "SELECT g.`id`,g.`project_id`,g.`review_id`,"
                        "g.`input_id`,g.`kind`,g.`status`,g.`revision`,"
                        "g.`identity_key`,g.`body`,g.`created_at` FROM "
                        "planning_governance_records g JOIN "
                        "contract_review_jobs j ON "
                        "j.id=json_extract(g.body,'$.job_id') WHERE "
                        "g.kind='summary' AND g.status IN ('requested',"
                        "'running','waiting_result') AND j.status IN "
                        "('interrupted','failed') ORDER BY g.created_at,"
                        "g.id LIMIT 100"
                    ),
                    (
                        "SELECT g.`id`,g.`project_id`,g.`review_id`,"
                        "g.`input_id`,g.`kind`,g.`status`,g.`revision`,"
                        "g.`identity_key`,g.`body`,g.`created_at` FROM "
                        "planning_governance_records g JOIN "
                        "contract_review_jobs j ON j.id=CASE WHEN "
                        "JSON_TYPE(JSON_EXTRACT(g.body,"
                        "'$.job_id'))=BINARY 'STRING' THEN "
                        "JSON_UNQUOTE(JSON_EXTRACT(g.body,'$.job_id')) "
                        "END COLLATE utf8mb4_0900_bin WHERE "
                        "g.kind='summary' AND g.status IN ('requested',"
                        "'running','waiting_result') AND j.status IN "
                        "('interrupted','failed') ORDER BY g.created_at,"
                        "g.id LIMIT 100"
                    ),
                )
            )
        ).mappings():
            binding = self.call_binding(conn, row)
            body = {
                **json.loads(row["body"]),
                **binding,
                "blocked_reason": "INTERRUPTED",
                "local_execution_status": "interrupted",
                "recoverable_original": bool(binding),
            }
            self.store.reserve_records(conn, len(canonical(body).encode()))
            self.store.execute(
                conn,
                (
                    "UPDATE planning_governance_records SET "
                    "status='interrupted',body=:body WHERE id=:id"
                ),
                id=row["id"],
                body=canonical(body),
            )

    def view(self, conn, row):
        value = json.loads(row["body"])
        binding = self.call_binding(conn, row)
        status = row["status"]
        if (
            status in ("requested", "running", "waiting_result")
            and binding.get("parent_job_status") == "interrupted"
        ):
            status = "interrupted"
        elif status == "running" and binding.get("parent_job_status") == "failed":
            status = "waiting_result" if binding else "failed"
        elif (
            status == "failed"
            and value.get("blocked_reason") in RECOVERABLE_LOCAL_ERRORS
            and binding
        ):
            status = "waiting_result"
        return {
            **value,
            **binding,
            "summary_id": row["id"],
            "status": status,
            "local_execution_status": status,
        }

    def list(self, review_id, summary_id=None):
        with self.store.read() as conn:
            self.service.require(conn, review_id)
            review = self.service.base.require_review(conn, review_id)
            project = self.store.row(
                conn, "SELECT repository_path FROM projects WHERE id=:id", id=review["project_id"]
            )
            self.service.sources.validate_path(project["repository_path"])
            values = []
            for row in conn.execute(
                text(
                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                    "`kind`,`status`,`revision`,`identity_key`,"
                    "`body`,`created_at` FROM "
                    "planning_governance_records WHERE review_id=:p0 "
                    "AND kind='summary' ORDER BY created_at,id"
                ),
                {"p0": review_id},
            ).mappings():
                if summary_id and row["id"] != summary_id:
                    continue
                value = self.view(conn, row)
                frozen = json.loads(
                    self.store.row(
                        conn,
                        "SELECT body FROM contract_review_inputs WHERE id=:id",
                        id=row["input_id"],
                    )["body"]
                )
                for document in frozen.get("source_bundle", []):
                    self.service.documents.require(conn, review["project_id"], document)
                values.append(
                    {
                        **value,
                        "applicability": "active"
                        if row["status"] == "completed"
                        and row["input_id"] == review["current_input_id"]
                        and not self.service.rules.outdated(conn, review_id)
                        else "stale",
                    }
                )
            if summary_id:
                if not values:
                    raise ReviewError("RESOURCE_NOT_FOUND", "摘要不属于本任务。", 404)
                return values[0]
            return {"items": values}

    def request(self, review_id, command, key):
        self.service.governance.require_enabled()
        with self.store.transaction() as conn:
            planning, review, parts, prior = self.service.inputs.command(
                conn, review_id, command, key, "summary"
            )
            if prior:
                return prior
            job = self.store.row(
                conn,
                (
                    "SELECT `id`,`review_id`,`input_id`,`attempt_no`,"
                    "`status`,`owner_boot_id`,`attempt_token`,"
                    "`started_at`,`deadline`,`finished_at`,`body`,"
                    "`error_code`,`created_at`,`record_bytes` FROM "
                    "contract_review_jobs WHERE id=:id"
                ),
                id=review["active_job_id"],
            )
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=review["current_input_id"],
                )["body"]
            )
            if not is_governed(frozen) or job["status"] not in ("queued", "running"):
                raise ReviewError(
                    "SUMMARY_ACTIVE_ANALYSIS_REQUIRED", "摘要需在活动分析作业的下一安全边界执行。"
                )
            attempts = conn.execute(
                text(
                    sql_for(
                        conn,
                        (
                            "SELECT count(*) FROM "
                            "planning_governance_records WHERE review_id=:p0 "
                            "AND kind='summary' AND status!='requested' AND "
                            "json_extract(body,'$.job_id')=:p1"
                        ),
                        (
                            "SELECT count(*) FROM "
                            "planning_governance_records WHERE review_id=:p0 "
                            "AND kind='summary' AND status!='requested' AND "
                            "CASE WHEN JSON_TYPE(JSON_EXTRACT(body,"
                            "'$.job_id'))=BINARY 'STRING' THEN "
                            "JSON_UNQUOTE(JSON_EXTRACT(body,'$.job_id')) END "
                            "COLLATE utf8mb4_0900_bin=:p1"
                        ),
                    )
                ),
                {"p0": review_id, "p1": job["id"]},
            ).scalar_one()
            if attempts >= frozen["execution_profile"]["governance"]["summary_calls_per_job"]:
                raise ReviewError("SUMMARY_LIMIT_EXHAUSTED", "本作业摘要调用上限已使用。")
            existing = self.store.row(
                conn,
                ("SELECT id FROM planning_governance_records WHERE identity_key=:key"),
                key="summary-request:" + job["id"],
            )
            if existing:
                summary_id = existing["id"]
            else:
                summary_id = identity("summary")
                self.insert(
                    conn,
                    summary_id,
                    review["project_id"],
                    review_id,
                    review["current_input_id"],
                    "summary-request:" + job["id"],
                    {"job_id": job["id"], "requested": True, "reason": command.reason},
                    "requested",
                )
            response = {
                "summary_id": summary_id,
                "job_id": job["id"],
                "input_id": review["current_input_id"],
                "status": "requested",
            }
            return self.service.base.remember(conn, *parts, 202, response)

    def insert(self, conn, record_id, project, review, input_id, key, body, status):
        raw = canonical(body)
        self.store.reserve_records(conn, len(raw.encode()))
        insert_full_value(
            conn,
            "planning_governance_records",
            {
                "id": record_id,
                "project_id": project,
                "review_id": review,
                "input_id": input_id,
                "kind": "summary",
                "status": status,
                "revision": 1,
                "identity_key": key,
                "body": raw,
                "created_at": now(),
            },
            execute=self.store.execute,
        )

    def active(self, conn, context, state):
        if not state.get("summary_ref"):
            return None
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE id=:id AND "
                "review_id=:review AND input_id=:input AND "
                "status='completed'"
            ),
            id=state["summary_ref"],
            review=context["review_id"],
            input=context["input_id"],
        )
        if row is None:
            return None
        body = json.loads(row["body"])
        if (
            body["profile_hash"] != context["frozen"]["profile_hash"]
            or body["rules_version"] != context["frozen"]["rules_version"]
        ):
            return None
        return {
            "summary_id": row["id"],
            **body["result"],
            "source_refs": body["source_refs"],
            "is_original_evidence": False,
        }

    def maybe_run(self, runner, sequence, state, data):
        context, frozen = runner.context, runner.context["frozen"]
        if (
            not is_governed(frozen)
            or not frozen["execution_profile"]["governance"]["semantic_compression"]
        ):
            return False
        settings = frozen["execution_profile"]["governance"]
        with self.store.read() as conn:
            summary = self.active(conn, context, state)
            if summary:
                data["summary_context"] = summary
            rows = list(
                conn.execute(
                    text(
                        "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                        "`kind`,`status`,`revision`,`identity_key`,"
                        "`body`,`created_at` FROM "
                        "planning_governance_records WHERE review_id=:p0 "
                        "AND input_id=:p1 AND kind='summary'"
                    ),
                    {"p0": context["review_id"], "p1": context["input_id"]},
                ).mappings()
            )
        own = [row for row in rows if json.loads(row["body"]).get("job_id") == context["job_id"]]
        requested = next((row for row in own if row["status"] == "requested"), None)
        completed_or_attempted = [row for row in own if row["status"] != "requested"]
        if any(
            row["status"] == "failed"
            and (
                json.loads(row["body"]).get("content_rejected", False)
                or json.loads(row["body"]).get("blocked_reason") in CONTENT_REJECTION_ERRORS
            )
            for row in rows
        ):
            raise ReviewError("SUMMARY_INVALID", "原摘要内容已被拒绝，当前输入不自动另派摘要。")
        covered = set(summary["covered_call_ids"]) if summary else set()
        new = [item for item in state["observations"] if item["call_id"] not in covered]
        if len(completed_or_attempted) >= settings["summary_calls_per_job"]:
            return False
        threshold = (
            frozen["execution_profile"]["context_characters"] * settings["summary_trigger_fraction"]
        )
        if requested is None and (
            len(new) < settings["summary_min_new_observations"]
            or projection_size(data, "analysis", frozen) < threshold
        ):
            return False
        summary_data = select_context(
            {
                "input_id": context["input_id"],
                "rules_version": frozen["rules_version"],
                "observations": state["observations"],
            },
            "summary",
            frozen,
        )
        if not summary_data["observations"]:
            return False
        summary_id = requested["id"] if requested else identity("summary")
        body = {
            "job_id": context["job_id"],
            "origin_input": context["input_id"],
            "profile_hash": frozen["profile_hash"],
            "rules_version": frozen["rules_version"],
            "checkpoint_sequence": sequence,
            "covered_call_ids": [item["call_id"] for item in summary_data["observations"]],
            "source_refs": [
                {key: value for key, value in ref.items() if key != "excerpt"}
                for item in summary_data["observations"]
                if item["result"].get("tool") in ("read_file", "read_document")
                for ref in item["result"].get("evidence", [])
            ],
            "requested": bool(requested),
        }
        with self.store.transaction() as conn:
            runner.ledger.fence(conn, context)
            if requested:
                self.store.execute(
                    conn,
                    (
                        "UPDATE planning_governance_records SET "
                        "status='running',body=:body WHERE id=:id AND "
                        "status='requested'"
                    ),
                    id=summary_id,
                    body=canonical(body),
                )
            else:
                self.insert(
                    conn,
                    summary_id,
                    context["project_id"],
                    context["review_id"],
                    context["input_id"],
                    "summary-step:" + context["job_id"] + ":" + str(len(completed_or_attempted)),
                    body,
                    "running",
                )
            self.store.event(
                conn,
                context["review_id"],
                context["input_id"],
                context["job_id"],
                "summary_step_started",
                {"summary_id": summary_id, "checkpoint_sequence": sequence},
            )
        summary_data["summary_step_id"] = summary_id
        summary_data["checkpoint_sequence"] = sequence
        try:
            call_id, result = runner.worker.model_call(context, "summary", summary_data, [])
            runner.capture(call_id, result)
            try:
                value = SummaryResult.model_validate(strict_json(result["content"])).model_dump()
            except ValueError as error:
                raise ReviewError("SUMMARY_INVALID", "摘要正文不符合受限schema。", 422) from error
            runner.accept(call_id, result, "summary", value, sequence)
        except Exception as error:
            with self.store.transaction() as conn:
                current = self.store.row(
                    conn,
                    (
                        "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                        "`kind`,`status`,`revision`,`identity_key`,"
                        "`body`,`created_at` FROM "
                        "planning_governance_records WHERE id=:id"
                    ),
                    id=summary_id,
                )
                binding = self.call_binding(conn, current)
                # Only an explicit content/schema verdict rejects a captured
                # response. Commit/storage/unknown infrastructure errors keep
                # its exact original identity for fail-closed explicit resume.
                code = getattr(error, "code", "SUMMARY_PROCESSING_FAILED")
                content_rejected = code in CONTENT_REJECTION_ERRORS
                recoverable = bool(binding) and not content_rejected
                failed = {
                    **json.loads(current["body"]),
                    **binding,
                    "blocked_reason": code,
                    "recoverable_original": recoverable,
                    "content_rejected": content_rejected,
                    "local_execution_status": "waiting_result" if recoverable else "failed",
                }
                self.store.reserve_records(conn, len(canonical(failed).encode()))
                self.store.execute(
                    conn,
                    (
                        "UPDATE planning_governance_records SET "
                        "status=:status,body=:body WHERE id=:id AND "
                        "status='running'"
                    ),
                    id=summary_id,
                    status="waiting_result" if recoverable else "failed",
                    body=canonical(failed),
                )
                if binding and content_rejected:
                    call = self.store.row(
                        conn,
                        (
                            "SELECT `id`,`job_id`,`step_id`,"
                            "`physical_retry_no`,`status`,`body`,`version` "
                            "FROM contract_review_calls WHERE id=:id"
                        ),
                        id=binding["call_id"],
                    )
                    if call["status"] == "response_recorded":
                        call_body = json.loads(call["body"])
                        call_body["acceptance"] = {"accepted": False, "reason": code}
                        self.store.execute(
                            conn,
                            (
                                "UPDATE contract_review_calls SET "
                                "status='rejected',body=:body,version=version+1 "
                                "WHERE id=:id"
                            ),
                            id=call["id"],
                            body=canonical(call_body),
                        )
            raise
        return True

    def accept_in_tx(self, conn, context, state, call, body, value):
        projected = json.loads(body["projection"]["payload"]["messages"][1]["content"])
        record_id = projected.get("summary_step_id")
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE id=:id AND "
                "review_id=:review AND input_id=:input AND "
                "kind='summary'"
            ),
            id=record_id,
            review=context["review_id"],
            input=context["input_id"],
        )
        if row is None or body.get("kind") != "model":
            raise ReviewError("SUMMARY_BINDING_INVALID", "摘要没有当前作业内持久子步骤。", 422)
        step = self.store.row(
            conn, "SELECT role FROM contract_review_steps WHERE id=:id", id=call["step_id"]
        )
        if step is None or step["role"] != "summary":
            raise ReviewError("SUMMARY_BINDING_INVALID", "摘要接受只能使用原summary调用。", 422)
        source = json.loads(row["body"])
        recoverable = row["status"] in ("running", "waiting_result", "interrupted") or (
            row["status"] == "failed" and source.get("blocked_reason") in RECOVERABLE_LOCAL_ERRORS
        )
        binding = self.call_binding(conn, row)
        if (
            not recoverable
            or binding.get("call_id") != call["id"]
            or source["profile_hash"] != context["frozen"]["profile_hash"]
            or source["rules_version"] != context["frozen"]["rules_version"]
            or projected.get("input_id") != context["input_id"]
        ):
            raise ReviewError("SUMMARY_BINDING_INVALID", "原摘要调用、依据或终态不允许接受。", 422)
        if source["job_id"] != call["job_id"] or source["checkpoint_sequence"] != projected.get(
            "checkpoint_sequence"
        ):
            raise ReviewError("SUMMARY_BINDING_INVALID", "摘要来源作业或检查点失配。", 422)
        validated = SummaryResult.model_validate(
            strict_json(body["result"]["content"])
        ).model_dump()
        refs = {ref["evidence_id"] for ref in source["source_refs"]}
        if (
            validated != value
            or set(value["covered_call_ids"]) != set(source["covered_call_ids"])
            or not set(value["evidence_refs"]) <= refs
        ):
            raise ReviewError(
                "SUMMARY_COVERAGE_INVALID", "摘要覆盖范围或原文引用与实际请求不同。", 422
            )
        completed = {
            **source,
            **binding,
            "result": value,
            "blocked_reason": None,
            "local_execution_status": "completed",
            "recoverable_original": False,
        }
        self.store.reserve_records(conn, len(canonical(completed).encode()), context["job_id"])
        self.store.execute(
            conn,
            ("UPDATE planning_governance_records SET status='completed',body=:body WHERE id=:id"),
            id=record_id,
            body=canonical(completed),
        )
        state["summary_ref"] = record_id
        self.store.event(
            conn,
            context["review_id"],
            context["input_id"],
            context["job_id"],
            "summary_accepted",
            {
                "summary_id": record_id,
                "call_id": call["id"],
                "covered_call_ids": source["covered_call_ids"],
            },
        )
