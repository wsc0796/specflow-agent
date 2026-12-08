"""Five-key races and Project HTTP on the actual registered MySQL write gate."""

import ast
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.business_sql import FULL_VALUE_KEYS, FullValueConflict, insert_full_value
from specflow.contract_review.impact_ledger import ImpactLedger
from specflow.contract_review.shared_ledger import SharedLedger
from specflow.db import Database
from specflow.mysql_migrations_v2 import migrate_runtime_schema


def normalize_seed_locators(conn):
    from specflow.business_sql import full_value_locator

    # Test-generated FK fixtures are initialized before application admission.
    for table, (field, locator, _, _) in FULL_VALUE_KEYS.items():
        for value in conn.execute(text(f"SELECT `{field}` FROM `{table}`")).scalars().all():
            conn.execute(
                text(f"UPDATE `{table}` SET `{locator}`=:marker WHERE `{field}`=:value"),
                {"marker": full_value_locator(value), "value": value},
            )


@pytest.mark.parametrize("table", list(FULL_VALUE_KEYS))
def test_real_database_write_gate_serializes_complete_identity_race(
    mysql_case,
    insert_mysql_row,
    table,
):
    case = mysql_case
    case.migrate()
    registration = migrate_runtime_schema(case.engine, case.registration)["runtime_registration"]
    field, _, _, columns = FULL_VALUE_KEYS[table]
    with case.engine.begin() as conn:
        seeded = insert_mysql_row(conn, table)
        pk = "row_id" if table == "contract_review_idempotency" else "id"
        conn.execute(text(f"DELETE FROM `{table}` WHERE `{pk}`=:pk"), {"pk": seeded[pk]})
        normalize_seed_locators(conn)
        template = {key: value for key, value in seeded.items() if key in columns.split()}
    database = Database(case.engine.url, mysql_test_registration=registration)
    database.start_mysql_runtime()
    database.create_schema()
    barrier = threading.Barrier(2)

    def attempt():
        values = {**template, field: "same exact identity é "}
        if "id" in values:
            values["id"] = str(uuid4())
        barrier.wait(timeout=10)
        try:
            with database.write_session() as session:
                conn = session.connection()
                assert conn.info["specflow_write_gate_active"] is True
                insert_full_value(conn, table, values)
                # MySQL's CLIENT_FOUND_ROWS contract preserves optimistic matched
                # row counts, including a matched assignment that changes nothing.
                assert (
                    conn.execute(
                        text(
                            "UPDATE contract_review_runtime "
                            "SET owner_boot_id=owner_boot_id WHERE id=1"
                        )
                    ).rowcount
                    == 1
                )
            return "inserted"
        except FullValueConflict:
            return "duplicate"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt) for _ in range(2)]
            assert sorted(future.result(timeout=20) for future in futures) == [
                "duplicate",
                "inserted",
            ]
        with case.engine.connect() as conn:
            assert (
                conn.execute(
                    text(f"SELECT count(*) FROM `{table}` WHERE `{field}`=:value"),
                    {"value": "same exact identity é "},
                ).scalar_one()
                == 1
            )
    finally:
        database.close()


