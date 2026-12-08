"""Report, Impact, UNKNOWN and S3 planning coexist in one real API/Worker database."""

import json

from fastapi.testclient import TestClient
from test_impact_discovery import ImpactAdapter, discover, terminal

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.impact_schemas import discovery_profile
from specflow.contract_review.provider import ProviderFailure


class MixedAdapter:
    execution_mode = "test"

    def __init__(self, legacy):
        self.legacy = ImpactAdapter(legacy)
        self.fail_legacy = False
        self.kinds = []

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "source_bundle" not in data:
            self.kinds.append("impact" if "change_request" in data else "report")
            if self.fail_legacy and "change_request" not in data:
                self.fail_legacy = False
                raise ProviderFailure("S4_SYNTHETIC_UNKNOWN", remote_outcome="unknown")
            return self.legacy.complete(payload)
        self.kinds.append("planning")
        if "candidate_plan" in data:
            value = {"schema_version": "planning-review.s1.v1", "outcome": "accept", "issues": []}
            value.update(
                {
                    key: data[key]
                    for key in (
                        "candidate_id",
                        "candidate_hash",
                        "input_id",
                        "rules_version",
                        "basis_sequence",
                    )
                }
            )
        elif not data["observations"]:
            value = {
                "schema_version": "planning.s2.v1",
                "action": "read_tool",
                "arguments": {"tool": "read_file", "path": "docs/api.md"},
            }
        else:
            refs = [
                ref["evidence_id"]
                for observation in data["observations"]
                for ref in observation["result"].get("evidence", [])
            ]
            value = {
                "schema_version": "planning.s2.v1",
                "action": "propose_plan",
                "delivery": "complete",
                "plan": {
                    "schema_version": "planning-plan.s2.v1",
                    "goal": data["request"],
                    "constraints": ["只验证类型隔离，不执行实施。"],
                    "existing_behavior": ["固定文档已读取。"],
                    "recommendation": "按当前原文交接配置调查。",
                    "scope": ["混合库工程合同"],
                    "failure_and_rollback": ["保留原报告和未知调用。"],
                    "changes": ["新增独立planning类型。"],
                    "evidence_refs": refs,
                    "acceptance": [
                        {
                            "criterion": "新旧入口及身份隔离。",
                            "method": "本工程断言。",
                            "evidence_refs": refs,
                        }
                    ],
                    "limitations": ["任务与Reviewer受控，业务语义NOT_RUN。"],
                },
            }
        return {"content": json.dumps(value), "usage": {"input_tokens": 3, "output_tokens": 4}}


def test_old_report_impact_unknown_and_plan_share_database_without_type_confusion(
    tmp_path, git_repo, test_profile, controlled_adapter, record_property
):
    root, _, original = git_repo
    adapter = MixedAdapter(controlled_adapter())
    security = ApiSecurity(api_key="s4-mixed", allowed_repository_roots=(str(tmp_path),))

    def application():
        return create_app(
            f"sqlite:///{(tmp_path / 'mixed.sqlite').as_posix()}",
            tmp_path / "artifacts",
            security,
            contract_review_profiles={test_profile["profile_id"]: test_profile},
            contract_impact_profiles={
                "impact-test": discovery_profile("impact-test", "controlled-test")
            },
            planning_profiles={
                "s3": {
                    "profile_id": "s3",
                    "engine_version": "planning-engine.s3",
                    "protocol_version": "planning.s2.v1",
                }
            },
            contract_review_adapter=adapter,
            include_run_api=False,
        )

    app = application()
    with TestClient(app) as client:
        client.headers["X-API-Key"] = "s4-mixed"
        response = client.post(
            "/api/v1/projects", json={"name": "Mixed", "repository_path": str(root)}
        )
        assert response.status_code == 201, response.text
        project = response.json()["id"]
        body = {
            **original,
            "project_id": project,
            "execution_profile_id": test_profile["profile_id"],
        }
        response = client.post(
            "/api/v1/contract-reviews", json=body, headers={"Idempotency-Key": "report"}
        )
        assert response.status_code == 202, response.text
        report_id = response.json()["review_id"]
        terminal(client, "/api/v1/contract-reviews/" + report_id)
        report = client.get(f"/api/v1/contract-reviews/{report_id}/report")
        assert report.status_code == 200, report.text
        impact_id, impact = discover(
            client,
            {
                "project_id": project,
                "change_request": "核对固定文档影响。",
                "source": original["source"],
                "authority_bindings": original["authority_bindings"],
                "ruleset_usage": {"mode": "none"},
                "execution_profile_id": "impact-test",
            },
        )
        adapter.fail_legacy = True
        response = client.post(
            "/api/v1/contract-reviews", json=body, headers={"Idempotency-Key": "unknown"}
        )
        assert response.status_code == 202, response.text
        unknown_id = response.json()["review_id"]
        unknown = terminal(client, "/api/v1/contract-reviews/" + unknown_id)
        assert unknown["status"] == "failed"
        response = client.post(
            "/api/v1/planning-requests",
            json={
                "project_id": project,
                "request": "普通配置需求，无finding和API target。",
                "source": {"kind": "git_commit", "commit_sha": original["source"]["commit_sha"]},
                "execution_profile_id": "s3",
            },
            headers={"Idempotency-Key": "plan"},
        )
        assert response.status_code == 202, response.text
        planning_id = response.json()["planning_id"]
        final = terminal(client, "/api/v1/planning-requests/" + planning_id)
        assert final["phase"] == "delivered", final
        plan = client.get(f"/api/v1/planning-requests/{planning_id}/plan").json()
        assert client.get(f"/api/v1/contract-reviews/{planning_id}").status_code == 404
        assert client.get(f"/api/v1/planning-requests/{report_id}").status_code == 404
        assert client.get(f"/api/v1/contract-impact-discoveries/{planning_id}").status_code == 404
        with app.state.contract_reviews.store.read() as conn:
            calls = list(
                conn.exec_driver_sql(
                    "SELECT c.status,c.body FROM contract_review_calls c "
                    "JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=?",
                    (unknown_id,),
                ).mappings()
            )
            assert len(calls) == 1 and calls[0]["status"] == "UNKNOWN"
            assert json.loads(calls[0]["body"])["local_io_state"] == "quiesced"
        record_property("same_database_types", "report,impact,UNKNOWN,planning")
        record_property("unknown_original_calls_preserved", len(calls))
    with TestClient(application()) as client:
        client.headers["X-API-Key"] = "s4-mixed"
        assert client.get(f"/api/v1/contract-reviews/{report_id}/report").json() == report.json()
        assert (
            client.get(f"/api/v1/contract-impact-discoveries/{impact_id}").json()["catalog"]
            == impact["catalog"]
        )
        assert client.get(f"/api/v1/planning-requests/{planning_id}/plan").json() == plan
        after = client.get(f"/api/v1/contract-reviews/{unknown_id}").json()
        assert after["current_input_revision_id"] == unknown["current_input_revision_id"]
        assert after["budget"] == unknown["budget"]
    assert set(adapter.kinds) == {"report", "impact", "planning"}
