"""Keep physical MySQL helper columns out of wildcard business row mappings."""

import re

from specflow.mysql_migrations_v2 import ORDER_TABLES
from specflow.mysql_schema import load_catalog

_AUXILIARY = {
    table["name"]: {column["name"] for column in table["columns"] if column["source"] is None}
    for table in load_catalog()["tables"]
}
for _name in ORDER_TABLES:
    _AUXILIARY[_name].add("record_order")


def _wildcard(statement):
    projection = re.match(r"\s*SELECT\s+(.*?)\bFROM\b", str(statement), re.I | re.S)
    return bool(projection and "*" in projection[1])


def _physical_keys(connection, result, statement):
    if connection.dialect.name != "mysql" or not _wildcard(statement):
        return set()
    fields = getattr(getattr(getattr(result, "cursor", None), "_result", None), "fields", ())
    # The frozen PyMySQL driver supplies original table/column names even for
    # aliases. A normal contract_reviews.active_job_id is NOT a child helper.
    return {
        field.name for field in fields if field.org_name in _AUXILIARY.get(field.org_table, set())
    }


def first_mapping(connection, result, statement):
    physical = _physical_keys(connection, result, statement)
    row = result.mappings().first()
    if row is None or not physical:
        return row
    return {key: value for key, value in row.items() if key not in physical}


def all_mappings(connection, result, statement):
    physical = _physical_keys(connection, result, statement)
    rows = result.mappings().all()
    if not physical:
        return rows
    return [{key: value for key, value in row.items() if key not in physical} for row in rows]
