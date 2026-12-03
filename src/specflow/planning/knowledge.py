"""Proposals commit with business state; candidate materialization is isolated and bounded."""

import json

from sqlalchemy import text

from specflow.business_sql import sql_for
from specflow.contract_review.common import ReviewError, canonical, digest, now


def originals(state):
    return {
        ref["evidence_id"]: ref
        for observation in state["observations"]
        if observation["result"].get("tool") in ("read_file", "read_document")
        for ref in observation["result"].get("evidence", [])
    }


class Knowledge:
    def __init__(self, service):
        self.service, self.store = service, service.store

    def retire(self, project_id, entry_id, command, key):
        if self.service.read_only:
            raise ReviewError("PLANNING_READ_ONLY", "当前构建拒绝候选维护。")
        scope = "planning:knowledge-retire:" + entry_id
        key_hash, payload_hash = self.service.base.key_hash(key), digest(command.model_dump())
        with self.store.transaction() as conn:
            self.service.base.decisions.require_project(conn, project_id)
            row = self.store.row(
                conn,
                ("SELECT * FROM project_knowledge_entries WHERE id=:id AND project_id=:project"),
                id=entry_id,
                project=project_id,
            )
            if row is None:
                raise ReviewError("RESOURCE_NOT_FOUND", "候选不属于本项目。", 404)
            prior = self.service.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            if row["revision"] != command.expected_revision or row["status"] != "candidate":
                raise ReviewError("KNOWLEDGE_REVISION_CONFLICT", "候选修订或状态已变化。")
            self.store.execute(
                conn,
                ("UPDATE project_knowledge_entries SET status='retired' WHERE id=:id"),
                id=entry_id,
            )
            self.store.event(
                conn,
                row["origin_request"],
                row["origin_input"],
                None,
                "knowledge_retired",
                {"entry_id": entry_id, "revision": row["revision"], "reason": command.reason},
            )
            return self.service.base.remember(
                conn,
                scope,
                key_hash,
                payload_hash,
                200,
                {
                    "entry_id": entry_id,
                    "status": "retired",
                    "revision": row["revision"],
                    "reason": command.reason,
                },
            )

    def propose_in_tx(self, conn, context, state, proposals):
        references = originals(state)
        for proposal in proposals:
            if not set(proposal["evidence_refs"]) <= set(references):
                raise ReviewError(
                    "KNOWLEDGE_PROVENANCE_INVALID",
                    "候选必须来自实际接受的原文，不得以答案/摘要为出处。",
                    422,
                )
            source_refs = [references[ref] for ref in proposal["evidence_refs"]]
            body = {
                **proposal,
                **(
                    {
                        "proposal_key": "exp_"
                        + digest(
                            {
                                "intent": context["knowledge_scope_id"],
                                "key": proposal["proposal_key"],
                            }
                        )[:56],
                        "original_proposal_key": proposal["proposal_key"],
                    }
                    if context.get("knowledge_scope_id")
                    else {}
                ),
                "source_refs": source_refs,
                "project_id": context["project_id"],
                "origin_request": context["review_id"],
                "origin_input": context["input_id"],
                "source_version": context["frozen"]["commit_sha"],
                "status": "candidate",
                **(
                    {
                        "origin_intent_id": context["knowledge_scope_id"],
                        "origin_bindings": context["origin_bindings"],
                    }
                    if context.get("knowledge_scope_id")
                    else {}
                ),
            }
            identifier = "pp_" + digest(
                {
                    "request": context["review_id"],
                    "proposal_key": proposal["proposal_key"],
                    "supersedes": proposal.get("supersedes_id"),
                    **(
                        {"intent": context["knowledge_scope_id"]}
                        if context.get("knowledge_scope_id")
                        else {}
                    ),
                }
            )
            old = self.store.row(
                conn, "SELECT body FROM planning_postprocessing WHERE id=:id", id=identifier
            )
            if old:
                if json.loads(old["body"])["proposal"] != body:
                    raise ReviewError(
                        "KNOWLEDGE_IDEMPOTENCY_CONFLICT", "同提案身份已用于其他内容。", 409
                    )
                continue
            self.store.reserve_records(conn, len(canonical(body).encode()))
            self.store.execute(
                conn,
                (
                    "INSERT INTO planning_postprocessing (id,"
                    "review_id,input_id,status,body) VALUES (:id,"
                    ":review,:input,'pending',:body)"
                ),
                id=identifier,
                review=context["review_id"],
                input=context["input_id"],
                body=canonical({"proposal": body}),
            )
            state.setdefault("memory_proposal_refs", []).append(identifier)

    def materialize_in_tx(self, conn, row):
        proposal = json.loads(row["body"])["proposal"]
        identifier = "pk_" + digest(row["id"].encode())
        existing = self.store.row(
            conn, "SELECT * FROM project_knowledge_entries WHERE id=:id", id=identifier
        )
        if existing is not None:
            if json.loads(existing["body"]) != proposal:
                raise ReviewError("KNOWLEDGE_IDEMPOTENCY_CONFLICT", "确定候选身份已用于不同正文。")
            self.store.execute(
                conn,
                ("UPDATE planning_postprocessing SET status='completed',body=:body WHERE id=:id"),
                id=row["id"],
                body=canonical({"proposal": proposal, "entry_id": identifier}),
            )
            if proposal.get("origin_intent_id"):
                self.service.experiences.materialized_in_tx(conn, proposal, identifier)
            return
        parent = None
        parent_id = proposal.get("supersedes_id") or proposal.get("corrects_entry_id")
        if parent_id:
            parent = self.store.row(
                conn,
                ("SELECT * FROM project_knowledge_entries WHERE id=:id AND project_id=:project"),
                id=parent_id,
                project=proposal["project_id"],
            )
            if parent is None or (
                proposal.get("supersedes_id") and parent["status"] != "candidate"
            ):
                raise ReviewError("KNOWLEDGE_REVISION_CONFLICT", "只能显式修订本项目当前候选。")
            if proposal.get("supersedes_id"):
                self.store.execute(
                    conn,
                    ("UPDATE project_knowledge_entries SET status='retired' WHERE id=:id"),
                    id=parent["id"],
                )
        revision = parent["revision"] + 1 if parent else 1
        self.store.reserve_records(conn, len(canonical(proposal).encode()))
        self.store.execute(
            conn,
            (
                "INSERT INTO project_knowledge_entries (id,"
                "project_id,origin_request,origin_input,"
                "proposal_key,revision,status,supersedes_id,body,"
                "created_at) VALUES (:id,:project,:request,"
                ":input,:key,:revision,'candidate',:supersedes,"
                ":body,:at)"
            ),
            id=identifier,
            project=proposal["project_id"],
            request=proposal["origin_request"],
            input=proposal["origin_input"],
            key=proposal["proposal_key"],
            revision=revision,
            supersedes=proposal.get("supersedes_id"),
            body=canonical(proposal),
            at=now(),
        )
        self.store.execute(
            conn,
            ("UPDATE planning_postprocessing SET status='completed',body=:body WHERE id=:id"),
            id=row["id"],
            body=canonical({"proposal": proposal, "entry_id": identifier}),
        )
        if proposal.get("origin_intent_id"):
            self.service.experiences.materialized_in_tx(conn, proposal, identifier)

    @staticmethod
    def require_idle_owner(conn, ledger):
        from specflow.contract_review.planning_lanes import retrieval_busy

        runtime = ledger.owner(conn)
        return not retrieval_busy(ledger.store, conn) and not any(
            runtime.get(key)
            for key in ("slot_call_id", "slot_discovery_call_id", "slot_execution_instance_id")
        )

    def process(self, review_id=None, *, ledger=None):
        with self.store.read() as conn:
            if ledger is not None and not self.require_idle_owner(conn, ledger):
                return
            if (
                ledger is not None
                and self.store.row(
                    conn,
                    sql_for(
                        conn,
                        (
                            "SELECT name FROM sqlite_master WHERE "
                            "type='table' AND name='planning_postprocessing'"
                        ),
                        (
                            "SELECT TABLE_NAME AS name FROM "
                            "information_schema.TABLES WHERE "
                            "TABLE_SCHEMA=DATABASE() AND "
                            "TABLE_NAME='planning_postprocessing'"
                        ),
                    ),
                )
                is None
            ):
                return
            pending = [
                dict(row)
                for row in conn.execute(
                    text(
                        "SELECT * FROM planning_postprocessing WHERE "
                        "(:p0 IS NULL OR review_id=:p1) AND status IN "
                        "('pending','processing') ORDER BY id LIMIT 10"
                    ),
                    {"p0": review_id, "p1": review_id},
                ).mappings()
            ]
        for row in pending:
            try:
                with self.store.transaction() as conn:
                    if ledger is not None and not self.require_idle_owner(conn, ledger):
                        return
                    current = self.store.row(
                        conn, "SELECT * FROM planning_postprocessing WHERE id=:id", id=row["id"]
                    )
                    if current is None or current["status"] not in ("pending", "processing"):
                        continue
                    # This consumer only writes SQLite. Claim, parent retirement,
                    # capacity, deterministic entry and completion share one
                    # short transaction; no committed processing gap remains.
                    self.materialize_in_tx(conn, current)
            except Exception as error:
                # The business transaction has already committed. No automatic retry.
                with self.store.transaction() as conn:
                    if ledger is not None and not self.require_idle_owner(conn, ledger):
                        return
                    body = json.loads(row["body"])
                    body["error_code"] = getattr(error, "code", "KNOWLEDGE_POSTPROCESS_FAILED")
                    self.store.execute(
                        conn,
                        (
                            "UPDATE planning_postprocessing SET "
                            "status='failed',body=:body WHERE id=:id AND "
                            "status IN ('pending','processing')"
                        ),
                        id=row["id"],
                        body=canonical(body),
                    )

    def available(self, conn, review, frozen):
        documents = {
            (item["document_key"], item["source_version"])
            for item in frozen.get("source_bundle", [])
        }
        catalog = json.loads(
            self.store.row(
                conn,
                "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                id=frozen["snapshot_id"],
            )["manifest"]
        )
        blobs = {(item["path"], item["oid"]) for item in catalog["files"]}
        values = []
        for row in conn.execute(
            text(
                "SELECT * FROM project_knowledge_entries WHERE "
                "project_id=:p0 AND status='candidate' ORDER BY "
                "id LIMIT 1000"
            ),
            {"p0": review["project_id"]},
        ).mappings():
            value = json.loads(row["body"])
            if value["source_version"] != frozen["commit_sha"]:
                continue
            if any(
                (
                    ref.get("source_kind") == "local_document"
                    and (ref["path"], ref["source_version"]) not in documents
                )
                or (
                    ref.get("source_kind") != "local_document"
                    and (ref["path"], ref["blob_oid"]) not in blobs
                )
                for ref in value["source_refs"]
            ):
                continue
            values.append(
                {
                    **value,
                    "id": row["id"],
                    "revision": row["revision"],
                    "status": row["status"],
                    "applicability_assessment": self.service.applicability.assessment(
                        conn,
                        frozen,
                        {
                            **dict(row),
                            "context_review_id": review.get(
                                "id", review.get("review_id", row["origin_request"])
                            ),
                        },
                    ),
                }
            )
        return values

    def projected_in_tx(self, conn, context, projection):
        for observation in projection.get("observations", []):
            candidates = observation["result"].get("candidates", [])
            if candidates:
                self.store.event(
                    conn,
                    context["review_id"],
                    context["input_id"],
                    context["job_id"],
                    "projected",
                    {
                        "call_id": context["accepting_call_id"],
                        "candidate_ids": [item["source_id"] for item in candidates],
                    },
                )

    def refresh_assessments(self, conn, context, projection):
        """Refresh host metadata, retaining the exact previously observed candidate text."""
        candidates = [
            observation["result"]["candidate"]
            for observation in projection.get("observations", [])
            if observation["result"].get("candidate")
        ]
        candidates.extend(projection.get("memory_context", []))
        for candidate in candidates:
            row = self.store.row(
                conn,
                ("SELECT * FROM project_knowledge_entries WHERE id=:id AND project_id=:project"),
                id=candidate["id"],
                project=context["project_id"],
            )
            if row is not None:
                candidate["applicability_assessment"] = self.service.applicability.assessment(
                    conn, context["frozen"], row
                )

    def plan_sources_in_tx(self, conn, context, state):
        """Recheck observed L2 actions against this input and the latest receipts.

        Reuse governance.review_view/fingerprints rather than a second approval
        model. The returned basis is included in the existing candidate hash;
        publication compares it again without changing an accepted candidate.
        """
        observed = {}
        for observation in state["observations"]:
            result = observation["result"]
            if result.get("tool") == "directory" and result.get("level") == "L2":
                value = result.get("candidate")
                if value:
                    observed[value["id"]] = value
        if not observed:
            return [], []
        uses = {}
        for row in conn.execute(
            text(
                "SELECT event_type,payload FROM contract_review_events "
                "WHERE review_id=:review AND input_id=:input "
                "AND event_type IN ('adopted','rejected') ORDER BY event_seq"
            ),
            {"review": context["review_id"], "input": context["input_id"]},
        ).mappings():
            use = json.loads(row["payload"])
            uses[use["entry_id"]] = {**use, "outcome": row["event_type"]}
        current = originals(state)
        entries, basis = [], []
        for identifier, visible in observed.items():
            row = self.store.row(
                conn,
                "SELECT * FROM project_knowledge_entries WHERE id=:id AND project_id=:project",
                id=identifier,
                project=context["project_id"],
            )
            use = uses.get(identifier, {})
            supported = False
            binding = {"entry_id": identifier, "input_id": context["input_id"]}
            if row:
                value = json.loads(row["body"])
                review = self.service.governance.review_view(conn, row)
                assessment = self.service.applicability.assessment(
                    conn,
                    context["frozen"],
                    {**dict(row), "context_review_id": context["review_id"]},
                )
                refs = [current.get(ref) for ref in use.get("current_evidence_refs", [])]

                def source_key(ref):
                    return (
                        ref["path"],
                        ref.get("blob_oid", ref.get("source_version")),
                        ref["excerpt_hash"],
                    )

                supported = (
                    use.get("outcome") == "adopted"
                    and row["revision"] == visible["revision"]
                    and value["text"] == visible["text"]
                    and value["source_refs"] == visible["source_refs"]
                    and review["reusable"]
                    and assessment["status"] == "match"
                    and bool(refs)
                    and all(ref is not None for ref in refs)
                    and {source_key(ref) for ref in value["source_refs"]}
                    <= {source_key(ref) for ref in refs if ref is not None}
                )
                binding.update(
                    entry_revision=row["revision"],
                    candidate_hash=review["candidate_hash"],
                    source_fingerprint=review["source_fingerprint"],
                    review_receipt=review["review_receipt"],
                    assessment=assessment,
                    current_evidence_refs=use.get("current_evidence_refs", []),
                )
            entries.append({"text": visible["text"], "supported": bool(supported)})
            basis.append({**binding, "supported": bool(supported)})
        return entries, basis

    def use_in_tx(self, conn, context, state, uses):
        available = {
            entry["id"]: entry
            for entry in self.available(
                conn, {"project_id": context["project_id"]}, context["frozen"]
            )
        }
        retrieved = {
            item["source_id"]
            for observation in state["observations"]
            for item in observation["result"].get("candidates", [])
            if item["source_kind"] == "candidate_memory"
        }
        # A full L2 read is stronger visibility than an L1 retrieval fragment.
        # Governance also checks the exact candidate on the accepting call wire.
        retrieved.update(
            observation["result"]["candidate"]["id"]
            for observation in state["observations"]
            if observation["result"].get("tool") == "directory"
            and observation["result"].get("level") == "L2"
            and observation["result"].get("candidate")
        )
        current_refs = originals(state)
        for use in uses:
            self.service.governance.validate_use(conn, context, state, use)
            if use["entry_id"] not in retrieved:
                raise ReviewError(
                    "KNOWLEDGE_NOT_RETRIEVED", "该候选未在当前输入实际检索并投影。", 422
                )
            entry = available.get(use["entry_id"])
            if use["outcome"] == "adopted":
                refs = [current_refs.get(ref) for ref in use["current_evidence_refs"]]
                if entry is None or not refs or any(ref is None for ref in refs):
                    raise ReviewError(
                        "KNOWLEDGE_CURRENT_SOURCE_REQUIRED",
                        "采用候选必须核对当前已接受的原文。",
                        422,
                    )
                required = {
                    (
                        ref["path"],
                        ref.get("blob_oid", ref.get("source_version")),
                        ref["excerpt_hash"],
                    )
                    for ref in entry["source_refs"]
                }
                verified = {
                    (
                        ref["path"],
                        ref.get("blob_oid", ref.get("source_version")),
                        ref["excerpt_hash"],
                    )
                    for ref in refs
                }
                if not required <= verified:
                    raise ReviewError(
                        "KNOWLEDGE_CURRENT_SOURCE_REQUIRED",
                        "当前原文未完整核验候选出处；冲突不能按相关性胜出。",
                        422,
                    )
            self.store.event(
                conn,
                context["review_id"],
                context["input_id"],
                context["job_id"],
                use["outcome"],
                {**use, "source_version": entry["source_version"] if entry else None},
            )
            state.setdefault("memory_use_refs", []).append(
                {"entry_id": use["entry_id"], "outcome": use["outcome"]}
            )

    def list(self, project_id):
        with self.store.read() as conn:
            self.service.base.decisions.require_project(conn, project_id)
            result = {
                "items": [
                    {
                        **json.loads(row["body"]),
                        "id": row["id"],
                        "status": row["status"],
                        "revision": row["revision"],
                        "supersedes_id": row["supersedes_id"],
                    }
                    for row in conn.execute(
                        text(
                            "SELECT * FROM project_knowledge_entries WHERE "
                            "project_id=:p0 ORDER BY created_at,id LIMIT 1000"
                        ),
                        {"p0": project_id},
                    ).mappings()
                ]
            }
            if self.service.governance.enabled:
                for item in result["items"]:
                    row = self.store.row(
                        conn, "SELECT * FROM project_knowledge_entries WHERE id=:id", id=item["id"]
                    )
                    item.update(self.service.governance.review_view(conn, row))
            return result
