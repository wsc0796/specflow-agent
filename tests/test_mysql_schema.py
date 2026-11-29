"""P2 source coverage and explicit target contracts, without any live DB."""

from copy import deepcopy

import pytest
from sqlalchemy import create_engine

from specflow.contract_review.common import digest
from specflow.contract_review.store import MIGRATIONS
from specflow.db import Base
from specflow.mysql_schema import create_table_sql, load_catalog, migration_plan, ordered_tables
from specflow.mysql_schema_signatures import (
    condition_signature,
    expected_signature,
    generated_signature,
)


def test_catalog_covers_final_sqlite_source_columns_and_seeds():
    catalog = load_catalog()
    target = {t["name"]: t for t in catalog["tables"]}
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for _, statements in MIGRATIONS:
            for statement in statements:
                conn.exec_driver_sql(statement)
        tables = conn.exec_driver_sql("SELECT name,sql FROM sqlite_master WHERE type='table'").all()
        assert len(tables) == 53
        source_columns = 0
        for name, sql in tables:
            if name == catalog["replaced_source_ledger"]:
                assert name not in target
                continue
            assert target[name]["source_sql"] == sql
            original = conn.exec_driver_sql(f'PRAGMA table_info("{name}")').mappings().all()
            mapped = {c["name"]: c for c in target[name]["columns"] if c["source"] is not None}
            assert set(mapped) == {c["name"] for c in original}
            source_columns += len(original)
            for col in original:
                assert mapped[col["name"]]["source"] == {
                    "type": col["type"],
                    "nullable": not bool(col["notnull"]),
                    "primary_key_order": col["pk"],
                    "server_default_sql": col["dflt_value"],
                }
        assert source_columns == 346
        for seed in catalog["seeds"]:
            row = conn.exec_driver_sql(f"SELECT * FROM {seed['table']}").mappings().one()
            assert dict(row) == seed["values"]
    assert catalog["source_checksums"] == [
        {"version": v, "checksum": digest(s)} for v, s in MIGRATIONS
    ]
    assert len(target) == 52
    engine.dispose()


def test_all_foreign_keys_keep_exact_types_collations_and_order():
    catalog = load_catalog()
    tables = {t["name"]: t for t in catalog["tables"]}
    evidence = {item["field"]: item for item in catalog["identity_generators"]}
    for table in tables.values():
        cols = {c["name"]: c for c in table["columns"]}
        for foreign in table["foreign_keys"]:
            referenced = {c["name"]: c for c in tables[foreign["target_table"]]["columns"]}
            for local, remote in zip(foreign["columns"], foreign["target_columns"], strict=True):
                assert foreign["target_table"] + "." + remote in evidence
                assert [cols[local][k] for k in ("type", "charset", "collation")] == [
                    referenced[remote][k] for k in ("type", "charset", "collation")
                ]
    answers = tables["planning_answers"]
    assert any(
        f["columns"] == ["review_id", "question_id", "question_revision"]
        and f["target_columns"] == ["review_id", "question_id", "revision"]
        for f in answers["foreign_keys"]
    )


def test_long_logical_keys_are_explicitly_not_claimed_unique():
    catalog = load_catalog()
    tables = {t["name"]: t for t in catalog["tables"]}
    expected = {
        "projects",
        "contract_review_source_blobs",
        "contract_review_idempotency",
        "contract_review_child_tasks",
        "planning_governance_records",
    }
    assert {t["name"] for t in tables.values() if t["logical_constraints"]} == expected
    for name in expected:
        table = tables[name]
        assert all(
            c["requires_p3_serialized_full_value_check"] for c in table["logical_constraints"]
        )
        locator = next(i for i in table["indexes"] if i["name"] == "ix_full_value_locator")
        assert locator["unique"] is False
        assert all(p is None for p in locator["prefix_lengths"])
    assert (
        next(c for c in tables["projects"]["columns"] if c["name"] == "repository_path")["type"]
        == "VARCHAR(1024)"
    )
    assert (
        next(c for c in tables["contract_review_idempotency"]["columns"] if c["name"] == "scope")[
            "type"
        ]
        == "LONGTEXT"
    )


def test_capacity_and_generated_constraints_and_client_defaults_are_explicit():
    tables = {t["name"]: t for t in load_catalog()["tables"]}
    for name in ["contract_review_capacity", "contract_review_runtime", "change_storage_capacity"]:
        assert not next(c for c in tables[name]["columns"] if c["name"] == "id")["auto_increment"]
    project = {c["name"]: c for c in tables["projects"]["columns"]}
    assert project["status"]["client_default"] == {"kind": "scalar", "value": "registered"}
    assert project["status"]["server_default"] is None
    assert project["updated_at"]["client_onupdate"] == {"kind": "sql", "expression": "now()"}
    assert project["updated_at"]["server_onupdate"] is None
    active = next(c for c in tables["change_executions"]["columns"] if c["generated"])
    assert generated_signature(active["generated"])[1] == [
        "status",
        "in",
        ["queued", "running", "unknown"],
    ]
    pending = next(
        i for i in tables["planning_requests"]["indexes"] if i["name"] == "planning_pending"
    )
    assert pending["unique"] is False
    assert all(c["type"] != "FLOAT" for t in tables.values() for c in t["columns"])


def test_target_ddl_is_deterministic_and_fk_creation_is_topological():
    catalog = load_catalog()
    seen = set()
    for table in ordered_tables(catalog):
        assert all(
            f["target_table"] == table["name"] or f["target_table"] in seen
            for f in table["foreign_keys"]
        )
        sql = create_table_sql(table)
        assert "IF NOT EXISTS" not in sql and "REPLACE" not in sql
        assert "utf8mb4_0900_bin" in sql
        assert all(x is None for idx in table["indexes"] for x in idx["prefix_lengths"])
        expected_signature(table)
        seen.add(table["name"])
    plan = migration_plan(catalog)
    assert len(plan["steps"]) == 55
    assert plan == migration_plan(deepcopy(catalog))
    changed = deepcopy(catalog)
    changed["tables"][0]["columns"][1]["nullable"] = True
    assert migration_plan(changed)["plan_checksum"] != plan["plan_checksum"]


@pytest.mark.parametrize(
    "actual,expected",
    [
        ("(`id` = 1)", "id=1"),
        (
            r"(`status` in (_utf8mb4\'started\',_utf8mb4\'applied\'))",
            "status IN ('started','applied')",
        ),
        (r"(`status` = _utf8mb4\'running\')", "status IN ('running')"),
    ],
)
def test_only_observed_mysql_display_forms_are_normalized(actual, expected):
    assert condition_signature(actual) == condition_signature(expected)


@pytest.mark.parametrize(
    "value", ["id=1 OR id=2", "id+1>0", "status IN ('running,queued')", "id<>1"]
)
def test_unknown_expression_shapes_are_not_silently_normalized(value):
    with pytest.raises(ValueError):
        condition_signature(value)
