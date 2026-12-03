"""Real isolated SQLite records and fixed documentation bytes, no Provider."""

from types import SimpleNamespace

import pytest

from specflow.changes.protocol import ChangeConfiguration, ValidationProfile
from specflow.changes.service import ChangeService
from specflow.changes.store import CHANGE_DDL
from specflow.contract_review.common import canonical, digest, now
from specflow.contract_review.service import ReviewService
from specflow.contract_review.store import ReviewStore
from specflow.db import Database


@pytest.fixture
def changes(tmp_path):
    database = Database(f"sqlite:///{(tmp_path / 'write.sqlite').as_posix()}")
    database.create_schema()
    store = ReviewStore(database)
    store.migrate()
    base = ReviewService(store, SimpleNamespace(validate_path=lambda path: None))
    configuration = ChangeConfiguration(
        enabled=True,
        execution_root=str(tmp_path / "executions"),
        allowed_profile_ids=("write-controlled",),
        validation_profiles={"documents": ValidationProfile(profile_id="documents")},
    )
    service = ChangeService(base, configuration)
    repository = tmp_path / "original"
    repository.mkdir()
    files = [
        ("source-doc", "docs/guide.md", ["documentation"], b"# Before\n"),
        ("source-doc2", "docs/other.md", ["documentation"], b"# Untouched\n"),
        ("source-code", "src/app.py", ["implementation"], b"raise RuntimeError('never run')\n"),
        ("source-test", "docs/expectations.md", ["documentation", "test"], b"expected=true\n"),
    ]
    for _, path, _, raw in files:
        target = repository / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    manifest = {
        "snapshot_id": "snapshot",
        "commit_sha": "a" * 40,
        "files": [
            {
                "source_id": source,
                "path": path,
                "roles": roles,
                "body_hash": digest(raw),
                "byte_count": len(raw),
            }
            for source, path, roles, raw in files
        ],
    }
    frozen = {
        "input_revision_id": "input",
        "snapshot_id": "snapshot",
        "execution_profile": {"profile_id": "write-controlled"},
    }
    report = {
        "report_revision_id": "report",
        "payload": {
            "work_items": [
                {
                    "id": "work",
                    "title": "Revise documentation",
                    "readiness": "ready",
                    "blockers": [],
                },
                {
                    "id": "blocked",
                    "title": "Unready",
                    "readiness": "not_ready",
                    "blockers": ["policy"],
                },
            ]
        },
    }
    with store.transaction() as conn:
        if not store.row(conn, "SELECT name FROM sqlite_master WHERE name='change_proposals'"):
            for statement in CHANGE_DDL:
                conn.exec_driver_sql(statement)
        store.execute(
            conn,
            "INSERT INTO projects(id,name,repository_path,context_version,status) "
            "VALUES ('project','Fixture',:path,0,'registered')",
            path=str(repository),
        )
        store.execute(
            conn,
            "INSERT INTO contract_reviews(id,project_id,status,version,current_input_id,"
            "current_report_id,created_at,updated_at) "
            "VALUES ('review','project','completed',1,'input','report',:at,:at)",
            at=now(),
        )
        store.execute(
            conn,
            "INSERT INTO contract_review_snapshots "
            "VALUES ('snapshot','project',:commit,:body,:size)",
            commit="a" * 40,
            body=canonical(manifest),
            size=sum(len(raw) for _, _, _, raw in files),
        )
        for source, path, roles, raw in files:
            store.execute(
                conn,
                "INSERT INTO contract_review_source_blobs "
                "VALUES (:id,'snapshot',:path,:roles,:raw,:hash)",
                id=source,
                path=path,
                roles=canonical(roles),
                raw=raw,
                hash=digest(raw),
            )
        store.execute(
            conn,
            "INSERT INTO contract_review_inputs "
            "VALUES ('input','review',1,'snapshot',:body,:hash,:at)",
            body=canonical(frozen),
            hash=digest(frozen),
            at=now(),
        )
        store.execute(
            conn,
            "INSERT INTO contract_review_jobs"
            "(id,review_id,input_id,attempt_no,status,body,created_at) "
            "VALUES ('job','review','input',1,'completed','{}',:at)",
            at=now(),
        )
        store.execute(
            conn,
            "INSERT INTO contract_review_reports "
            "VALUES ('report','review','input','job',1,:body,:at)",
            body=canonical(report),
            at=now(),
        )
        store.execute(conn, "UPDATE contract_review_runtime SET owner_boot_id='boot' WHERE id=1")
        account = {
            "grant": {"execution_seconds": 900, "tool_actions": 60, "model_calls": 36},
            "execution_seconds_charged": 0,
            "execution_seconds_reserved": 0,
            "tool_actions": 0,
            "model_calls": 0,
        }
        store.execute(
            conn,
            "INSERT INTO contract_review_budget_accounts VALUES ('review',:body,1)",
            body=canonical(account),
        )
    yield service, repository
    database.engine.dispose()
