"""Explicit online SQL choices and the five full-value identities.

Locators narrow a lookup; only the complete, unchanged Python string is identity.
The instance write gate serializes the check and INSERT on one physical session.
This module never translates arbitrary SQL or retries a transaction.
"""

import hashlib

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

# table: (full-value column, locator column, other identity columns, business columns)
FULL_VALUE_KEYS = {
    "projects": (
        "repository_path",
        "repository_path_locator",
        (),
        "id name repository_path latest_scan_id context_version status created_at updated_at",
    ),
    "contract_review_source_blobs": (
        "path",
        "path_locator",
        ("snapshot_id",),
        "id snapshot_id path roles raw_bytes body_hash",
    ),
    "contract_review_idempotency": (
        "scope",
        "scope_locator",
        ("key_digest",),
        "scope key_digest payload_hash status_code response created_at",
    ),
    "contract_review_child_tasks": (
        "result_ref",
        "result_ref_locator",
        (),
        "id job_id parent_call_id result_ref status body latest_review",
    ),
    "planning_governance_records": (
        "identity_key",
        "identity_key_locator",
        (),
        "id project_id review_id input_id kind status revision identity_key body created_at",
    ),
}


class FullValueConflict(IntegrityError):
    """Same complete logical identity already exists; not a digest collision."""

    def __init__(self):
        super().__init__("Full-value identity already exists", {}, ValueError("duplicate identity"))


def is_mysql(conn):
    return conn.dialect.name == "mysql"


def sql_for(conn, sqlite, mysql):
    """Choose two explicitly authored statements at the call site."""
    return mysql if is_mysql(conn) else sqlite


def full_value_locator(value):
    if not isinstance(value, str):
        raise ValueError("Full-value identity must be a non-null string")
    return hashlib.sha256(value.encode("utf-8")).digest()


def _require_gate(conn):
    if conn.info.get("specflow_write_gate_active") is not True:
        raise RuntimeError("Full-value identity requires the active instance write gate")


def find_full_value(conn, table, value, **partition):
    column, locator, partition_columns, columns = FULL_VALUE_KEYS[table]
    if set(partition) != set(partition_columns):
        raise ValueError("Invalid full-value identity partition")
    params = {"full_value": value, **partition}
    if is_mysql(conn):
        params["locator"] = full_value_locator(value)
        predicates = [f"`{locator}`=:locator"]
    else:
        predicates = [f"`{column}`=:full_value"]
    predicates += [f"`{name}`=:{name}" for name in partition_columns]
    rows = conn.execute(
        text(
            "SELECT "
            + ",".join(f"`{name}`" for name in columns.split())
            + f" FROM `{table}` WHERE "
            + " AND ".join(predicates)
        ),
        params,
    ).mappings()
    # The digest is not identity, and SQL collation is not Python string equality.
    return next((dict(row) for row in rows if row[column] == value), None)


def insert_full_value(conn, table, values, *, execute=None):
    column, locator, partitions, columns = FULL_VALUE_KEYS[table]
    allowed = set(columns.split())
    if not set(values) <= allowed or column not in values:
        raise ValueError("Invalid full-value business columns")
    params = dict(values)
    if is_mysql(conn):
        _require_gate(conn)
        value = values[column]
        marker = full_value_locator(value)
        if find_full_value(conn, table, value, **{name: values[name] for name in partitions}):
            raise FullValueConflict()
        params[locator] = marker
    names = list(params)
    statement = (
        f"INSERT INTO {table} ("
        + ",".join(f"`{name}`" for name in names)
        + ") VALUES ("
        + ",".join(":" + name for name in names)
        + ")"
    )
    if execute is not None:
        return execute(conn, statement, **params)
    return conn.execute(text(statement), params)


def validate_mysql_full_value_keys(conn):
    """Fail closed on malformed locators or duplicate complete identities."""
    if not is_mysql(conn):
        return
    _require_gate(conn)
    for table, (column, locator, partitions, _) in FULL_VALUE_KEYS.items():
        seen = set()
        names = [column, locator, *partitions]
        result = conn.execute(
            text("SELECT " + ",".join(f"`{name}`" for name in names) + f" FROM `{table}`")
        ).mappings()
        for row in result:
            value = row[column]
            if not isinstance(value, str) or row[locator] != full_value_locator(value):
                raise RuntimeError("MYSQL_FULL_VALUE_LOCATOR_INVALID: " + table)
            identity = (value, *(row[name] for name in partitions))
            if identity in seen:
                raise RuntimeError("MYSQL_FULL_VALUE_IDENTITY_DUPLICATE: " + table)
            seen.add(identity)


def ensure_row(conn, table, values, identity):
    """Insert if this explicit expected key is absent; propagate all other errors."""
    allowed = {
        "project_contract_rulesets": ("project_id", "version"),
        "project_governance_policies": ("project_id", "asset_id", "active_version_id", "version"),
        "planning_retrieval_indexes": ("input_id", "status", "body"),
    }
    keys = {
        "project_contract_rulesets": ("project_id",),
        "project_governance_policies": ("project_id", "asset_id"),
        "planning_retrieval_indexes": ("input_id",),
    }
    if set(values) != set(allowed[table]) or set(identity) != set(keys[table]):
        raise ValueError("Invalid expected insert key")
    if is_mysql(conn):
        _require_gate(conn)
    where = " AND ".join(f"`{key}`=:{key}" for key in identity)
    if conn.execute(text(f"SELECT 1 FROM `{table}` WHERE {where}"), identity).first():
        return
    # The instance gate (SQLite BEGIN IMMEDIATE / MySQL physical owner) protects
    # this existence check. Never swallow length, NOT NULL, FK, or other conflicts.
    conn.execute(
        text(
            f"INSERT INTO `{table}` ("
            + ",".join(f"`{name}`" for name in values)
            + ") VALUES ("
            + ",".join(":" + name for name in values)
            + ")"
        ),
        values,
    )
