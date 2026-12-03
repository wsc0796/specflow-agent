"""S1 intake and same-input resume; one shared queue, budget, and idempotency ledger."""

import json

from sqlalchemy import text

from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.planning.protocol import registered_profile
from specflow.planning.sources import PlanningSources


class ToolPreflightError(ReviewError):
    """A known, side-effect-free tool prerequisite/argument mistake only."""


def initial_state():
    return {
        "schema_version": "planning-checkpoint.s1.v1",
        "observations": [],
        "pending_tool": None,
        "candidate_id": None,
        "review_id": None,
        "revisions": 0,
        "candidate_count": 0,
        "review_count": 0,
    }


class PlanningService:
    def __init__(self, base, profiles=None, *, read_only=False, embedding_directory=None):
        self.base, self.store = base, base.store
        self.profiles = {}
        self.read_only = read_only or not profiles
        for key, raw in (profiles or {}).items():
            profile = registered_profile(raw)
            if base.runtime_assets.assets:
                profile = registered_profile(base.runtime_assets.profile(profile))
            if profile["profile_id"] != key:
                raise RuntimeError("Planning profile registration identity mismatch")
            self.profiles[key] = profile
        self.sources = PlanningSources(base.snapshot_reader.validate_path, self.store)
        from specflow.planning.inputs import InputService
        from specflow.planning.questions import QuestionService

        self.inputs = InputService(self)
        self.questions = QuestionService(self)
        from specflow.planning.documents import Documents
        from specflow.planning.rules import Rules

        self.documents, self.rules = Documents(self), Rules(self)
        self.embedding_directory = embedding_directory
        from specflow.planning.knowledge import Knowledge
        from specflow.planning.retrieval import Retrieval

        self.knowledge, self.retrieval = Knowledge(self), Retrieval(self)
        from specflow.planning.applicability import ApplicabilityService

        self.applicability = ApplicabilityService(self)
        from specflow.planning.governance import GovernanceService

        self.governance = GovernanceService(self)
        from specflow.planning.summaries import Summaries

        self.summaries = Summaries(self)
        from specflow.planning.experiences import Experiences

        self.experiences = Experiences(self)

    def tool_availability(self, review_id):
        """Describe actual current-input prerequisites without initializing an encoder/index."""
        with self.store.read() as conn:
            review, frozen = self.retrieval.context(conn, review_id)
            index = self.store.row(
                conn,
                ("SELECT status,body FROM planning_retrieval_indexes WHERE input_id=:id"),
                id=review["current_input_id"],
            )
            index_status = self.retrieval.status(conn, review, frozen, index)
        encoder = self.embedding_directory is not None or self.retrieval._encoder is not None
        ready = index_status == "ready"
        return {
            "encoder_configured": encoder,
            "index_status": index_status,
            "index_ready": ready,
            "available_tools": ["list_tree", "search", "read_file", "directory"]
            + (["read_document"] if frozen["source_bundle"] else [])
            + (["build_index"] if encoder else [])
            + (["retrieve"] if ready else []),
            "build_index": {
                "available": encoder,
                "reason": "explicit_local_encoder_configured"
                if encoder
                else "local_encoder_not_configured; no automatic download or setup",
            },
            "retrieve": {
                "available": ready,
                "reason": "current_input_index_ready"
                if ready
                else "current_input_index_not_ready; explicit build_index required",
                "modes": (["literal", "keyword"] + (["hybrid"] if encoder else []))
                if ready
                else [],
            },
            "activation": (
                "Runtime must explicitly configure a local encoder; build_index must be explicit "
                "before retrieve. Schema membership does not imply tool readiness."
            ),
        }

    def execute_tool(self, context, catalog, arguments):
        frozen = context["frozen"]
        if frozen["execution_profile"]["engine_version"] != "planning-engine.s3":
            return self.sources.execute(catalog, arguments)
        with self.store.read() as conn:
            self.rules.fence(conn, context["review_id"], frozen)
            if (
                self.base.require_review(conn, context["review_id"])["current_input_id"]
                != context["input_id"]
            ):
                raise ReviewError("STALE_EXECUTION", "资料输入已变化。")
            if arguments["tool"] == "read_document":
                reference = next(
                    (
                        item
                        for item in frozen["source_bundle"]
                        if item["document_key"] == arguments["document_key"]
                    ),
                    None,
                )
                if reference is None:
                    raise ReviewError("SOURCE_OUT_OF_SCOPE", "文档不在当前显式授权输入。", 403)
                return self.documents.read(
                    conn,
                    context["project_id"],
                    reference,
                    arguments["start_line"],
                    arguments["end_line"],
                )
        if arguments["tool"] == "build_index":
            return {
                "tool": "build_index",
                "index": self.retrieval.build(context["review_id"]),
                "evidence": [],
            }
        if arguments["tool"] == "retrieve":
            return self.retrieval.search(context["review_id"], arguments)
        if arguments["tool"] == "directory":
            if arguments["level"] == "L2":
                path = arguments["path_prefix"]
                with self.store.read() as conn:
                    memory = next(
                        (
                            entry
                            for entry in self.knowledge.available(
                                conn, {"project_id": context["project_id"]}, frozen
                            )
                            if (entry.get("logical_path") or "memory/" + entry["id"]) == path
                        ),
                        None,
                    )
                if memory:
                    return {
                        "tool": "directory",
                        "level": "L2",
                        "candidate": memory,
                        "source_refs": memory["source_refs"],
                        "evidence": [],
                        "usage": "logical_path_is_not_a_file; explicitly_read_current_source_refs",
                    }
                document = next(
                    (item for item in frozen["source_bundle"] if item["document_key"] == path), None
                )
                return self.execute_tool(
                    context,
                    catalog,
                    {
                        "tool": "read_document",
                        "document_key": path,
                        "start_line": 1,
                        "end_line": 200,
                    }
                    if document
                    else {"tool": "read_file", "path": path, "start_line": 1, "end_line": 200},
                )
            return self.retrieval.directory(context["review_id"], arguments)
        result = self.sources.execute(catalog, arguments)
        if arguments["tool"] == "search":
            document_evidence = []
            with self.store.read() as conn:
                for document in frozen["source_bundle"]:
                    if arguments["path_contains"] not in document["document_key"]:
                        continue
                    raw = self.documents.require(conn, context["project_id"], document)["raw_bytes"]
                    for number, line in enumerate(raw.decode("utf-8").splitlines(keepends=True), 1):
                        if arguments["query"] in line and len(document_evidence) < 20:
                            document_evidence.extend(
                                self.documents.read(
                                    conn, context["project_id"], document, number, number
                                )["evidence"]
                            )
            result["document_matches"] = document_evidence
            result["document_coverage"] = [item["document_key"] for item in frozen["source_bundle"]]
        return result

    def preflight_tool_in_tx(self, conn, context, arguments):
        """Reject known mistakes before a durable tool intent or budget charge exists."""
        frozen = context["frozen"]
        if frozen["execution_profile"]["engine_version"] != "planning-engine.s3":
            return
        review, current = self.retrieval.context(conn, context["review_id"])
        if review["current_input_id"] != context["input_id"] or current != frozen:
            raise ReviewError("STALE_EXECUTION", "工具接受依据已变化。")
        tool = arguments["tool"]
        if tool in ("retrieve", "build_index"):
            index = self.store.row(
                conn,
                ("SELECT status,body FROM planning_retrieval_indexes WHERE input_id=:id"),
                id=context["input_id"],
            )
            ready = self.retrieval.status(conn, review, frozen, index) == "ready"
            encoder = self.embedding_directory is not None or self.retrieval._encoder is not None
            if tool == "retrieve" and not ready or tool == "build_index" and not encoder:
                raise ToolPreflightError(
                    "TOOL_NOT_READY",
                    "当前输入索引未就绪。" if tool == "retrieve" else "未显式配置本地编码器。",
                    422,
                    field="arguments.tool",
                    tool=tool,
                    alternatives=["list_tree", "search", "read_file", "directory/L0 or L1"],
                    guidance="使用当前可用只读工具调查；不要安装、下载或伪造检索结果。",
                )
        if tool == "directory" and arguments["level"] == "L2":
            path = arguments["path_prefix"]
            if any(item["document_key"] == path for item in frozen["source_bundle"]) or any(
                (item.get("logical_path") or "memory/" + item["id"]) == path
                for item in self.knowledge.available(conn, review, frozen)
            ):
                return
            catalog = json.loads(
                self.store.row(
                    conn,
                    "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                    id=frozen["snapshot_id"],
                )["manifest"]
            )
            paths = {item["path"] for item in catalog["files"]}
            if path in paths:
                return
            if path and any(item.startswith(path + "/") for item in paths):
                raise ToolPreflightError(
                    "TOOL_ARGUMENT_INVALID",
                    "L2需要精确文件，当前path_prefix是固定授权目录。",
                    422,
                    field="arguments.path_prefix",
                    tool=tool,
                    alternatives=["directory/L1", "list_tree", "read_file"],
                    guidance="先用L1列出目录，再读取返回的精确文件路径与短行段。",
                )
            raise ReviewError("SOURCE_OUT_OF_SCOPE", "L2路径不在当前授权来源。", 403)

    def refresh(self, review_id, body, key):
        if self.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "只读构建不能刷新资料。")
        with self.store.read() as conn:
            review = self.base.require_review(conn, review_id)
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=review["current_input_id"],
                )["body"]
            )
            if frozen["execution_profile"]["engine_version"] != "planning-engine.s3":
                raise ReviewError(
                    "PLANNING_OPERATION_UNSUPPORTED", "显式资料刷新需要S3 profile。", 422
                )
            prior = self.base.replay(
                conn,
                "planning:refresh:" + review_id,
                self.base.key_hash(key),
                digest(body.model_dump()),
            )
            if prior:
                return prior
            repository = self.store.row(
                conn, "SELECT repository_path FROM projects WHERE id=:id", id=review["project_id"]
            )["repository_path"]
        catalog = self.sources.prepare(repository, body.source)
        documents = self.documents.prepare(review["project_id"], body.documents)
        with self.store.transaction() as conn:
            planning, review, identity_parts, prior = self.inputs.command(
                conn, review_id, body, key, "refresh"
            )
            if prior:
                return prior
            cp, state = self.checkpoint(conn, review_id)
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=review["current_input_id"],
                )["body"]
            )
            self.store.reserve_records(conn, len(canonical(catalog).encode()))
            self.store.execute(
                conn,
                (
                    "INSERT INTO contract_review_snapshots (id,"
                    "project_id,commit_sha,manifest,byte_count) "
                    "VALUES (:id,:project,:commit,:body,0)"
                ),
                id=catalog["snapshot_id"],
                project=review["project_id"],
                commit=catalog["commit_sha"],
                body=canonical(catalog),
            )
            frozen.update(
                snapshot_id=catalog["snapshot_id"],
                commit_sha=catalog["commit_sha"],
                catalog_hash=digest(catalog),
                source_bundle=self.documents.save_in_tx(conn, documents),
                rules_basis=self.rules.freeze(conn, review["project_id"], catalog["commit_sha"]),
            )
            frozen["rules_version"] = "project-rules:" + str(
                frozen["rules_basis"]["ruleset_version"]
            )
            response = self.inputs.new_input_in_tx(
                conn,
                planning,
                review,
                self.inputs.seed(cp, state, restart=True),
                frozen,
                reason=body.reason,
            )
            return self.inputs.remember(conn, identity_parts, response)

    def require(self, conn, review_id):
        row = self.store.row(
            conn, "SELECT * FROM planning_requests WHERE review_id=:id", id=review_id
        )
        if row is None:
            raise ReviewError("PLANNING_NOT_FOUND", "规划需求不存在。", 404)
        return row

    def checkpoint(self, conn, review_id):
        planning = self.require(conn, review_id)
        row = self.store.row(
            conn,
            "SELECT * FROM planning_checkpoints WHERE id=:id",
            id=planning["current_checkpoint_id"],
        )
        return row, json.loads(row["body"])

    def append_checkpoint(self, conn, context, sequence, state):
        checkpoint_id = identity("pcp")
        body = canonical(state)
        self.store.reserve_records(conn, len(body.encode()), context["job_id"])
        self.store.execute(
            conn,
            (
                "INSERT INTO planning_checkpoints (id,review_id,"
                "input_id,sequence,body,created_at) VALUES (:id,"
                ":review,:input,:sequence,:body,:at)"
            ),
            id=checkpoint_id,
            review=context["review_id"],
            input=context["input_id"],
            sequence=sequence,
            body=body,
            at=now(),
        )
        self.store.execute(
            conn,
            (
                "UPDATE planning_requests SET "
                "current_checkpoint_id=:checkpoint WHERE "
                "review_id=:review"
            ),
            checkpoint=checkpoint_id,
            review=context["review_id"],
        )
        return checkpoint_id

    def create(self, request, key):
        if self.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "当前构建仅提供规划历史读取。", 409)
        payload = request.identity_payload()
        payload_hash, key_hash = digest(payload), self.base.key_hash(key)
        scope = "planning:create:" + request.project_id
        with self.store.read() as conn:
            prior = self.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            project = self.store.row(
                conn, "SELECT repository_path FROM projects WHERE id=:id", id=request.project_id
            )
            if project is None:
                raise ReviewError("PROJECT_NOT_FOUND", "项目不存在。", 404)
            repository = project["repository_path"]
        profile = self.profiles.get(request.execution_profile_id)
        if profile is None:
            raise ReviewError("PLANNING_PROFILE_UNAVAILABLE", "未配置相应离线规划 profile。")
        catalog = self.sources.prepare(repository, request.source)
        s3 = profile["engine_version"] == "planning-engine.s3"
        if request.documents and not s3:
            raise ReviewError("PLANNING_OPERATION_UNSUPPORTED", "知识文档需要显式S3 profile。", 422)
        documents = self.documents.prepare(request.project_id, request.documents) if s3 else []
        review_id, input_id, job_id = identity("planreq"), identity("pir"), identity("job")
        frozen = {
            "work_kind": "planning",
            "protocol_version": profile["protocol_version"],
            "input_revision_id": input_id,
            "snapshot_id": catalog["snapshot_id"],
            "request": request.request,
            "execution_profile": profile,
            "commit_sha": catalog["commit_sha"],
            "profile_hash": digest(profile),
            "catalog_hash": digest(catalog),
            "rules_version": "planning-config-rules.s1.v1",
        }
        if request.task_activities is not None:
            from specflow.planning.applicability import activity_confirmation

            frozen["task_activities"] = request.task_activities.model_dump()
            frozen["task_activity_confirmation"] = activity_confirmation(
                frozen["task_activities"], "control_create"
            )
        if profile["protocol_version"] == "planning.s2.v1":
            frozen.update(request_revision=1, answer_ids=[])
        self.base.runtime_assets.freeze(frozen)
        frozen["input_hash"] = digest(frozen)
        grant = {"model_calls": 36, "tool_actions": 60, "execution_seconds": 900}
        if profile["execution_mode"] == "live":
            grant = {
                "model_calls": profile["model_call_limit"],
                "tool_actions": profile["tool_action_limit"],
                "execution_seconds": profile["attempt_seconds"],
            }
        response = {
            "planning_id": review_id,
            "input_id": input_id,
            "job_id": job_id,
            "status": "queued",
            "accepted": True,
            "work_kind": "planning",
        }
        if profile["protocol_version"] == "planning.s2.v1":
            response.update(control_version=1, phase="investigating", continuation="queued")
        with self.store.transaction() as conn:
            prior = self.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            self.base.capacity(conn)
            project = self.store.row(
                conn, "SELECT repository_path FROM projects WHERE id=:id", id=request.project_id
            )
            if project is None or project["repository_path"] != repository:
                raise ReviewError("PROJECT_SOURCE_CHANGED", "项目来源已变化。")
            self.sources.validate_path(repository)
            self.store.execute(
                conn,
                (
                    "INSERT INTO contract_reviews (id,project_id,"
                    "status,version,current_input_id,active_job_id,"
                    "created_at,updated_at) VALUES (:id,:project,"
                    "'queued',1,:input,:job,:at,:at)"
                ),
                id=review_id,
                project=request.project_id,
                input=input_id,
                job=job_id,
                at=now(),
            )
            self.store.reserve_records(conn, len(canonical(catalog).encode()))
            self.store.execute(
                conn,
                (
                    "INSERT INTO contract_review_snapshots (id,"
                    "project_id,commit_sha,manifest,byte_count) "
                    "VALUES (:id,:project,:commit,:manifest,0)"
                ),
                id=catalog["snapshot_id"],
                project=request.project_id,
                commit=catalog["commit_sha"],
                manifest=canonical(catalog),
            )
            if s3:
                frozen["source_bundle"] = self.documents.save_in_tx(conn, documents)
                frozen["rules_basis"] = self.rules.freeze(
                    conn, request.project_id, catalog["commit_sha"]
                )
                frozen["rules_version"] = "project-rules:" + str(
                    frozen["rules_basis"]["ruleset_version"]
                )
                frozen.pop("input_hash", None)
                frozen["input_hash"] = digest(frozen)
            self.base.save_input(conn, review_id, frozen, 1)
            self.enqueue(conn, review_id, input_id, job_id, 1)
            self.store.execute(
                conn,
                (
                    "INSERT INTO contract_review_budget_accounts "
                    "(review_id,body,version) VALUES (:id,:body,1)"
                ),
                id=review_id,
                body=canonical(
                    {
                        "grant": grant,
                        "model_calls": 0,
                        "tool_actions": 0,
                        "execution_seconds_charged": 0,
                        "execution_seconds_reserved": 0,
                        "input_tokens": None,
                        "output_tokens": None,
                        "usage_status": "unknown",
                    }
                ),
            )
            checkpoint_id = identity("pcp")
            from specflow.planning.questions import s2_state

            state = (
                s2_state() if profile["protocol_version"] == "planning.s2.v1" else initial_state()
            )
            self.store.reserve_records(conn, len(canonical(state).encode()))
            self.store.execute(
                conn,
                (
                    "INSERT INTO planning_checkpoints (id,review_id,"
                    "input_id,sequence,body,created_at) VALUES (:id,"
                    ":review,:input,0,:body,:at)"
                ),
                id=checkpoint_id,
                review=review_id,
                input=input_id,
                body=canonical(state),
                at=now(),
            )
            self.store.execute(
                conn,
                (
                    "INSERT INTO planning_requests (review_id,"
                    "protocol_version,current_checkpoint_id,"
                    "current_plan_id) VALUES (:id,:protocol,"
                    ":checkpoint,NULL)"
                ),
                id=review_id,
                protocol=profile["protocol_version"],
                checkpoint=checkpoint_id,
            )
            self.store.event(conn, review_id, input_id, job_id, "planning_created", response)
            return self.base.remember(conn, scope, key_hash, payload_hash, 202, response)

    def preflight_create(self, request, key):
        if self.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "当前构建拒绝业务写入。")
        with self.store.read() as conn:
            if (
                self.store.row(conn, "SELECT id FROM projects WHERE id=:id", id=request.project_id)
                is None
            ):
                raise ReviewError("PROJECT_NOT_FOUND", "项目不存在。", 404)
            return self.base.replay(
                conn,
                "planning:create:" + request.project_id,
                self.base.key_hash(key),
                digest(request.identity_payload()),
            )

    def enqueue(
        self, conn, review_id, input_id, job_id, attempt, *, purpose="analysis", intent_id=None
    ):
        frozen = json.loads(
            self.store.row(
                conn, "SELECT body FROM contract_review_inputs WHERE id=:id", id=input_id
            )["body"]
        )
        self.store.execute(
            conn,
            (
                "INSERT INTO contract_review_jobs (id,review_id,"
                "input_id,attempt_no,status,body,created_at) "
                "VALUES (:id,:review,:input,:attempt,'queued',"
                ":body,:at)"
            ),
            id=job_id,
            review=review_id,
            input=input_id,
            attempt=attempt,
            at=now(),
            body=canonical(
                {
                    "work_kind": "planning",
                    "execution_mode": frozen["execution_profile"]["execution_mode"],
                    "resume": attempt > 1,
                    **(
                        {"purpose": purpose, "intent_id": intent_id}
                        if purpose != "analysis"
                        else {}
                    ),
                }
            ),
        )

    def resume(self, review_id, key):
        if self.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "当前构建仅提供规划历史读取。")
        key_hash, scope = self.base.key_hash(key), "planning:resume:" + review_id
        with self.store.transaction() as conn:
            self.require(conn, review_id)
            prior = self.base.replay(conn, scope, key_hash, digest(review_id))
            if prior:
                return prior
            review = self.base.require_review(conn, review_id)
            if review["status"] != "failed":
                raise ReviewError("PLANNING_NOT_RESUMABLE", "只允许失败或中断的同输入接续。")
            self.base.capacity(conn)
            prior_job = self.store.row(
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
            if prior_job["status"] not in ("failed", "interrupted"):
                raise ReviewError("PLANNING_NOT_RESUMABLE", "当前作业尚未结束。")
            job_id = identity("job")
            self.enqueue(
                conn, review_id, review["current_input_id"], job_id, prior_job["attempt_no"] + 1
            )
            self.store.execute(
                conn,
                (
                    "UPDATE contract_reviews SET active_job_id=:job,"
                    "status='queued',version=version+1 WHERE id=:id"
                ),
                id=review_id,
                job=job_id,
            )
            response = {
                "planning_id": review_id,
                "input_id": review["current_input_id"],
                "job_id": job_id,
                "status": "queued",
            }
            self.store.event(
                conn, review_id, review["current_input_id"], job_id, "planning_resumed", response
            )
            return self.base.remember(conn, scope, key_hash, digest(review_id), 202, response)

    def get(self, review_id):
        with self.store.read() as conn:
            planning = self.require(conn, review_id)
            review = self.base.require_review(conn, review_id)
            cp, state = self.checkpoint(conn, review_id)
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
            account = self.store.row(
                conn,
                ("SELECT body FROM contract_review_budget_accounts WHERE review_id=:id"),
                id=review_id,
            )
            result = {
                "planning_id": review_id,
                "project_id": review["project_id"],
                "input_id": review["current_input_id"],
                "job_id": job["id"],
                "status": review["status"],
                "error_code": job["error_code"],
                "checkpoint_id": cp["id"],
                "checkpoint_sequence": cp["sequence"],
                "observation_count": len(state["observations"]),
                "current_plan_id": planning["current_plan_id"],
                "budget": json.loads(account["body"]),
            }
            outdated = self.rules.outdated(conn, review_id)
            frozen = json.loads(
                self.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=review["current_input_id"],
                )["body"]
            )
            s3 = frozen["execution_profile"]["engine_version"] == "planning-engine.s3"
            result.update(
                input_hash=frozen["input_hash"],
                task_activities=frozen.get("task_activities"),
                task_activity_confirmation=frozen.get("task_activity_confirmation"),
            )
            result["basis_outdated"] = outdated
            result["postprocessing"] = [
                {
                    "id": row["id"],
                    "status": row["status"],
                    "error_code": json.loads(row["body"]).get("error_code"),
                }
                for row in (
                    conn.execute(
                        text(
                            "SELECT id,status,body FROM "
                            "planning_postprocessing WHERE review_id=:p0 "
                            "ORDER BY id LIMIT 100"
                        ),
                        {"p0": review_id},
                    ).mappings()
                    if s3
                    else ()
                )
            ]
            index = (
                self.store.row(
                    conn,
                    ("SELECT status,body FROM planning_retrieval_indexes WHERE input_id=:id"),
                    id=review["current_input_id"],
                )
                if s3
                else None
            )
            result["retrieval_index"] = (
                {"status": index["status"], **json.loads(index["body"])}
                if index
                else {"status": "not_built"}
            )
            if index:
                frozen = json.loads(
                    self.store.row(
                        conn,
                        "SELECT body FROM contract_review_inputs WHERE id=:id",
                        id=review["current_input_id"],
                    )["body"]
                )
                result["retrieval_index"]["status"] = (
                    "stale" if outdated else self.retrieval.status(conn, review, frozen, index)
                )
            if outdated:
                result.update(current_plan_id=None, status="basis_outdated")
            if planning["protocol_version"] == "planning.s2.v1":
                from specflow.planning.questions import ready_todos, unresolved
                from specflow.planning.ui import planning_actions

                actions = planning_actions(self.store, conn, review, planning, frozen)
                if self.read_only:
                    actions = {
                        key: {"enabled": False, "reason": "PLANNING_READ_ONLY"} for key in actions
                    }

                result.update(
                    review_version=review["version"],
                    request=frozen["request"],
                    readmodel_version="planning-ui.v1",
                    allowed_actions=actions,
                    phase=planning["phase"],
                    reason=planning["reason"],
                    control_version=planning["control_version"],
                    pending_input_id=planning["pending_input_id"],
                    ready_todo_ids=ready_todos(state),
                    unresolved_question_ids=sorted(unresolved(state)),
                    inheritance=state["inheritance"],
                    conclusions=list(state["conclusions"].values()),
                    todos=list(state["todos"].values()),
                )
                if job["input_id"] != review["current_input_id"]:
                    result.update(job_id=None, error_code=None)
                if outdated:
                    result.update(
                        phase="basis_outdated", reason="formal_rules_changed", ready_todo_ids=[]
                    )
            if frozen["execution_profile"].get("governance_version") == "planning-governance.v1":
                result.update(
                    conflict_proposals=list(state.get("conflict_proposals", {}).values()),
                    historical_conflict_proposals=state.get("historical_conflict_proposals", []),
                    memory_uses=state.get("memory_use_refs", []),
                    source_receipts=self.experiences.receipts_in_tx(conn, review_id),
                    job_purpose=json.loads(job["body"]).get("purpose", "analysis"),
                    background_blocked_reason=job["error_code"]
                    if json.loads(job["body"]).get("purpose")
                    else None,
                )
                if json.loads(job["body"]).get("purpose"):
                    result["error_code"] = None
            return result

    def plan(self, review_id, plan_id=None):
        with self.store.read() as conn:
            planning = self.require(conn, review_id)
            if plan_id is None and self.rules.outdated(conn, review_id):
                raise ReviewError("BASIS_OUTDATED", "旧方案规则依据已过期；显式继续后整体复核。")
            row = self.store.row(
                conn,
                ("SELECT body FROM planning_plans WHERE id=:id AND review_id=:review"),
                id=plan_id or planning["current_plan_id"],
                review=review_id,
            )
            if row is None:
                raise ReviewError("PLAN_NOT_PUBLISHED", "尚无正式发布方案。", 404)
            return json.loads(row["body"])

    def on_job_failure(self, conn, job, code):
        if json.loads(job["body"]).get("purpose") == "memory_extraction":
            self.experiences.on_job_failure(conn, job, code)
            return
        frozen = json.loads(
            self.store.row(
                conn, "SELECT body FROM contract_review_inputs WHERE id=:id", id=job["input_id"]
            )["body"]
        )
        if frozen.get("protocol_version") != "planning.s2.v1":
            return
        self.store.execute(
            conn,
            (
                "UPDATE planning_requests SET "
                "phase='blocked_runtime',reason=:reason WHERE "
                "review_id=:id AND paused=0 AND "
                "phase!='cancelled' AND EXISTS (SELECT 1 FROM "
                "contract_reviews r WHERE r.id=:id AND "
                "r.current_input_id=:input AND "
                "r.active_job_id=:job)"
            ),
            id=job["review_id"],
            input=job["input_id"],
            job=job["id"],
            reason=code,
        )

    def events(self, review_id, after=0, limit=50):
        with self.store.read() as conn:
            self.require(conn, review_id)
            rows = list(
                conn.execute(
                    text(
                        "SELECT event_seq,body FROM "
                        "contract_review_events WHERE review_id=:p0 AND "
                        "event_seq>:p1 ORDER BY event_seq LIMIT :p2"
                    ),
                    {"p0": review_id, "p1": after, "p2": limit + 1},
                )
            )
            return {
                "items": [json.loads(row[1]) for row in rows[:limit]],
                "next_cursor": rows[limit - 1][0] if len(rows) > limit else None,
            }

    def event_detail(self, review_id, event_id):
        from specflow.contract_review.queries import event_view

        with self.store.read() as conn:
            self.require(conn, review_id)
            row = self.store.row(
                conn,
                ("SELECT * FROM contract_review_events WHERE id=:id AND review_id=:review"),
                id=event_id,
                review=review_id,
            )
            if row is None:
                raise ReviewError("RESOURCE_NOT_FOUND", "事件不属于本规划任务。", 404)
            metadata, payload = event_view(row)
            if not metadata["payload_available"]:
                raise ReviewError(
                    "EVENT_PAYLOAD_NOT_AVAILABLE",
                    "事件正文不能可靠重建。",
                    404,
                    missing_evidence=metadata["missing_evidence"],
                )
            return {**metadata, "payload": payload}
