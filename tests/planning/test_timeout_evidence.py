"""Local timeout facts, identity fencing and late cleanup without provider traffic."""

import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from test_runtime_evaluation import runtime, submit_and_wait
from test_runtime_evaluation import trial_source as trial_source
from test_s1 import fixed_git as fixed_git

from specflow.contract_review.common import ReviewError, canonical
from specflow.contract_review.provider import (
    OpenAIReviewAdapter,
    ProviderFailure,
    safe_provider_diagnostics,
)
from specflow.contract_review.worker import ReviewWorker
from specflow.llm.providers.config import OpenAICompatibleConfig


class UnknownTimeout(httpx.TimeoutException):
    pass


def request_for(adapter):
    profile = {
        "model": "diagnostic-model",
        "execution_mode": "test",
        "max_output_tokens": 32,
        "provider_binding": adapter.binding,
    }
    payload = {
        "model": profile["model"],
        "messages": [{"role": "user", "content": "synthetic-request-do-not-record"}],
        "temperature": 0.0,
        "max_tokens": 32,
        "response_format": {"type": "json_object"},
    }
    return payload, profile


def adapter_for(handler):
    return OpenAIReviewAdapter(
        OpenAICompatibleConfig(
            "https://synthetic-do-not-record.invalid",
            "synthetic-secret-do-not-record",
            "diagnostic-model",
            45,
        ),
        transport=httpx.MockTransport(handler),
        execution_mode="test",
    )


@pytest.mark.parametrize(
    "error_type,subtype",
    [
        (httpx.ConnectTimeout, "connect"),
        (httpx.ReadTimeout, "read"),
        (httpx.WriteTimeout, "write"),
        (httpx.PoolTimeout, "pool"),
        (UnknownTimeout, "unspecified"),
    ],
)
def test_mock_transport_timeout_keeps_old_contract_and_only_local_facts(error_type, subtype):
    seen = []

    def respond(request):
        seen.append(request.extensions["timeout"])
        raise error_type("synthetic-exception-and-secret-do-not-record", request=request)

    with adapter_for(respond) as adapter:
        payload, profile = request_for(adapter)
        with adapter.request_timeout(7):
            with pytest.raises(ProviderFailure) as caught:
                adapter.complete(payload, profile=profile)
        failure = caught.value
        assert failure.code == "PROVIDER_TIMEOUT" and failure.retryable
        assert failure.remote_outcome == "unknown" and failure.usage == {}
        diagnostics = failure.diagnostics
        assert diagnostics["timeout_subtype"] == subtype
        assert diagnostics["elapsed_seconds"] >= 0
        assert diagnostics["effective_timeout_seconds"] == seen[0]["read"] == 7
        assert diagnostics["effective_pool_timeout_seconds"] == seen[0]["pool"] == 5
        assert diagnostics["local_stages"] == [
            "adapter_started",
            "client_ready",
            "request_stream_started",
        ]
        assert len(seen) == 1
        assert all(
            marker not in canonical(diagnostics)
            for marker in (
                "synthetic-secret",
                "synthetic-exception",
                "synthetic-request",
                "https://",
                "Authorization",
                "remote_request_id",
            )
        )


@pytest.mark.parametrize("first_chunk", [False, True])
def test_body_read_timeout_distinguishes_attempted_read_from_received_bytes(first_chunk):
    class InterruptedBody(httpx.SyncByteStream):
        def __iter__(self):
            if first_chunk:
                yield b"x" * 8192
            raise httpx.ReadTimeout("synthetic-body-error-do-not-record")

    with adapter_for(lambda _: httpx.Response(200, stream=InterruptedBody())) as adapter:
        payload, profile = request_for(adapter)
        with pytest.raises(ProviderFailure) as caught:
            adapter.complete(payload, profile=profile)
        diagnostics = caught.value.diagnostics
        assert diagnostics["timeout_subtype"] == "read"
        assert diagnostics["effective_timeout_seconds"] == 45
        assert "response_headers_received" in diagnostics["local_stages"]
        assert "response_body_read_attempted" in diagnostics["local_stages"]
        assert ("response_body_chunk_received" in diagnostics["local_stages"]) is first_chunk
        assert "response_body_complete" not in diagnostics["local_stages"]


