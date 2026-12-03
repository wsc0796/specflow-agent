"""Bounded planning-only export from physically stopped SQLite, without plan insertion."""

import base64
import json
import sqlite3
from contextlib import closing

from specflow.contract_review.common import digest

TABLES = (
    "projects",
    "contract_reviews",
    "contract_review_inputs",
    "contract_review_jobs",
    "contract_review_calls",
    "contract_review_steps",
    "contract_review_events",
    "contract_review_budget_accounts",
    "contract_review_budget_entries",
    "contract_review_runtime",
    "contract_review_snapshots",
    "contract_review_source_blobs",
    "planning_requests",
    "planning_checkpoints",
    "planning_acceptances",
    "planning_candidates",
    "planning_reviews",
    "planning_plans",
    "planning_model_responses",
)


def write_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def export_worker(database):
    tables = {}
    total_bytes = 0
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        available = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in TABLES:
            if table not in available:
                continue
            rows = []
            for row in conn.execute(f"SELECT * FROM {table} LIMIT 10001"):
                if len(rows) >= 10000:
                    raise ValueError("PLANNING_ARCHIVE_ROW_LIMIT")
                item = dict(row)
                for key, value in item.items():
                    if isinstance(value, bytes):
                        item[key] = {
                            "encoding": "base64",
                            "value": base64.b64encode(value).decode(),
                            "sha256": digest(value),
                        }
                total_bytes += len(json.dumps(item, ensure_ascii=False).encode())
                if total_bytes > 64 * 1024 * 1024:
                    raise ValueError("PLANNING_ARCHIVE_BYTE_LIMIT")
                rows.append(item)
            tables[table] = rows
    return {"schema_version": "planning-worker-evidence.v1", "tables": tables}
