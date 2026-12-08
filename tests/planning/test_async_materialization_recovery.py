"""Real child interruption between durable postprocessing intent and materialization."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from specflow.contract_review.common import canonical, now
from specflow.contract_review.store import ReviewStore
from specflow.db import Database
from specflow.planning.knowledge import Knowledge


def open_knowledge(path):
    database = Database(f"sqlite:///{Path(path).as_posix()}")
    database.create_schema()
    store = ReviewStore(database)
    store.migrate()
    return database, Knowledge(SimpleNamespace(store=store))


def child(path, marker):
    database, knowledge = open_knowledge(path)
    original = knowledge.materialize_in_tx

    def barrier(conn, row):
        Path(marker).write_text(
            canonical({"pid": os.getpid(), "row_id": row["id"]}), encoding="utf-8"
        )
        while True:
            time.sleep(0.02)
        return original(conn, row)  # pragma: no cover

    knowledge.materialize_in_tx = barrier
    knowledge.process("review")
    database.engine.dispose()


def test_committed_processing_survives_child_crash_and_materializes_once(tmp_path):
    path, marker = tmp_path / "materialization.sqlite", tmp_path / "barrier.json"
    database, knowledge = open_knowledge(path)
    store = knowledge.store
    proposal = {
        "proposal_key": "task-completion",
        "kind": "experience",
        "text": "Keep constraints",
        "applicability": "Same project and version",
        "source_refs": [],
        "execution_status": "NOT_RUN",
        "project_id": "project",
        "origin_request": "review",
        "origin_input": "input",
        "source_version": "a" * 40,
        "status": "candidate",
    }
    with store.transaction() as conn:
        store.execute(
            conn,
            "INSERT INTO projects(id,name,repository_path,context_version,status) "
            "VALUES ('project','Crash fixture',:path,0,'registered')",
            path=str(tmp_path),
        )
        store.execute(
            conn,
            "INSERT INTO contract_reviews(id,project_id,status,version,created_at,updated_at) "
            "VALUES ('review','project','completed',1,:at,:at)",
            at=now(),
        )
        store.execute(
            conn,
            "INSERT INTO planning_postprocessing VALUES ('post','review','input','pending',:body)",
            body=canonical({"proposal": proposal}),
        )
    stdout_path, stderr_path = tmp_path / "child.stdout", tmp_path / "child.stderr"
    process = None
    try:
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(
                str(Path(value).resolve()) for value in sys.path if value
            )
            process = subprocess.Popen(
                [
                    sys._base_executable if os.name == "nt" else sys.executable,
                    str(Path(__file__).resolve()),
                    "--child",
                    str(path),
                    str(marker),
                ],
                stdout=stdout,
                stderr=stderr,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            deadline = time.monotonic() + 15
            while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert marker.exists(), stderr_path.read_text(encoding="utf-8", errors="replace")
            assert json.loads(marker.read_text(encoding="utf-8"))["pid"] == process.pid
            with store.read() as conn:
                interrupted = store.row(
                    conn, "SELECT status FROM planning_postprocessing WHERE id='post'"
                )["status"]
                entries_before = store.row(
                    conn, "SELECT count(*) AS n FROM project_knowledge_entries"
                )["n"]
            # Terminate solely this owned test child after observing the durable
            # boundary; never address unrelated Python processes or a live DB.
            process.kill()
            returncode = process.wait(timeout=10)
        knowledge.process("review")
        knowledge.process("review")
        with store.read() as conn:
            after = store.row(
                conn, "SELECT status,body FROM planning_postprocessing WHERE id='post'"
            )
            entries_after = store.row(conn, "SELECT count(*) AS n FROM project_knowledge_entries")[
                "n"
            ]
        observation = {
            "child_pid": process.pid,
            "returncode": returncode,
            "barrier": json.loads(marker.read_text(encoding="utf-8")),
            "interrupted_status": interrupted,
            "entries_before": entries_before,
            "restart_status": after["status"],
            "entries_after_two_restart_drains": entries_after,
            "database": str(path),
            "stdout": str(stdout_path),
            "stderr": str(stderr_path),
        }
        (tmp_path / "observation.json").write_text(canonical(observation), encoding="utf-8")
        assert interrupted in ("processing", "pending") and entries_before == 0
        assert after["status"] == "completed", observation
        assert entries_after == 1
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        database.engine.dispose()


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--child":
    child(sys.argv[2], sys.argv[3])
