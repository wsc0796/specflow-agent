"""Single-request synchronous OpenAI-compatible adapter with bounded streaming reads."""

import contextvars
import math
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx

from specflow.contract_review.common import ReviewError
from specflow.contract_review.sources import strict_json
from specflow.llm.providers.config import OpenAICompatibleConfig


def safe_provider_diagnostics(value):
    """Keep only bounded local timeout facts; never exception text or request data."""
    if not isinstance(value, dict):
        return {}
    result = {}
    if isinstance(value.get("timeout_subtype"), str) and value["timeout_subtype"] in {
        "connect",
        "read",
        "write",
        "pool",
        "unspecified",
    }:
        result["timeout_subtype"] = value["timeout_subtype"]
    for field in ("elapsed_seconds", "effective_timeout_seconds", "effective_pool_timeout_seconds"):
        number = value.get(field)
        if type(number) in (int, float):
            try:
                if math.isfinite(number) and number >= 0:
                    result[field] = number
            except OverflowError:
                pass
    allowed_stages = {
        "adapter_started",
        "client_ready",
        "request_stream_started",
        "response_headers_received",
        "response_body_read_attempted",
        "response_body_chunk_received",
        "response_body_complete",
        "worker_wait_started",
    }
    stages = value.get("local_stages")
    if isinstance(stages, (list, tuple)):
        safe_stages = list(
            dict.fromkeys(
                stage for stage in stages if isinstance(stage, str) and stage in allowed_stages
            )
        )
        if safe_stages:
            result["local_stages"] = safe_stages
    for field in ("context_deadline", "child_deadline"):
        deadline = value.get(field)
        if isinstance(deadline, str) and len(deadline) <= 64:
            try:
                parsed = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
                if parsed.tzinfo is not None and parsed.utcoffset() is not None:
                    result[field] = parsed.astimezone(UTC).isoformat()
            except (ValueError, OverflowError):
                pass
    return result


class ProviderFailure(ReviewError):
    def __init__(
        self, code, *, retryable=False, usage=None, remote_outcome="unknown", diagnostics=None
    ):
        super().__init__(code, "模型依赖未产生可接受响应。")
        self.retryable = retryable
        self.usage = usage or {}
        self.remote_outcome = remote_outcome
        self.diagnostics = safe_provider_diagnostics(diagnostics)


class _NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False


class _RequestTransport(httpx.BaseTransport):
    """Stable Client transport; per-call guards wrap one stable underlying pool."""

    def __init__(self, owner):
        self.owner = owner

    def handle_request(self, request):
        target = self.owner._transport or self.owner._pooled_transport()
        return target.handle_request(request)

    def close(self):
        self.owner._close_owned_transport()


