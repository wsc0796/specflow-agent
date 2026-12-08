"""Read only the explicitly marked controlled database and one Web-created review."""

import json
import sqlite3
import sys
from pathlib import Path

workspace = Path(sys.argv[1]).resolve()
marker = json.loads((workspace / "CONTROLLED-FIXTURE.json").read_text(encoding="utf-8"))
if marker["kind"] != "specflow-controlled.v1":
    raise RuntimeError("Not a controlled fixture")
project, review = sys.argv[2:4]
candidate = sys.argv[4] if len(sys.argv) > 4 else ""
connection = sqlite3.connect((workspace / "local.sqlite3").as_uri() + "?mode=ro", uri=True)
connection.row_factory = sqlite3.Row
connection.execute("PRAGMA query_only=ON")


def rows(query, parameters):
    return [dict(row) for row in connection.execute(query, parameters)]


result = {
    "entries": rows(
        "SELECT * FROM project_knowledge_entries WHERE project_id=? "
        "AND (origin_request=? OR id=?) ORDER BY created_at,id",
        (project, review, candidate),
    ),
    "reviews": rows(
        "SELECT v.* FROM project_knowledge_reviews v JOIN project_knowledge_entries e "
        "ON e.id=v.entry_id WHERE e.project_id=? AND (e.origin_request=? OR e.id=?) "
        "ORDER BY v.rowid",
        (project, review, candidate),
    ),
    "intents": rows(
        "SELECT id,review_id,input_id,kind,status,body FROM planning_governance_records "
        "WHERE project_id=? AND review_id=? AND kind IN "
        "('memory_extraction','knowledge_revision') ORDER BY created_at,id",
        (project, review),
    ),
    "budgets": rows(
        "SELECT a.review_id,a.body FROM contract_review_budget_accounts a "
        "JOIN contract_reviews r ON r.id=a.review_id WHERE r.project_id=? AND r.id=?",
        (project, review),
    ),
    "calls": [],
    "events": rows(
        "SELECT id,event_type,event_seq,input_id,job_id,payload,payload_hash "
        "FROM contract_review_events WHERE review_id=? ORDER BY event_seq",
        (review,),
    ),
}
for row in rows(
    "SELECT c.id,c.job_id,c.step_id,c.status,c.body,s.role,j.review_id,j.input_id,"
    "j.body AS job_body FROM contract_review_calls c "
    "JOIN contract_review_steps s ON s.id=c.step_id "
    "JOIN contract_review_jobs j ON j.id=c.job_id JOIN contract_reviews r ON r.id=j.review_id "
    "WHERE r.project_id=? AND j.review_id=? ORDER BY j.created_at,s.step_seq",
    (project, review),
):
    body = json.loads(row["body"])
    messages = body.get("projection", {}).get("payload", {}).get("messages", [])
    wire = json.loads(messages[1]["content"]) if len(messages) > 1 else {}
    result["calls"].append(
        {
            **{
                key: row[key]
                for key in ("id", "job_id", "step_id", "status", "role", "review_id", "input_id")
            },
            "purpose": json.loads(row["job_body"]).get("purpose", "analysis"),
            "kind": body.get("kind"),
            "wire": wire,
            "result": body.get("result"),
            "tool_arguments": body.get("projection", {}).get("payload", {}).get("arguments"),
        }
    )
print(json.dumps(result, ensure_ascii=True))
