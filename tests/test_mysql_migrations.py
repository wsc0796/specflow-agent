"""P2 preflight/output boundaries must fail before external effects."""

import importlib.util
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest

from specflow.mysql_migrations import MigrationRefusal, canonical_lock_name, migrate_schema
from specflow.mysql_schema import migration_plan


@pytest.fixture
def registration():
    return {
        "purpose": "specflow-mysql-p2-schema-tests",
        "registered_empty": True,
        "registration_id": "a" * 32,
        "server_uuid": "a" * 8 + "-" + "a" * 4 + "-" + "a" * 4 + "-" + "a" * 4 + "-" + "a" * 12,
        "database": "specflow_p2_" + "a" * 12,
    }


@pytest.fixture
def schema_script():
    path = Path(__file__).resolve().parents[1] / "scripts/mysql_schema_probe.py"
    spec = importlib.util.spec_from_file_location("mysql_schema_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_unregistered_database_refuses_before_engine(registration):
    registration["database"] = "specflow_p1_probe"
    engine = Mock()
    with pytest.raises(MigrationRefusal, match="DATABASE_NOT_REGISTERED"):
        migrate_schema(engine, registration)
    engine.connect.assert_not_called()


def test_mutated_step_without_new_checksum_refuses_before_engine(registration):
    plan = deepcopy(migration_plan())
    plan["steps"][0]["sql"] = "DROP TABLE projects"
    engine = Mock()
    with pytest.raises(MigrationRefusal, match="PLAN_NOT_SELF_CONSISTENT"):
        migrate_schema(engine, registration, plan=plan)
    engine.connect.assert_not_called()


def test_lock_identity_uses_server_and_database_not_account_or_url():
    lock = canonical_lock_name("server", "database")
    assert lock == canonical_lock_name("server", "database")
    assert lock != canonical_lock_name("server", "other")
    assert len(lock) <= 64 and "@" not in lock


def test_migration_result_existing_or_competing_file_preserved_before_engine(
    tmp_path, monkeypatch, schema_script
):
    output = tmp_path / "result.json"
    original = b"prior evidence\x00\xff"
    output.write_bytes(original)
    engine = Mock()
    monkeypatch.setattr(schema_script, "registered_engine", engine)
    with pytest.raises(FileExistsError):
        schema_script.migrate_registered(tmp_path / "unused", output)
    assert output.read_bytes() == original
    engine.assert_not_called()


def test_new_database_registration_refuses_existing_directory_before_docker(
    tmp_path, monkeypatch, schema_script
):
    directory = tmp_path / "existing"
    directory.mkdir()
    marker = directory / "connection.json"
    marker.write_bytes(b"old private config")
    docker = Mock()
    monkeypatch.setattr(schema_script, "_docker", docker)
    with pytest.raises(FileExistsError):
        schema_script.register_database(directory, tmp_path / "unused")
    assert marker.read_bytes() == b"old private config"
    docker.assert_not_called()


def test_registration_output_race_refuses_before_docker(tmp_path, monkeypatch, schema_script):
    directory = tmp_path / "new"
    marker = directory / "registration.json"
    original_open = Path.open
    original = b"competing writer evidence"

    def competing_open(path, mode="r", *args, **kwargs):
        if path == marker and mode == "x":
            marker.write_bytes(original)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", competing_open)
    monkeypatch.setattr(schema_script, "_secure", Mock())
    docker = Mock()
    monkeypatch.setattr(schema_script, "_docker", docker)
    with pytest.raises(FileExistsError):
        schema_script.register_database(directory, tmp_path / "unused")
    assert marker.read_bytes() == original
    docker.assert_not_called()
