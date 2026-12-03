"""Real MySQL full-value contracts on new opt-in synthetic databases.

These helper-level cases deliberately mark a fixture transaction as gated; they
do not claim to prove the separate P3 physical instance/write-gate implementation.
"""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from specflow import business_sql
from specflow.business_sql import (
    FULL_VALUE_KEYS,
    FullValueConflict,
    find_full_value,
    insert_full_value,
    validate_mysql_full_value_keys,
)
from specflow.contract_review.impact_ledger import ImpactLedger
from specflow.contract_review.service import ReviewService
from specflow.planning.summaries import Summaries


def seed_locators(conn):
    """Initialize only this test's generated FK fixtures with valid locators."""
    for table, (field, locator, _, _) in FULL_VALUE_KEYS.items():
        rows = conn.execute(text(f"SELECT `{field}` FROM `{table}`")).scalars().all()
        for value in rows:
            conn.execute(
                text(f"UPDATE `{table}` SET `{locator}`=:marker WHERE `{field}`=:value"),
                {"marker": business_sql.full_value_locator(value), "value": value},
            )


@pytest.mark.parametrize("table", list(FULL_VALUE_KEYS))
def test_complete_keys_collision_null_and_startup_refusal(
    mysql_case, insert_mysql_row, monkeypatch, table
):
    case = mysql_case
    case.migrate()
    field, locator, partitions, columns = FULL_VALUE_KEYS[table]
    with case.engine.begin() as conn:
        template = insert_mysql_row(conn, table)
        identity = "row_id" if table == "contract_review_idempotency" else "id"
        conn.execute(
            text(f"DELETE FROM `{table}` WHERE `{identity}`=:id"), {"id": template[identity]}
        )
        seed_locators(conn)
        values = {name: value for name, value in template.items() if name in columns.split()}
        # Long strings, case, trailing spaces, and canonically equivalent Unicode
        # remain five different identities, even with an artificially identical digest.
        base = "长" * (900 if table == "projects" else 5000)
        variants = [base + "A", base + "a", base + "a ", base + "é", base + "e\u0301"]
        original = business_sql.full_value_locator
        monkeypatch.setattr(
            business_sql,
            "full_value_locator",
            lambda value: (
                b"forced collision".ljust(32, b"!") if value in variants else original(value)
            ),
        )

        def record(value):
            result = {**values, field: value}
            if "id" in result:
                result["id"] = str(uuid4())
            return result

        with pytest.raises(RuntimeError, match="active instance write gate"):
            insert_full_value(conn, table, record(variants[0]))
        conn.info["specflow_write_gate_active"] = True
        inserted = []
        for value in variants:
            row = record(value)
            insert_full_value(conn, table, row)
            inserted.append(row)
            observed = find_full_value(conn, table, value, **{k: row[k] for k in partitions})
            assert observed[field] == value
            with pytest.raises(FullValueConflict):
                insert_full_value(conn, table, record(value))
        with pytest.raises(ValueError, match="non-null string"):
            insert_full_value(conn, table, record(None))
        validate_mysql_full_value_keys(conn)

        # Child result references are global, even when the second row has another job.
        if table == "contract_review_child_tasks":
            another = insert_mysql_row(conn, "contract_review_jobs")
            seed_locators(conn)
            row = {**record(variants[0]), "job_id": another["id"]}
            with pytest.raises(FullValueConflict):
                insert_full_value(conn, table, row)
        # The remaining columns are part of these two composite identities.
        if table == "contract_review_idempotency":
            insert_full_value(conn, table, {**record(variants[0]), "key_digest": "f" * 64})
        if table == "contract_review_source_blobs":
            snapshot = insert_mysql_row(conn, "contract_review_snapshots")
            seed_locators(conn)
            insert_full_value(conn, table, {**record(variants[0]), "snapshot_id": snapshot["id"]})

        conn.execute(
            text(f"UPDATE `{table}` SET `{locator}`=:bad WHERE `{field}`=:value"),
            {"bad": b"x" * 32, "value": variants[0]},
        )
        with pytest.raises(RuntimeError, match="LOCATOR_INVALID"):
            validate_mysql_full_value_keys(conn)
        seed_locators(conn)
        duplicate = record(variants[0])
        duplicate[locator] = business_sql.full_value_locator(variants[0])
        conn.execute(
            text(
                f"INSERT INTO `{table}` ("
                + ",".join(f"`{key}`" for key in duplicate)
                + ") VALUES ("
                + ",".join(":" + key for key in duplicate)
                + ")"
            ),
            duplicate,
        )
        with pytest.raises(RuntimeError, match="IDENTITY_DUPLICATE"):
            validate_mysql_full_value_keys(conn)
        conn.info.pop("specflow_write_gate_active")


