"""Only additive governance records; original migration tuples are never rewritten."""

GOVERNANCE_DDL = (
    "CREATE TABLE planning_governance_records (id TEXT PRIMARY KEY, "
    "project_id TEXT NOT NULL REFERENCES projects(id), "
    "review_id TEXT REFERENCES contract_reviews(id), input_id TEXT, "
    "kind TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, "
    "identity_key TEXT NOT NULL UNIQUE, body TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE INDEX governance_by_review "
    "ON planning_governance_records(review_id,kind,created_at,id)",
    "CREATE INDEX governance_by_project ON planning_governance_records(project_id,kind,status)",
    "CREATE TABLE project_knowledge_reviews (id TEXT PRIMARY KEY, "
    "entry_id TEXT NOT NULL REFERENCES project_knowledge_entries(id), "
    "entry_revision INTEGER NOT NULL, candidate_hash TEXT NOT NULL, "
    "source_fingerprint TEXT NOT NULL, decision TEXT NOT NULL, body TEXT NOT NULL, "
    "created_at TEXT NOT NULL)",
    "CREATE INDEX knowledge_review_history ON project_knowledge_reviews(entry_id,created_at,id)",
    "CREATE TABLE project_governance_policies (project_id TEXT NOT NULL REFERENCES projects(id), "
    "asset_id TEXT NOT NULL, active_version_id TEXT NOT NULL, version INTEGER NOT NULL, "
    "PRIMARY KEY(project_id,asset_id))",
)
