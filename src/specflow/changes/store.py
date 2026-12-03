"""Additive records; Core alone appends CHANGE_DDL to the migration ledger."""

CHANGE_DDL = (
    "CREATE TABLE change_proposals (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), input_id TEXT NOT NULL, origin_kind TEXT NOT NULL, "
    "origin_id TEXT NOT NULL, proposal_hash TEXT NOT NULL, body TEXT NOT NULL, "
    "created_at TEXT NOT NULL)",
    "CREATE TABLE change_approvals (id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL "
    "REFERENCES change_proposals(id), decision TEXT NOT NULL, body TEXT NOT NULL, "
    "created_at TEXT NOT NULL)",
    "CREATE INDEX change_approvals_by_proposal ON change_approvals(proposal_id,created_at,id)",
    "CREATE TABLE change_executions (id TEXT PRIMARY KEY, review_id TEXT NOT NULL "
    "REFERENCES contract_reviews(id), proposal_id TEXT NOT NULL UNIQUE "
    "REFERENCES change_proposals(id), approval_id TEXT NOT NULL REFERENCES change_approvals(id), "
    "status TEXT NOT NULL, owner_boot_id TEXT, attempt_token TEXT, body TEXT NOT NULL, "
    "created_at TEXT NOT NULL)",
    "CREATE UNIQUE INDEX change_one_active_execution ON change_executions(review_id) "
    "WHERE status IN ('queued','running','unknown')",
    "CREATE TABLE change_operations (id TEXT PRIMARY KEY, execution_id TEXT NOT NULL "
    "REFERENCES change_executions(id), sequence INTEGER NOT NULL, kind TEXT NOT NULL, "
    "status TEXT NOT NULL, body TEXT NOT NULL, UNIQUE(execution_id,sequence))",
    "CREATE TABLE change_artifacts (id TEXT PRIMARY KEY, execution_id TEXT NOT NULL UNIQUE "
    "REFERENCES change_executions(id), body TEXT NOT NULL, created_at TEXT NOT NULL)",
)
