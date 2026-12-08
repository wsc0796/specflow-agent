"""S3 uses actual HTTP/Worker/ledger; encoder doubles prove contracts only."""

import json

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, get, wait
from test_s2 import app_client as app_client

from specflow.contract_review.common import ReviewError
from specflow.planning.protocol import ACTION, S2_ACTION, S3_ACTION


def s3_create(client, fixed_git, document=None, key="s3-create"):
    root, sha = fixed_git
    project = client.post("/api/v1/projects", json={"name": key, "repository_path": str(root)})
    assert project.status_code == 201, project.text
    body = {
        "project_id": project.json()["id"],
        "request": "调查权限范围并给出有依据的方案。",
        "source": {"kind": "git_commit", "commit_sha": sha},
        "execution_profile_id": "s2-test",
        "documents": [{"document_key": "guide/policy.md", "path": str(document)}]
        if document
        else [],
    }
    result = client.post("/api/v1/planning-requests", json=body, headers={"Idempotency-Key": key})
    assert result.status_code == 202, result.text
    return result.json(), body


def rule(client, project, version=0, operation="confirm", scope=None, effects=(), key="rule"):
    return client.post(
        f"/api/v1/projects/{project}/project-rules",
        json={
            "expected_ruleset_version": version,
            "operation": operation,
            "text": "保留已有权限，不扩大授权。",
            "scope": scope or {"scope_kind": "project"},
            "effects": list(effects),
            "reason": "显式项目业务政策。",
        },
        headers={"Idempotency-Key": key},
    )


def test_s3_protocol_preserves_old_action_boundaries():
    action = {
        "schema_version": "planning.s2.v1",
        "action": "read_tool",
        "arguments": {"tool": "retrieve", "query": "权限"},
    }
    assert S3_ACTION.validate_python(action).arguments.mode == "hybrid"
    with pytest.raises(ValueError):
        S2_ACTION.validate_python(action)
    with pytest.raises(ValueError):
        ACTION.validate_python({**action, "schema_version": "planning.s1.v1"})


def test_document_snapshot_is_fixed_refresh_is_explicit(app_client, fixed_git, tmp_path):
    document = tmp_path / "guide.md"
    document.write_text("Original permission policy.\n", encoding="utf-8", newline="\n")
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git, document)
        domain = app.state.contract_reviews.planning
        key = accepted["planning_id"]
        with domain.store.read() as conn:
            frozen = json.loads(
                domain.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=accepted["input_id"],
                )["body"]
            )
            reference = frozen["source_bundle"][0]
            assert reference["source_kind"] == "local_document"
        document.write_text("Changed permission policy.\n", encoding="utf-8")
        with domain.store.read() as conn:
            result = domain.documents.read(conn, body["project_id"], reference, 1, 10)
            assert result["evidence"][0]["excerpt"] == "Original permission policy.\n"
        state = get(client, key)
        response = client.post(
            f"/api/v1/planning-requests/{key}/refresh",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "source": body["source"],
                "documents": body["documents"],
                "reason": "显式刷新已授权正文。",
            },
            headers={"Idempotency-Key": "refresh"},
        )
        assert response.status_code == 202, response.text
        assert response.json()["input_id"] != accepted["input_id"]
        with domain.store.read() as conn:
            changed = json.loads(
                domain.store.row(
                    conn,
                    "SELECT body FROM contract_review_inputs WHERE id=:id",
                    id=response.json()["input_id"],
                )["body"]
            )
            assert changed["source_bundle"][0]["body_hash"] != reference["body_hash"]
            assert domain.documents.read(conn, body["project_id"], reference, 1, 1)["evidence"][0][
                "excerpt"
            ].startswith("Original")


def test_rules_outdate_no_job_reads_without_dispatch_and_preserve_client_text(
    app_client, fixed_git
):
    with app_client(Adapter(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = s3_create(client, fixed_git)
        key = accepted["planning_id"]
        state = wait(client, key)
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            jobs = conn.exec_driver_sql("SELECT count(*) FROM contract_review_jobs").scalar_one()
        published = rule(client, body["project_id"])
        assert published.status_code == 201, published.text
        for _ in range(2):
            state = get(client, key)
            assert state["basis_outdated"] and state["current_plan_id"] is None
            assert state["phase"] == "basis_outdated"
        with domain.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_jobs").scalar_one()
                == jobs
            )
        response = client.post(
            f"/api/v1/planning-requests/{key}/answers",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "answers": [
                    {
                        "question_id": "policy",
                        "question_revision": 1,
                        "text": "保留我正在提交的文字。",
                    }
                ],
            },
            headers={"Idempotency-Key": "stale-answer"},
        )
        assert response.status_code == 409, response.text
        assert "保留我正在提交的文字" in response.text
        response = client.post(
            f"/api/v1/planning-requests/{key}/resume",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "reason": "按新规则整体复核。",
            },
            headers={"Idempotency-Key": "continue"},
        )
        assert response.status_code == 202, response.text
        assert response.json()["input_id"] != state["input_id"]


def test_rules_partial_supersede_and_legacy_read_refuses_new_format(
    app_client, fixed_git, monkeypatch
):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        _, body = s3_create(client, fixed_git)
        project = body["project_id"]
        first = rule(client, project).json()
        part = {"scope_kind": "path_prefix", "path_prefix": "src"}
        result = rule(
            client,
            project,
            1,
            "supersede",
            part,
            [{"project_decision_id": first["project_decision_id"], "effective_scope": part}],
            key="supersede",
        )
        assert result.status_code == 201, result.text
        repeated = rule(
            client,
            project,
            2,
            "withdraw",
            part,
            [{"project_decision_id": first["project_decision_id"], "effective_scope": part}],
            key="removed",
        )
        assert repeated.status_code == 409, repeated.text
        base = app.state.contract_reviews
        monkeypatch.setattr(base.decisions, "require_enabled", lambda: None)
        # Old endpoint must not return a silently filtered, incomplete ruleset.
        with pytest.raises(ReviewError, match="新格式") as error:
            base.decisions.list(project)
        assert error.value.code == "RULE_FORMAT_UNSUPPORTED"
