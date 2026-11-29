"""Conservative MySQL 8.4 catalog signatures; unknown expression forms refuse."""

import re

from sqlalchemy import text

from specflow.mysql_schema import COLLATION


def _outer(value):
    value = value.strip()
    while value.startswith("(") and value.endswith(")"):
        depth, quoted, wraps = 0, False, True
        for i, char in enumerate(value):
            if char == "'":
                quoted = not quoted
            if not quoted:
                depth += (char == "(") - (char == ")")
            if depth == 0 and i != len(value) - 1:
                wraps = False
                break
        if not wraps:
            break
        value = value[1:-1].strip()
    return value


def _quoted(value):
    value = _outer(value)
    # MySQL 8.4 INFORMATION_SCHEMA renders the frozen CHECK status literals as
    # _utf8mb4\'value\'. Only unwrap this exact display form, without treating
    # arbitrary backslash escapes or altered expressions as equivalent.
    escaped = re.fullmatch(r"(?:_utf8mb4)?\\'([^\\']*)\\'", value, re.I)
    if escaped:
        return escaped[1]
    match = re.fullmatch(r"(?:_utf8mb4)?'((?:''|[^'])*)'", value, re.I)
    if not match:
        raise ValueError("Unrecognized catalog string literal")
    return match[1].replace("''", "'")


def condition_signature(expression):
    value = _outer(expression)
    comparison = re.fullmatch(r"`?([a-z_]+)`?\s*(>=|>|=)\s*(-?\d+)", value, re.I)
    if comparison:
        return [comparison[1].lower(), comparison[2], int(comparison[3])]
    equality = re.fullmatch(r"`?([a-z_]+)`?\s*=\s*(.+)", value, re.I)
    if equality:
        # MySQL renders the singleton IN('running') CASE as = 'running'.
        return [equality[1].lower(), "in", [_quoted(equality[2])]]
    membership = re.fullmatch(r"`?([a-z_]+)`?\s+IN\s*\((.*)\)", value, re.I)
    if membership:
        # The frozen status vocabularies contain neither commas nor escapes.
        return [membership[1].lower(), "in", [_quoted(v.strip()) for v in membership[2].split(",")]]
    raise ValueError("Unrecognized CHECK expression; refusing normalization")


def generated_signature(expression):
    match = re.fullmatch(
        r"CASE\s+WHEN\s+(.*?)\s+THEN\s+`?([a-z_]+)`?\s+ELSE\s+NULL\s+END",
        _outer(expression),
        re.I,
    )
    if not match:
        raise ValueError("Unrecognized generated expression")
    return ["case", condition_signature(match[1]), match[2].lower(), None]


def _default_signature(value, kind):
    if value is None:
        return None
    if kind == "BIGINT":
        if not re.fullmatch(r"-?\d+", str(value)):
            raise ValueError("Unrecognized integer default")
        return {"kind": "integer", "value": int(value)}
    if kind == "DATETIME(6)":
        if str(value).lower() != "current_timestamp(6)":
            raise ValueError("Unrecognized DATETIME default")
        return {"kind": "timestamp"}
    return {"kind": "literal", "value": _quoted(str(value)) if kind == "LONGTEXT" else str(value)}


def expected_signature(table):
    columns = []
    for number, column in enumerate(table["columns"], 1):
        default = column["server_default"]
        columns.append(
            {
                "name": column["name"],
                "ordinal": number,
                "type": column["type"].lower(),
                "nullable": column["nullable"],
                "default": default,
                "charset": column["charset"],
                "collation": column["collation"],
                "auto_increment": column["auto_increment"],
                "generated": generated_signature(column["generated"])
                if column["generated"]
                else None,
                "generation_kind": "stored" if column["generated"] else None,
                "default_generated": bool(
                    default and (default["kind"] == "timestamp" or column["type"] == "LONGTEXT")
                ),
                "onupdate": None,
            }
        )
    return {
        "engine": "INNODB",
        "collation": COLLATION,
        "table_type": "BASE TABLE",
        "columns": columns,
        "indexes": sorted(table["indexes"], key=lambda x: x["name"]),
        "foreign_keys": sorted(
            [{**f, "target_schema": "SELF"} for f in table["foreign_keys"]], key=lambda x: x["name"]
        ),
        "checks": sorted(
            [
                {
                    "name": c["name"],
                    "condition": condition_signature(c["expression"]),
                    "enforced": c["enforced"],
                }
                for c in table["checks"]
            ],
            key=lambda x: x["name"],
        ),
    }


def _rows(conn, sql, table):
    return conn.execute(text(sql), {"table": table}).mappings().all()


