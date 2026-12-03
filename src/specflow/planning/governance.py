"""Reviewable knowledge and host-bound adoption checks for the opt-in profile."""

import json

from specflow.business_sql import sql_for
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now
from specflow.planning.applicability import confirmed_guard, guard_confirmation, valid_guard
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.questions import allowed_refs, check_refs, unresolved
from specflow.planning.rules import intersects, subset


class GovernanceService:
    def __init__(self, planning):
        self.planning, self.base, self.store = planning, planning.base, planning.store

    @property
    def enabled(self):
        return any(
            profile.get("governance_version") == GOVERNANCE_VERSION
            for profile in self.planning.profiles.values()
        )

    def require_enabled(self):
        if not self.enabled:
            raise ReviewError("GOVERNANCE_NOT_CONFIGURED", "未登记治理profile。", 403)
        if self.base.business_read_only:
            raise ReviewError("PLANNING_READ_ONLY", "兼容保全模式拒绝治理写入。")

    def entry(self, conn, project_id, entry_id):
        self.base.decisions.require_project(conn, project_id)
        row = self.store.row(
            conn,
            ("SELECT * FROM project_knowledge_entries WHERE id=:id AND project_id=:project"),
            id=entry_id,
            project=project_id,
        )
        if row is None:
            raise ReviewError("RESOURCE_NOT_FOUND", "候选不属于本项目。", 404)
        project = self.store.row(
            conn, "SELECT repository_path FROM projects WHERE id=:id", id=project_id
        )
        self.planning.sources.validate_path(project["repository_path"])
        origin = self.store.row(
            conn,
            ("SELECT body FROM contract_review_inputs WHERE id=:input AND review_id=:review"),
            input=row["origin_input"],
            review=row["origin_request"],
        )
        if origin is None:
            raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "候选原始输入缺失。", 409)
        frozen = json.loads(origin["body"])
        if json.loads(row["body"]).get("origin_bindings"):
            self.planning.experiences.validate_origins(conn, row)
        for ref in json.loads(row["body"])["source_refs"]:
            if ref.get("source_kind") == "local_document":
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
                    raise ReviewError("KNOWLEDGE_PROVENANCE_INVALID", "候选文档来源不匹配。")
                self.planning.documents.require(conn, project_id, document)
        return row

    @staticmethod
    def fingerprints(row):
        body = json.loads(row["body"])
        return digest(body), digest(
            {"source_refs": body["source_refs"], "origin_bindings": body["origin_bindings"]}
        ) if body.get("origin_bindings") else digest(body["source_refs"])

    def review_view(self, conn, row):
        candidate_hash, source_fingerprint = self.fingerprints(row)
        review = self.store.row(
            conn,
            sql_for(
                conn,
                (
                    "SELECT `id`,`entry_id`,`entry_revision`,"
                    "`candidate_hash`,`source_fingerprint`,"
                    "`decision`,`body`,`created_at` FROM "
                    "project_knowledge_reviews WHERE entry_id=:id "
                    "ORDER BY rowid DESC LIMIT 1"
                ),
                (
                    "SELECT `id`,`entry_id`,`entry_revision`,"
                    "`candidate_hash`,`source_fingerprint`,"
                    "`decision`,`body`,`created_at` FROM "
                    "project_knowledge_reviews WHERE entry_id=:id "
                    "ORDER BY record_order DESC LIMIT 1"
                ),
            ),
            id=row["id"],
        )
        state = {
            "review_status": "pending_review",
            "approval_valid": False,
            "reusable": False,
            "review_receipt": None,
            "candidate_hash": candidate_hash,
            "source_fingerprint": source_fingerprint,
            "invalid_reason": "legacy_unreviewed",
            "guard_valid": valid_guard(json.loads(row["body"])) is not None,
        }
        if review is None:
            return state
        status = {"approve": "approved", "reject": "rejected", "withdraw": "withdrawn"}[
            review["decision"]
        ]
        same = (
            review["entry_revision"] == row["revision"]
            and review["candidate_hash"] == candidate_hash
            and review["source_fingerprint"] == source_fingerprint
            and row["status"] == "candidate"
        )
        valid = (
            status == "approved"
            and same
            and confirmed_guard(json.loads(row["body"]), json.loads(review["body"]))
        )
        revised = self.planning.experiences.revision_for_entry(conn, row["id"])
        valid = valid and revised is None
        state.update(
            review_status=status,
            approval_valid=valid,
            reusable=valid,
            review_receipt=json.loads(review["body"]),
            invalid_reason=None
            if valid
            else "revision_requested"
            if revised
            else "review_not_current_or_not_approved",
            applicability_change={
                "kind": "user_correction",
                "revision_request_id": revised["id"],
                "source_event_id": json.loads(revised["body"])["correction_event_id"],
            }
            if revised
            else None,
        )
        return state

    def detail(self, project_id, entry_id):
        with self.store.read() as conn:
            row = self.entry(conn, project_id, entry_id)
            maintainable = row[
                "status"
            ] == "candidate" and not self.planning.experiences.revision_for_entry(conn, row["id"])
            return {
                **json.loads(row["body"]),
                "id": row["id"],
                "revision": row["revision"],
                "status": row["status"],
                **self.review_view(conn, row),
                "allowed_actions": {
                    "knowledge.review": {
                        "enabled": bool(maintainable),
                        "reason": None if maintainable else "KNOWLEDGE_REVISION_CONFLICT",
                    },
                    "knowledge.revise": {
                        "enabled": bool(maintainable),
                        "reason": None if maintainable else "KNOWLEDGE_REVISION_CONFLICT",
                    },
                },
            }

    def review(self, project_id, entry_id, command, key):
        self.require_enabled()
        scope = "governance:knowledge-review:" + entry_id
        key_hash, payload_hash = self.base.key_hash(key), digest(command.model_dump())
        with self.store.transaction() as conn:
            row = self.entry(conn, project_id, entry_id)
            prior = self.base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return prior
            candidate_hash, source_fingerprint = self.fingerprints(row)
            if (
                row["status"] != "candidate"
                or row["revision"] != command.expected_revision
                or candidate_hash != command.candidate_hash
                or source_fingerprint != command.source_fingerprint
                or command.operation == "approve"
                and self.planning.experiences.revision_for_entry(conn, entry_id)
            ):
                raise ReviewError("KNOWLEDGE_REVISION_CONFLICT", "候选版本、状态或来源已变化。")
            body = json.loads(row["body"])
            if command.operation == "approve" and (
                valid_guard(body) is None
                or not command.confirmed_applicability_guard
                or not command.confirmed_original_text
                or body["applicability_guard"]["scope"] == "universal"
                and not command.confirmed_universal
            ):
                raise ReviewError(
                    "KNOWLEDGE_APPLICABILITY_CONFIRMATION_INVALID",
                    "须核对当前原文并显式确认有效条件；通用范围须另行确认。",
                    422,
                )
            receipt = {
                "review_receipt_id": identity("kmreview"),
                "entry_id": entry_id,
                "entry_revision": row["revision"],
                "candidate_hash": candidate_hash,
                "source_fingerprint": source_fingerprint,
                "operation": command.operation,
                "reason": command.reason,
                "actor_verified": False,
                "created_at": now(),
                "applicability_confirmation": {
                    **guard_confirmation(body),
                    "universal_confirmed": command.confirmed_universal,
                    "actor_verified": False,
                }
                if command.operation == "approve"
                else None,
            }
            self.store.reserve_records(conn, len(canonical(receipt).encode()))
            self.store.execute(
                conn,
                (
                    "INSERT INTO project_knowledge_reviews (id,"
                    "entry_id,entry_revision,candidate_hash,"
                    "source_fingerprint,decision,body,created_at) "
                    "VALUES (:id,:entry,:revision,:candidate,:source,"
                    ":decision,:body,:at)"
                ),
                id=receipt["review_receipt_id"],
                entry=entry_id,
                revision=row["revision"],
                candidate=candidate_hash,
                source=source_fingerprint,
                decision=command.operation,
                body=canonical(receipt),
                at=receipt["created_at"],
            )
            self.store.event(
                conn,
                row["origin_request"],
                row["origin_input"],
                None,
                "knowledge_human_reviewed",
                receipt,
            )
            return self.base.remember(
                conn,
                scope,
                key_hash,
                payload_hash,
                201,
                {**receipt, **self.review_view(conn, row)},
            )

    def validate_use(self, conn, context, state, use):
        assessment = use.get("assessment")
        if assessment:
            check_refs(assessment["condition_refs"], context, state)
        active_rules = {
            rule["project_decision_id"]
            for rule in context["frozen"].get("rules_basis", {}).get("active", [])
        }
        if assessment and not set(assessment.get("rule_refs", [])) <= active_rules:
            raise ReviewError("PLAN_EVIDENCE_INVALID", "条件引用不属于当前正式规则basis。", 422)
        if use["outcome"] != "adopted":
            return
        row = self.entry(conn, context["project_id"], use["entry_id"])
        current = self.base.require_review(conn, context["review_id"])
        if current["current_input_id"] != context["input_id"]:
            raise ReviewError("INPUT_REVISION_CONFLICT", "采用输入已变化。")
        frozen = json.loads(
            self.store.row(
                conn,
                ("SELECT body FROM contract_review_inputs WHERE id=:id AND review_id=:review"),
                id=context["input_id"],
                review=context["review_id"],
            )["body"]
        )
        host_assessment = self.planning.applicability.assessment(
            conn, frozen, {**dict(row), "context_review_id": context["review_id"]}
        )
        if host_assessment["status"] != "match":
            code = "KNOWLEDGE_APPLICABILITY_" + host_assessment["status"].upper()
            raise ReviewError(code, "宿主适用性判定未匹配：" + canonical(host_assessment), 422)
        if not self.review_view(conn, row)["reusable"]:
            raise ReviewError("KNOWLEDGE_HUMAN_REVIEW_REQUIRED", "经验尚未经有效人工确认。", 422)
        body = json.loads(row["body"])
        call = self.store.row(
            conn,
            "SELECT body FROM contract_review_calls WHERE id=:id",
            id=context["accepting_call_id"],
        )
        projection = json.loads(call["body"])["projection"]["payload"]
        data = json.loads(projection["messages"][1]["content"])
        candidates = [
            observation["result"]["candidate"]
            for observation in data.get("observations", [])
            if observation["result"].get("tool") == "directory"
            and observation["result"].get("level") == "L2"
            and observation["result"].get("candidate")
        ]
        candidates.extend(data.get("memory_context", []))
        visible = any(
            candidate.get("id") == row["id"]
            and candidate.get("revision") == row["revision"]
            and isinstance(candidate.get("applicability_assessment"), dict)
            and candidate["applicability_assessment"].get("status")
            in ("match", "mismatch", "unknown")
            and isinstance(candidate["applicability_assessment"].get("gaps"), list)
            and all(
                candidate["applicability_assessment"].get(field) == host_assessment[field]
                for field in ("input_id", "input_hash", "candidate_hash")
            )
            and all(
                candidate.get(field) == body.get(field)
                for field in (
                    "text",
                    "applicability",
                    "applicability_guard",
                    "source_refs",
                    "execution_status",
                )
            )
            for candidate in candidates
        )
        if not visible:
            raise ReviewError(
                "KNOWLEDGE_COMPLETE_CONDITIONS_REQUIRED",
                "当前真实模型请求未包含该版本完整候选条件；不能以检索片段替代。",
                422,
            )
        self.store.event(
            conn,
            context["review_id"],
            context["input_id"],
            context["job_id"],
            "knowledge_applicability_reviewed",
            {
                "entry_id": row["id"],
                "entry_revision": row["revision"],
                "call_id": context["accepting_call_id"],
                "assessment": assessment,
                "semantic_claim_only": True,
                "host_assessment": host_assessment,
                "candidate_hash": self.fingerprints(row)[0],
            },
        )

    def conflicts_in_tx(self, conn, context, state, proposals):
        if not proposals:
            return
        rules = {
            rule["project_decision_id"]: rule
            for rule in context["frozen"].get("rules_basis", {}).get("active", [])
        }
        sources = {
            key: {"kind": "accepted_current_reference", "input_id": context["input_id"]}
            for key in allowed_refs(context, state)
        }
        sources.update(
            {
                key: {"kind": "project_rule", "fingerprint": digest(rule)}
                for key, rule in rules.items()
            }
        )
        for key, value in state["conclusions"].items():
            claim = {"kind": "accepted_conclusion", "fingerprint": digest(value)}
            sources.setdefault(key, claim)
            sources["conclusion:" + key] = claim
        candidate_sources = {}
        for observation in state["observations"]:
            result = observation["result"]
            for ref in result.get("evidence", []):
                if ref["evidence_id"] in sources:
                    sources[ref["evidence_id"]] = {
                        "kind": "accepted_original",
                        "fingerprint": digest(ref),
                    }
            candidates = result.get("candidates", [])
            if result.get("candidate"):
                candidates = [*candidates, result["candidate"]]
            for candidate in candidates:
                if candidate.get("source_kind") == "candidate_memory" or candidate.get(
                    "id", ""
                ).startswith("pk_"):
                    identifier = (
                        candidate.get("source_id")
                        if candidate.get("source_kind") == "candidate_memory"
                        else candidate.get("id")
                    )
                    if identifier:
                        candidate_sources[identifier] = candidate
                        sources[identifier] = {"kind": "candidate"}
        for proposal in proposals:
            # Natural language conflict claims remain reviewable claims. The
            # host proves their provenance and a real tracked follow-up only.
            refs = set(proposal["left_refs"] + proposal["right_refs"])
            if not refs <= set(sources):
                raise ReviewError(
                    "PLAN_EVIDENCE_INVALID", "冲突双方引用不属于当前basis或已接受来源。", 422
                )
            for ref in refs & set(candidate_sources):
                candidate = candidate_sources[ref]
                entry = self.entry(conn, context["project_id"], ref)
                if candidate.get("revision", entry["revision"]) != entry["revision"]:
                    raise ReviewError("CONFLICT_SOURCE_STALE", "冲突候选版本已变化。", 422)
                sources[ref] = {
                    "kind": "candidate",
                    "revision": entry["revision"],
                    "fingerprint": digest(json.loads(entry["body"])),
                }
            question, todo = proposal.get("question_id"), proposal.get("todo_id")
            policy = proposal["kind"] in ("project_rule", "requirement")
            if policy != bool(question):
                raise ReviewError(
                    "CONFLICT_FOLLOWUP_KIND_INVALID",
                    "政策取舍需问题；源码事实和经验前提缺口需调查待办。",
                    422,
                )
            if (
                question
                and question not in state["questions"]
                or todo
                and todo not in state["todos"]
            ):
                raise ReviewError(
                    "CONFLICT_FOLLOWUP_INVALID", "冲突缺少当前已登记问题或调查义务。", 422
                )
            if question and (
                question not in unresolved(state) or not state["questions"][question]["blocking"]
            ):
                raise ReviewError(
                    "CONFLICT_FOLLOWUP_INVALID", "政策冲突须绑定当前未答的blocking问题。", 422
                )
            if todo and state["todos"][todo]["status"] != "pending":
                raise ReviewError(
                    "CONFLICT_FOLLOWUP_INVALID", "事实冲突须绑定当前未完成调查义务。", 422
                )
            left_rules = [rules[ref] for ref in proposal["left_refs"] if ref in rules]
            right_rules = [rules[ref] for ref in proposal["right_refs"] if ref in rules]
            if (
                left_rules
                and right_rules
                and refs <= set(rules)
                and not any(
                    self.active_rule_overlap(left, right)
                    for left in left_rules
                    for right in right_rules
                )
            ):
                raise ReviewError(
                    "CONFLICT_SCOPE_DISJOINT",
                    "两侧正式政策当前有效范围互不相交，不阻塞为政策冲突。",
                    422,
                )
            bound = {
                **proposal,
                "input_id": context["input_id"],
                "call_id": context["accepting_call_id"],
                "basis_fingerprint": digest(context["frozen"].get("rules_basis")),
                "source_fingerprints": {ref: sources[ref] for ref in sorted(refs)},
                "semantic_claim_only": True,
            }
            old = state.setdefault("conflict_proposals", {}).get(proposal["id"])
            if old and {key: value for key, value in old.items() if key != "call_id"} != {
                key: value for key, value in bound.items() if key != "call_id"
            }:
                raise ReviewError("CONFLICT_ID_REUSED", "同一冲突身份内容已变化。", 422)
            if old is None:
                if len(state["conflict_proposals"]) >= 100:
                    raise ReviewError(
                        "CHECKPOINT_CAPACITY_EXCEEDED", "当前冲突提案超限，未静默丢弃。", 503
                    )
                state["conflict_proposals"][proposal["id"]] = bound
                self.store.event(
                    conn,
                    context["review_id"],
                    context["input_id"],
                    context["job_id"],
                    "conflict_proposed",
                    bound,
                )

    @staticmethod
    def active_rule_overlap(left, right):
        first, second = left["scope"], right["scope"]
        if not intersects(first, second):
            return False
        overlap = second if subset(second, first) else first
        removals = [
            *left["effective_scope_expression"]["removal_slices"],
            *right["effective_scope_expression"]["removal_slices"],
        ]
        return not any(subset(overlap, removal) for removal in removals)
