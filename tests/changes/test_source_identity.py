"""Host-generated Planning source identifiers keep their full SHA256 identity."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_proposals import proposal_request

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.changes.protocol import ReportProposalRequest
from specflow.contract_review.common import canonical


def test_full_host_source_identity_is_accepted_without_truncation():
    for source_id in ("psrc_" + "a" * 64, "x" * 128):
        request = proposal_request(
            edits=[{"op": "replace", "source_id": source_id, "new_text": "after"}]
        )
        assert request.candidate.edits[0].source_id == source_id


@pytest.mark.parametrize("invalid", ["", "x" * 129, 123, None, ["psrc"], {"id": "psrc"}])
def test_invalid_source_identity_stays_strict(invalid):
    body = proposal_request().model_dump()
    body["candidate"]["edits"][0]["source_id"] = invalid
    with pytest.raises(ValidationError):
        ReportProposalRequest.model_validate(body)


def test_actual_http_replaces_full_host_source_identity(changes, tmp_path):
    service, _ = changes
    source_id = "psrc_" + "a" * 64
    with service.store.transaction() as conn:
        manifest = json.loads(
            service.store.row(
                conn, "SELECT manifest FROM contract_review_snapshots WHERE id='snapshot'"
            )["manifest"]
        )
        manifest["files"][0]["source_id"] = source_id
        service.store.execute(
            conn,
            "UPDATE contract_review_snapshots SET manifest=:body WHERE id='snapshot'",
            body=canonical(manifest),
        )
        service.store.execute(
            conn,
            "UPDATE contract_review_source_blobs SET id=:id WHERE id='source-doc'",
            id=source_id,
        )
    app = create_app(
        str(service.store.database.engine.url),
        tmp_path / "artifacts",
        ApiSecurity(api_key="write-source-key", allowed_repository_roots=(str(tmp_path),)),
        contract_review_profiles={},
        change_configuration=service.configuration,
    )
    with TestClient(app, headers={"X-API-Key": "write-source-key"}) as client:
        route = "/api/v1/contract-reviews/review/change-proposals"
        source = client.get("/api/v1/contract-reviews/review/change-sources/" + source_id)
        assert source.status_code == 200
        body = proposal_request().model_dump()
        body["candidate"]["edits"][0]["source_id"] = source_id
        accepted = client.post(route, json=body, headers={"Idempotency-Key": "full-source"})
        assert accepted.status_code == 201, accepted.text
        view = client.get(route + "/" + accepted.json()["proposal_id"])
        assert view.status_code == 200
        assert view.json()["edits"][0]["source_id"] == source_id
        assert view.json()["edits"][0]["path"] == "docs/guide.md"
