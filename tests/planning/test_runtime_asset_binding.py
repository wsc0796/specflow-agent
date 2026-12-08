"""Host asset application must reach immutable input and actual adapter boundary."""

import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from test_s1 import fixed_git as fixed_git
from test_s2 import PROFILE, Adapter, wait

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import digest
from specflow.planning.protocol import registered_profile
from specflow.planning.runtime_assets import RuntimeAssets


def asset():
    value = {
        "asset_id": "application.analysis",
        "kind": "prompt",
        "version_id": "fixture-v2",
        "text": "先区分正式约束与事实缺口，未执行的内容保持NOT_RUN。",
        "config": {"focus": "current-source"},
    }
    return {**value, "content_hash": digest({"text": value["text"], "config": value["config"]})}


class BoundaryAdapter(Adapter):
    def __init__(self):
        super().__init__()
        self.payloads = []

    def complete(self, payload):
        self.payloads.append(deepcopy(payload))
        return super().complete(payload)


def test_actual_planning_input_profile_and_analysis_wire_apply_host_asset(fixed_git, tmp_path):
    registered = asset()
    binding = {
        "run_id": "host-run",
        "reset_identity": "isolated-reset",
        "case_id": "host-case",
        "arm": "candidate",
        "dataset_fingerprint": digest("host-dataset"),
        "asset_fingerprint": digest(registered),
        "source_version": fixed_git[1],
    }
    adapter = BoundaryAdapter()
    profile = {**PROFILE, "engine_version": "planning-engine.s3"}
    app = create_app(
        f"sqlite:///{tmp_path / 'assets.sqlite'}",
        tmp_path / "artifacts",
        ApiSecurity(api_key="host-key", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={"s2-test": profile},
        contract_review_adapter=adapter,
        host_applied_assets=[registered],
        host_regression_binding=binding,
    )
    with TestClient(app) as client:
        client.headers["X-API-Key"] = "host-key"
        project = client.post(
            "/api/v1/projects", json={"name": "host", "repository_path": str(fixed_git[0])}
        ).json()["id"]
        body = {
            "project_id": project,
            "request": "当前范围待澄清。",
            "execution_profile_id": "s2-test",
            "source": {"kind": "git_commit", "commit_sha": fixed_git[1]},
        }
        created = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "host-input"}
        )
        assert created.status_code == 202, created.text
        accepted = created.json()
        wait(client, accepted["planning_id"], ("waiting_user",))
        with app.state.contract_reviews.store.read() as conn:
            frozen = json.loads(
                conn.exec_driver_sql(
                    "SELECT body FROM contract_review_inputs WHERE id=?", (accepted["input_id"],)
                ).scalar_one()
            )
        assert frozen["applied_assets"] == [registered] and frozen["regression_binding"] == binding
        assert registered["text"] in frozen["execution_profile"]["analysis_prompt"]
        assert frozen["profile_hash"] == digest(frozen["execution_profile"])
        assert frozen["input_hash"] == digest(
            {key: value for key, value in frozen.items() if key != "input_hash"}
        )
        assert all(
            json.loads(payload["messages"][1]["content"])["applied_assets"] == [registered]
            for payload in adapter.payloads
        )
        assert all(
            json.loads(payload["messages"][1]["content"])["regression_binding"] == binding
            for payload in adapter.payloads
        )
        assert all(
            registered["text"] in payload["messages"][0]["content"] for payload in adapter.payloads
        )
        original = registered_profile(profile)
        for key in (
            "model_call_limit",
            "tool_action_limit",
            "context_characters",
            "max_output_tokens",
            "attempt_seconds",
        ):
            assert frozen["execution_profile"][key] == original[key]
        forged = client.post(
            "/api/v1/planning-requests",
            json={**body, "applied_assets": [registered], "regression_binding": binding},
            headers={"Idempotency-Key": "forged-host-fields"},
        )
        assert forged.status_code == 422


def test_unregistered_profiles_keep_original_shape_and_hash():
    profile = registered_profile({**PROFILE, "engine_version": "planning-engine.s3"})
    runtime = RuntimeAssets()
    assert digest(runtime.profile(profile)) == digest(profile)
    frozen = {"commit_sha": "a" * 40, "execution_profile": profile}
    assert set(runtime.freeze(deepcopy(frozen))) == set(frozen)
    assert runtime.wire(frozen, {"input_id": "original"}) == {"input_id": "original"}


@pytest.mark.parametrize(
    "patch", [{"config": {"budget": 99}}, {"content_hash": "0" * 64}, {"permissions": ["write"]}]
)
def test_host_asset_cannot_change_permission_budget_or_forge_hash(patch):
    with pytest.raises(ValueError):
        RuntimeAssets([{**asset(), **patch}])
