"""Opt-in real MySQL P2 tests; every case allocates a fresh registered DB/user."""

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from specflow.mysql_migrations import migrate_schema
from specflow.mysql_schema import identifier, load_catalog


def pytest_addoption(parser):
    parser.addoption("--mysql-p2-evidence-root", default=None)
    parser.addoption("--mysql-p2-source-reference", default=None)


@pytest.fixture(scope="session")
def mysql_p2_factory(request):
    root_value = request.config.getoption("--mysql-p2-evidence-root", default=None)
    source_value = request.config.getoption("--mysql-p2-source-reference", default=None)
    if root_value is None:
        pytest.skip("P2 real MySQL tests require an explicitly allocated new evidence root")
    if source_value is None:
        raise pytest.UsageError("--mysql-p2-source-reference is required for real P2 tests")
    root = Path(root_value)
    root.mkdir()  # Never reuse/overwrite a previous batch.
    script = Path(__file__).resolve().parents[2] / "scripts/mysql_schema_probe.py"
    spec = importlib.util.spec_from_file_location("mysql_schema_probe_real_tests", script.resolve())
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._secure(root)
    engines = []
    catalog = {t["name"]: t for t in load_catalog()["tables"]}

    def allocate(label="case"):
        directory = root / (label + "-" + uuid4().hex[:12])
        module.register_database(directory, Path(source_value))
        engine, registration = module.registered_engine(directory)
        engines.append(engine)
        return SimpleNamespace(
            engine=engine,
            registration=registration,
            directory=directory,
            migrate=lambda **kw: migrate_schema(engine, registration, **kw),
            catalog=catalog,
        )

    yield allocate
    for engine in engines:
        engine.dispose()


@pytest.fixture
def mysql_case(mysql_p2_factory, request):
    return mysql_p2_factory(request.node.originalname or request.node.name)


@pytest.fixture
def insert_mysql_row():
    """Create synthetic legal FK trees; no app/provider/owner initialization."""
    catalog = {t["name"]: t for t in load_catalog()["tables"]}

    def insert(conn, name, **supplied):
        table = catalog[name]
        values = dict(supplied)
        # Composite foreign keys must be filled together, before shorter aliases.
        for foreign in sorted(table["foreign_keys"], key=lambda f: -len(f["columns"])):
            cols = {c["name"]: c for c in table["columns"]}
            required = all(not cols[c]["nullable"] for c in foreign["columns"])
            if not required or all(c in values for c in foreign["columns"]):
                continue
            partial = {
                remote: values[local]
                for local, remote in zip(foreign["columns"], foreign["target_columns"], strict=True)
                if local in values
            }
            referenced = insert(conn, foreign["target_table"], **partial)
            for local, remote in zip(foreign["columns"], foreign["target_columns"], strict=True):
                values[local] = referenced[remote]
        for col in table["columns"]:
            if (
                col["name"] in values
                or col["nullable"]
                or col["generated"]
                or col["auto_increment"]
                or col["server_default"]
            ):
                continue
            kind = col["type"]
            if kind == "BIGINT":
                value = 1
            elif kind == "DATETIME(6)":
                value = datetime.now(UTC).replace(tzinfo=None)
            elif kind == "JSON":
                value = "{}"
            elif kind in {"LONGBLOB", "BINARY(32)"}:
                value = b"test bytes" if kind == "LONGBLOB" else bytes.fromhex(uuid4().hex * 2)
            elif col["name"] == "status":
                value = (
                    "reserved"
                    if name == "change_storage_reservations"
                    else "accepted"
                    if name == "contract_review_replay_bindings"
                    else "completed"
                )
            elif col["name"] == "kind" and name == "contract_review_replay_bindings":
                value = "model"
            elif col["name"] == "created_at":
                value = "2026-11-24T01:02:03.123456Z"
            else:
                value = str(uuid4()) if kind == "VARCHAR(36)" else uuid4().hex
            values[col["name"]] = value
        fields = ",".join(identifier(c) for c in values)
        placeholders = ",".join(":" + c for c in values)
        result = conn.execute(
            text(f"INSERT INTO {identifier(name)} ({fields}) VALUES ({placeholders})"), values
        )
        for col in table["columns"]:
            if col["auto_increment"] and col["name"] not in values:
                values[col["name"]] = result.lastrowid
        return values

    return insert


def write_json_exclusive(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, default=str)
