"""The browser fixture discovers approved knowledge through real L1/L2/current originals."""

import json

from fastapi.testclient import TestClient
from test_automatic_experience import await_entries, human_approve
from test_s2 import wait

from specflow.planning.dev_runtime import EXPERIENCE_PROFILE_ID, SYNTHETIC_KEY, controlled_app


def test_controlled_experience_navigation_rechecks_originals_and_records_real_adoption(tmp_path):
    app = controlled_app(tmp_path / "experience-fixture")
    with TestClient(app) as client:
        client.headers["X-API-Key"] = SYNTHETIC_KEY
        fixture = app.state.controlled_fixture
        project = client.post(
            "/api/v1/projects",
            json={"name": "experience", "repository_path": fixture["repository_path"]},
        ).json()["id"]
        body = {
            "project_id": project,
            "request": "调查当前范围并保存待审方法。",
            "execution_profile_id": EXPERIENCE_PROFILE_ID,
            "source": {"kind": "git_commit", "commit_sha": fixture["commit_sha"]},
            "task_activities": {"version": "task-activities.v1", "activities": ["investigate"]},
        }
        first = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "first-task"}
        )
        assert first.status_code == 202, first.text
        wait(client, first.json()["planning_id"], ("delivered",))
        entry = await_entries(client, project, 1)[0]
        assert human_approve(client, project, entry, "approve-method").status_code == 201
        second = client.post(
            "/api/v1/planning-requests",
            json={**body, "request": "复用已批准经验，核对当前固定资料并给出方案。"},
            headers={"Idempotency-Key": "reuse-task"},
        )
        assert second.status_code == 202, second.text
        final = wait(client, second.json()["planning_id"], ("delivered",))
        with app.state.contract_reviews.store.read() as conn:
            events = [
                json.loads(row[0])
                for row in conn.exec_driver_sql(
                    "SELECT payload FROM contract_review_events "
                    "WHERE review_id=? AND event_type='adopted'",
                    (second.json()["planning_id"],),
                ).all()
            ]
            adoption_event = conn.exec_driver_sql(
                "SELECT id FROM contract_review_events WHERE review_id=? AND event_type='adopted'",
                (second.json()["planning_id"],),
            ).scalar_one()
            calls = [
                json.loads(row[0])
                for row in conn.exec_driver_sql(
                    "SELECT c.body FROM contract_review_calls c "
                    "JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=?",
                    (second.json()["planning_id"],),
                ).all()
            ]
        assert len(events) == 1 and events[0]["entry_id"] == entry["id"]
        assert (
            client.get(
                f"/api/v1/planning-requests/{second.json()['planning_id']}/events/{adoption_event}"
            ).json()["payload"]
            == events[0]
        )
        assert (
            client.get(
                f"/api/v1/planning-requests/{first.json()['planning_id']}/events/{adoption_event}"
            ).status_code
            == 404
        )
        assert final["memory_uses"] == [{"entry_id": entry["id"], "outcome": "adopted"}]
        wire = [
            json.loads(call["projection"]["payload"]["messages"][1]["content"])
            for call in calls
            if call["kind"] == "model"
        ]
        adopting = next(
            data
            for data in wire
            if any(
                observation["result"].get("candidate", {}).get("id") == entry["id"]
                for observation in data["observations"]
            )
        )
        assert entry["applicability"] in json.dumps(adopting, ensure_ascii=False)
        tools = [
            call["projection"]["payload"]["arguments"] for call in calls if call["kind"] == "tool"
        ]
        assert any(tool.get("tool") == "directory" and tool.get("level") == "L1" for tool in tools)
        l2_index = next(
            index
            for index, tool in enumerate(tools)
            if tool.get("tool") == "directory" and tool.get("level") == "L2"
        )
        assert any(tool["tool"] == "read_file" for tool in tools[l2_index + 1 :])
        assert final["budget"]["tool_actions"] >= 5