def test_exhausted_effective_timeout_does_not_claim_transport_entry():
    seen = []
    with adapter_for(lambda request: seen.append(request)) as adapter:
        payload, profile = request_for(adapter)
        with adapter.request_timeout(0), pytest.raises(ProviderFailure) as caught:
            adapter.complete(payload, profile=profile)
        failure = caught.value
        assert failure.code == "PROVIDER_TIMEOUT" and not failure.retryable
        assert failure.remote_outcome == "not_applicable" and not seen
        assert failure.diagnostics["effective_timeout_seconds"] == 0
        assert failure.diagnostics["local_stages"] == ["adapter_started"]


def test_diagnostics_white_list_discards_secrets_and_invalid_values():
    supplied = {
        "timeout_subtype": "read",
        "elapsed_seconds": 0.25,
        "effective_timeout_seconds": 45,
        "effective_pool_timeout_seconds": 5,
        "local_stages": ["adapter_started", "synthetic-secret", {}, "adapter_started"],
        "context_deadline": "2026-11-10T08:00:00+08:00",
        "child_deadline": "synthetic-secret",
        "url": "https://synthetic-secret.invalid",
        "headers": {"Authorization": "synthetic-secret"},
        "request": {"messages": ["synthetic-secret"]},
        "exception": "synthetic-secret",
        "remote_request_id": "synthetic-secret",
        "remote_accepted": True,
    }
    expected = {
        "timeout_subtype": "read",
        "elapsed_seconds": 0.25,
        "effective_timeout_seconds": 45,
        "effective_pool_timeout_seconds": 5,
        "local_stages": ["adapter_started"],
        "context_deadline": "2026-11-10T00:00:00+00:00",
    }
    assert safe_provider_diagnostics(supplied) == expected
    failure = ProviderFailure(
        "PROVIDER_TIMEOUT",
        retryable=True,
        usage={"input_tokens": 3},
        remote_outcome="unknown",
        diagnostics=supplied,
    )
    supplied["local_stages"].append("client_ready")
    assert failure.diagnostics == expected and failure.usage == {"input_tokens": 3}
    assert "synthetic-secret" not in canonical(failure.diagnostics)
    legacy = ProviderFailure("LEGACY_CODE")
    assert legacy.diagnostics == {} and legacy.remote_outcome == "unknown"


@pytest.mark.parametrize(
    "value",
    [
        None,
        "synthetic-secret",
        {
            "timeout_subtype": [],
            "elapsed_seconds": True,
            "effective_timeout_seconds": float("nan"),
            "effective_pool_timeout_seconds": -1,
            "local_stages": [{}],
            "context_deadline": "synthetic-secret",
        },
    ],
)
def test_invalid_diagnostics_cannot_escape_the_white_list(value):
    assert safe_provider_diagnostics(value) == {}


def stored_call(app, call_id):
    with app.state.contract_reviews.store.read() as conn:
        row = conn.exec_driver_sql(
            "SELECT status,version,body FROM contract_review_calls WHERE id=?", (call_id,)
        ).one()
    return row.status, row.version, json.loads(row.body)


