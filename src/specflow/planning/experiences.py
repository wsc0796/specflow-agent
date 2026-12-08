"""Source-bound durable experience intents, served by the existing planning worker."""

import json
from copy import deepcopy

from sqlalchemy import text

from specflow.business_sql import insert_full_value, sql_for
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.planning.extraction_context import freeze_extraction_context
from specflow.planning.governance_protocol import is_governed
from specflow.planning.questions import applicable_answers


class Experiences:
    def __init__(self, service):
        self.service, self.base, self.store = service, service.base, service.store

    def context(self, conn, review_id, input_id=None):
        planning = self.service.require(conn, review_id)
        review = self.base.require_review(conn, review_id)
        frozen = json.loads(
            self.store.row(
                conn,
                "SELECT body FROM contract_review_inputs WHERE id=:id",
                id=review["current_input_id"],
            )["body"]
        )
        if not is_governed(frozen):
            raise ReviewError("GOVERNANCE_NOT_CONFIGURED", "当前输入没有治理能力。", 403)
        if input_id and review["current_input_id"] != input_id:
            raise ReviewError("INPUT_VERSION_CONFLICT", "当前输入已变化。")
        project = self.store.row(
            conn, "SELECT repository_path FROM projects WHERE id=:id", id=review["project_id"]
        )
        self.service.sources.validate_path(project["repository_path"])
        for document in frozen.get("source_bundle", []):
            self.service.documents.require(conn, review["project_id"], document)
        cp, state = self.service.checkpoint(conn, review_id)
        return (
            {
                "project_id": review["project_id"],
                "review_id": review_id,
                "input_id": review["current_input_id"],
            },
            dict(planning),
            frozen,
            cp,
            state,
        )

    def sources(self, conn, context, frozen, state):
        sources = {}
        for observation in state["observations"]:
            if observation["result"].get("tool") not in ("read_file", "read_document"):
                continue
            call = self.store.row(
                conn,
                (
                    "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                    "c.`physical_retry_no`,c.`status`,c.`body`,"
                    "c.`version` FROM contract_review_calls c JOIN "
                    "planning_acceptances a ON a.call_id=c.id WHERE "
                    "c.id=:id AND a.review_id=:review"
                ),
                id=observation["call_id"],
                review=context["review_id"],
            )
            if call is not None:
                result = json.loads(call["body"])["result"]
                sources[("investigation", call["id"])] = {
                    "kind": "investigation",
                    "receipt_id": call["id"],
                    "payload": result,
                    "fingerprint": digest(result),
                }
        for row in conn.execute(
            text(
                sql_for(
                    conn,
                    (
                        "SELECT p.body FROM planning_plans p JOIN "
                        "contract_review_inputs i ON i.id=p.input_id "
                        "WHERE p.review_id=:p0 AND json_extract(i.body,"
                        "'$.commit_sha')=:p1 ORDER BY p.revision DESC "
                        "LIMIT 5"
                    ),
                    (
                        "SELECT p.body FROM planning_plans p JOIN "
                        "contract_review_inputs i ON i.id=p.input_id "
                        "WHERE p.review_id=:p0 AND CASE WHEN "
                        "JSON_TYPE(JSON_EXTRACT(i.body,"
                        "'$.commit_sha'))=BINARY 'STRING' THEN "
                        "JSON_UNQUOTE(JSON_EXTRACT(i.body,"
                        "'$.commit_sha')) END COLLATE "
                        "utf8mb4_0900_bin=:p1 ORDER BY p.revision DESC "
                        "LIMIT 5"
                    ),
                )
            ),
            {"p0": context["review_id"], "p1": frozen["commit_sha"]},
        ).mappings():
            plan = json.loads(row["body"])
            sources[("plan_review", plan["plan_id"])] = {
                "kind": "plan_review",
                "receipt_id": plan["plan_id"],
                "payload": plan,
                "fingerprint": digest(plan),
            }
        for row in conn.execute(
            text(
                "SELECT id,event_type,payload,payload_hash FROM "
                "contract_review_events WHERE review_id=:p0 AND "
                "input_id=:p1 AND event_type IN "
                "('planning_input_changed',"
                "'knowledge_correction_received') ORDER BY "
                "event_seq DESC LIMIT 10"
            ),
            {"p0": context["review_id"], "p1": context["input_id"]},
        ).mappings():
            payload = json.loads(row["payload"])
            if (
                row["event_type"] == "planning_input_changed"
                and payload.get("source_kind") != "user_correction"
            ):
                continue
            if digest(payload) != row["payload_hash"]:
                raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "纠正来源完整性错误。")
            source = {
                "event": payload,
                "request": frozen["request"],
                "answers": list(state["answers"].values()),
            }
            sources[("user_correction", row["id"])] = {
                "kind": "user_correction",
                "receipt_id": row["id"],
                "payload": source,
                "fingerprint": digest(payload),
            }
        return sources

    def receipts_in_tx(self, conn, review_id):
        context, _, frozen, _, state = self.context(conn, review_id)
        sources = self.sources(conn, context, frozen, state)
        ordered = sorted(
            sources, key=lambda key: (key[0] != "user_correction", key[0] != "plan_review", key[1])
        )
        return [{"kind": kind, "receipt_id": identifier} for kind, identifier in ordered[:19]]

    def insert(self, conn, record_id, context, kind, status, key, body):
        self.store.reserve_records(conn, len(canonical(body).encode()))
        insert_full_value(
            conn,
            "planning_governance_records",
            {
                "id": record_id,
                "project_id": context["project_id"],
                "review_id": context["review_id"],
                "input_id": context["input_id"],
                "kind": kind,
                "status": status,
                "revision": 1,
                "identity_key": key,
                "body": canonical(body),
                "created_at": now(),
            },
            execute=self.store.execute,
        )

    def register_in_tx(self, conn, review_id, receipts, *, trigger, reason, corrects_entry_id=None):
        context, _, frozen, cp, state = self.context(conn, review_id)
        receipts = [
            {"kind": kind, "receipt_id": identifier}
            for kind, identifier in sorted(
                {(item["kind"], item["receipt_id"]) for item in receipts}
            )
        ]
        available = self.sources(conn, context, frozen, state)
        selected = []
        for receipt in receipts:
            source = available.get((receipt["kind"], receipt["receipt_id"]))
            if source is None:
                raise ReviewError(
                    "KNOWLEDGE_PROVENANCE_INVALID",
                    "提炼来源不属于当前输入的已接受调查、方案或真实纠正。",
                    422,
                )
            selected.append(source)
        if not selected:
            raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "提炼必须绑定实际来源。", 422)
        key = "extraction:" + digest(
            {
                "review": review_id,
                "input": context["input_id"],
                "trigger": trigger,
                "sources": receipts,
                "profile": frozen["profile_hash"],
                "corrects": corrects_entry_id,
            }
        )
        prior = self.store.row(
            conn, ("SELECT id FROM planning_governance_records WHERE identity_key=:key"), key=key
        )
        if prior:
            return prior["id"]
        identifier = identity("extraction")
        model_data = {
            "intent_id": identifier,
            "input_id": context["input_id"],
            "rules_version": frozen["rules_version"],
            "profile_id": frozen["execution_profile"]["profile_id"],
            "source_receipts": receipts,
            "source_payloads": selected,
            "observations": [
                deepcopy(item)
                for item in state["observations"]
                if item["result"].get("tool") in ("read_file", "read_document")
            ],
            "corrects_entry_id": corrects_entry_id,
            "request": frozen["request"],
            "reason": reason,
        }
        if corrects_entry_id:
            entry = self.service.governance.entry(conn, context["project_id"], corrects_entry_id)
            model_data["corrects_entry"] = {
                "id": entry["id"],
                "revision": entry["revision"],
                **json.loads(entry["body"]),
            }
        model_data.update(
            source_commit_sha=frozen["commit_sha"],
            source_checkpoint_id=cp["id"],
            answers=deepcopy(applicable_answers(state)),
            rules_basis=deepcopy(frozen["rules_basis"]),
            questions=deepcopy(state["questions"]),
            todos=deepcopy(state["todos"]),
            conclusions=deepcopy(state["conclusions"]),
            inheritance=deepcopy(state["inheritance"]),
        )
        model_data, blocked_reason = freeze_extraction_context(model_data, frozen)
        body = {
            "purpose": "memory_extraction",
            "profile_hash": frozen["profile_hash"],
            "source_checkpoint_id": cp["id"],
            "source_receipts": receipts,
            "origin_bindings": [
                {key: value for key, value in source.items() if key != "payload"}
                for source in selected
            ],
            "model_data": model_data,
            "entry_ids": [],
            "postprocessing_ids": [],
            "corrects_entry_id": corrects_entry_id,
            "trigger": trigger,
            "job_id": None,
            "blocked_reason": blocked_reason,
        }
        self.insert(
            conn,
            identifier,
            context,
            "memory_extraction",
            "blocked" if blocked_reason else "pending",
            key,
            body,
        )
        self.store.event(
            conn,
            review_id,
            context["input_id"],
            None,
            "memory_extraction_registered",
            {
                "extraction_id": identifier,
                "source_receipts": receipts,
                "trigger": trigger,
                "blocked_reason": blocked_reason,
            },
        )
        return identifier

    def automatic_in_tx(self, conn, review_id, receipt, *, trigger):
        _, _, frozen, _, _ = self.context(conn, review_id)
        if frozen["execution_profile"]["governance"]["automatic_experience"]:
            return self.register_in_tx(
                conn,
                review_id,
                [receipt],
                trigger=trigger,
                reason="实际完成或用户纠正自动提炼；结果仍待人工审阅。",
            )
        return None

    def request(self, review_id, command, key):
        self.service.governance.require_enabled()
        scope, hashed, payload_hash = (
            "planning:memory-extraction:" + review_id,
            self.base.key_hash(key),
            digest(command.model_dump()),
        )
        with self.store.transaction() as conn:
            prior = self.base.replay(conn, scope, hashed, payload_hash)
            if prior:
                return prior
            context, planning, _, _, _ = self.context(conn, review_id, command.expected_input_id)
            if planning["control_version"] != command.expected_control_version:
                raise ReviewError("INPUT_VERSION_CONFLICT", "提炼控制版本已变化。")
            self.require_idle(conn, review_id)
            identifier = self.register_in_tx(
                conn,
                review_id,
                [item.model_dump() for item in command.source_receipts],
                trigger="explicit-source-request",
                reason=command.reason,
            )
            self.promote_in_tx(conn)
            return self.base.remember(
                conn,
                scope,
                hashed,
                payload_hash,
                202,
                {"extraction_id": identifier, "input_id": context["input_id"]},
            )

    def require_idle(self, conn, review_id):
        self.base.require_no_change_execution(conn, review_id)
        if self.store.row(
            conn,
            (
                "SELECT id FROM contract_review_jobs WHERE "
                "review_id=:id AND status IN ('queued','running')"
            ),
            id=review_id,
        ):
            raise ReviewError("REVIEW_BUSY", "当前分析或后台作业尚未结束。")

    def promote_in_tx(self, conn):
        if self.service.read_only or not self.service.governance.enabled:
            return
        for row in conn.execute(
            text(
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE "
                "kind='memory_extraction' AND status='pending' "
                "ORDER BY created_at,id LIMIT 20"
            )
        ).mappings():
            review = self.base.require_review(conn, row["review_id"])
            planning = self.service.require(conn, row["review_id"])
            body = json.loads(row["body"])
            if row["input_id"] != review["current_input_id"]:
                self.update(conn, row["id"], body, "stale", "SOURCE_INPUT_SUPERSEDED")
                continue
            if planning["paused"] or planning["phase"] == "cancelled":
                continue
            try:
                self.require_idle(conn, row["review_id"])
                self.base.capacity(conn)
            except ReviewError as error:
                if error.code in ("REVIEW_BUSY", "QUEUE_FULL"):
                    continue
                raise
            account = json.loads(
                self.store.row(
                    conn,
                    ("SELECT body FROM contract_review_budget_accounts WHERE review_id=:id"),
                    id=row["review_id"],
                )["body"]
            )
            if (
                account["model_calls"] >= account["grant"]["model_calls"]
                or account["execution_seconds_charged"] + account["execution_seconds_reserved"]
                >= account["grant"]["execution_seconds"]
            ):
                self.update(conn, row["id"], body, "blocked", "REVIEW_BUDGET_EXHAUSTED")
                continue
            attempt = conn.execute(
                text(
                    "SELECT coalesce(max(attempt_no),0)+1 FROM "
                    "contract_review_jobs WHERE review_id=:p0"
                ),
                {"p0": row["review_id"]},
            ).scalar_one()
            job_id = identity("job")
            body["return_phase"], body["return_reason"] = planning["phase"], planning["reason"]
            self.service.enqueue(
                conn,
                row["review_id"],
                row["input_id"],
                job_id,
                attempt,
                purpose="memory_extraction",
                intent_id=row["id"],
            )
            body["job_id"] = job_id
            self.update(conn, row["id"], body, "queued")
            self.store.execute(
                conn,
                (
                    "UPDATE contract_reviews SET active_job_id=:job,"
                    "status='queued',version=version+1 WHERE id=:id "
                    "AND current_input_id=:input"
                ),
                job=job_id,
                id=row["review_id"],
                input=row["input_id"],
            )

    def update(self, conn, identifier, body, status, blocked_reason=None):
        value = {**body, "blocked_reason": blocked_reason}
        self.store.reserve_records(conn, len(canonical(value).encode()))
        self.store.execute(
            conn,
            ("UPDATE planning_governance_records SET status=:status,body=:body WHERE id=:id"),
            id=identifier,
            status=status,
            body=canonical(value),
        )

    def intent(self, conn, review_id, identifier):
        row = self.store.row(
            conn,
            (
                "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                "`kind`,`status`,`revision`,`identity_key`,"
                "`body`,`created_at` FROM "
                "planning_governance_records WHERE id=:id AND "
                "review_id=:review AND kind='memory_extraction'"
            ),
            id=identifier,
            review=review_id,
        )
        if row is None:
            raise ReviewError("RESOURCE_NOT_FOUND", "提炼意图不属于本任务。", 404)
        return row

    def call_binding(self, conn, row):
        call = self.store.row(
            conn,
            sql_for(
                conn,
                (
                    "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                    "c.`physical_retry_no`,c.`status`,c.`body`,"
                    "c.`version`,s.role FROM contract_review_calls c "
                    "JOIN contract_review_steps s ON s.id=c.step_id "
                    "JOIN contract_review_jobs j ON j.id=c.job_id "
                    "WHERE j.review_id=:review AND j.input_id=:input "
                    "AND s.role='extraction' AND "
                    "json_extract(json_extract(c.body,"
                    "'$.projection.payload.messages[1].content'),"
                    "'$.intent_id')=:id ORDER BY j.attempt_no DESC,"
                    "s.step_seq DESC LIMIT 1"
                ),
                (
                    "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                    "c.`physical_retry_no`,c.`status`,c.`body`,"
                    "c.`version`,s.role FROM contract_review_calls c "
                    "JOIN contract_review_steps s ON s.id=c.step_id "
                    "JOIN contract_review_jobs j ON j.id=c.job_id "
                    "WHERE j.review_id=:review AND j.input_id=:input "
                    "AND s.role='extraction' AND CASE WHEN "
                    "JSON_TYPE(JSON_EXTRACT(CASE WHEN "
                    "JSON_TYPE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content'))=BIN"
                    "ARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content')) "
                    "END COLLATE utf8mb4_0900_bin,"
                    "'$.intent_id'))=BINARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(CASE WHEN "
                    "JSON_TYPE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content'))=BIN"
                    "ARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(c.body,"
                    "'$.projection.payload.messages[1].content')) "
                    "END COLLATE utf8mb4_0900_bin,'$.intent_id')) "
                    "END COLLATE utf8mb4_0900_bin=:id ORDER BY "
                    "j.attempt_no DESC,s.step_seq DESC LIMIT 1"
                ),
            ),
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
            "call_remote_outcome": body["remote_outcome"],
            "local_io_state": body["local_io_state"],
        }

    def view(self, conn, row):
        body = json.loads(row["body"])
        materialization = [
            dict(item)
            for item in conn.execute(
                text(
                    sql_for(
                        conn,
                        (
                            "SELECT id,status,body FROM "
                            "planning_postprocessing WHERE json_extract(body,"
                            "'$.proposal.origin_intent_id')=:p0"
                        ),
                        (
                            "SELECT id,status,body FROM "
                            "planning_postprocessing WHERE CASE WHEN "
                            "JSON_TYPE(JSON_EXTRACT(body,"
                            "'$.proposal.origin_intent_id'))=BINARY 'STRING' "
                            "THEN JSON_UNQUOTE(JSON_EXTRACT(body,"
                            "'$.proposal.origin_intent_id')) END COLLATE "
                            "utf8mb4_0900_bin=:p0"
                        ),
                    )
                ),
                {"p0": row["id"]},
            ).mappings()
        ]
        failures = [
            {"id": item["id"], "code": json.loads(item["body"]).get("error_code")}
            for item in materialization
            if item["status"] == "failed"
        ]
        return {
            **{key: value for key, value in body.items() if key != "model_data"},
            **self.call_binding(conn, row),
            "extraction_id": row["id"],
            "input_id": row["input_id"],
            "status": row["status"],
            "materialization_status": "failed"
            if failures
            else "pending"
            if any(item["status"] != "completed" for item in materialization)
            else "completed"
            if materialization
            else "not_proposed",
            "materialization_errors": failures,
            **({"blocked_reason": "KNOWLEDGE_POSTPROCESS_FAILED"} if failures else {}),
        }

    def list(self, review_id, identifier=None):
        with self.store.read() as conn:
            self.service.require(conn, review_id)
            review = self.base.require_review(conn, review_id)
            project = self.store.row(
                conn, "SELECT repository_path FROM projects WHERE id=:id", id=review["project_id"]
            )
            self.service.sources.validate_path(project["repository_path"])
            if identifier:
                return self.view(conn, self.intent(conn, review_id, identifier))
            return {
                "items": [
                    self.view(conn, row)
                    for row in conn.execute(
                        text(
                            "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                            "`kind`,`status`,`revision`,`identity_key`,"
                            "`body`,`created_at` FROM "
                            "planning_governance_records WHERE review_id=:p0 "
                            "AND kind='memory_extraction' ORDER BY "
                            "created_at,id LIMIT 100"
                        ),
                        {"p0": review_id},
                    ).mappings()
                ]
            }

    def accept_in_tx(self, conn, context, intent, result):
        body = json.loads(intent["body"])
        allowed = {(item["kind"], item["receipt_id"]) for item in body["source_receipts"]}
        _, state = self.service.checkpoint(conn, context["review_id"])
        supplied = []
        evidence_ids = {
            ref["evidence_id"]
            for observation in body["model_data"]["observations"]
            for ref in observation["result"].get("evidence", [])
        }
        for proposal in result["memory_proposals"]:
            if (
                not {(item["kind"], item["receipt_id"]) for item in proposal["origin_refs"]}
                <= allowed
                or not set(proposal["evidence_refs"]) <= evidence_ids
                or proposal.get("supersedes_id")
                or proposal.get("corrects_entry_id") not in (None, body.get("corrects_entry_id"))
            ):
                raise ReviewError(
                    "KNOWLEDGE_PROVENANCE_INVALID", "提炼候选越过冻结来源或试图退役旧记忆。", 422
                )
            supplied.append({**proposal, "corrects_entry_id": body.get("corrects_entry_id")})
        scoped = {
            **context,
            "knowledge_scope_id": intent["id"],
            "origin_bindings": body["origin_bindings"],
        }
        self.service.knowledge.propose_in_tx(conn, scoped, state, supplied)
        post_ids = [
            row["id"]
            for row in conn.execute(
                text(
                    sql_for(
                        conn,
                        (
                            "SELECT id FROM planning_postprocessing WHERE "
                            "json_extract(body,"
                            "'$.proposal.origin_intent_id')=:p0"
                        ),
                        (
                            "SELECT id FROM planning_postprocessing WHERE "
                            "CASE WHEN JSON_TYPE(JSON_EXTRACT(body,"
                            "'$.proposal.origin_intent_id'))=BINARY 'STRING' "
                            "THEN JSON_UNQUOTE(JSON_EXTRACT(body,"
                            "'$.proposal.origin_intent_id')) END COLLATE "
                            "utf8mb4_0900_bin=:p0"
                        ),
                    )
                ),
                {"p0": intent["id"]},
            ).mappings()
        ]
        self.update(conn, intent["id"], {**body, "postprocessing_ids": post_ids}, "completed")

    def materialized_in_tx(self, conn, proposal, entry_id):
        identifier = proposal.get("origin_intent_id")
        if not identifier:
            return
        row = self.intent(conn, proposal["origin_request"], identifier)
        body = json.loads(row["body"])
        if entry_id not in body["entry_ids"]:
            body["entry_ids"].append(entry_id)
            self.update(conn, identifier, body, row["status"], body.get("blocked_reason"))

    def revision(self, project_id, entry_id, command, key):
        self.service.governance.require_enabled()
        scope, hashed, payload_hash = (
            "knowledge:revision:" + entry_id,
            self.base.key_hash(key),
            digest(command.model_dump()),
        )
        with self.store.transaction() as conn:
            entry = self.service.governance.entry(conn, project_id, entry_id)
            prior = self.base.replay(conn, scope, hashed, payload_hash)
            if prior:
                return prior
            input_row = self.store.row(
                conn,
                "SELECT review_id FROM contract_review_inputs WHERE id=:id",
                id=command.context_input_id,
            )
            if input_row is None:
                raise ReviewError("RESOURCE_NOT_FOUND", "纠正上下文不存在。", 404)
            context, planning, _, _, _ = self.context(
                conn, input_row["review_id"], command.context_input_id
            )
            if context["project_id"] != project_id:
                raise ReviewError("RESOURCE_NOT_FOUND", "纠正上下文不属于本项目。", 404)
            if (
                entry["status"] != "candidate"
                or entry["revision"] != command.expected_revision
                or self.service.governance.fingerprints(entry)[0] != command.candidate_hash
                or planning["control_version"] != command.control_version
                or self.revision_for_entry(conn, entry_id)
            ):
                raise ReviewError(
                    "KNOWLEDGE_REVISION_CONFLICT", "原候选、来源、控制版本或修订请求已变化。"
                )
            self.require_idle(conn, context["review_id"])
            receipts = [item.model_dump() for item in command.source_receipts]
            event = self.store.event(
                conn,
                context["review_id"],
                context["input_id"],
                None,
                "knowledge_correction_received",
                {
                    "entry_id": entry_id,
                    "expected_revision": entry["revision"],
                    "candidate_hash": command.candidate_hash,
                    "correction_text": command.correction_text,
                    "source_receipts": receipts,
                    "actor_verified": False,
                },
            )
            receipts.append({"kind": "user_correction", "receipt_id": event["event_id"]})
            extraction = self.register_in_tx(
                conn,
                context["review_id"],
                receipts,
                trigger="knowledge-revision:" + entry_id + ":" + str(entry["revision"]),
                reason=command.correction_text,
                corrects_entry_id=entry_id,
            )
            revision_id = identity("kmrevision")
            self.insert(
                conn,
                revision_id,
                context,
                "knowledge_revision",
                "requested",
                "knowledge-revision:" + entry_id + ":" + str(entry["revision"]),
                {
                    "entry_id": entry_id,
                    "entry_revision": entry["revision"],
                    "candidate_hash": command.candidate_hash,
                    "extraction_id": extraction,
                    "correction_event_id": event["event_id"],
                },
            )
            self.promote_in_tx(conn)
            return self.base.remember(
                conn,
                scope,
                hashed,
                payload_hash,
                202,
                {
                    "revision_request_id": revision_id,
                    "extraction_id": extraction,
                    "entry_id": entry_id,
                    "entry_revision": entry["revision"],
                    "new_entry_id": None,
                },
            )

    def revision_for_entry(self, conn, entry_id):
        return self.store.row(
            conn,
            sql_for(
                conn,
                (
                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                    "`kind`,`status`,`revision`,`identity_key`,"
                    "`body`,`created_at` FROM "
                    "planning_governance_records WHERE "
                    "kind='knowledge_revision' AND json_extract(body,"
                    "'$.entry_id')=:id ORDER BY created_at DESC "
                    "LIMIT 1"
                ),
                (
                    "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                    "`kind`,`status`,`revision`,`identity_key`,"
                    "`body`,`created_at` FROM "
                    "planning_governance_records WHERE "
                    "kind='knowledge_revision' AND CASE WHEN "
                    "JSON_TYPE(JSON_EXTRACT(body,"
                    "'$.entry_id'))=BINARY 'STRING' THEN "
                    "JSON_UNQUOTE(JSON_EXTRACT(body,'$.entry_id')) "
                    "END COLLATE utf8mb4_0900_bin=:id ORDER BY "
                    "created_at DESC LIMIT 1"
                ),
            ),
            id=entry_id,
        )

    def revision_view(self, project_id, entry_id, revision_id):
        with self.store.read() as conn:
            self.service.governance.entry(conn, project_id, entry_id)
            row = self.store.row(
                conn,
                sql_for(
                    conn,
                    (
                        "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                        "`kind`,`status`,`revision`,`identity_key`,"
                        "`body`,`created_at` FROM "
                        "planning_governance_records WHERE id=:id AND "
                        "project_id=:project AND "
                        "kind='knowledge_revision' AND json_extract(body,"
                        "'$.entry_id')=:entry"
                    ),
                    (
                        "SELECT `id`,`project_id`,`review_id`,`input_id`,"
                        "`kind`,`status`,`revision`,`identity_key`,"
                        "`body`,`created_at` FROM "
                        "planning_governance_records WHERE id=:id AND "
                        "project_id=:project AND "
                        "kind='knowledge_revision' AND CASE WHEN "
                        "JSON_TYPE(JSON_EXTRACT(body,"
                        "'$.entry_id'))=BINARY 'STRING' THEN "
                        "JSON_UNQUOTE(JSON_EXTRACT(body,'$.entry_id')) "
                        "END COLLATE utf8mb4_0900_bin=:entry"
                    ),
                ),
                id=revision_id,
                project=project_id,
                entry=entry_id,
            )
            if row is None:
                raise ReviewError("RESOURCE_NOT_FOUND", "修订请求不属于本条目。", 404)
            body = json.loads(row["body"])
            extraction = self.view(conn, self.intent(conn, row["review_id"], body["extraction_id"]))
            return {
                **body,
                **extraction,
                "revision_request_id": row["id"],
                "entry_id": entry_id,
                "new_entry_id": next(iter(extraction["entry_ids"]), None),
            }

    def on_job_failure(self, conn, job, code):
        job_body = json.loads(job["body"])
        intent_id = job_body.get("intent_id")
        if not intent_id:
            return
        row = self.intent(conn, job["review_id"], intent_id)
        if row["status"] == "completed":
            return
        body = json.loads(row["body"])
        binding = self.call_binding(conn, row)
        content_rejected = code in {
            "EXTRACTION_SCHEMA_INVALID",
            "EXTRACTION_BINDING_INVALID",
            "KNOWLEDGE_PROVENANCE_INVALID",
            "KNOWLEDGE_REVISION_CONFLICT",
        }
        self.update(
            conn,
            intent_id,
            {**body, **binding, "content_rejected": content_rejected},
            "failed" if content_rejected else "waiting_result" if binding else "blocked",
            code,
        )
        if content_rejected and binding and binding["call_status"] == "response_recorded":
            call = self.store.row(
                conn,
                (
                    "SELECT `id`,`job_id`,`step_id`,"
                    "`physical_retry_no`,`status`,`body`,`version` "
                    "FROM contract_review_calls WHERE id=:id"
                ),
                id=binding["call_id"],
            )
            raw = json.loads(call["body"])
            raw["acceptance"] = {"accepted": False, "reason": code}
            self.store.execute(
                conn,
                (
                    "UPDATE contract_review_calls SET "
                    "status='rejected',body=:body,version=version+1 "
                    "WHERE id=:id"
                ),
                id=call["id"],
                body=canonical(raw),
            )
        planning = self.service.require(conn, job["review_id"])
        self.store.execute(
            conn,
            (
                "UPDATE contract_reviews SET status=:phase WHERE "
                "id=:id AND current_input_id=:input AND "
                "active_job_id=:job"
            ),
            phase=planning["phase"],
            id=job["review_id"],
            input=job["input_id"],
            job=job["id"],
        )

    def validate_origins(self, conn, row):
        body = json.loads(row["body"])
        for binding in body.get("origin_bindings", []):
            kind, identifier = binding["kind"], binding["receipt_id"]
            if kind == "investigation":
                source = self.store.row(
                    conn,
                    (
                        "SELECT c.body FROM contract_review_calls c JOIN "
                        "planning_acceptances a ON a.call_id=c.id WHERE "
                        "c.id=:id AND a.review_id=:review"
                    ),
                    id=identifier,
                    review=row["origin_request"],
                )
                value = json.loads(source["body"])["result"] if source else None
            elif kind == "plan_review":
                source = self.store.row(
                    conn,
                    ("SELECT body FROM planning_plans WHERE id=:id AND review_id=:review"),
                    id=identifier,
                    review=row["origin_request"],
                )
                value = json.loads(source["body"]) if source else None
            else:
                source = self.store.row(
                    conn,
                    (
                        "SELECT payload,payload_hash FROM "
                        "contract_review_events WHERE id=:id AND "
                        "review_id=:review AND event_type IN "
                        "('planning_input_changed',"
                        "'knowledge_correction_received')"
                    ),
                    id=identifier,
                    review=row["origin_request"],
                )
                value = json.loads(source["payload"]) if source else None
                if source and digest(value) != source["payload_hash"]:
                    value = None
            if value is None or digest(value) != binding["fingerprint"]:
                raise ReviewError(
                    "KNOWLEDGE_PROVENANCE_INVALID", "经验原始来源回执已缺失或不一致。", 409
                )

    def resume_in_tx(self, conn, review, planning, job):
        intent_id = json.loads(job["body"])["intent_id"]
        row = self.intent(conn, review["id"], intent_id)
        body = json.loads(row["body"])
        binding = self.call_binding(conn, row)
        if (
            binding.get("call_status") == "UNKNOWN"
            or binding.get("call_remote_outcome") == "unknown"
        ):
            raise ReviewError("CALL_RESULT_UNKNOWN", "原提炼远端结果未知，不能另派调用。")
        if (
            row["status"] == "failed"
            or not binding
            or binding["call_status"] != "response_recorded"
            or binding["local_io_state"] != "quiesced"
        ):
            raise ReviewError(
                "EXTRACTION_RESULT_UNAVAILABLE", "没有可接受的已收尾原提炼响应，不另派调用。"
            )
        self.require_idle(conn, review["id"])
        self.base.capacity(conn)
        attempt = conn.execute(
            text(
                "SELECT coalesce(max(attempt_no),0)+1 FROM contract_review_jobs WHERE review_id=:p0"
            ),
            {"p0": review["id"]},
        ).scalar_one()
        job_id = identity("job")
        self.service.enqueue(
            conn,
            review["id"],
            review["current_input_id"],
            job_id,
            attempt,
            purpose="memory_extraction",
            intent_id=intent_id,
        )
        self.update(conn, intent_id, {**body, "job_id": job_id}, "queued")
        self.store.execute(
            conn,
            (
                "UPDATE contract_reviews SET active_job_id=:job,"
                "status='queued',version=version+1 WHERE id=:id"
            ),
            id=review["id"],
            job=job_id,
        )
        self.store.execute(
            conn,
            (
                "UPDATE planning_requests SET paused=0,"
                "phase=:phase,reason=:reason,"
                "control_version=control_version+1 WHERE "
                "review_id=:id"
            ),
            id=review["id"],
            phase=body.get("return_phase", planning["phase"]),
            reason=body.get("return_reason", ""),
        )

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
                        "g.kind='memory_extraction' AND g.status IN "
                        "('queued','running','waiting_result') AND "
                        "j.status IN ('failed','interrupted') ORDER BY "
                        "g.created_at,g.id LIMIT 100"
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
                        "g.kind='memory_extraction' AND g.status IN "
                        "('queued','running','waiting_result') AND "
                        "j.status IN ('failed','interrupted') ORDER BY "
                        "g.created_at,g.id LIMIT 100"
                    ),
                )
            )
        ).mappings():
            body = json.loads(row["body"])
            self.update(
                conn,
                row["id"],
                {**body, **self.call_binding(conn, row)},
                "interrupted",
                "INTERRUPTED",
            )
