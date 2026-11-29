"""Atomic intake, stable replay and authenticated evidence queries."""

import copy
import json

import pytest
from sqlalchemy import text

from specflow.contract_review.common import ReviewError, digest
from specflow.contract_review.schemas import Check, CreateReview
from specflow.contract_review.service import ReviewService

URL = "/api/v1/contract-reviews"


def create(client, body, key="create-one"):
    return client.post(URL, json=body, headers={"Idempotency-Key": key})


def test_accepted_input_is_durable_and_replay_returns_original_response(review_client):
    client, domain, body = review_client
    first = create(client, body)
    assert first.status_code == 202, first.text
    accepted = first.json()
    review_id = accepted["review_id"]
    status = client.get(URL + "/" + review_id).json()
    assert status["status"] == "queued"
    assert status["report_available"] is False
    assert len(status["check_manifest"]) == 2
    assert status["execution_profile"]["execution_mode"] == "test"
    assert status["dispatch_gate"]["reason_codes"] == ["runtime_not_ready"]
    assert (
        client.get(URL + "/" + review_id + "/report").json()["error"]["code"]
        == "REPORT_NOT_AVAILABLE"
    )
    with domain.store.read() as conn:
        row = domain.store.row(
            conn,
            "SELECT body FROM contract_review_inputs WHERE id=:id",
            id=accepted["input_revision_id"],
        )
        assert json.loads(row["body"])["original_request"] == body
        assert (
            domain.store.row(conn, "SELECT count(*) AS n FROM contract_review_source_blobs")["n"]
            == 4
        )
    assert create(client, body).json() == accepted
    altered = copy.deepcopy(body)
    altered["request"] += "changed"
    assert create(client, altered).json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    with domain.store.read() as conn:
        assert domain.store.row(conn, "SELECT count(*) AS n FROM contract_reviews")["n"] == 1


def test_event_append_failure_rolls_back_entire_intake(review_client, monkeypatch):
    client, domain, body = review_client

    def fail(*args, **kwargs):
        raise ReviewError("STORAGE_CAPACITY_EXCEEDED", "Injected write failure", 503)

    monkeypatch.setattr(domain.store, "event", fail)
    assert create(client, body).status_code == 503
    with domain.store.read() as conn:
        for table in (
            "contract_reviews",
            "contract_review_inputs",
            "contract_review_snapshots",
            "contract_review_jobs",
            "contract_review_source_blobs",
            "contract_review_idempotency",
        ):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
        assert (
            domain.store.row(conn, "SELECT * FROM contract_review_capacity WHERE id=1")[
                "snapshot_bytes"
            ]
            == 0
        )


def test_snapshot_capacity_and_invalid_authority_create_no_partial_review(review_client):
    client, domain, body = review_client
    domain.store.snapshot_capacity = 1
    assert create(client, body).json()["error"]["code"] == "STORAGE_CAPACITY_EXCEEDED"
    domain.store.snapshot_capacity = 1024**3
    body["authority_bindings"][0]["path"] = "missing.json"
    assert create(client, body).json()["error"]["code"] == "INVALID_AUTHORITY_BINDING"
    with domain.store.read() as conn:
        assert domain.store.row(conn, "SELECT count(*) AS n FROM contract_reviews")["n"] == 0


def test_event_body_is_available_only_under_correct_review(review_client):
    client, _, body = review_client
    first, second = create(client, body).json(), create(client, body, "second").json()
    base = URL + "/" + first["review_id"]
    events = client.get(base + "/events").json()
    assert events["next_cursor"] is None
    event_id = events["items"][0]["event_id"]
    assert client.get(base + "/events/" + event_id).json()["payload"] == first
    wrong = client.get(URL + "/" + second["review_id"] + "/events/" + event_id)
    assert wrong.status_code == 404
    assert client.get(base + "/events", params={"job_id": second["job_id"]}).status_code == 404
    assert client.get(base, params={"unknown": "value"}).status_code == 422
    assert client.get(base + "/events", params={"cursor": "not-a-cursor"}).status_code == 422
    client.headers.pop("X-API-Key")
    assert client.get(base + "/events/" + event_id).status_code == 401


def test_oversized_request_and_disabled_profile_do_not_create_rows(review_client):
    client, domain, body = review_client
    response = client.post(URL, content=b"x" * (1024**2 + 1), headers={"Idempotency-Key": "large"})
    assert response.status_code == 413
    domain.profiles.clear()
    assert create(client, body).json()["error"]["code"] == "RETRY_PROFILE_UNAVAILABLE"
    with domain.store.read() as conn:
        assert domain.store.row(conn, "SELECT count(*) AS n FROM contract_reviews")["n"] == 0


def test_profile_does_not_accept_or_echo_credentials_or_unselected_options(review_client):
    _, domain, _ = review_client
    profiles = copy.deepcopy(domain.profiles)
    profile = next(iter(profiles.values()))
    profile["api_key"] = "synthetic-credential-sentinel"
    with pytest.raises(RuntimeError) as caught:
        ReviewService(domain.store, domain.snapshot_reader, profiles)
    assert "synthetic-credential-sentinel" not in str(caught.value)
    del profile["api_key"]
    profile["options"]["write"] = True
    with pytest.raises(RuntimeError):
        ReviewService(domain.store, domain.snapshot_reader, profiles)


