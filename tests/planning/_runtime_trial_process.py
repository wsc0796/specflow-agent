"""Run the real offline trial CLI with a scoped route to its API child."""

import json
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import httpx

FORCED_FAILURE = "CONTROLLED_STOP_BEFORE_INTAKE"


def run_trial(cli, arguments):
    force_stop = "--force-stop-before-intake" in arguments
    if force_stop:
        arguments.remove("--force-stop-before-intake")
    assert "--offline" in arguments
    output = Path(arguments[arguments.index("--output") + 1]).resolve()
    owner = None
    port = None
    policy = sys.modules.get("specflow_inference_guard")
    # The checkout guard may already have sealed transports via sitecustomize.
    send = policy._SYNC_SEND if policy is not None else httpx.HTTPTransport.handle_request
    original_client_init = httpx.Client.__init__
    original_request = httpx.Client.request

    def blocked(*args, **kwargs):
        raise AssertionError("Real HTTP outside the owned trial API is forbidden")

    class TrialProcess(subprocess.Popen):
        def __init__(self, argv, *args, **kwargs):
            nonlocal owner, port
            if isinstance(argv, list) and argv[1:3] == [str(cli), "--_serve"]:
                assert owner is None
                _, _, _, configuration_flag, configuration_name, port_flag, port_text, *_ = argv
                configuration = Path(configuration_name).resolve()
                assert configuration_flag == "--configuration"
                assert configuration == output / "configuration.json"
                assert json.loads(configuration.read_text(encoding="utf-8"))["mode"] == "offline"
                assert port_flag == "--port" and 0 < int(port_text) < 65536
                super().__init__(argv, *args, **kwargs)
                owner, port = self, int(port_text)
            else:
                super().__init__(argv, *args, **kwargs)

        def wait(self, timeout=None):
            if force_stop and self is owner and timeout == 45:
                raise subprocess.TimeoutExpired(self.args, timeout)
            return super().wait(timeout)

    class TrialTransport(httpx.HTTPTransport):
        def handle_request(self, request):
            if (request.url.scheme, request.url.host, request.url.port) != (
                "http",
                "127.0.0.1",
                port,
            ):
                return blocked()
            if owner.poll() is not None:
                raise httpx.ConnectError("The owned trial API has exited", request=request)
            return send(self, request)

    def init_client(client, *args, **kwargs):
        if owner is not None and kwargs.get("base_url") == f"http://127.0.0.1:{port}":
            assert kwargs.get("trust_env") is False
            assert not {"mounts", "proxy", "transport"}.intersection(kwargs)
            kwargs["transport"] = TrialTransport(trust_env=False)
        return original_client_init(client, *args, **kwargs)

    def request_with_forced_exit(client, method, url, *args, **kwargs):
        if force_stop and method.upper() == "POST" and str(url).endswith("/api/v1/projects"):
            raise RuntimeError(FORCED_FAILURE)
        return original_request(client, method, url, *args, **kwargs)

    async def block_async(*args, **kwargs):
        blocked()

    with (
        patch.object(sys, "argv", [str(cli), *arguments]),
        patch.object(subprocess, "Popen", TrialProcess),
        patch.object(httpx.HTTPTransport, "handle_request", blocked),
        patch.object(httpx.AsyncHTTPTransport, "handle_async_request", block_async),
        patch.object(httpx.Client, "__init__", init_client),
        patch.object(httpx.Client, "request", request_with_forced_exit),
    ):
        try:
            runpy.run_path(str(cli), run_name="__main__")
        except RuntimeError as error:
            if not force_stop or str(error) != FORCED_FAILURE:
                raise
        finally:
            if owner is not None and owner.poll() is None:
                owner.kill()
                owner.wait(timeout=10)


if __name__ == "__main__":
    run_trial(Path(sys.argv[1]).resolve(), sys.argv[2:])
