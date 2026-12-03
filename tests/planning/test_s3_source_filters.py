"""Negative project/grant/version cases through product source and retrieval APIs."""

import shutil

from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, get, wait
from test_s2 import app_client as app_client
from test_s3 import s3_create
from test_s3_faults import ContractEncoder, ProposalAdapter


class DocumentProposalAdapter(ProposalAdapter):
    def action(self, data):
        if not data["observations"]:
            return self.wrap(
                "read_tool", arguments={"tool": "read_document", "document_key": "guide/policy.md"}
            )
        return super().action(data)


class NoMemoryAdapter(Adapter):
    def action(self, data):
        if not data["observations"]:
            return self.wrap("read_tool", arguments={"tool": "read_file", "path": "settings.ts"})
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))


def test_project_and_document_version_are_filtered_before_ranking(app_client, fixed_git, tmp_path):
    document = tmp_path / "policy.md"
    document.write_text("Policy revision one.", encoding="utf-8")
    with app_client(DocumentProposalAdapter(), engine_version="planning-engine.s3") as (
        client,
        app,
    ):
        first, body = s3_create(client, fixed_git, document)
        wait(client, first["planning_id"], ("delivered",))
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = ContractEncoder()
        entry = client.get(f"/api/v1/projects/{body['project_id']}/knowledge").json()["items"][0]
        assert entry["source_refs"][0]["source_kind"] == "local_document"
        app.state.contract_reviews.worker.adapter = NoMemoryAdapter()
        isolated_root = tmp_path / "isolated-repository"
        shutil.copytree(fixed_git[0], isolated_root)
        other, other_body = s3_create(client, (isolated_root, fixed_git[1]), key="isolated-project")
        wait(client, other["planning_id"], ("delivered",))
        other_base = f"/api/v1/planning-requests/{other['planning_id']}"
        assert client.post(other_base + "/index").status_code == 200
        isolated = client.post(
            other_base + "/retrieval",
            json={"tool": "retrieve", "query": "Policy", "mode": "hybrid"},
        )
        assert isolated.status_code == 200, isolated.text
        assert all(
            item["project_id"] == other_body["project_id"] and item["source_id"] != entry["id"]
            for item in isolated.json()["candidates"]
        )
        base = f"/api/v1/planning-requests/{first['planning_id']}"
        state = get(client, first["planning_id"])
        paused = client.post(
            base + "/pause",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "reason": "暂停中刷新文档来源。",
            },
            headers={"Idempotency-Key": "pause"},
        )
        assert paused.status_code == 202
        state = get(client, first["planning_id"])
        document.write_text("Policy revision two.", encoding="utf-8")
        refreshed = client.post(
            base + "/refresh",
            json={
                "expected_input_id": state["input_id"],
                "expected_control_version": state["control_version"],
                "source": body["source"],
                "documents": body["documents"],
                "reason": "显式新文档版本。",
            },
            headers={"Idempotency-Key": "refresh"},
        )
        assert refreshed.status_code == 202, refreshed.text
        assert refreshed.json()["phase"] == "paused"
        assert client.post(base + "/index").status_code == 200
        current = client.post(
            base + "/retrieval", json={"tool": "retrieve", "query": "Policy", "mode": "hybrid"}
        )
        assert current.status_code == 200
        assert all(item["source_id"] != entry["id"] for item in current.json()["candidates"])
        assert any(item["source_kind"] == "local_document" for item in current.json()["candidates"])


def test_local_format_and_outside_grant_are_rejected_before_intake(app_client, fixed_git, tmp_path):
    unsupported = tmp_path / "policy.json"
    unsupported.write_text("{}", encoding="utf-8")
    outside = tmp_path.parent / (tmp_path.name + "-outside.md")
    outside.write_text("Outside allowed project root.", encoding="utf-8")
    with app_client(engine_version="planning-engine.s3") as (client, app):
        _, body = s3_create(client, fixed_git)
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            count = conn.exec_driver_sql("SELECT count(*) FROM contract_reviews").scalar_one()
        for file, code in ((unsupported, 422), (outside, 403)):
            response = client.post(
                "/api/v1/planning-requests",
                json={
                    **body,
                    "documents": [{"document_key": "guide/policy.md", "path": str(file)}],
                },
                headers={"Idempotency-Key": file.stem},
            )
            assert response.status_code == code, response.text
        with domain.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_reviews").scalar_one() == count
            )
