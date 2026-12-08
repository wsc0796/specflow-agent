"""Actual authenticated HTTP receipts restore identity without persisting or returning bodies."""

from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, create, wait
from test_s2 import app_client as app_client

from specflow.contract_review.common import canonical


def test_bootstrap_lists_and_source_options_use_actual_registered_sources(app_client, fixed_git):
    with app_client() as (client, app):
        boot = client.get("/api/v1/ui/bootstrap")
        assert boot.status_code == 200, boot.text
        assert boot.json()["profiles"][0]["id"] == "s2-test"
        root, commit = fixed_git
        project = client.post(
            "/api/v1/projects", json={"name": "ui", "repository_path": str(root)}
        ).json()
        listing = client.get("/api/v1/projects").json()
        assert [item["id"] for item in listing["items"]] == [project["id"]]
        assert "repository_path" not in canonical(listing)
        options = client.get(f"/api/v1/projects/{project['id']}/source-options")
        assert options.status_code == 200, options.text
        assert options.json()["commits"][0]["commit_sha"] == commit
        assert options.json()["authority_bindings"] == []
        assert options.json()["authority_requires_explicit_selection"] is True
        assert client.get("/api/v1/planning-requests").json()["items"] == []
        client.headers.pop("X-API-Key")
        assert client.get("/api/v1/ui/bootstrap").status_code == 401


def test_project_receipt_is_atomic_and_body_free_after_identity_only_reload(app_client, fixed_git):
    with app_client() as (client, app):
        root, _ = fixed_git
        body = {"name": "private-project-name", "repository_path": str(root)}
        headers = {"Idempotency-Key": "project-command"}
        first = client.post("/api/v1/projects", json=body, headers=headers)
        assert first.status_code == 201, first.text
        duplicate = client.post("/api/v1/projects", json=body, headers=headers)
        assert duplicate.status_code == 201
        assert first.json() == duplicate.json()
        lookup = {
            "operation": "project.create",
            "scope": {"parent_kind": "service"},
            "command_id": "project-command",
            "idempotency_key": "project-command",
        }
        response = client.post("/api/v1/command-receipts/lookup", json=lookup)
        assert response.status_code == 200, response.text
        value = response.json()
        assert value["receipt_state"] == "recorded"
        assert str(root) not in canonical(value)
        assert body["name"] not in canonical(value)
        with app.state.database.engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM projects").scalar() == 1
        lookup["idempotency_key"] = "unreceived-command"
        missing = client.post("/api/v1/command-receipts/lookup", json=lookup).json()
        assert missing["receipt_state"] == "not_recorded"
        assert missing["resource_refs"] == []
        client.headers.pop("X-API-Key")
        assert client.post("/api/v1/command-receipts/lookup", json=lookup).status_code == 401


def test_reused_project_key_with_changed_body_is_not_a_new_project(app_client, fixed_git):
    with app_client() as (client, app):
        root, _ = fixed_git
        headers = {"Idempotency-Key": "project-command"}
        first = {"name": "first", "repository_path": str(root)}
        assert client.post("/api/v1/projects", json=first, headers=headers).status_code == 201
        changed = client.post(
            "/api/v1/projects", json={**first, "name": "changed"}, headers=headers
        )
        assert changed.status_code == 409
        assert changed.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_non_governed_s3_exposes_server_actions_without_weakening_answer_fences(
    app_client, fixed_git
):
    with app_client(Adapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, fixed_git)
        identifier = accepted["planning_id"]
        state = wait(client, identifier)
        assert state["readmodel_version"] == "planning-ui.v1"
        assert state["allowed_actions"]["planning.answers"] == {"enabled": True, "reason": None}
        assert state["review_version"] >= 1
        assert state["request"]
        questions = client.get(f"/api/v1/planning-requests/{identifier}/questions")
        assert questions.status_code == 200, questions.text
        assert {item["id"] for item in questions.json()["items"]} == {"policy", "exception"}
        payload = {
            "expected_input_id": state["input_id"],
            "expected_control_version": state["control_version"] + 1,
            "answers": [{"question_id": "policy", "question_revision": 1, "text": "不补齐"}],
        }
        stale = client.post(
            f"/api/v1/planning-requests/{identifier}/answers",
            json=payload,
            headers={"Idempotency-Key": "stale-control"},
        )
        assert stale.status_code == 409
        app.state.contract_reviews.planning.read_only = True
        readonly = client.get(f"/api/v1/planning-requests/{identifier}").json()
        assert readonly["allowed_actions"]["planning.answers"] == {
            "enabled": False,
            "reason": "PLANNING_READ_ONLY",
        }
        payload["expected_control_version"] = state["control_version"]
        denied = client.post(
            f"/api/v1/planning-requests/{identifier}/answers",
            json=payload,
            headers={"Idempotency-Key": "read-only-control"},
        )
        assert denied.status_code == 409
        assert denied.json()["error"]["code"] == "PLANNING_READ_ONLY"
        app.state.contract_reviews.planning.read_only = False
        accepted_answer = client.post(
            f"/api/v1/planning-requests/{identifier}/answers",
            json=payload,
            headers={"Idempotency-Key": "valid-control"},
        )
        assert accepted_answer.status_code == 202, accepted_answer.text
        assert accepted_answer.json()["input_id"] != state["input_id"]
        updated = wait(client, identifier)
        assert updated["unresolved_question_ids"] == ["exception"]
