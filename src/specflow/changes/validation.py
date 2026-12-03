"""Bounded real trusted-reader process; arbitrary argv fails closed as NOT_RUN."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from specflow.changes.protocol import ValidationProfile
from specflow.contract_review.common import digest, now


def registered_argv(profile):
    if profile.kind == "trusted_document_reader":
        return [
            sys.executable,
            "-I",
            "-S",
            str(Path(__file__).with_name("validation_reader.py").resolve()),
        ]
    return list(profile.argv)


def freeze_profile(profile):
    """Bind the actual shipped reader and interpreter before proposal approval."""
    if profile.kind != "trusted_document_reader" or profile.argv:
        return profile
    argv = registered_argv(profile)
    dependency = digest(
        {
            "python_version": sys.version,
            "interpreter_hash": digest(Path(sys.executable).read_bytes()),
            "reader_hash": digest(Path(argv[-1]).read_bytes()),
            "dependencies": "isolated-stdlib-only",
        }
    )
    return profile.model_copy(update={"argv": tuple(argv), "dependency_fingerprint": dependency})


def run_validation(
    delivery,
    output,
    profile_body,
    expected,
    changed_paths,
    before_start=None,
    *,
    timeout_seconds=None,
    before_dispatch=None,
):
    profile = ValidationProfile.model_validate(
        {
            **profile_body,
            **{
                key: tuple(profile_body[key])
                for key in ("argv", "environment_allowlist", "success_exit_codes")
            },
        }
    )
    argv = registered_argv(profile)
    effective_timeout = (
        min(profile.timeout_seconds, timeout_seconds)
        if timeout_seconds is not None
        else profile.timeout_seconds
    )
    base = {
        "profile_id": profile.profile_id,
        "profile_hash": digest(profile.model_dump()),
        "argv": [*argv, "<delivery>"],
        "dependency_fingerprint": profile.dependency_fingerprint,
        "environment_keys": sorted(
            key for key in profile.environment_allowlist if key in os.environ
        ),
        "os_sandbox": False,
        "started_at": now(),
        "process_tree_quiesced": True,
        "effective_timeout_seconds": max(0, effective_timeout),
    }
    if effective_timeout <= 0:
        return {
            **base,
            "result": "NOT_RUN",
            "reason": "CHANGE_BUDGET_EXHAUSTED",
            "process_id": None,
            "process_started": False,
        }
    if profile.kind != "trusted_document_reader" or tuple(profile.argv) != tuple(argv):
        return {
            **base,
            "result": "NOT_RUN",
            "reason": "OS_ISOLATION_UNAVAILABLE",
            "process_id": None,
            "process_started": False,
        }
    actual = freeze_profile(profile.model_copy(update={"argv": ()}))
    if actual.dependency_fingerprint != profile.dependency_fingerprint:
        return {
            **base,
            "result": "NOT_RUN",
            "reason": "VALIDATION_DEPENDENCY_CHANGED",
            "process_id": None,
            "process_started": False,
        }
    if (
        profile.network_policy != "no_network_code"
        or profile.filesystem_policy != "trusted_read_only_code"
        or profile.process_policy != "trusted_no_spawn_code"
    ):
        return {
            **base,
            "result": "NOT_RUN",
            "reason": "REQUESTED_ISOLATION_UNAVAILABLE",
            "process_id": None,
            "process_started": False,
        }
    # The only executable program is shipped trusted stdlib-only reader code. It
    # performs no write/network/spawn calls and never executes target content.
    # This is an application contract, explicitly not an OS sandbox claim.
    env = {key: os.environ[key] for key in profile.environment_allowlist if key in os.environ}
    if before_dispatch is not None:
        effective_timeout = min(effective_timeout, before_dispatch())
        base["effective_timeout_seconds"] = max(0, effective_timeout)
    output.mkdir(exist_ok=True)
    stdout_path, stderr_path = output / "validation.stdout", output / "validation.stderr"
    with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
        try:
            process = subprocess.Popen(
                [*argv, str(delivery)],
                cwd=delivery,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
        except OSError:
            return {
                **base,
                "result": "NOT_RUN",
                "reason": "VALIDATION_PROCESS_UNAVAILABLE",
                "process_started": False,
                "process_id": None,
            }
        timed_out, oversized = False, threading.Event()
        lock, retained, errors = threading.Lock(), [0], []

        def drain(pipe, handle):
            try:
                while block := pipe.read(4096):
                    with lock:
                        allowed = max(0, profile.output_bytes - retained[0])
                        handle.write(block[:allowed])
                        retained[0] += min(allowed, len(block))
                        if len(block) > allowed:
                            oversized.set()
                            process.kill()
            except OSError as error:
                errors.append(error)

        def feed():
            try:
                process.stdin.write(
                    json.dumps({"files": expected, "changed_paths": changed_paths}).encode()
                )
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        readers = [
            threading.Thread(target=drain, args=(pipe, handle))
            for pipe, handle in ((process.stdout, stdout), (process.stderr, stderr))
        ]
        for reader in readers:
            reader.start()
        feeder = None
        try:
            if before_start:
                before_start(process.pid)
            feeder = threading.Thread(target=feed)
            feeder.start()
            process.wait(timeout=effective_timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
        except BaseException:
            process.kill()
            raise
        finally:
            process.wait()
            if feeder is not None:
                feeder.join()
            else:
                process.stdin.close()
            for reader in readers:
                reader.join()
            process.stdout.close()
            process.stderr.close()
        if errors:
            raise errors[0]
    raw_stdout, raw_stderr = stdout_path.read_bytes(), stderr_path.read_bytes()
    output_ok = not oversized.is_set()
    try:
        result = json.loads(raw_stdout) if output_ok else {}
    except (ValueError, UnicodeError):
        result = {}
    passed = (
        not timed_out
        and output_ok
        and process.returncode in profile.success_exit_codes
        and result.get("passed") is True
    )
    return {
        **base,
        "process_started": True,
        "process_id": process.pid,
        "process_identity": "this_popen_child",
        "child_processes": [],
        "process_tree_evidence": "trusted_reader_contains_no_child_spawn_code;direct_child_waited",
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "output_bounded": output_ok,
        "stdout_hash": digest(raw_stdout),
        "stderr_hash": digest(raw_stderr),
        "stdout": raw_stdout[: profile.output_bytes].decode("utf-8", errors="replace"),
        "stderr": raw_stderr[: profile.output_bytes].decode("utf-8", errors="replace"),
        "checks": result.get("checks", []),
        "result": "PASS" if passed else "FAIL",
        "finished_at": now(),
    }