def actual_signature(conn, table):
    table_rows = _rows(
        conn,
        "SELECT ENGINE,TABLE_COLLATION,TABLE_TYPE FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:table",
        table,
    )
    if not table_rows:
        return None
    head = table_rows[0]
    columns = []
    for col in _rows(
        conn,
        "SELECT COLUMN_NAME,ORDINAL_POSITION,COLUMN_TYPE,IS_NULLABLE,COLUMN_DEFAULT,"
        "CHARACTER_SET_NAME,COLLATION_NAME,EXTRA,GENERATION_EXPRESSION "
        "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:table "
        "ORDER BY ORDINAL_POSITION",
        table,
    ):
        extra = col["EXTRA"].lower()
        # Every remaining extra token is meaningful; do not silently ignore it.
        rest = (
            extra.replace("auto_increment", "")
            .replace("default_generated", "")
            .replace("stored generated", "")
            .strip()
        )
        if rest:
            raise ValueError("Unexpected column EXTRA; structure drift")
        kind = col["COLUMN_TYPE"].upper()
        columns.append(
            {
                "name": col["COLUMN_NAME"],
                "ordinal": col["ORDINAL_POSITION"],
                "type": kind.lower(),
                "nullable": col["IS_NULLABLE"] == "YES",
                "default": _default_signature(col["COLUMN_DEFAULT"], kind),
                "charset": col["CHARACTER_SET_NAME"],
                "collation": col["COLLATION_NAME"],
                "auto_increment": "auto_increment" in extra,
                "generated": generated_signature(col["GENERATION_EXPRESSION"])
                if col["GENERATION_EXPRESSION"]
                else None,
                "generation_kind": "stored" if "stored generated" in extra else None,
                "default_generated": "default_generated" in extra,
                "onupdate": None,
            }
        )
    index_groups = {}
    for row in _rows(
        conn,
        "SELECT INDEX_NAME,NON_UNIQUE,SEQ_IN_INDEX,COLUMN_NAME,SUB_PART,COLLATION,"
        "INDEX_TYPE,EXPRESSION FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:table ORDER BY INDEX_NAME,SEQ_IN_INDEX",
        table,
    ):
        if row["EXPRESSION"] is not None:
            raise ValueError("Unexpected functional index")
        item = index_groups.setdefault(
            row["INDEX_NAME"],
            {
                "name": row["INDEX_NAME"],
                "unique": not bool(row["NON_UNIQUE"]),
                "columns": [],
                "prefix_lengths": [],
                "directions": [],
                "type": row["INDEX_TYPE"],
            },
        )
        item["columns"].append(row["COLUMN_NAME"])
        item["prefix_lengths"].append(row["SUB_PART"])
        item["directions"].append(row["COLLATION"])
    foreign_groups = {}
    for row in _rows(
        conn,
        "SELECT k.CONSTRAINT_NAME,k.COLUMN_NAME,k.REFERENCED_TABLE_SCHEMA,"
        "k.REFERENCED_TABLE_NAME,k.REFERENCED_COLUMN_NAME,r.UPDATE_RULE,r.DELETE_RULE,"
        "k.REFERENCED_TABLE_SCHEMA=DATABASE() AS SELF_SCHEMA "
        "FROM information_schema.KEY_COLUMN_USAGE k "
        "JOIN information_schema.REFERENTIAL_CONSTRAINTS r "
        "ON r.CONSTRAINT_SCHEMA=k.CONSTRAINT_SCHEMA "
        "AND r.CONSTRAINT_NAME=k.CONSTRAINT_NAME AND r.TABLE_NAME=k.TABLE_NAME "
        "WHERE k.TABLE_SCHEMA=DATABASE() AND k.TABLE_NAME=:table "
        "AND k.REFERENCED_TABLE_NAME IS NOT NULL "
        "ORDER BY k.CONSTRAINT_NAME,k.ORDINAL_POSITION",
        table,
    ):
        item = foreign_groups.setdefault(
            row["CONSTRAINT_NAME"],
            {
                "name": row["CONSTRAINT_NAME"],
                "columns": [],
                "target_table": row["REFERENCED_TABLE_NAME"],
                "target_columns": [],
                "update_rule": row["UPDATE_RULE"],
                "delete_rule": row["DELETE_RULE"],
                "target_schema": "SELF" if row["SELF_SCHEMA"] else row["REFERENCED_TABLE_SCHEMA"],
            },
        )
        item["columns"].append(row["COLUMN_NAME"])
        item["target_columns"].append(row["REFERENCED_COLUMN_NAME"])
    checks = [
        {
            "name": row["CONSTRAINT_NAME"],
            "condition": condition_signature(row["CHECK_CLAUSE"]),
            "enforced": row["ENFORCED"] == "YES",
        }
        for row in _rows(
            conn,
            "SELECT t.CONSTRAINT_NAME,t.ENFORCED,c.CHECK_CLAUSE "
            "FROM information_schema.TABLE_CONSTRAINTS t "
            "JOIN information_schema.CHECK_CONSTRAINTS c "
            "ON c.CONSTRAINT_SCHEMA=t.CONSTRAINT_SCHEMA AND c.CONSTRAINT_NAME=t.CONSTRAINT_NAME "
            "WHERE t.TABLE_SCHEMA=DATABASE() AND t.TABLE_NAME=:table AND t.CONSTRAINT_TYPE='CHECK' "
            "ORDER BY t.CONSTRAINT_NAME",
            table,
        )
    ]
    return {
        "engine": (head["ENGINE"] or "").upper(),
        "collation": head["TABLE_COLLATION"],
        "table_type": head["TABLE_TYPE"],
        "columns": columns,
        "indexes": sorted(index_groups.values(), key=lambda x: x["name"]),
        "foreign_keys": sorted(foreign_groups.values(), key=lambda x: x["name"]),
        "checks": checks,
    }
