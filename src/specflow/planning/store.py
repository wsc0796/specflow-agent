"""Additive planning records; jobs, calls, events and budgets remain shared."""

PLANNING_DDL = (
    "CREATE TABLE planning_requests (review_id TEXT PRIMARY KEY REFERENCES contract_reviews(id), "
    "protocol_version TEXT NOT NULL, current_checkpoint_id TEXT NOT NULL, current_plan_id TEXT)",
    "CREATE TABLE planning_checkpoints (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), input_id TEXT NOT NULL "
    "REFERENCES contract_review_inputs(id), "
    "sequence INTEGER NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL, "
    "UNIQUE(review_id,input_id,sequence))",
    "CREATE TABLE planning_acceptances (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), input_id TEXT NOT NULL, call_id TEXT NOT NULL UNIQUE "
    "REFERENCES contract_review_calls(id), result_hash TEXT NOT NULL, receipt TEXT NOT NULL)",
    "CREATE TABLE planning_candidates (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), input_id TEXT NOT NULL, content_hash TEXT NOT NULL, "
    "rules_version TEXT NOT NULL, basis_sequence INTEGER NOT NULL, body TEXT NOT NULL)",
    "CREATE TABLE planning_reviews (id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL "
    "REFERENCES planning_candidates(id), call_id TEXT NOT NULL UNIQUE "
    "REFERENCES contract_review_calls(id), body TEXT NOT NULL)",
    "CREATE TABLE planning_plans (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), input_id TEXT NOT NULL, revision INTEGER NOT NULL, "
    "publication_id TEXT NOT NULL UNIQUE, publication_hash TEXT NOT NULL, body TEXT NOT NULL, "
    "UNIQUE(review_id,revision))",
)

S2_DDL = (
    "ALTER TABLE planning_requests ADD COLUMN phase TEXT NOT NULL DEFAULT 'investigating'",
    "ALTER TABLE planning_requests ADD COLUMN reason TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE planning_requests ADD COLUMN pending_input_id TEXT",
    "ALTER TABLE planning_requests ADD COLUMN control_version INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE planning_requests ADD COLUMN paused INTEGER NOT NULL DEFAULT 0",
    "CREATE TABLE planning_questions (review_id TEXT NOT NULL REFERENCES contract_reviews(id), "
    "question_id TEXT NOT NULL, revision INTEGER NOT NULL, input_id TEXT NOT NULL "
    "REFERENCES contract_review_inputs(id), body TEXT NOT NULL, created_at TEXT NOT NULL, "
    "PRIMARY KEY(review_id,question_id,revision))",
    "CREATE TABLE planning_answers (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), question_id TEXT NOT N"
    "ULL, question_revision INTEGER NOT NULL, "
    "input_id TEXT NOT NULL REFERENCES contract_review_inputs(id), body TEXT NOT NULL, "
    "supersedes_id TEXT REFERENCES planning_answers(id), created_at TEXT NOT NULL, "
    "FOREIGN KEY(review_id,question_id,question_revision) "
    "REFERENCES planning_questions(review_id,question_id,revision))",
    "CREATE INDEX planning_pending ON planning_requests(pending_input_id) "
    "WHERE pending_input_id IS NOT NULL",
)

S3_DDL = (
    "CREATE TABLE planning_document_snapshots (id TEXT PRIMARY KEY, project_id TEXT NOT NULL "
    "REFERENCES projects(id), document_key TEXT NOT NULL, source_version TEXT NOT NULL, "
    "grant_path TEXT NOT NULL, raw_bytes BLOB NOT NULL, body TEXT NOT NULL, "
    "created_at TEXT NOT NULL)",
    "CREATE TABLE planning_retrieval_indexes (input_id TEXT PRIMARY KEY REFERENCES "
    "contract_review_inputs(id), status TEXT NOT NULL, body TEXT NOT NULL)",
    "CREATE TABLE planning_retrieval_units (id TEXT PRIMARY KEY, input_id TEXT NOT NULL "
    "REFERENCES contract_review_inputs(id), project_id TEXT NOT NULL, "
    "body TEXT NOT NULL, vector TEXT)",
    "CREATE INDEX planning_retrieval_by_input ON planning_retrieval_units(input_id)",
    "CREATE TABLE project_knowledge_entries (id TEXT PRIMARY KEY, project_id TEXT NOT NULL "
    "REFERENCES projects(id), origin_request TEXT NOT NULL, origin_input TEXT NOT NULL, "
    "proposal_key TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL, "
    "supersedes_id TEXT, body TEXT NOT NULL, created_at TEXT NOT NULL, "
    "UNIQUE(origin_request,proposal_key,revision))",
    "CREATE TABLE planning_postprocessing (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), input_id TEXT NOT NULL, "
    "status TEXT NOT NULL, body TEXT NOT NULL)",
)
