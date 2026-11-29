"""Probe outputs must not overwrite evidence, including check/create races."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def probe_script():
    path = Path(__file__).resolve().parents[1] / "scripts/mysql_foundation_probe.py"
    spec = importlib.util.spec_from_file_location("mysql_foundation_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_provision_rejects_existing_environment_before_docker(tmp_path, monkeypatch, probe_script):
    environment = tmp_path / "environment.json"
    original = b"prior environment\x00\xff"
    environment.write_bytes(original)
    docker = Mock()
    monkeypatch.setattr(probe_script, "docker", docker)

    with pytest.raises(FileExistsError):
        probe_script.provision(tmp_path / "private")

    assert environment.read_bytes() == original
    assert not (tmp_path / "private").exists()
    docker.assert_not_called()


def test_provision_exclusive_create_survives_stale_check(tmp_path, monkeypatch, probe_script):
    environment = tmp_path / "environment.json"
    original = b"another writer won the race"
    environment.write_bytes(original)
    original_exists = Path.exists
    monkeypatch.setattr(
        Path, "exists", lambda path: False if path == environment else original_exists(path)
    )
    docker = Mock()
    monkeypatch.setattr(probe_script, "docker", docker)

    with pytest.raises(FileExistsError):
        probe_script.provision(tmp_path / "private")

    assert environment.read_bytes() == original
    docker.assert_not_called()


def test_provision_still_refuses_existing_private_directory(tmp_path, monkeypatch, probe_script):
    private = tmp_path / "private"
    private.mkdir()
    original = b"existing private material"
    (private / "marker").write_bytes(original)
    docker = Mock()
    monkeypatch.setattr(probe_script, "docker", docker)

    with pytest.raises(FileExistsError):
        probe_script.provision(private)

    assert (private / "marker").read_bytes() == original
    assert not (tmp_path / "environment.json").exists()
    docker.assert_not_called()


def test_probe_rejects_existing_result_before_engine(tmp_path, monkeypatch, probe_script):
    output = tmp_path / "result.json"
    original = b"prior probe\x00\xff"
    output.write_bytes(original)
    engine = Mock()
    monkeypatch.setattr(probe_script, "create_probe_capable_engine", engine)

    with pytest.raises(FileExistsError):
        probe_script.probe(tmp_path / "unused-config.json", output)

    assert output.read_bytes() == original
    engine.assert_not_called()


def test_probe_exclusive_create_rejects_competing_writer(tmp_path, monkeypatch, probe_script):
    output = tmp_path / "result.json"
    original = b"concurrent probe evidence"
    original_open = Path.open

    def competing_open(path, mode="r", *args, **kwargs):
        if path == output and mode == "x":
            output.write_bytes(original)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", competing_open)
    engine = Mock()
    monkeypatch.setattr(probe_script, "create_probe_capable_engine", engine)

    with pytest.raises(FileExistsError):
        probe_script.probe(tmp_path / "unused-config.json", output)

    assert output.read_bytes() == original
    engine.assert_not_called()


@pytest.mark.parametrize("command", ["provision", "probe"])
def test_fresh_output_stream_remains_exclusive(tmp_path, monkeypatch, probe_script, command):
    def write_result(*args):
        stream = args[-1]
        assert stream.mode == "x"
        stream.write('{"test": "new evidence"}')

    if command == "provision":
        monkeypatch.setattr(probe_script, "_provision", write_result)
        probe_script.provision(tmp_path / "private")
        output = tmp_path / "environment.json"
    else:
        monkeypatch.setattr(probe_script, "_probe", write_result)
        output = tmp_path / "result.json"
        probe_script.probe(tmp_path / "unused-config.json", output)

    assert output.read_text("utf-8") == '{"test": "new evidence"}'
