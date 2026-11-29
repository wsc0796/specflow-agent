"""Supported CR02 entry points must not assemble historical orchestration."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROBE = r"""
import importlib
import json
import sys
from pathlib import Path

import httpx

def blocked(*args, **kwargs):
    raise AssertionError("Real provider HTTP is forbidden")

httpx.HTTPTransport.handle_request = blocked
httpx.AsyncHTTPTransport.handle_async_request = blocked
mode, checkout, root = sys.argv[1:]
root = Path(root)
phases = {}

def record(phase):
    phases[phase] = sorted(name for name in sys.modules if name.startswith('specflow.'))

if mode in ('config', 'public-config', 'providers-config'):
    module = importlib.import_module({
        'config': 'specflow.llm.providers.config',
        'public-config': 'specflow.llm',
        'providers-config': 'specflow.llm.providers',
    }[mode])
    config = module.OpenAICompatibleConfig('https://offline.invalid', 'synthetic', 'model', 5)
    from specflow.llm.exceptions import LLMConfigurationError
    from specflow.llm.providers.config import OpenAICompatibleConfig
    assert type(config) is OpenAICompatibleConfig
    try:
        OpenAICompatibleConfig('', 'synthetic', 'model')
    except LLMConfigurationError:
        pass
    else:
        raise AssertionError('configuration validation was bypassed')
    record('configured')
else:
    if mode == 'runtime':
        sys.path.insert(0, str(Path(checkout) / 'scripts' / 'contract_review'))
        from review_runtime import build_review_app
    else:
        from specflow.app_factory import create_app
    record('imported')
    from fastapi.testclient import TestClient
    from specflow.api_security import ApiSecurity
    from specflow.contract_review.profiles import dynamic_profile
    from specflow.db import Database, Project, WorkflowRun

    # Existing shared data must stay readable; CR02 must not recover old runs.
    root.mkdir()
    database = Database(f"sqlite:///{(root / 'reviews.sqlite').as_posix()}")
    database.create_schema()
    with database.factory() as session:
        session.add(Project(id='existing-project', name='existing', repository_path=str(root)))
        session.flush()
        session.add(WorkflowRun(id='existing-run', project_id='existing-project',
                                workflow_type='multi-agent', current_state='running',
                                result_status='running'))
        session.commit()
    database.engine.dispose()

    class Adapter:
        execution_mode = 'test'
        binding = None
        def complete(self, *args, **kwargs):
            raise AssertionError('No completion expected')

    profile = dynamic_profile('isolated', 'controlled-test', delegation=False)
    if mode == 'runtime':
        app = build_review_app(root=root, profiles={'isolated': profile}, adapter=Adapter(),
                               allowed_roots=(str(root),), api_key='synthetic', mode='offline')
    else:
        app = create_app(database_url=f"sqlite:///{(root / 'reviews.sqlite').as_posix()}",
                         artifact_root=root / 'artifacts',
                         security=ApiSecurity(api_key='synthetic',
                                              allowed_repository_roots=(str(root),)),
                         contract_review_profiles={'isolated': profile},
                         contract_review_adapter=Adapter(), include_run_api=False)
    record('assembled')
    with TestClient(app) as client:
        assert client.get('/health').status_code == 200
        assert client.get('/api/v1/projects').status_code == 401
        headers = {'X-API-Key': 'synthetic'}
        response = client.get('/api/v1/projects/existing-project', headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()['id'] == 'existing-project'
        schema = client.get('/openapi.json', headers=headers).json()
        assert '/api/v1/runs' not in schema['paths']
        assert client.get('/api/v1/runs', headers=headers).status_code == 404
        worker = app.state.contract_reviews.worker
        assert worker.thread.is_alive()
        record('started')
    assert not worker.thread.is_alive()
    import sqlite3
    with sqlite3.connect(root / 'reviews.sqlite') as connection:
        state = connection.execute(
            'SELECT result_status FROM workflow_runs WHERE id=?', ('existing-run',)
        ).fetchone()[0]
    assert state == 'running', state
    record('closed')
print(json.dumps({'mode': mode, 'phases': phases}))
"""

LEGACY_MODULES = (
    "specflow.main",
    "specflow.runs",
    "specflow.runner",
    "specflow.runner_multi",
    "specflow.agents",
    "specflow.coordinator",
    "specflow.plan",
    "specflow.policy",
    "specflow.prompts",
    "specflow.llm.providers.openai_compatible",
)


@pytest.mark.parametrize(
    "mode", ["config", "public-config", "providers-config", "runtime", "factory"]
)
def test_cr02_supported_entry_keeps_legacy_orchestration_unloaded(tmp_path, mode):
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("SPECFLOW_", "ANTHROPIC_", "OPENAI_", "DEEPSEEK_"))
    }
    environment.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            PROBE,
            mode,
            str(Path(__file__).resolve().parents[1]),
            str(tmp_path / "app"),
        ],
        env=environment,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert process.returncode == 0, process.stdout + process.stderr
    result = json.loads(process.stdout)
    print(json.dumps(result))
    for phase, modules in result["phases"].items():
        unexpected = [
            name
            for name in modules
            if any(name == prefix or name.startswith(prefix + ".") for prefix in LEGACY_MODULES)
        ]
        assert not unexpected, (mode, phase, unexpected)
