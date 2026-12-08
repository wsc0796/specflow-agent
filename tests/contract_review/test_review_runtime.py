"""Shared CR02 assembly and the credential-free command, with no provider network."""

import copy
import importlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
from contextlib import nullcontext
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from specflow.contract_review.profiles import dynamic_profile
from specflow.contract_review.provider import OpenAIReviewAdapter
from specflow.llm.providers.config import OpenAICompatibleConfig

REPO = Path(__file__).resolve().parents[2]
SCRIPT_ROOT = REPO / "scripts" / "contract_review"


@pytest.fixture
def runtime(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT_ROOT))
    return importlib.import_module("review_runtime")


@pytest.fixture
def demo(runtime):
    return importlib.import_module("demo_offline_review")


@pytest.fixture
def app_options(tmp_path, controlled_adapter):
    repository = tmp_path / "allowed"
    repository.mkdir()
    profile = dynamic_profile("runtime-test", "controlled-test", delegation=False)
    return {
        "root": tmp_path / "runtime",
        "profiles": {profile["profile_id"]: profile},
        "adapter": controlled_adapter(),
        "allowed_roots": (str(repository),),
        "api_key": "synthetic-runtime-key",
        "mode": "offline",
    }


def review_threads():
    return {
        thread for thread in threading.enumerate() if thread.name.startswith("contract-review-")
    }


@pytest.mark.parametrize("raise_inside", [False, True])
def test_lifespan_releases_worker_database_and_instance_lock(runtime, app_options, raise_inside):
    before = review_threads()
    app = runtime.build_review_app(**app_options)
    expected = (
        pytest.raises(RuntimeError, match="simulated caller failure")
        if raise_inside
        else nullcontext()
    )
    with expected:
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/api/v1/contract-reviews").status_code == 401
            worker = app.state.contract_reviews.worker
            assert worker.adapter is app_options["adapter"]
            assert worker.thread.is_alive()
            if raise_inside:
                raise RuntimeError("simulated caller failure")
    assert not worker.thread.is_alive()
    assert review_threads() == before
    with sqlite3.connect(app_options["root"] / "reviews.sqlite") as database:
        assert database.execute("PRAGMA quick_check").fetchone() == ("ok",)
    with TestClient(runtime.build_review_app(**app_options)) as second:
        assert second.get("/health").status_code == 200
    assert review_threads() == before


@pytest.mark.parametrize("invalid", ["mode", "profile_mode", "profile_id", "api_key", "roots"])
def test_invalid_assembly_stops_before_resources_are_created(runtime, app_options, invalid):
    options = {**app_options, "profiles": copy.deepcopy(app_options["profiles"])}
    if invalid == "mode":
        options["mode"] = "automatic"
    elif invalid == "profile_mode":
        options["profiles"]["runtime-test"]["execution_mode"] = "live"
    elif invalid == "profile_id":
        options["profiles"]["runtime-test"]["profile_id"] = "different"
    elif invalid == "api_key":
        options["api_key"] = ""
    else:
        options["allowed_roots"] = ()
    with pytest.raises((ValueError, RuntimeError)):
        runtime.build_review_app(**options)
    assert not options["root"].exists()


def test_plain_live_provider_cannot_enter_shared_runtime(runtime, app_options):
    config = OpenAICompatibleConfig("https://offline.invalid", "synthetic-provider-key", "model", 5)
    adapter = OpenAIReviewAdapter(config)
    profile = dynamic_profile(
        "plain-live",
        "model",
        execution_mode="live",
        delegation=False,
        provider_binding=adapter.binding,
    )
    with pytest.raises((ValueError, RuntimeError)):
        runtime.build_review_app(
            **{
                **app_options,
                "profiles": {"plain-live": profile},
                "adapter": adapter,
                "mode": "live",
            }
        )
    assert not app_options["root"].exists()