def test_real_mysql_receipt_reuses_original_status_body_and_rejects_changed_body(mysql_case):
    case = mysql_case
    case.migrate()
    store = SimpleNamespace(
        reserve_records=lambda *args: None,
        execute=lambda conn, statement, **params: conn.execute(text(statement), params),
    )
    service = object.__new__(ReviewService)
    service.store = store
    with case.engine.begin() as conn:
        conn.info["specflow_write_gate_active"] = True
        service.remember(
            conn, "scope" * 2000, "k" * 64, "h" * 64, 202, {"original": [1, None, "x"]}
        )
        assert service.replay(conn, "scope" * 2000, "k" * 64, "h" * 64) == (
            202,
            {"original": [1, None, "x"]},
        )
        with pytest.raises(Exception) as error:
            service.replay(conn, "scope" * 2000, "k" * 64, "changed")
        assert error.value.code == "IDEMPOTENCY_KEY_REUSED"
        assert service.replay(conn, "scope" * 2000 + " ", "k" * 64, "changed") is None
        conn.info.pop("specflow_write_gate_active")


def test_real_mysql_nested_summary_binding_distinguishes_string_number_missing_and_null(
    mysql_case,
    insert_mysql_row,
):
    case = mysql_case
    case.migrate()

    def row(conn, statement, **params):
        value = conn.execute(text(statement), params).mappings().first()
        return dict(value) if value else None

    summaries = Summaries(SimpleNamespace(store=SimpleNamespace(row=row)))
    with case.engine.begin() as conn:
        call = insert_mysql_row(conn, "contract_review_calls")
        conn.execute(
            text("UPDATE contract_review_steps SET role='summary' WHERE id=:id"),
            {"id": call["step_id"]},
        )
        job = row(conn, "SELECT * FROM contract_review_jobs WHERE id=:id", id=call["job_id"])
        request = {
            "id": "123",
            "review_id": job["review_id"],
            "input_id": job["input_id"],
            "body": json.dumps({"job_id": job["id"]}),
        }
        for inner, matches in [
            ({"summary_step_id": "123"}, True),
            ({"summary_step_id": 123}, False),
            ({}, False),
            ({"summary_step_id": None}, False),
        ]:
            payload = {
                "projection": {"payload": {"messages": [{}, {"content": json.dumps(inner)}]}}
            }
            conn.execute(
                text("UPDATE contract_review_calls SET body=:body WHERE id=:id"),
                {"body": json.dumps(payload), "id": call["id"]},
            )
            binding = summaries.call_binding(conn, request)
            assert bool(binding) is matches
            if matches:
                assert binding["call_id"] == call["id"]


def test_real_mysql_recovery_budget_preserves_sqlite_json_storage_classes(
    mysql_case,
    insert_mysql_row,
):
    case = mysql_case
    case.migrate()
    selected, expected = [], set()
    with case.engine.begin() as conn:
        ledger = object.__new__(ImpactLedger)
        ledger.store = SimpleNamespace(transaction=lambda: nullcontext(conn))
        ledger.owner = lambda conn: None
        ledger.reconcile_dead_process = lambda: None
        ledger.settle_time = lambda conn, row, elapsed: selected.append(row["id"])
        for value, matches in [
            (0, False),
            (-1, False),
            (1, True),
            (0.5, True),
            (True, True),
            (False, False),
            (None, False),
            ("0", True),
            ("-1", True),
            ("x", True),
            ([], True),
            ({}, True),
        ]:
            row = insert_mysql_row(
                conn,
                "contract_impact_discoveries",
                status="failed",
                body=json.dumps(
                    {
                        "budget": {"execution_seconds_reserved": value},
                        "started_at": "2026-11-24T00:00:00+00:00",
                    }
                ),
            )
            if matches:
                expected.add(row["id"])
        insert_mysql_row(
            conn,
            "contract_impact_discoveries",
            status="failed",
            body=json.dumps({"budget": {}, "started_at": "2026-11-24T00:00:00+00:00"}),
        )
        ledger.start()
        assert set(selected) == expected