def test_required_sources_freeze_implementation_without_rule_authority(review_client):
    client, domain, body = review_client
    required = [{"path": "src/api.py", "selector": {"kind": "full"}}]
    body["targets"][0]["checks"][0]["required_source_selectors"] = required
    response = create(client, body)
    assert response.status_code == 202, response.text
    accepted = response.json()
    with domain.store.read() as conn:
        frozen = domain.verifications.input(
            conn, accepted["review_id"], accepted["input_revision_id"]
        )
    refs = frozen["check_manifest"][0]["required_source_refs"]
    assert len(refs) == 1 and refs[0]["selector"] == {"kind": "full"}
    with domain.store.read() as conn:
        snapshot = json.loads(
            domain.store.row(
                conn,
                "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
                id=frozen["snapshot_id"],
            )["manifest"]
        )
    implementation = next(source for source in snapshot["files"] if source["path"] == "src/api.py")
    assert refs[0]["source_id"] == implementation["source_id"]
    assert implementation["roles"] == ["implementation"]
    assert all(
        record["body_ref"]["source_id"] != implementation["source_id"]
        for record in frozen["adoption_records"]
    )
    assert "required_source_refs" not in frozen["check_manifest"][1]
    assert frozen["original_request"] == body
    assert create(client, body).json() == accepted
    body["targets"][0]["checks"][0]["required_source_selectors"][0]["path"] = "docs/api.md"
    assert create(client, body).json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        [{"path": "src/api.py", "selector": {"kind": "full"}}] * 2,
        [
            {"path": "src/api.py", "selector": {"kind": "lines", "start_line": n, "end_line": n}}
            for n in range(1, 22)
        ],
        [{"path": "../api.py", "selector": {"kind": "full"}}],
        [{"path": "src/api.py", "selector": {"kind": "lines", "start_line": 3, "end_line": 1}}],
    ],
)
def test_required_source_selector_rejects_invalid_explicit_values(review_client, value):
    with pytest.raises(ValueError):
        Check.model_validate(
            {"key": "c", "behavior": "核对正文", "required_source_selectors": value}
        )
    client, domain, body = review_client
    body["targets"][0]["checks"][0]["required_source_selectors"] = value
    assert create(client, body).status_code == 422
    with domain.store.read() as conn:
        assert conn.execute(text("SELECT count(*) FROM contract_reviews")).scalar_one() == 0


def test_required_source_must_be_selected_even_if_present_in_commit(review_client):
    client, domain, body = review_client
    body["source"]["groups"] = [
        group for group in body["source"]["groups"] if group["role"] != "implementation"
    ]
    body["targets"][0]["checks"][0]["required_source_selectors"] = [
        {"path": "src/api.py", "selector": {"kind": "full"}}
    ]
    assert create(client, body).status_code == 422
    with domain.store.read() as conn:
        for table in (
            "contract_reviews",
            "contract_review_snapshots",
            "contract_review_source_blobs",
            "contract_review_idempotency",
        ):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0


def test_required_source_selector_bound_and_legacy_canonical_payload(review_client):
    client, domain, body = review_client
    raw = {"key": "c", "behavior": "核对正文"}
    assert Check.model_validate(raw).required_source_selectors is None
    assert Check.model_validate(raw).model_dump(exclude_none=True) == {**raw, "rule_selectors": []}
    values = [
        {"path": "src/api.py", "selector": {"kind": "lines", "start_line": n, "end_line": n}}
        for n in range(1, 21)
    ]
    assert (
        len(
            Check.model_validate(
                {**raw, "required_source_selectors": values}
            ).required_source_selectors
        )
        == 20
    )
    expected = copy.deepcopy(body)
    for target in expected["targets"]:
        for check in target["checks"]:
            check.setdefault("rule_selectors", [])
    assert CreateReview.model_validate(body).model_dump(exclude_none=True) == expected
    accepted = create(client, body).json()
    assert create(client, body).json() == accepted
    with domain.store.read() as conn:
        remembered = domain.store.row(conn, "SELECT * FROM contract_review_idempotency")
        assert remembered["payload_hash"] == digest(expected)
        frozen = domain.verifications.input(
            conn, accepted["review_id"], accepted["input_revision_id"]
        )
    assert all(
        set(item) == {"check_id", "target_id", "key", "behavior", "rule_source_refs"}
        for item in frozen["check_manifest"]
    )


@pytest.mark.parametrize(
    "reference",
    [
        {"path": "not-selected.py", "selector": {"kind": "full"}},
        {"path": "src/api.py", "selector": {"kind": "lines", "start_line": 1, "end_line": 9999}},
        {"path": "contracts/v2.json", "selector": {"kind": "json_pointer", "pointer": "/missing"}},
    ],
)
def test_unavailable_required_source_is_rejected_atomically(review_client, reference):
    client, domain, body = review_client
    body["targets"][0]["checks"][0]["required_source_selectors"] = [reference]
    result = create(client, body)
    assert result.status_code == 422, result.text
    with domain.store.read() as conn:
        for table in (
            "contract_reviews",
            "contract_review_inputs",
            "contract_review_snapshots",
            "contract_review_jobs",
            "contract_review_source_blobs",
            "contract_review_idempotency",
        ):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