def test_demo_uses_shared_factory_and_preserves_evidence(demo, runtime, tmp_path, monkeypatch):
    assemblies = []
    before = review_threads()

    def build(**kwargs):
        app = runtime.build_review_app(**kwargs)
        assemblies.append((kwargs, app))
        return app

    monkeypatch.setattr(demo, "build_review_app", build)
    output = tmp_path / "demo"
    result = demo.run_demo(REPO, output)
    assert result["status"] == "COMPLETED", result
    assert result["mode"] == "offline"
    assert result["semantic_verdict"] == "NOT_RUN"
    assert result["business_model_http_attempts"] == 0
    assert len(assemblies) == 1
    options, app = assemblies[0]
    assert options["mode"] == "offline"
    assert app.state.contract_reviews.worker.adapter is options["adapter"]
    assert not app.state.contract_reviews.worker.thread.is_alive()
    assert review_threads() == before
    evidence = json.loads((output / "review-evidence.json").read_text("utf-8"))
    assert evidence["collection_complete"] is True
    assert evidence["status"]["report_available"] is True
    assert evidence["status"]["status"] == "completed_degraded"
    assert evidence["report_json"] and evidence["report_markdown"]
    assert (output / "report.md").read_text("utf-8").strip()
    diagnosis = json.loads((output / "diagnosis" / "diagnosis.json").read_text("utf-8"))
    assert diagnosis["subject"]["review_id"] == evidence["accepted"]["review_id"]
    assert (output / "diagnosis" / "diagnosis.md").read_text("utf-8").strip()


def test_demo_failure_after_start_releases_worker_and_returns_failure(demo, tmp_path, monkeypatch):
    before = review_threads()

    def fail(*args, **kwargs):
        raise RuntimeError("simulated observation failure")

    monkeypatch.setattr(demo, "submit_and_observe", fail)
    output = tmp_path / "failed-demo"
    result = demo.run_demo(REPO, output)
    assert result["status"] == "FAILED"
    assert result["business_model_http_attempts"] == 0
    assert review_threads() == before
    assert json.loads((output / "run.json").read_text("utf-8"))["status"] == "FAILED"


def test_demo_refuses_checkout_and_existing_output(demo, tmp_path):
    with pytest.raises(ValueError):
        demo.run_demo(REPO, REPO / "forbidden-demo-output")
    output = tmp_path / "existing"
    output.mkdir()
    marker = output / "keep.txt"
    marker.write_text("existing work", encoding="utf-8")
    with pytest.raises(ValueError):
        demo.run_demo(REPO, output)
    assert list(output.iterdir()) == [marker]
    assert marker.read_text("utf-8") == "existing work"


def test_no_key_cli_completes_with_provider_network_blocked(tmp_path):
    output = tmp_path / "cli-demo"
    environment = dict(os.environ)
    for name in tuple(environment):
        if name.startswith(("SPECFLOW_", "ANTHROPIC_", "OPENAI_", "DEEPSEEK_")):
            environment.pop(name)
    environment.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    script = SCRIPT_ROOT / "demo_offline_review.py"
    # Exercise the real command body in an isolated interpreter and make any
    # accidental Provider transport dispatch fail, even without credentials.
    launcher = """
import runpy
import sys
from pathlib import Path
import httpx

def blocked(*args, **kwargs):
    raise AssertionError('Demo attempted provider network I/O')

httpx.HTTPTransport.handle_request = blocked
httpx.AsyncHTTPTransport.handle_async_request = blocked
script, output = sys.argv[1:]
sys.path.insert(0, str(Path(script).parent))
sys.argv = [script, '--output', output]
runpy.run_path(script, run_name='__main__')
"""
    process = subprocess.run(
        [sys.executable, "-c", launcher, str(script), str(output)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert process.returncode == 0, process.stdout + process.stderr
    result = json.loads((output / "run.json").read_text("utf-8"))
    assert result["status"] == "COMPLETED"
    assert result["business_model_http_attempts"] == 0
    assert (output / "report.md").is_file()
    assert (output / "diagnosis" / "diagnosis.json").is_file()
