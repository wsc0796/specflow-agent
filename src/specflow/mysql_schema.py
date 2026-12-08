"""Explicit P2 target catalog. This does not translate or enable business SQL."""

import hashlib
import json
from importlib.resources import files

CHARSET = "utf8mb4"
COLLATION = "utf8mb4_0900_bin"
VERSIONS = "specflow_mysql_schema_versions"
STEPS = "specflow_mysql_schema_steps"


def checksum(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def load_catalog():
    return json.loads(files("specflow").joinpath("mysql_schema_catalog.json").read_text("utf-8"))


def identifier(value):
    if not value or not all(c.isascii() and (c.isalnum() or c == "_") for c in value):
        raise ValueError("Catalog identifier is invalid")
    return f"`{value}`"


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def create_table_sql(table):
    clauses = []
    for column in table["columns"]:
        part = f"{identifier(column['name'])} {column['type']}"
        if column.get("charset"):
            part += f" CHARACTER SET {column['charset']} COLLATE {column['collation']}"
        if column.get("generated"):
            part += f" GENERATED ALWAYS AS ({column['generated']}) STORED"
        else:
            part += " NULL" if column["nullable"] else " NOT NULL"
            default = column.get("server_default")
            if default:
                if default["kind"] == "timestamp":
                    part += " DEFAULT CURRENT_TIMESTAMP(6)"
                elif default["kind"] == "integer":
                    part += f" DEFAULT {int(default['value'])}"
                elif default["kind"] == "literal":
                    value = literal(default["value"])
                    part += (
                        f" DEFAULT ({value})"
                        if column["type"] == "LONGTEXT"
                        else f" DEFAULT {value}"
                    )
                else:
                    raise ValueError("Unknown catalog default")
            if column.get("auto_increment"):
                part += " AUTO_INCREMENT"
        clauses.append(part)
    for index in table["indexes"]:
        columns = ",".join(identifier(c) for c in index["columns"])
        if index["name"] == "PRIMARY":
            clauses.append(f"PRIMARY KEY ({columns})")
        else:
            kind = "UNIQUE KEY" if index["unique"] else "KEY"
            clauses.append(f"{kind} {identifier(index['name'])} ({columns})")
    for foreign in table["foreign_keys"]:
        columns = ",".join(identifier(c) for c in foreign["columns"])
        target = ",".join(identifier(c) for c in foreign["target_columns"])
        clauses.append(
            f"CONSTRAINT {identifier(foreign['name'])} FOREIGN KEY ({columns}) "
            f"REFERENCES {identifier(foreign['target_table'])} ({target}) "
            "ON DELETE RESTRICT ON UPDATE RESTRICT"
        )
    for check in table["checks"]:
        clauses.append(
            f"CONSTRAINT {identifier(check['name'])} CHECK ({check['expression']}) ENFORCED"
        )
    return (
        f"CREATE TABLE {identifier(table['name'])} ("
        + ", ".join(clauses)
        + f") ENGINE=InnoDB DEFAULT CHARSET={CHARSET} COLLATE={COLLATION}"
    )


def ordered_tables(catalog):
    pending = {t["name"]: t for t in catalog["tables"]}
    result = []
    while pending:
        completed = {t["name"] for t in result}
        ready = sorted(
            name
            for name, table in pending.items()
            if all(
                f["target_table"] == name or f["target_table"] in completed
                for f in table["foreign_keys"]
            )
        )
        if not ready:
            raise ValueError("Catalog has a cross-table FK cycle")
        result.extend(pending.pop(name) for name in ready)
    return result


def migration_plan(catalog=None):
    catalog = load_catalog() if catalog is None else catalog
    steps = []
    for table in ordered_tables(catalog):
        steps.append(
            {
                "id": "table:" + table["name"],
                "kind": "ddl",
                "table": table["name"],
                "sql": create_table_sql(table),
                "postcondition": table,
            }
        )
    for seed in catalog["seeds"]:
        steps.append({"id": "seed:" + seed["table"], "kind": "seed", **seed})
    for step in steps:
        step["checksum"] = checksum(step)
    return {
        "version": 1,
        "source_checksum": checksum(catalog["source_checksums"]),
        "plan_checksum": checksum({"catalog": catalog, "steps": steps}),
        "steps": steps,
        "ledger_tables": catalog["ledger_tables"],
        "catalog": catalog,
    }
