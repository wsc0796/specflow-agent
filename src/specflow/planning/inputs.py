"""Caller-owned input/control transactions and durable pending-to-queue promotion."""

import json
from copy import deepcopy

from sqlalchemy import text

from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.contract_review.planning_lanes import retrieval_busy
from specflow.contract_review.provider import safe_provider_diagnostics
from specflow.planning.questions import s2_state


class InputService:
    def __init__(self, service):
        self.service, self.store = service, service.store

    def _failure_call_in_tx(self, conn, ledger, context, call_id, instance_id=None):
        ledger.owner(conn)
        row = self.store.row(
            conn,
            (
                "SELECT c.`id`,c.`job_id`,c.`step_id`,"
                "c.`physical_retry_no`,c.`status`,c.`body`,"
                "c.`version`,j.attempt_token FROM "
                "contract_review_calls c JOIN "
                "contract_review_jobs j ON j.id=c.job_id WHERE "
                "c.id=:call AND c.job_id=:job AND "
                "j.input_id=:input AND j.review_id=:review"
            ),
            call=call_id,
            job=context["job_id"],
            input=context["input_id"],
            review=context["review_id"],
        )
        if row is None or row["attempt_token"] != context["attempt_token"]:
            raise ReviewError("STALE_EXECUTION", "原调用失败身份不符。")
        body = json.loads(row["body"])
        if (
            body["owner_boot_id"] != ledger.boot_id
            or body["acceptance"] is not None
            or body.get("input_id") != context["input_id"]
            or instance_id is not None
            and body["execution_instance_id"] != instance_id
        ):
            raise ReviewError("STALE_EXECUTION", "不能覆盖其他调用或已接受结果。")
        return body

    @staticmethod
    def _failure_diagnostics(context, diagnostics):
        safe = safe_provider_diagnostics(diagnostics)
        if not safe:
            return {}
        return safe_provider_diagnostics(
            {
                **safe,
                "context_deadline": context.get("deadline"),
                "child_deadline": context.get("child_deadline"),
            }
        )

    def record_local_wait(self, ledger, context, call_id, instance_id, diagnostics):
        diagnostics = self._failure_diagnostics(context, diagnostics)
        if not diagnostics:
            return
        with self.store.transaction() as conn:
            body = self._failure_call_in_tx(conn, ledger, context, call_id, instance_id)
            if "local_wait_diagnostics" in body:
                return
            body["local_wait_diagnostics"] = diagnostics
            self.store.execute(
                conn,
                ("UPDATE contract_review_calls SET body=:body,version=version+1 WHERE id=:id"),
                body=canonical(body),
                id=call_id,
            )

    def record_failure(self, ledger, context, call_id, failure):
        with self.store.transaction() as conn:
            body = self._failure_call_in_tx(conn, ledger, context, call_id)
            metadata = {"code": failure.code, "retryable": failure.retryable}
            diagnostics = self._failure_diagnostics(context, getattr(failure, "diagnostics", None))
            if diagnostics:
                metadata["diagnostics"] = diagnostics
            if body.get("failure") == metadata:
                return
            body["failure"] = metadata
            self.store.execute(
                conn,
                (
                    "UPDATE contract_review_calls SET status=:status,"
                    "body=:body,version=version+1 WHERE id=:id"
                ),
                id=call_id,
                status="UNKNOWN" if failure.remote_outcome == "unknown" else "failed",
                body=canonical(body),
            )
            self.store.event(
                conn,
                context["review_id"],
                context["input_id"],
                context["job_id"],
                "planning_original_call_failed",
                {"code": failure.code},
                call_id=call_id,
            )

    def fail_original(self, ledger, context, code, elapsed):
        with self.store.transaction() as conn:
            ledger.owner(conn)
            row = self.store.row(
                conn,
                (
                    "SELECT `id`,`review_id`,`input_id`,`attempt_no`,"
                    "`status`,`owner_boot_id`,`attempt_token`,"
                    "`started_at`,`deadline`,`finished_at`,`body`,"
                    "`error_code`,`created_at`,`record_bytes` FROM "
                    "contract_review_jobs WHERE id=:id"
                ),
                id=context["job_id"],
            )
            if row is None or row["attempt_token"] != context["attempt_token"]:
                return
            if row["status"] == "running":
                ledger._fail(conn, row, code, interrupted=code == "INTERRUPTED")
            for call in conn.execute(
                text(
                    "SELECT `id`,`job_id`,`step_id`,"
                    "`physical_retry_no`,`status`,`body`,`version` "
                    "FROM contract_review_calls WHERE job_id=:p0 AND "
                    "status IN ('intent_recorded','dispatch_started')"
                ),
                {"p0": row["id"]},
            ).mappings():
                body = json.loads(call["body"])
                body["remote_outcome"] = "unknown"
                if body["local_io_state"] != "quiesced":
                    body["local_io_state"] = "unconfirmed"
                self.store.execute(
                    conn,
                    (
                        "UPDATE contract_review_calls SET "
                        "status='UNKNOWN',body=:body,version=version+1 "
                        "WHERE id=:id"
                    ),
                    id=call["id"],
                    body=canonical(body),
                )
            ledger.owner(conn)
            if elapsed is not None and ledger.job_quiesced(conn, row["id"]):
                body = json.loads(row["body"])
                if "time_reserved" in body:
                    ledger.settle_time(conn, row, elapsed)

    def require_s2(self, conn, review_id):
        planning = self.service.require(conn, review_id)
        if planning["protocol_version"] != "planning.s2.v1":
            raise ReviewError("PLANNING_OPERATION_UNSUPPORTED", "该操作需要显式S2协议。", 422)
        return planning

    def command(self, conn, review_id, body, key, operation):
        planning = self.require_s2(conn, review_id)
        if self.service.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "当前构建拒绝业务写入。")
        scope, key_hash = f"planning:{operation}:{review_id}", self.service.base.key_hash(key)
        payload_hash = digest(
            body.model_dump(
                exclude={"task_activities"}
                if (operation == "revise" and body.task_activities is None)
                else set()
            )
        )
        prior = self.service.base.replay(conn, scope, key_hash, payload_hash)
        if prior:
            return planning, None, (scope, key_hash, payload_hash), prior
        review = self.service.base.require_review(conn, review_id)
        self.service.base.require_no_change_execution(conn, review_id)
        if planning["phase"] == "cancelled":
            raise ReviewError("PLANNING_CANCELLED", "已取消需求拒绝答案、修订和恢复。")
        if (
            body.expected_input_id != review["current_input_id"]
            or body.expected_control_version != planning["control_version"]
        ):
            raise ReviewError(
                "INPUT_VERSION_CONFLICT",
                "输入或控制版本已变化，保留待提交文本。",
                current_input_id=review["current_input_id"],
                control_version=planning["control_version"],
                submitted=body.model_dump(),
            )
        if operation in ("answers", "revise") and self.service.rules.outdated(conn, review_id):
            raise ReviewError(
                "BASIS_OUTDATED",
                "规则依据已变化，保留提交文本；请显式继续。",
                submitted=body.model_dump(),
            )
        return planning, review, (scope, key_hash, payload_hash), None

    def remember(self, conn, identity_parts, response):
        return self.service.base.remember(conn, *identity_parts, 202, response)

    def promote_in_tx(self, conn, review_id=None):
        if self.service.read_only:
            return
        runtime = self.store.row(conn, "SELECT * FROM contract_review_runtime WHERE id=1")
        if (
            runtime["slot_call_id"]
            or runtime["slot_discovery_call_id"]
            or retrieval_busy(self.store, conn)
        ):
            return
        rows = list(
            conn.execute(
                text(
                    "SELECT p.*,r.current_input_id FROM "
                    "planning_requests p JOIN contract_reviews r ON "
                    "r.id=p.review_id WHERE p.pending_input_id IS "
                    "NOT NULL AND p.paused=0 AND "
                    "p.phase!='cancelled' ORDER BY r.created_at,r.id "
                    "LIMIT 20"
                )
            ).mappings()
        )
        for planning in rows:
            if review_id and planning["review_id"] != review_id:
                continue
            key = planning["review_id"]
            if planning["pending_input_id"] != planning["current_input_id"]:
                raise ReviewError("PLANNING_CONTEXT_INVALID", "pending未指向当前输入。")
            active = self.store.row(
                conn,
                (
                    "SELECT id FROM contract_review_jobs WHERE "
                    "review_id=:id AND status IN ('queued','running')"
                ),
                id=key,
            )
            if active:
                continue
            try:
                self.service.base.capacity(conn)
            except ReviewError as error:
                if error.code == "QUEUE_FULL":
                    return  # Business input is durable; dispatch waits for queue capacity.
                raise
            attempt = self.store.row(
                conn,
                (
                    "SELECT coalesce(max(attempt_no),0)+1 AS n FROM "
                    "contract_review_jobs WHERE review_id=:id"
                ),
                id=key,
            )["n"]
            job_id = identity("job")
            self.service.enqueue(conn, key, planning["current_input_id"], job_id, attempt)
            self.store.execute(
                conn,
                (
                    "UPDATE contract_reviews SET active_job_id=:job,"
                    "status='queued',version=version+1 WHERE id=:id"
                ),
                job=job_id,
                id=key,
            )
            self.store.execute(
                conn,
                (
                    "UPDATE planning_requests SET "
                    "pending_input_id=NULL,phase='investigating',"
                    "reason='' WHERE review_id=:id"
                ),
                id=key,
            )
            self.store.event(
                conn,
                key,
                planning["current_input_id"],
                job_id,
                "planning_pending_queued",
                {"job_id": job_id},
            )

    def stop_job_in_tx(self, conn, review, reason):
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
        if job and job["status"] in ("queued", "running"):
            self.store.execute(
                conn,
                (
                    "UPDATE contract_review_jobs SET "
                    "status='interrupted',error_code=:reason,"
                    "finished_at=:at WHERE id=:id"
                ),
                id=job["id"],
                reason=reason,
                at=now(),
            )
            self.store.event(
                conn,
                review["id"],
                job["input_id"],
                job["id"],
                "planning_business_stopped",
                {"reason": reason},
            )

    def seed(self, cp, old, *, restart=False):
        state = s2_state(cp["id"])
        for field in (
            "questions",
            "answers",
            "todos",
            "conclusions",
            "delivery_items",
            "inheritance",
        ):
            state[field] = deepcopy(old[field])
        if not restart:
            state["observations"] = deepcopy(old["observations"])
        else:
            for todo in state["todos"].values():
                if todo["status"] != "cancelled":
                    todo["status"] = "pending"
        if old.get("conflict_proposals") or old.get("historical_conflict_proposals"):
            history = deepcopy(old.get("historical_conflict_proposals", []))
            history.extend(
                {**item, "applicability": "historical"}
                for item in old.get("conflict_proposals", {}).values()
            )
            if len(history) > 100:
                raise ReviewError(
                    "CHECKPOINT_CAPACITY_EXCEEDED", "冲突历史超限，未丢弃来源责任。", 503
                )
            state["historical_conflict_proposals"] = history
        for group, prefix in (
            ("conclusions", "conclusion"),
            ("delivery_items", "work_item"),
            ("questions", "question"),
            ("todos", "todo"),
        ):
            for key, value in old[group].items():
                item_id = prefix + ":" + key
                state["inheritance"].setdefault(
                    item_id,
                    {
                        "item_id": item_id,
                        "origin_input_id": cp["input_id"],
                        "kind": prefix,
                        "source_id": key,
                        "outcome": "pending",
                        "reason": "新输入需复核。",
                    },
                )
        for item in state["inheritance"].values():
            if item["outcome"] != "cancelled":
                item["previous_outcome"] = item["outcome"]
                item["outcome"] = "pending"
                item["reason"] = "新输入需整体复核；之前去向保留在历史检查点。"
        if len(state["inheritance"]) > 300:
            raise ReviewError("CHECKPOINT_CAPACITY_EXCEEDED", "继承责任超限，未丢弃未决项。", 503)
        return state

    def new_input_in_tx(
        self,
        conn,
        planning,
        review,
        state,
        frozen,
        *,
        reason,
        request=None,
        restart=False,
        answers=(),
        task_activities=None,
    ):
        cp, old = self.service.checkpoint(conn, review["id"])
        input_id = identity("pir")
        number = self.store.row(
            conn,
            ("SELECT max(revision_no)+1 AS n FROM contract_review_inputs WHERE review_id=:id"),
            id=review["id"],
        )["n"]
        changed = deepcopy(frozen)
        changed.update(
            input_revision_id=input_id,
            predecessor_input_id=review["current_input_id"],
            change_reason=reason,
        )
        if request is not None:
            changed["request"] = request
            changed["request_revision"] = frozen.get("request_revision", 1) + 1
        if task_activities is not None:
            from specflow.planning.applicability import activity_confirmation

            changed["task_activities"] = task_activities.model_dump()
            changed["task_activity_confirmation"] = activity_confirmation(
                changed["task_activities"], "control_revise"
            )
        elif changed.get("task_activity_confirmation"):
            # Preserve the activity authority/provenance, never input-scoped supplements.
            changed["task_activity_confirmation"] = {
                **changed["task_activity_confirmation"],
                "inherited_from_input_id": review["current_input_id"],
            }
        if restart:
            changed.update(
                restart_id=identity("restart"), restart_of_input_id=review["current_input_id"]
            )
        else:
            changed.pop("restart_id", None)
            changed.pop("restart_of_input_id", None)
        changed["answer_ids"] = [item["answer_id"] for item in state["answers"].values()]
        changed.pop("input_hash", None)
        changed["input_hash"] = digest(changed)
        self.service.base.save_input(conn, review["id"], changed, number)
        for answer in answers:
            body = canonical(
                {"text": answer["text"], "question_revision": answer["question_revision"]}
            )
            self.store.reserve_records(conn, len(body.encode()))
            self.store.execute(
                conn,
                (
                    "INSERT INTO planning_answers (id,review_id,"
                    "question_id,question_revision,input_id,body,"
                    "supersedes_id,created_at) VALUES (:id,:review,"
                    ":question,:revision,:input,:body,:supersedes,"
                    ":at)"
                ),
                id=answer["answer_id"],
                review=review["id"],
                question=answer["question_id"],
                revision=answer["question_revision"],
                input=input_id,
                body=body,
                supersedes=answer.get("supersedes_answer_id"),
                at=now(),
            )
        self.service.append_checkpoint(
            conn, {"review_id": review["id"], "input_id": input_id, "job_id": None}, 0, state
        )
        self.store.execute(
            conn,
            (
                "UPDATE contract_reviews SET "
                "current_input_id=:input,status=:status,"
                "version=version+1,updated_at=:at WHERE id=:id"
            ),
            id=review["id"],
            input=input_id,
            at=now(),
            status="paused" if planning["paused"] else "queued",
        )
        self.store.execute(
            conn,
            (
                "UPDATE planning_requests SET "
                "current_plan_id=NULL,pending_input_id=:input,"
                "control_version=control_version+1,phase=:phase,"
                "reason=:reason WHERE review_id=:id"
            ),
            id=review["id"],
            input=input_id,
            phase="paused" if planning["paused"] else "investigating",
            reason=reason,
        )
        self.stop_job_in_tx(conn, review, "SUPERSEDED")
        changed_event = self.store.event(
            conn,
            review["id"],
            input_id,
            None,
            "planning_input_changed",
            {
                "previous_input_id": review["current_input_id"],
                "reason": reason,
                "restart_id": changed.get("restart_id"),
                "checkpoint_parent": cp["id"],
                "source_kind": "user_correction"
                if request is not None or answers
                else "control_or_source_refresh",
            },
        )
        if (request is not None or answers) and changed["execution_profile"].get(
            "governance_version"
        ):
            self.service.experiences.automatic_in_tx(
                conn,
                review["id"],
                {"kind": "user_correction", "receipt_id": changed_event["event_id"]},
                trigger=changed_event["event_id"],
            )
        self.promote_in_tx(conn, review["id"])
        response = self.continuation(conn, review["id"])
        if restart:
            response.update(
                restart_id=changed["restart_id"],
                restart_of_input_id=review["current_input_id"],
                reason=reason,
            )
        return response

    def continuation(self, conn, review_id):
        planning = self.service.require(conn, review_id)
        review = self.service.base.require_review(conn, review_id)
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
        current_job = (
            job
            and job["input_id"] == review["current_input_id"]
            and job["status"] in ("queued", "running")
        )
        return {
            "planning_id": review_id,
            "input_id": review["current_input_id"],
            "control_version": planning["control_version"],
            "phase": planning["phase"],
            "continuation": "none"
            if planning["phase"] == "cancelled"
            else "queued"
            if current_job
            else "pending",
            "job_id": job["id"] if current_job else None,
            "reason": planning["reason"],
        }

    def revise(self, review_id, body, key):
        with self.store.transaction() as conn:
            planning, review, identity_parts, prior = self.command(
                conn, review_id, body, key, "revise"
            )
            if prior:
                return prior
            cp, state = self.service.checkpoint(conn, review_id)
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=review["current_input_id"],
                )["body"]
            )
            response = self.new_input_in_tx(
                conn,
                planning,
                review,
                self.seed(cp, state),
                frozen,
                reason=body.reason,
                request=body.request,
                task_activities=body.task_activities,
            )
            return self.remember(conn, identity_parts, response)

    def answer(self, review_id, body, key):
        with self.store.transaction() as conn:
            planning, review, identity_parts, prior = self.command(
                conn, review_id, body, key, "answers"
            )
            if prior:
                return prior
            cp, state = self.service.checkpoint(conn, review_id)
            seed, answers = self.seed(cp, state), []
            seen = set()
            for supplied in body.answers:
                question = state["questions"].get(supplied.question_id)
                previous = state["answers"].get(supplied.question_id)
                if (
                    supplied.question_id in seen
                    or question is None
                    or question["status"] != "open"
                    or question["revision"] != supplied.question_revision
                    or previous
                    and previous["question_revision"] == supplied.question_revision
                    and supplied.supersedes_answer_id != previous["answer_id"]
                    or supplied.supersedes_answer_id
                    and (previous is None or previous["answer_id"] != supplied.supersedes_answer_id)
                ):
                    raise ReviewError(
                        "QUESTION_VERSION_CONFLICT",
                        "问题版本、状态或答案替代关系已变化。",
                        submitted=body.model_dump(),
                        current_input_id=review["current_input_id"],
                    )
                seen.add(supplied.question_id)
                answer = {**supplied.model_dump(), "answer_id": identity("answer")}
                answers.append(answer)
                seed["answers"][supplied.question_id] = answer
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=review["current_input_id"],
                )["body"]
            )
            response = self.new_input_in_tx(
                conn, planning, review, seed, frozen, reason="partial_answers", answers=answers
            )
            return self.remember(conn, identity_parts, response)

    def verify_checkpoint(self, conn, cp, state):
        if state.get("schema_version") != "planning-checkpoint.s2.v1":
            raise ReviewError("PLANNING_CONTEXT_INVALID", "不兼容检查点，不能静默重来。")
        source_input = self.store.row(
            conn,
            (
                "SELECT i.body,r.project_id FROM "
                "contract_review_inputs i JOIN contract_reviews "
                "r ON r.id=i.review_id WHERE i.id=:id"
            ),
            id=cp["input_id"],
        )
        if source_input is None:
            raise ReviewError("CHECKPOINT_REFERENCE_MISSING", "检查点输入缺失。")
        for document in json.loads(source_input["body"]).get("source_bundle", []):
            self.service.documents.require(conn, source_input["project_id"], document)
        for observation in state["observations"]:
            for reference in observation["result"].get("evidence", []):
                if (
                    reference.get("source_kind") != "local_document"
                    and self.store.row(
                        conn,
                        "SELECT id FROM contract_review_source_blobs WHERE id=:id",
                        id=reference["source_id"],
                    )
                    is None
                ):
                    raise ReviewError("CHECKPOINT_REFERENCE_MISSING", "检查点所需正文缺失。")

    def control(self, review_id, operation, body, key):
        with self.store.transaction() as conn:
            planning, review, identity_parts, prior = self.command(
                conn, review_id, body, key, operation
            )
            if prior:
                return prior
            cp, state = self.service.checkpoint(conn, review_id)
            if operation == "restart":
                frozen = json.loads(
                    self.store.row(
                        conn,
                        "SELECT body FROM contract_review_inputs WHERE id=:id",
                        id=review["current_input_id"],
                    )["body"]
                )
                response = self.new_input_in_tx(
                    conn,
                    planning,
                    review,
                    self.seed(cp, state, restart=True),
                    frozen,
                    reason=body.reason,
                    restart=True,
                )
                return self.remember(conn, identity_parts, response)
            if operation == "resume":
                self.verify_checkpoint(conn, cp, state)
                purpose_job = self.store.row(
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
                if json.loads(purpose_job["body"]).get(
                    "purpose"
                ) == "memory_extraction" and purpose_job["status"] in ("failed", "interrupted"):
                    self.service.experiences.resume_in_tx(conn, review, planning, purpose_job)
                    return self.remember(conn, identity_parts, self.continuation(conn, review_id))
                if self.service.rules.outdated(conn, review_id):
                    frozen = json.loads(
                        self.store.row(
                            conn,
                            "SELECT body FROM contract_review_inputs WHERE id=:id",
                            id=review["current_input_id"],
                        )["body"]
                    )
                    for document in frozen.get("source_bundle", []):
                        self.service.documents.require(conn, review["project_id"], document)
                    frozen["rules_basis"] = self.service.rules.freeze(
                        conn, review["project_id"], frozen["commit_sha"]
                    )
                    frozen["rules_version"] = "project-rules:" + str(
                        frozen["rules_basis"]["ruleset_version"]
                    )
                    # Explicit continue releases paused dispatch and creates a new input.
                    planning = {**dict(planning), "paused": 0}
                    self.store.execute(
                        conn,
                        "UPDATE planning_requests SET paused=0 WHERE review_id=:id",
                        id=review_id,
                    )
                    response = self.new_input_in_tx(
                        conn,
                        planning,
                        review,
                        self.seed(cp, state),
                        frozen,
                        reason="formal_rules_changed",
                    )
                    return self.remember(conn, identity_parts, response)
                if planning["phase"] not in ("paused", "waiting_user", "blocked_runtime", "failed"):
                    raise ReviewError("PLANNING_NOT_RESUMABLE", "已交付方案需明确修订或restart。")
                unknown = self.store.row(
                    conn,
                    (
                        "SELECT c.id FROM contract_review_calls c JOIN "
                        "contract_review_jobs j ON j.id=c.job_id WHERE "
                        "j.review_id=:review AND j.input_id=:input AND "
                        "c.status='UNKNOWN' LIMIT 1"
                    ),
                    review=review_id,
                    input=review["current_input_id"],
                )
                if unknown:
                    raise ReviewError(
                        "CALL_RESULT_UNKNOWN", "同输入存在UNKNOWN；resume不能替代未知调用。"
                    )
                self.store.execute(
                    conn,
                    (
                        "UPDATE planning_requests SET paused=0,"
                        "pending_input_id=:input,phase='investigating',"
                        "reason=:reason,"
                        "control_version=control_version+1 WHERE "
                        "review_id=:id"
                    ),
                    id=review_id,
                    input=review["current_input_id"],
                    reason=body.reason,
                )
                self.promote_in_tx(conn, review_id)
            else:
                phase = "paused" if operation == "pause" else "cancelled"
                self.stop_job_in_tx(conn, review, operation.upper())
                self.store.execute(
                    conn,
                    (
                        "UPDATE planning_requests SET phase=:phase,"
                        "paused=:paused,reason=:reason,"
                        "pending_input_id=CASE WHEN :phase='cancelled' "
                        "THEN NULL ELSE pending_input_id END,"
                        "current_plan_id=CASE WHEN :phase='cancelled' "
                        "THEN NULL ELSE current_plan_id END,"
                        "control_version=control_version+1 WHERE "
                        "review_id=:id"
                    ),
                    id=review_id,
                    phase=phase,
                    paused=int(operation == "pause"),
                    reason=body.reason,
                )
                self.store.execute(
                    conn,
                    ("UPDATE contract_reviews SET status=:phase,version=version+1 WHERE id=:id"),
                    id=review_id,
                    phase=phase,
                )
            response = self.continuation(conn, review_id)
            self.store.event(
                conn,
                review_id,
                review["current_input_id"],
                response["job_id"],
                "planning_" + operation,
                {"reason": body.reason, **response},
            )
            return self.remember(conn, identity_parts, response)