def test_real_mysql_project_http_duplicate_and_idempotency_replay(mysql_case, tmp_path):
    case = mysql_case
    case.migrate()
    registration = migrate_runtime_schema(case.engine, case.registration)["runtime_registration"]
    ordinary, idempotent = tmp_path / "ordinary", tmp_path / "idempotent"
    ordinary.mkdir()
    idempotent.mkdir()
    app = create_app(
        database_url=case.engine.url,
        mysql_test_registration=registration,
        security=ApiSecurity(
            api_key="mysql-offline-test-key", allowed_repository_roots=(str(tmp_path),)
        ),
        artifact_root=tmp_path / "artifacts",
        include_run_api=False,
        contract_review_profiles={},
        contract_review_adapter=None,
    )
    with TestClient(app, headers={"X-API-Key": "mysql-offline-test-key"}) as client:
        payload = {"name": "Project", "repository_path": str(ordinary)}
        first = client.post("/api/v1/projects", json=payload)
        assert first.status_code == 201
        assert client.post("/api/v1/projects", json=payload).status_code == 409
        assert "repository_path" not in first.json()
        assert not any(
            "locator" in key or key in {"row_id", "record_order"} for key in first.json()
        )
        payload = {"name": "Idempotent", "repository_path": str(idempotent)}
        headers = {"Idempotency-Key": "project-replay"}
        barrier = threading.Barrier(2)

        def concurrent_create():
            barrier.wait(timeout=10)
            return client.post("/api/v1/projects", json=payload, headers=headers)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(concurrent_create) for _ in range(2)]
            accepted, competing = [future.result(timeout=20) for future in futures]
        assert accepted.status_code == 201
        assert competing.status_code == accepted.status_code
        assert competing.json() == accepted.json()
        replay = client.post("/api/v1/projects", json=payload, headers=headers)
        assert replay.status_code == accepted.status_code
        assert replay.json() == accepted.json()
        changed = client.post(
            "/api/v1/projects", json={**payload, "name": "Changed"}, headers=headers
        )
        assert changed.status_code == 409
        assert changed.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_online_mysql_statements_resolve_against_actual_v2_schema(mysql_case):
    """EXPLAIN only: resolve actual authored SQL without dispatching or writing it."""
    import re

    case = mysql_case
    case.migrate()
    migrate_runtime_schema(case.engine, case.registration)
    groups = {
        "contract_review": (
            "service sources checkpoints decisions retries replay verification impact_service "
            "impact_ledger shared_ledger dynamic_ledger dynamic_runner impact_runner queries api"
        ),
        "planning": (
            "service inputs workflow runner purpose_runner rules knowledge retrieval sources "
            "governance experiences summaries improvements applicability evidence api acceptance "
            "plans questions change_capacity documents"
        ),
        "changes": "service execution",
    }
    statements = set()

    def selected_sql(expression):
        if isinstance(expression, ast.Constant) and isinstance(expression.value, str):
            return expression.value
        if isinstance(expression, ast.Call) and isinstance(expression.func, ast.Name):
            if expression.func.id == "sql_for":
                return selected_sql(expression.args[2])
            if expression.func.id == "text":
                return selected_sql(expression.args[0])
        return None

    for group, names in groups.items():
        for name in names.split():
            path = Path(__file__).resolve().parents[2] / "src/specflow" / group / (name + ".py")
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                expression = None
                if isinstance(node.func, ast.Name) and node.func.id == "text":
                    expression = node.args[0]
                elif isinstance(node.func, ast.Attribute) and node.func.attr in {"row", "execute"}:
                    if len(node.args) > 1:
                        expression = node.args[1]
                statement = selected_sql(expression)
                if statement and statement.startswith(("SELECT", "INSERT", "UPDATE", "DELETE")):
                    statements.add(statement)
    assert len(statements) > 100
    with case.engine.connect() as conn:
        for statement in sorted(statements):
            # Values are synthetic bind placeholders. EXPLAIN never runs these
            # mutations. LIMIT has a numeric grammar rather than SQL NULL.
            params = dict.fromkeys(text(statement)._bindparams)
            for key in re.findall(r"\bLIMIT\s+:(\w+)", statement):
                params[key] = 1
            try:
                conn.execute(text("EXPLAIN " + statement), params).all()
            except Exception as error:
                raise AssertionError("MySQL did not resolve authored SQL: " + statement) from error
        # The shared queue is assembled from authored fragments rather than one
        # static literal; execute its empty-queue branch to verify its UNION alias.
        ledger = object.__new__(SharedLedger)
        ledger.service = SimpleNamespace(planning=SimpleNamespace(profiles={}, read_only=False))
        ledger.store = SimpleNamespace(
            transaction=lambda: nullcontext(conn),
            row=lambda conn, statement, **params: (
                conn.execute(text(statement), params).mappings().first()
            ),
        )
        assert ledger._claim_selected({}) is None


@pytest.mark.parametrize("host", [None, "", "definitely-another-host-" + "0" * 64])
def test_impact_mysql_reconciliation_preserves_unknown_and_foreign_host_slot(monkeypatch, host):
    from specflow.contract_review import process_identity

    process = {"platform": "nt", "pid": 1, "creation_time": 1}
    if host is not None:
        process["host_id"] = host
    call = {"id": "call", "body": json.dumps({"process": process})}
    conn = SimpleNamespace(dialect=SimpleNamespace(name="mysql"))
    ledger = object.__new__(ImpactLedger)
    ledger.owner = lambda conn: {"slot_discovery_call_id": "call"}
    ledger.store = SimpleNamespace(
        read=lambda: nullcontext(conn),
        row=lambda *args, **kwargs: call,
    )

    def forbidden_settlement(*args, **kwargs):
        raise AssertionError("Unknown or foreign host is not proof of local process exit")

    ledger.settle_call = forbidden_settlement
    monkeypatch.setattr(process_identity, "original_process_exited", lambda process: True)
    monkeypatch.setattr(
        "specflow.contract_review.impact_ledger.original_process_exited",
        lambda process: True,
    )
    ledger.reconcile_dead_process()
