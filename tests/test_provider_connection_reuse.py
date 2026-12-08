"""Real HTTP/1.1 loopback TCP accepts; all other destinations retain offline blocking."""

import json
import socket
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from specflow.contract_review.provider import OpenAIReviewAdapter, ProviderFailure
from specflow.llm.providers.config import OpenAICompatibleConfig

REAL_HANDLE_REQUEST = httpx.HTTPTransport.handle_request


@pytest.fixture
def tcp_server(monkeypatch):
    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def get_request(self):
            connection, address = super().get_request()
            with self.count_lock:
                self.accepts += 1
                self.active_connections += 1
            return connection, address

        def close_request(self, request):
            try:
                super().close_request(request)
            finally:
                with self.count_lock:
                    self.active_connections -= 1

        def handle_error(self, *args):
            self.connection_errors += 1

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.requests.append(
                {
                    "path": self.path,
                    "model": body["model"],
                    "authorization": self.headers.get("Authorization"),
                    "cookie": self.headers.get("Cookie"),
                }
            )
            mode = self.server.modes.pop(0) if self.server.modes else "valid"
            content = '{"ok":true}'
            if self.server.model_callback is not None:
                mode, content = self.server.model_callback(body)
            if mode == "disconnect":
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            data = (
                b"x" * (128 * 1024 + 1)
                if mode == "oversized"
                else b"\xff"
                if mode == "invalid"
                else json.dumps(
                    {
                        "model": body["model"],
                        "choices": [{"message": {"content": content}}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                    }
                ).encode()
            )
            self.send_response(500 if mode == "server_error" else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Set-Cookie", "untrusted_session=must_not_propagate; Path=/")
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()

    server = Server(("127.0.0.1", 0), Handler)
    server.accepts = server.connection_errors = 0
    server.active_connections = 0
    server.count_lock = threading.Lock()
    server.model_callback = None
    server.requests = []
    server.modes = []
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def only_bound_loopback(transport, request):
        policy = sys.modules.get("specflow_inference_guard")
        if policy is not None:
            return policy.send_to_fixture(server, transport, request)
        # The per-test network guard on older checkouts installs after collection.
        if (request.url.scheme, request.url.host, request.url.port) == ("http", "127.0.0.1", port):
            return REAL_HANDLE_REQUEST(transport, request)
        raise AssertionError("Non-fixture HTTP remains forbidden")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", only_bound_loopback)
    server.base_url = f"http://127.0.0.1:{port}"
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def request_for(adapter, model="tcp-model"):
    profile = {
        "provider_binding": adapter.binding,
        "model": model,
        "execution_mode": adapter.execution_mode,
        "max_output_tokens": 8,
    }
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Synthetic local protocol probe."}],
        "temperature": 0.0,
        "max_tokens": 8,
        "response_format": {"type": "json_object"},
    }
    return payload, profile


def test_three_requests_reuse_one_tcp_and_fresh_client_control_uses_three(
    tcp_server, record_property
):
    config = OpenAICompatibleConfig(tcp_server.base_url, "synthetic-a", "tcp-model", 2)
    with OpenAIReviewAdapter(config) as adapter:
        payload, profile = request_for(adapter)
        for _ in range(3):
            assert adapter.complete(payload, profile=profile)["content"] == '{"ok":true}'
        assert tcp_server.accepts == 1 and len(tcp_server.requests) == 3
        record_property("pooled_requests", len(tcp_server.requests))
        record_property("pooled_tcp_accepts", tcp_server.accepts)
        assert all(request["cookie"] is None for request in tcp_server.requests)
    first = tcp_server.accepts
    # Equivalent previous Client lifecycle, not execution of the old whole build.
    for _ in range(3):
        with OpenAIReviewAdapter(config) as fresh:
            payload, profile = request_for(fresh)
            fresh.complete(payload, profile=profile)
    assert tcp_server.accepts - first == 3
    record_property("fresh_equivalent_lifecycle_tcp_accepts", tcp_server.accepts - first)
    with pytest.raises(AssertionError):
        httpx.get("https://example.invalid/must-remain-blocked")


@pytest.mark.parametrize(
    "mode,code",
    [
        ("oversized", "PROVIDER_RESPONSE_TOO_LARGE"),
        ("disconnect", "PROVIDER_CONNECTION_ERROR"),
        ("invalid", "PROVIDER_RESPONSE_INVALID"),
        ("server_error", "PROVIDER_SERVER_ERROR"),
    ],
)
def test_error_releases_response_and_next_explicit_call_can_rebuild(tcp_server, mode, code):
    tcp_server.modes = [mode, "valid"]
    with OpenAIReviewAdapter(
        OpenAICompatibleConfig(tcp_server.base_url, "synthetic", "tcp-model", 2)
    ) as adapter:
        payload, profile = request_for(adapter)
        with pytest.raises(ProviderFailure) as error:
            adapter.complete(payload, profile=profile)
        assert error.value.code == code and len(tcp_server.requests) == 1  # No implicit POST retry.
        assert adapter.complete(payload, profile=profile)["usage"] == {
            "input_tokens": 1,
            "output_tokens": 1,
        }
        assert len(tcp_server.requests) == 2


def test_configurations_and_request_authentication_are_isolated(tcp_server):
    with (
        OpenAIReviewAdapter(
            OpenAICompatibleConfig(tcp_server.base_url, "synthetic-a", "model-a", 2)
        ) as a,
        OpenAIReviewAdapter(
            OpenAICompatibleConfig(tcp_server.base_url, "synthetic-b", "model-b", 2)
        ) as b,
    ):
        for adapter, model in ((a, "model-a"), (b, "model-b"), (a, "model-a")):
            payload, profile = request_for(adapter, model)
            adapter.complete(payload, profile=profile)
    assert tcp_server.accepts == 2
    assert [item["authorization"] for item in tcp_server.requests] == [
        "Bearer synthetic-a",
        "Bearer synthetic-b",
        "Bearer synthetic-a",
    ]
    assert all(item["cookie"] is None for item in tcp_server.requests)


def test_external_transport_not_closed_and_remaining_timeout_is_applied():
    class External(httpx.MockTransport):
        closed_count = 0

        def close(self):
            self.closed_count += 1

    seen = []

    def respond(request):
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    transport = External(respond)
    adapter = OpenAIReviewAdapter(
        OpenAICompatibleConfig("https://local.invalid", "synthetic", "tcp-model", 20),
        transport=transport,
        execution_mode="test",
    )
    payload, profile = request_for(adapter)
    with adapter.request_timeout(0.25):
        adapter.complete(payload, profile=profile)
    assert seen[0]["pool"] == 0.25 and seen[0]["read"] == 0.25
    assert adapter.close() and adapter.close() and transport.closed_count == 0
    transport.close()
    assert transport.closed_count == 1


def test_owned_transport_closes_once_after_active_physical_call(monkeypatch):
    entered, release = threading.Event(), threading.Event()

    class Owned(httpx.MockTransport):
        closed_count = 0

        def close(self):
            self.closed_count += 1

    def respond(request):
        entered.set()
        assert release.wait(4)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    owned = Owned(respond)

    def construct(**kwargs):
        assert kwargs["retries"] == 0 and not kwargs["trust_env"]
        assert kwargs["limits"].max_connections == 1
        return owned

    monkeypatch.setattr(httpx, "HTTPTransport", construct)
    adapter = OpenAIReviewAdapter(
        OpenAICompatibleConfig("https://local.invalid", "synthetic", "tcp-model", 2)
    )
    payload, profile = request_for(adapter)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(adapter.complete, payload, profile=profile)
        try:
            assert entered.wait(2)
            assert not adapter.close() and adapter.lifecycle["phase"] == "draining"
            assert owned.closed_count == 0
            with pytest.raises(ProviderFailure) as error:
                adapter.complete(payload, profile=profile)
            assert error.value.code == "PROVIDER_CLOSED"
        finally:
            release.set()
            future.result(timeout=3)
    assert adapter.lifecycle["phase"] == "closed" and owned.closed_count == 1
    assert adapter.close() and owned.closed_count == 1


@pytest.mark.parametrize("owned", [False, True])
def test_app_only_closes_adapter_when_owned_after_worker_quiesces(tmp_path, monkeypatch, owned):
    from fastapi.testclient import TestClient

    from specflow.api_security import ApiSecurity
    from specflow.app_factory import create_app
    from specflow.contract_review.worker import ReviewWorker

    order = []
    close_worker = ReviewWorker.close

    def worker_close(self):
        close_worker(self)
        order.append("worker_quiesced")

    monkeypatch.setattr(ReviewWorker, "close", worker_close)

    class Controlled:
        execution_mode = "test"

        def complete(self, _):
            raise AssertionError("No model work is scheduled")

        def close(self):
            assert order == ["worker_quiesced"]
            order.append("adapter_closed")

    adapter = Controlled()
    app = create_app(
        f"sqlite:///{(tmp_path / 'owned.sqlite').as_posix()}",
        tmp_path / "artifacts",
        ApiSecurity(api_key="owned-test", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={"p": {"profile_id": "p"}},
        contract_review_adapter=adapter,
        contract_review_adapter_owned=owned,
    )
    with TestClient(app):
        dispose = app.state.database.engine.dispose

        def disposed():
            order.append("engine_disposed")
            dispose()

        monkeypatch.setattr(app.state.database.engine, "dispose", disposed)
    assert order == (
        ["worker_quiesced", "adapter_closed", "engine_disposed"]
        if owned
        else ["worker_quiesced", "engine_disposed"]
    )


def test_app_retains_engine_until_owned_adapter_reports_closed(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from specflow.api_security import ApiSecurity
    from specflow.app_factory import create_app

    entered, release, disposed = threading.Event(), threading.Event(), threading.Event()

    def held(request):
        entered.set()
        assert release.wait(4)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    adapter = OpenAIReviewAdapter(
        OpenAICompatibleConfig("https://offline.invalid", "synthetic", "tcp-model", 2),
        transport=httpx.MockTransport(held),
        execution_mode="test",
    )
    payload, profile = request_for(adapter)
    app = create_app(
        f"sqlite:///{(tmp_path / 'drain.sqlite').as_posix()}",
        tmp_path / "artifacts",
        ApiSecurity(api_key="drain-test", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={"p": {"profile_id": "p"}},
        contract_review_adapter=adapter,
        contract_review_adapter_owned=True,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        with TestClient(app):
            original = app.state.database.engine.dispose

            def dispose():
                original()
                disposed.set()

            monkeypatch.setattr(app.state.database.engine, "dispose", dispose)
            future = pool.submit(adapter.complete, payload, profile=profile)
            assert entered.wait(2)
        try:
            assert app.state.shutdown_phase == "draining" and not disposed.is_set()
            assert adapter.lifecycle["active_calls"] == 1
        finally:
            release.set()
            future.result(timeout=3)
    assert disposed.wait(2) and adapter.wait_closed(0)
    app.state.adapter_drain.join(timeout=2)
    assert app.state.shutdown_phase == "closed"