def test_host_wait_is_preserved_when_original_adapter_times_out_later(
    tmp_path, trial_source, monkeypatch
):
    entered, release = threading.Event(), threading.Event()

    def held(*_):
        entered.set()
        assert release.wait(5), "Controlled test did not release original adapter"
        raise httpx.ReadTimeout("synthetic-late-timeout-secret")

    # Exercise the existing host branch deterministically; production limits are unchanged.
    monkeypatch.setattr(ReviewWorker, "remaining_scope_seconds", staticmethod(lambda _: 0.05))
    app, adapter, ledger, captures, sha = runtime(tmp_path, trial_source, on_transport=held)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        worker = app.state.contract_reviews.worker
        try:
            accepted, status = submit_and_wait(client, trial_source[0], sha)
            assert entered.is_set() and status["error_code"] == "CALL_RESULT_UNKNOWN", status
            assert len(captures) == 1 and worker.pending is not None
            _, _, call_id, instance_id, context = worker.pending
            before_status, before_version, before = stored_call(app, call_id)
            assert before_status == "UNKNOWN" and before["acceptance"] is None
            assert before["input_id"] == status["input_id"] == context["input_id"]
            assert before["execution_instance_id"] == instance_id
            local = before["local_wait_diagnostics"]
            assert local["local_stages"] == ["worker_wait_started"]
            assert local["effective_timeout_seconds"] == 0.05
            assert local["elapsed_seconds"] >= 0.05
            assert "context_deadline" in local and "failure" not in before
            inputs = app.state.contract_reviews.planning.inputs
            inputs.record_local_wait(
                worker.ledger,
                context,
                call_id,
                instance_id,
                {"elapsed_seconds": 999, "local_stages": ["worker_wait_started"]},
            )
            assert stored_call(app, call_id)[1:] == (before_version, before)
            for changed_context, changed_instance in (
                ({**context, "input_id": "other-input"}, instance_id),
                ({**context, "attempt_token": "other-attempt"}, instance_id),
                (context, "other-instance"),
            ):
                with pytest.raises(ReviewError) as stale:
                    inputs.record_local_wait(
                        worker.ledger,
                        changed_context,
                        call_id,
                        changed_instance,
                        {"elapsed_seconds": 0.1},
                    )
                assert stale.value.code == "STALE_EXECUTION"
        finally:
            release.set()
        deadline = time.monotonic() + 3
        while worker.pending is not None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert worker.pending is None and adapter.lifecycle["active_calls"] == 0
        final_status, version, after = stored_call(app, call_id)
        assert final_status == "UNKNOWN" and after["local_io_state"] == "quiesced"
        assert after["local_wait_diagnostics"] == local and after["acceptance"] is None
        failure = after["failure"]
        assert failure["code"] == "PROVIDER_TIMEOUT" and failure["retryable"]
        assert failure["diagnostics"]["timeout_subtype"] == "read"
        assert failure["diagnostics"]["effective_timeout_seconds"] == 0.05
        # Adapter execution and host waiting have distinct monotonic start points.
        assert failure["diagnostics"]["elapsed_seconds"] >= 0
        assert failure["diagnostics"]["local_stages"] == [
            "adapter_started",
            "client_ready",
            "request_stream_started",
        ]
        inputs.record_failure(
            worker.ledger,
            context,
            call_id,
            ProviderFailure("PROVIDER_TIMEOUT", retryable=True, diagnostics=failure["diagnostics"]),
        )
        assert stored_call(app, call_id) == (final_status, version, after)
        final = client.get(f"/api/v1/planning-requests/{accepted['planning_id']}").json()
        assert final["status"] == "failed" and final["error_code"] == "CALL_RESULT_UNKNOWN"
        assert final["current_plan_id"] is None and len(captures) == 1
        assert final["budget"]["tool_actions"] == 0
        assert ledger.export()["calls"][0]["state"] == "UNKNOWN"
    assert adapter.lifecycle["phase"] == "closed"


def test_original_failure_without_diagnostics_keeps_old_shape_and_idempotence(
    tmp_path, trial_source
):
    class EmptyResponse:
        def handle(self, _):
            return {"choices": [{"message": {"content": ""}}]}

    contexts = []

    def remember(*_):
        contexts.append(app.state.contract_reviews.worker.pending[4])

    app, _, _, captures, sha = runtime(
        tmp_path, trial_source, model=EmptyResponse(), on_transport=remember
    )
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["error_code"] == "PROVIDER_RESPONSE_INVALID", status
        call_id = captures[0]["call"]["id"]
        before = stored_call(app, call_id)
        assert before[0] == "failed"
        assert before[2]["failure"] == {"code": "PROVIDER_RESPONSE_INVALID", "retryable": False}
        assert "local_wait_diagnostics" not in before[2]
        service = app.state.contract_reviews
        failure = ProviderFailure("PROVIDER_RESPONSE_INVALID", remote_outcome="known")
        service.planning.inputs.record_failure(service.worker.ledger, contexts[0], call_id, failure)
        assert stored_call(app, call_id) == before
        with pytest.raises(ReviewError) as stale:
            service.planning.inputs.record_failure(
                service.worker.ledger,
                {**contexts[0], "input_id": "foreign-input"},
                call_id,
                failure,
            )
        assert stale.value.code == "STALE_EXECUTION"
