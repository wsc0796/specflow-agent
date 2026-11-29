"""The local browser fixture reaches the actual worker and persisted plan."""

import io
import json
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from specflow.planning.dev_runtime import (
    PROFILE_ID,
    SUMMARY_PROFILE_ID,
    SYNTHETIC_KEY,
    controlled_app,
)


def test_planning_write_routes_reach_shared_worker_and_authorized_zip(tmp_path):
    app = controlled_app(tmp_path / "shared-write")
    with TestClient(app) as client:
        client.headers["X-API-Key"] = SYNTHETIC_KEY
        fixture = app.state.controlled_fixture
        project = client.post(
            "/api/v1/projects",
            json={"name": "shared", "repository_path": fixture["repository_path"]},
        ).json()
        response = client.post(
            "/api/v1/planning-requests",
            json={
                "project_id": project["id"],
                "request": "修正文档。",
                "source": {"kind": "git_commit", "commit_sha": fixture["commit_sha"]},
                "execution_profile_id": PROFILE_ID,
            },
            headers={"Idempotency-Key": "analysis"},
        )
        assert response.status_code == 202, response.text
        review_id = response.json()["planning_id"]
        base = f"/api/v1/planning-requests/{review_id}"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = client.get(base).json()
            background = client.get(base + "/background-jobs").json()["items"]
            if state["phase"] == "delivered" and all(
                item["status"] == "completed" for item in background
            ):
                break
            time.sleep(0.02)
        assert state["phase"] == "delivered", state
        assert all(item["status"] == "completed" for item in background), background
        choices = client.get(base + "/change-proposals").json()
        doc = next(item for item in choices["sources"] if item["path"] == "docs/guide.md")
        created = client.post(
            base + "/change-proposals",
            json={
                "expected_version": choices["version"],
                "input_revision_id": choices["input_revision_id"],
                "plan_id": choices["origin_id"],
                "candidate": {
                    "candidate_ref": choices["candidate_ref"],
                    "work_item_refs": [choices["ready_work_items"][0]["id"]],
                    "rationale": "获准的文档修订。",
                    "edits": [
                        {
                            "op": "replace",
                            "source_id": doc["source_id"],
                            "new_text": "# Approved document\n",
                        }
                    ],
                    "validation_profile_id": "documents",
                },
            },
            headers={"Idempotency-Key": "propose"},
        )
        assert created.status_code == 201, created.text
        proposal = created.json()
        approved = client.post(
            base + f"/change-proposals/{proposal['proposal_id']}/approvals",
            json={
                "expected_version": proposal["version"],
                "operation": "approve",
                "proposal_hash": proposal["proposal_hash"],
                "reason": "人工确认精确内容。",
                "actor_label": "local-human",
                "execute_validation": True,
            },
            headers={"Idempotency-Key": "approval"},
        )
        assert approved.status_code == 201, approved.text
        approval = approved.json()
        execution_request = {
            "expected_version": approval["version"],
            "proposal_id": proposal["proposal_id"],
            "approval_id": approval["approval_id"],
        }
        queued = client.post(
            base + "/change-executions",
            json=execution_request,
            headers={"Idempotency-Key": "execute"},
        )
        assert queued.status_code == 202, queued.text
        assert (
            client.post(
                base + "/change-executions",
                json=execution_request,
                headers={"Idempotency-Key": "execute"},
            ).json()
            == queued.json()
        )
        execution_id = queued.json()["execution_id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status = client.get(base + "/change-executions/" + execution_id).json()
            if status["status"] not in ("queued", "running"):
                break
            time.sleep(0.02)
        assert status["status"] == "completed", status
        assert status["validation_result"] == "PASS", status
        artifact = client.get("/api/v1/change-artifacts/" + status["artifact_id"])
        assert artifact.status_code == 200, artifact.text
        with zipfile.ZipFile(io.BytesIO(artifact.content)) as archive:
            assert any(
                archive.read(name) == b"# Approved document\n"
                for name in archive.namelist()
                if name.endswith("guide.md")
            )
        from pathlib import Path

        assert (
            (Path(fixture["repository_path"]) / "docs/guide.md")
            .read_text()
            .startswith("# Controlled")
        )
        client.headers.pop("X-API-Key")
        assert client.get("/api/v1/change-artifacts/" + status["artifact_id"]).status_code == 401


@pytest.mark.parametrize("profile_id", [PROFILE_ID, SUMMARY_PROFILE_ID])
def test_controlled_app_uses_real_intake_worker_and_fixed_sources(tmp_path, profile_id):
    app = controlled_app(tmp_path / "dev")
    with TestClient(app) as client:
        client.headers["X-API-Key"] = SYNTHETIC_KEY
        fixture = app.state.controlled_fixture
        created = client.post(
            "/api/v1/projects",
            json={"name": "controlled", "repository_path": fixture["repository_path"]},
            headers={"Idempotency-Key": "project"},
        )
        assert created.status_code == 201, created.text
        response = client.post(
            "/api/v1/planning-requests",
            json={
                "project_id": created.json()["id"],
                "request": "仅配置查看组，并修正文档说明。",
                "source": {"kind": "git_commit", "commit_sha": fixture["commit_sha"]},
                "execution_profile_id": profile_id,
            },
            headers={"Idempotency-Key": "request"},
        )
        assert response.status_code == 202, response.text
        key = response.json()["planning_id"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = client.get("/api/v1/planning-requests/" + key).json()
            if state.get("phase") in ("delivered", "failed", "blocked_runtime"):
                break
            time.sleep(0.02)
        assert state["phase"] == "delivered", state
        assert state["allowed_actions"]["planning.revisions"]["enabled"] is True
        plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
        assert plan["payload"]["work_items"][0]["id"] == "document-update"
        assert plan["payload"]["execution_status"] == "NOT_RUN"
        wire = app.state.contract_reviews.worker.adapter.requests
        assert len(wire) >= 4
        assert all("model_protocol" in json.loads(call["messages"][1]["content"]) for call in wire)


def test_only_manifest_assets_and_shell_are_anonymous(tmp_path):
    dist = tmp_path / "dist"
    (dist / ".vite").mkdir(parents=True)
    (dist / "assets").mkdir()
    (dist / "index.html").write_text("<html>Empty application shell</html>", encoding="utf-8")
    (dist / "assets" / "app-12345678.js").write_text("export {};", encoding="utf-8")
    (dist / ".vite" / "manifest.json").write_text(
        json.dumps({"index.html": {"file": "assets/app-12345678.js", "isEntry": True}}),
        encoding="utf-8",
    )
    app = controlled_app(tmp_path / "dev", web_directory=dist)
    with TestClient(app) as client:
        assert client.get("/app/").status_code == 200
        assert client.get("/app/assets/app-12345678.js").status_code == 200
        assert client.head("/app/").status_code == 200
        assert client.get("/api/v1/ui/bootstrap").status_code == 401
        assert client.get("/app/.vite/manifest.json").status_code == 401
        assert client.get("/app/assets/not-in-manifest.js").status_code == 401
        assert client.post("/app/").status_code == 401
