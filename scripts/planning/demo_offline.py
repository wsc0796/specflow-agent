"""Run the actual API/worker path against an authorized fixed Git object database."""

import argparse
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.planning.demo import ControlledPlanningAdapter
from specflow.planning.paperless_demo import PaperlessConfigAdapter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--commit-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--request-file", type=Path)
    parser.add_argument("--paperless-config", action="store_true")
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    adapter = (
        PaperlessConfigAdapter() if arguments.paperless_config else ControlledPlanningAdapter()
    )
    app = create_app(
        f"sqlite:///{(output / 'planning.sqlite').as_posix()}",
        output / "artifacts",
        ApiSecurity(
            api_key="public-offline-demo-key",
            allowed_repository_roots=(str(arguments.repository.resolve()),),
        ),
        include_run_api=False,
        planning_profiles={"offline-s1": {"profile_id": "offline-s1"}},
        contract_review_adapter=adapter,
    )

    def save(name, value):
        (output / name).write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    with TestClient(app) as client:
        client.headers["X-API-Key"] = "public-offline-demo-key"
        project = client.post(
            "/api/v1/projects",
            json={
                "name": "Fixed complete Git demo",
                "repository_path": str(arguments.repository.resolve()),
            },
        )
        project.raise_for_status()
        request = {
            "project_id": project.json()["id"],
            "request": "调查现有设置入口与权限边界，形成配置步骤和方案级验收。",
            "source": {"kind": "git_commit", "commit_sha": arguments.commit_sha},
            "execution_profile_id": "offline-s1",
        }
        if arguments.request_file:
            request["request"] = arguments.request_file.read_text(encoding="utf-8")
        save("input.json", request)
        accepted = client.post(
            "/api/v1/planning-requests", json=request, headers={"Idempotency-Key": "offline-s1"}
        )
        accepted.raise_for_status()
        save("accepted.json", accepted.json())
        planning_id = accepted.json()["planning_id"]
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            status = client.get("/api/v1/planning-requests/" + planning_id)
            status.raise_for_status()
            if status.json()["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        save("status.json", status.json())
        save("model-requests.json", adapter.requests)
        save(
            "events.json",
            client.get(f"/api/v1/planning-requests/{planning_id}/events?limit=100").json(),
        )
        domain = app.state.contract_reviews
        with domain.store.read() as conn:
            catalog = json.loads(
                conn.exec_driver_sql("SELECT manifest FROM contract_review_snapshots").scalar()
            )
            save("source-manifest.json", catalog)
            save(
                "calls.json",
                [
                    dict(row)
                    for row in conn.exec_driver_sql(
                        "SELECT id,job_id,status,body FROM contract_review_calls ORDER BY rowid"
                    ).mappings()
                ],
            )
        if status.json()["status"] != "completed":
            raise RuntimeError("Offline engineering chain failed: " + status.text)
        plan = client.get(f"/api/v1/planning-requests/{planning_id}/plan")
        plan.raise_for_status()
        save("plan.json", plan.json())
        rendered = client.get(f"/api/v1/planning-requests/{planning_id}/plan?format=markdown")
        rendered.raise_for_status()
        (output / "plan.md").write_text(rendered.text, encoding="utf-8")
        print(
            json.dumps(
                {
                    "status": "completed",
                    "files": len(catalog["files"]),
                    "commit": catalog["commit_sha"],
                    "output": str(output),
                    "semantic_N01_N02": "NOT_RUN",
                    "ROI": "NOT_RUN",
                }
            )
        )


if __name__ == "__main__":
    main()