class OpenAIReviewAdapter:
    def __init__(self, config: OpenAICompatibleConfig, *, transport=None, execution_mode="live"):
        if not isinstance(config, OpenAICompatibleConfig):
            raise TypeError("Expected validated provider configuration")
        if execution_mode not in ("test", "live"):
            raise ValueError("Unknown execution mode")
        if execution_mode == "test" and not isinstance(transport, httpx.MockTransport):
            raise ValueError("Test HTTP adapter requires MockTransport")
        self._config, self._transport = config, transport
        self.execution_mode = execution_mode
        self._base_transport = transport
        self._owns_transport = transport is None
        self._transport_closed = False
        self._client = None
        self._state_lock = threading.RLock()
        self._active_calls = 0
        self._closing = self._closed = False
        self._closed_event = threading.Event()
        self._timeout = contextvars.ContextVar("provider_call_timeout", default=None)
        self._limits = httpx.Limits(
            max_connections=1, max_keepalive_connections=1, keepalive_expiry=30.0
        )

    def __repr__(self):
        return "OpenAIReviewAdapter(synchronous, credentials_hidden=True)"

    @property
    def binding(self):
        return {
            "adapter_version": "openai-compatible.sync.v1",
            "base_url": self._config.base_url,
            "timeout_seconds": self._config.timeout_seconds,
        }

    def _pooled_transport(self):
        with self._state_lock:
            if self._base_transport is None:
                self._base_transport = httpx.HTTPTransport(
                    retries=0, trust_env=False, limits=self._limits
                )
            return self._base_transport

    def _close_owned_transport(self):
        with self._state_lock:
            if (
                self._owns_transport
                and not self._transport_closed
                and self._base_transport is not None
            ):
                self._base_transport.close()
                self._transport_closed = True

    def _http_client(self):
        with self._state_lock:
            if self._client is None:
                self._client = httpx.Client(
                    transport=_RequestTransport(self),
                    trust_env=False,
                    follow_redirects=False,
                    cookies=CookieJar(policy=_NoCookies()),
                    limits=self._limits,
                )
            return self._client

    @contextmanager
    def request_timeout(self, seconds):
        """Host-only remaining call budget; leaves the public complete contract intact."""
        token = self._timeout.set(max(0, min(float(seconds), self._config.timeout_seconds)))
        try:
            yield
        finally:
            self._timeout.reset(token)

    def _finish_close(self):
        if not self._closed and self._active_calls == 0:
            if self._client is not None:
                self._client.close()
            else:
                self._close_owned_transport()
            self._closed = True
            self._closed_event.set()

    def close(self):
        """Stop new calls; an active original call retains resources until its return."""
        with self._state_lock:
            self._closing = True
            self._finish_close()
            return self._closed

    def wait_closed(self, timeout=None):
        return self._closed_event.wait(timeout)

    @property
    def lifecycle(self):
        with self._state_lock:
            return {
                "phase": "closed" if self._closed else "draining" if self._closing else "open",
                "active_calls": self._active_calls,
                "owns_transport": self._owns_transport,
            }

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def prepare(self, payload, profile):
        if (
            profile.get("provider_binding") != self.binding
            or profile["model"] != self._config.model
            or profile["execution_mode"] != self.execution_mode
            or payload["model"] != self._config.model
            or payload["max_tokens"] != profile["max_output_tokens"]
            or payload.get("temperature") != 0.0
            or payload.get("response_format") != {"type": "json_object"}
            or set(payload) != {"model", "messages", "temperature", "max_tokens", "response_format"}
        ):
            raise ReviewError("RETRY_PROFILE_UNAVAILABLE", "实际 Provider 配置与冻结输入不符。")
        return {**payload, "model": self._config.model}

    def complete(self, payload, *, profile):
        wire = self.prepare(payload, profile)
        with self._state_lock:
            if self._closing:
                raise ProviderFailure("PROVIDER_CLOSED", remote_outcome="not_applicable")
            self._active_calls += 1
        try:
            return self._complete_response(wire)
        finally:
            with self._state_lock:
                self._active_calls -= 1
                if self._closing:
                    self._finish_close()

    def _complete_response(self, wire):
        failure, body = None, bytearray()
        started = time.monotonic()
        stages = ["adapter_started"]
        seconds = self._timeout.get()
        seconds = self._config.timeout_seconds if seconds is None else seconds
        diagnostics = None

        def timeout_diagnostics(subtype):
            return {
                "timeout_subtype": subtype,
                "elapsed_seconds": time.monotonic() - started,
                "effective_timeout_seconds": seconds,
                "effective_pool_timeout_seconds": min(5.0, seconds),
                "local_stages": stages,
            }

        if seconds <= 0:
            raise ProviderFailure(
                "PROVIDER_TIMEOUT",
                remote_outcome="not_applicable",
                diagnostics=timeout_diagnostics("unspecified"),
            )
        try:
            client = self._http_client()
            stages.extend(("client_ready", "request_stream_started"))
            with client.stream(
                "POST",
                self._config.completions_url,
                json=wire,
                headers={
                    "Authorization": "Bearer " + self._config.api_key,
                    "Accept-Encoding": "identity",
                },
                timeout=httpx.Timeout(seconds, pool=min(5.0, seconds)),
            ) as response:
                stages.append("response_headers_received")
                status = response.status_code
                if status != 200:
                    code = (
                        "PROVIDER_AUTH_FAILURE"
                        if status in (401, 403)
                        else "PROVIDER_RATE_LIMITED"
                        if status == 429
                        else "PROVIDER_SERVER_ERROR"
                        if status >= 500
                        else "PROVIDER_REQUEST_REJECTED"
                    )
                    failure = (code, status == 429 or status >= 500, "known")
                elif response.headers.get("content-encoding", "identity").lower() != "identity":
                    failure = ("PROVIDER_RESPONSE_ENCODING_UNSUPPORTED", False, "known")
                else:
                    stages.append("response_body_read_attempted")
                    for chunk in response.iter_bytes(chunk_size=8192):
                        if chunk and "response_body_chunk_received" not in stages:
                            stages.append("response_body_chunk_received")
                        if len(body) + len(chunk) > 128 * 1024:
                            failure = ("PROVIDER_RESPONSE_TOO_LARGE", False, "known")
                            break
                        body.extend(chunk)
                    if failure is None:
                        stages.append("response_body_complete")
        except httpx.TimeoutException as error:
            failure = ("PROVIDER_TIMEOUT", True, "unknown")
            subtype = next(
                (
                    name
                    for error_type, name in (
                        (httpx.ConnectTimeout, "connect"),
                        (httpx.ReadTimeout, "read"),
                        (httpx.WriteTimeout, "write"),
                        (httpx.PoolTimeout, "pool"),
                    )
                    if isinstance(error, error_type)
                ),
                "unspecified",
            )
            diagnostics = timeout_diagnostics(subtype)
        except httpx.RequestError:
            failure = ("PROVIDER_CONNECTION_ERROR", True, "unknown")
        except Exception:
            failure = ("PROVIDER_ERROR", False, "unknown")
        if failure:
            raise ProviderFailure(
                failure[0],
                retryable=failure[1],
                remote_outcome=failure[2],
                diagnostics=diagnostics,
            )
        invalid, usage, content, model = False, {}, None, None
        try:
            parsed = strict_json(bytes(body).decode("utf-8"))
            content = parsed["choices"][0]["message"]["content"]
            model = parsed.get("model") or self._config.model
            raw_usage = parsed.get("usage", {})
            if raw_usage is None:
                raw_usage = {}
            if not isinstance(raw_usage, dict):
                raise ValueError("Invalid usage")
            for name, key in (
                ("prompt_tokens", "input_tokens"),
                ("completion_tokens", "output_tokens"),
            ):
                if name in raw_usage and raw_usage[name] is not None:
                    value = raw_usage[name]
                    if type(value) is not int or value < 0:
                        raise ValueError("Invalid token count")
                    usage[key] = value
            total = raw_usage.get("total_tokens")
            if total is not None and (
                type(total) is not int
                or total < 0
                or len(usage) == 2
                and total != sum(usage.values())
            ):
                usage = {}
                raise ValueError("Inconsistent total usage")
            if not isinstance(content, str) or not content.strip() or not isinstance(model, str):
                raise ValueError("Missing content")
        except (ValueError, UnicodeError, KeyError, IndexError, TypeError, AttributeError):
            invalid = True
        if invalid:
            raise ProviderFailure("PROVIDER_RESPONSE_INVALID", usage=usage, remote_outcome="known")
        return {"content": content, "model": model, "usage": usage}
