"""New explicit runtime, committed guards, actual wire grammar and archive rejection."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_s1 import fixed_git as fixed_git

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import ReviewError, canonical, digest
from specflow.contract_review.provider import OpenAIReviewAdapter, ProviderFailure
from specflow.contract_review.worker import ReviewWorker
from specflow.llm.providers.config import OpenAICompatibleConfig
from specflow.planning.controlled_trial import ControlledTrialModel
from specflow.planning.protocol import S3_ACTION, ReviewResult, registered_profile
from specflow.planning.runtime import build_planning_app
from specflow.planning.scoring import PlanningScoreError, score_archive, validate_worker_budget
from specflow.planning.trial_archive import write_json
from specflow.planning.trial_guard import (
    GuardedPlanningAdapter,
    PlanningTrialLedger,
    PlanningTrialPolicy,
)

REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "scripts/planning/run_paperless_trial.py"


@pytest.fixture
def trial_source(fixed_git):
    root, _ = fixed_git
    (root / "settings.html").write_text(
        "Default Permissions\ndefault_view_groups\nThese settings do not apply to documents.\n",
        encoding="utf-8",
    )
    (root / "edit-dialog.ts").write_text(
        "const default_view_groups = settings.default_view_groups;\n", encoding="utf-8"
    )
    (root / "routing.ts").write_text(
        "SettingsComponent requires Change UISettings;\n", encoding="utf-8"
    )
    subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-m",
            "controlled runtime source",
        ],
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    return root, sha


def runtime(tmp_path, source, *, model=None, policy_changes=None, on_transport=None):
    root, sha = source
    now = datetime.now(UTC)
    data = dict(
        trial_id="synthetic-only-01",
        model="controlled-planning-provider",
        base_url="https://planning-offline.invalid",
        not_before=(now - timedelta(minutes=1)).isoformat(),
        expires=(now + timedelta(minutes=1)).isoformat(),
    )
    data.update(policy_changes or {})
    policy = PlanningTrialPolicy(**data)
    ledger = PlanningTrialLedger(tmp_path / "budget.sqlite", policy, tmp_path / "planning.sqlite")
    model = model or ControlledTrialModel()
    captures = []

    def handler(request):
        snapshot = ledger.export()
        call = snapshot["calls"][-1]
        captures.append({"wire": json.loads(request.content), "call": call})
        assert call["state"] == "transport_entered" and call["settled"] is None
        if on_transport:
            on_transport(ledger, call, captures[-1]["wire"], profile)
        return httpx.Response(200, json=model.handle(request))

    adapter = GuardedPlanningAdapter(
        OpenAICompatibleConfig(
            base_url=policy.base_url,
            api_key="synthetic-only",
            model=policy.model,
            timeout_seconds=5,
        ),
        ledger,
        transport=httpx.MockTransport(handler),
    )
    profile = registered_profile(
        {
            "profile_id": "new-s3",
            "engine_version": "planning-engine.s3",
            "execution_mode": "test",
            "model": policy.model,
            "provider_binding": adapter.binding,
            "policy_binding": policy.binding,
        }
    )
    app = build_planning_app(
        root=tmp_path,
        profiles={"new-s3": profile},
        adapter=adapter,
        allowed_roots=[root],
        api_key="synthetic-only",
    )
    return app, adapter, ledger, captures, sha


def submit_and_wait(client, source, sha):
    project = client.post(
        "/api/v1/projects", json={"name": "runtime", "repository_path": str(source)}
    )
    assert project.status_code == 201, project.text
    response = client.post(
        "/api/v1/planning-requests",
        json={
            "project_id": project.json()["id"],
            "request": "配置现有用户Web默认组，不执行服务。",
            "source": {"kind": "git_commit", "commit_sha": sha},
            "execution_profile_id": "new-s3",
            "documents": [],
        },
        headers={"Idempotency-Key": "runtime-create"},
    )
    assert response.status_code == 202, response.text
    accepted = response.json()
    deadline = time.monotonic() + 25
    while True:
        state = client.get("/api/v1/planning-requests/" + accepted["planning_id"]).json()
        if state["status"] not in ("queued", "running"):
            return accepted, state
        assert time.monotonic() < deadline, state
        time.sleep(0.02)


def test_legacy_profile_canonical_hashes_remain_byte_exact():
    samples = json.loads(
        (Path(__file__).parent / "fixtures/runtime_legacy_profiles.json").read_text(
            encoding="utf-8"
        )
    )["samples"]
    for sample in samples:
        frozen = registered_profile(sample["raw_registration"])
        assert frozen == sample["frozen_profile"]
        assert canonical(frozen) == sample["canonical_profile_json"]
        assert digest(frozen) == sample["profile_hash"]
        assert "provider_binding" not in frozen and "policy_binding" not in frozen


def test_actual_wire_schema_committed_guard_correction_and_reviewer_revision(
    tmp_path, trial_source
):
    duplicates = []

    def callback(ledger, call, wire, profile):
        # Real independent SQLite read at the exact MockTransport entry boundary.
        with sqlite3.connect(ledger.path) as conn:
            row = conn.execute(
                "SELECT reserved,settled,instance_id FROM calls WHERE id=?", (call["id"],)
            ).fetchone()
        assert row == (call["reserved"], None, call["instance_id"])
        ledger.verify_worker(call["identity"], wire, profile)
        with pytest.raises(ProviderFailure) as duplicate:
            ledger.reserve(call["identity"], wire, profile)
        assert duplicate.value.code == "PLANNING_DUPLICATE_CALL"
        duplicates.append(call["id"])

    app, adapter, ledger, captures, sha = runtime(
        tmp_path,
        trial_source,
        model=ControlledTrialModel(invalid_first=True, review_outcomes=("revise", "accept")),
        on_transport=callback,
    )
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        accepted, status = submit_and_wait(client, trial_source[0], sha)
        assert status["status"] == "delivered", status
        plan = client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()
        assert plan["payload"]["work_items"] == []
        assert len(captures) == len(duplicates) == 12
        for capture in captures:
            data = json.loads(capture["wire"]["messages"][1]["content"])
            protocol = data["model_protocol"]
            expected = (
                ReviewResult.model_json_schema()
                if protocol["response_kind"] == "review"
                else S3_ACTION.json_schema()
            )
            assert protocol["response_schema"] == expected
            assert protocol["rules"]["rules_version"] == data["rules_version"]
            assert protocol["rules"]["rules_basis"] == data["rules_basis"]
            assert protocol["reference_domain"]["input_id"] == status["input_id"]
            assert "C08" not in canonical(capture["wire"]) and "oracle/" not in canonical(
                capture["wire"]
            )
        assert (
            sum(
                json.loads(item["wire"]["messages"][1]["content"])["model_protocol"][
                    "response_kind"
                ]
                == "review"
                for item in captures
            )
            == 2
        )
        shared_client = adapter._http_client()
        assert adapter._http_client() is shared_client
        assert ledger.export()["summary"]["reserved_units"] == 0
    assert adapter.lifecycle["phase"] == "closed"
    assert not app.state.contract_reviews.worker.thread.is_alive()


@pytest.mark.parametrize(
    "change,expected,calls",
    [
        (
            {
                "expires": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
                "not_before": (datetime.now(UTC) - timedelta(minutes=2)).isoformat(),
            },
            "PLANNING_TRIAL_WINDOW_CLOSED",
            0,
        ),
        ({"budget_units": 1}, "PLANNING_BUDGET_EXHAUSTED", 0),
        ({"call_limit": 1}, "PLANNING_CALL_LIMIT", 1),
    ],
)
def test_guard_refuses_expired_exhausted_and_call_limit(
    tmp_path, trial_source, change, expected, calls
):
    app, _, ledger, captures, sha = runtime(tmp_path, trial_source, policy_changes=change)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["status"] == "failed" and status["error_code"] == expected, status
        assert len(captures) == calls == ledger.export()["summary"]["calls"]


def test_unknown_usage_retains_liability_and_stops_further_requests(tmp_path, trial_source):
    app, _, ledger, captures, sha = runtime(
        tmp_path, trial_source, model=ControlledTrialModel(unknown_usage=True)
    )
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], sha)
        assert status["error_code"] == "PLANNING_USAGE_UNKNOWN"
        assert len(captures) == 1
        summary = ledger.export()["summary"]
        assert summary["reserved_units"] > 0 and summary["settled_units"] == 0
        assert ledger.export()["calls"][0]["settled"] is None


def test_trial_identity_reuse_and_unauthorized_provider_are_rejected(tmp_path, trial_source):
    app, adapter, ledger, _, _ = runtime(tmp_path, trial_source)
    with pytest.raises(ValueError, match="ALREADY_USED"):
        PlanningTrialLedger(ledger.path, ledger.policy, ledger.worker_database)
    raw = {
        "profile_id": "new-s3",
        "engine_version": "planning-engine.s3",
        "execution_mode": "live",
        "model": ledger.policy.model,
        "provider_binding": adapter.binding,
        "policy_binding": ledger.policy.binding,
    }
    assert registered_profile(raw)["execution_mode"] == "live"
    plain = OpenAIReviewAdapter(
        OpenAICompatibleConfig(
            base_url=ledger.policy.base_url,
            api_key="synthetic-only",
            model=ledger.policy.model,
            timeout_seconds=5,
        )
    )
    application = create_app(
        database_url=f"sqlite:///{(tmp_path / 'unauthorized.sqlite').as_posix()}",
        security=ApiSecurity(api_key="synthetic-only", allowed_repository_roots=[trial_source[0]]),
        planning_profiles={"new-s3": raw},
        contract_review_adapter=plain,
        include_run_api=False,
    )
    with pytest.raises(ValueError, match="guarded adapter"):
        with TestClient(application):
            pass
    bare_worker = object.__new__(ReviewWorker)
    bare_worker.adapter = plain
    with pytest.raises(ReviewError) as no_bypass:
        bare_worker.model_call(
            {"work_kind": "planning", "frozen": {"execution_profile": registered_profile(raw)}},
            "analysis",
            {},
            [],
        )
    assert no_bypass.value.code == "PLANNING_GUARDED_ADAPTER_REQUIRED"
    plain.close()
    adapter.close()
    for engine in ("planning-engine.s1", "planning-engine.s2"):
        with pytest.raises(ValueError, match="explicit S3"):
            registered_profile({**raw, "engine_version": engine})
    for field, wrong in (
        ("model", "wrong"),
        ("execution_mode", "live"),
        ("policy_binding", "0" * 64),
        ("provider_binding", {**adapter.binding, "base_url": "https://other.invalid"}),
    ):
        with pytest.raises(ValueError, match="mismatch"):
            adapter.check_profile(
                {**registered_profile({**raw, "execution_mode": "test"}), field: wrong}
            )


@pytest.fixture
def cli_module():
    spec = importlib.util.spec_from_file_location("planning_trial_cli", CLI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_prepare_has_no_worker_provider_or_subprocess(
    tmp_path, trial_source, cli_module, monkeypatch
):
    request_path = tmp_path / "request.md"
    request_path.write_text("只规划配置", encoding="utf-8")

    def forbidden(*args, **kwargs):
        raise AssertionError("Prepare may not spawn a model process")

    monkeypatch.setattr(cli_module, "execute_offline", forbidden)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(CLI),
            "--output",
            str(tmp_path / "prepared"),
            "--repository",
            str(trial_source[0]),
            "--request",
            str(request_path),
            "--commit",
            trial_source[1],
        ],
    )
    cli_module.main()
    receipt = json.loads((tmp_path / "prepared/prepare-receipt.json").read_text(encoding="utf-8"))
    assert receipt["model_dispatches"] == 0 and receipt["real_remote_requests"] == 0
    assert not (tmp_path / "prepared/planning.sqlite").exists()
    assert not (tmp_path / "prepared/trial-budget.sqlite").exists()


@pytest.fixture
def offline_archive(tmp_path, trial_source, cli_module):
    request = tmp_path / "request.md"
    request.write_text("为已有用户手工配置默认组，不操作服务。", encoding="utf-8")
    output = tmp_path / "offline"
    environment = cli_module.isolated_environment()
    completed = subprocess.run(
        [
            sys.executable,
            str(CLI),
            "--output",
            str(output),
            "--repository",
            str(trial_source[0]),
            "--request",
            str(request),
            "--commit",
            trial_source[1],
            "--offline",
        ],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=75,
    )
    assert completed.returncode == 0, (
        completed.stdout + completed.stderr + (output / "child.log").read_text(encoding="utf-8")
    )
    receipt = json.loads((output / "run-receipt.json").read_text(encoding="utf-8"))
    assert receipt["exit_code"] == 0 and receipt["process_exited"]
    assert receipt["pid"] != receipt["parent_pid"] != os.getpid()
    lifecycle = json.loads((output / "child-lifecycle.json").read_text(encoding="utf-8"))
    assert receipt["runtime_identity_verified"]
    assert receipt["runtime_identity"]["pid"] == receipt["pid"] == lifecycle["pid"]
    assert receipt["runtime_identity"]["parent_pid"] == receipt["parent_pid"]
    return output


def rubric(tmp_path, sha):
    required = ["C08", "C09", "C10", "N01", "N02"]
    manifest = tmp_path / "case.json"
    template = tmp_path / "template.json"
    packet = tmp_path / "packet.md"
    write_json(
        manifest, {"commit": sha, "applicability": {"PLX-CONFIG-01": {"required": required}}}
    )
    write_json(template, {"criteria": [{"id": key} for key in ["C01", *required]]})
    packet.write_text(
        "\n".join("| " + key + " | frozen requirement |" for key in required)
        + "\n"
        + "\n".join("- F0" + str(i) + "：conditional fatal" for i in range(1, 7)),
        encoding="utf-8",
    )
    return dict(case_manifest=manifest, template=template, review_packet=packet)


def test_real_subprocess_score_binding_rejects_wrong_identity_and_hash(
    tmp_path, offline_archive, trial_source
):
    inputs = rubric(tmp_path, trial_source[1])
    score = score_archive(offline_archive, **inputs)
    assert score["structural_verdict"] == "PASS", score["missing_evidence"]
    assert score["business_verdict"] == "PENDING" and score["human_semantics"] == "NOT_RUN"
    assert [item["id"] for item in score["criteria"] if item["applicable"]] == [
        "C08",
        "C09",
        "C10",
        "N01",
        "N02",
    ]
    assert all(item["score"] == "U" for item in score["criteria"] if item["applicable"])
    run_path = offline_archive / "run-receipt.json"
    original_run = json.loads(run_path.read_text(encoding="utf-8"))
    identity_manifest_path = offline_archive / "archive-manifest.json"
    identity_manifest = json.loads(identity_manifest_path.read_text(encoding="utf-8"))
    for field in ("trial_id", "configuration_hash", "runtime_launch_id"):
        wrong_run = json.loads(json.dumps(original_run))
        if field == "runtime_launch_id":
            wrong_run["runtime_identity"]["launch_id"] = "wrong-launch"
        else:
            wrong_run[field] = "wrong"
        write_json(run_path, wrong_run)
        identity_manifest["files"]["run-receipt.json"] = digest(run_path.read_bytes())
        write_json(identity_manifest_path, identity_manifest)
        with pytest.raises(PlanningScoreError, match="IDENTITY_MISMATCH"):
            score_archive(offline_archive, **inputs)
    missing_run = {key: value for key, value in original_run.items() if key != "runtime_identity"}
    write_json(run_path, missing_run)
    identity_manifest["files"]["run-receipt.json"] = digest(run_path.read_bytes())
    write_json(identity_manifest_path, identity_manifest)
    assert score_archive(offline_archive, **inputs)["structural_verdict"] == "UNDETERMINED"
    write_json(run_path, original_run)
    identity_manifest["files"]["run-receipt.json"] = digest(run_path.read_bytes())
    write_json(identity_manifest_path, identity_manifest)
    for key in ("expected_plan_id", "expected_input_id", "expected_plan_hash"):
        with pytest.raises(PlanningScoreError, match="MISMATCH"):
            score_archive(offline_archive, **inputs, **{key: "wrong"})
    worker_path = offline_archive / "worker-evidence.json"
    manifest_path = offline_archive / "archive-manifest.json"
    original_worker = json.loads(worker_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    missing_worker = json.loads(json.dumps(original_worker))
    missing_worker["tables"]["planning_acceptances"] = []
    write_json(worker_path, missing_worker)
    manifest["files"]["worker-evidence.json"] = digest(worker_path.read_bytes())
    write_json(manifest_path, manifest)
    assert score_archive(offline_archive, **inputs)["structural_verdict"] == "UNDETERMINED"
    wrong_worker = json.loads(json.dumps(original_worker))
    wrong_worker["tables"]["planning_candidates"][0]["content_hash"] = "0" * 64
    write_json(worker_path, wrong_worker)
    manifest["files"]["worker-evidence.json"] = digest(worker_path.read_bytes())
    write_json(manifest_path, manifest)
    with pytest.raises(PlanningScoreError, match="CANDIDATE_BINDING_MISMATCH"):
        score_archive(offline_archive, **inputs)
    write_json(worker_path, original_worker)
    manifest["files"]["worker-evidence.json"] = digest(worker_path.read_bytes())
    write_json(manifest_path, manifest)
    for field, expected in (
        ("review_id", "BUDGET_ACCOUNT_IDENTITY"),
        ("model_calls", "CUMULATIVE_BUDGET"),
    ):
        wrong = json.loads(json.dumps(original_worker))
        account = wrong["tables"]["contract_review_budget_accounts"][0]
        if field == "review_id":
            account["review_id"] = "wrong-review"
        else:
            body = json.loads(account["body"])
            body["model_calls"] += 1
            account["body"] = canonical(body)
        write_json(worker_path, wrong)
        manifest["files"]["worker-evidence.json"] = digest(worker_path.read_bytes())
        write_json(manifest_path, manifest)
        with pytest.raises(PlanningScoreError, match=expected):
            score_archive(offline_archive, **inputs)
    write_json(worker_path, original_worker)
    manifest["files"]["worker-evidence.json"] = digest(worker_path.read_bytes())
    write_json(manifest_path, manifest)
    transport_path = offline_archive / "transport-requests.json"
    original_transport = json.loads(transport_path.read_text(encoding="utf-8"))
    write_json(transport_path, original_transport[:1])
    manifest["files"]["transport-requests.json"] = digest(transport_path.read_bytes())
    write_json(manifest_path, manifest)
    partial = score_archive(offline_archive, **inputs)
    assert partial["structural_verdict"] == "UNDETERMINED"
    assert any("actual Provider transport request:" in item for item in partial["missing_evidence"])
    (offline_archive / "transport-requests.json").unlink()
    assert score_archive(offline_archive, **inputs)["structural_verdict"] == "UNDETERMINED"


def test_forced_stop_owns_actual_api_process_and_no_provider_dispatch(
    tmp_path, trial_source, cli_module
):
    output = tmp_path / "forced"
    request = tmp_path / "request.md"
    request.write_text("只做受控进程退出验证", encoding="utf-8")
    code = r"""
import importlib.util,json,sqlite3,subprocess,sys
from pathlib import Path
spec=importlib.util.spec_from_file_location('forced_trial_cli',sys.argv[1])
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
config=module.prepare(Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4]),sys.argv[5],'forced-api-only')
original_request=module.httpx.Client.request
def request(self,method,url,*args,**kwargs):
    if method.upper()=='POST' and str(url).endswith('/api/v1/projects'):
        raise RuntimeError('CONTROLLED_STOP_BEFORE_INTAKE')
    return original_request(self,method,url,*args,**kwargs)
module.httpx.Client.request=request
original_wait=subprocess.Popen.wait
def wait(self,timeout=None):
    if timeout==45:
        raise subprocess.TimeoutExpired(self.args,timeout)
    return original_wait(self,timeout)
subprocess.Popen.wait=wait
try: module.execute_offline(config)
except RuntimeError: pass
receipt=json.loads((Path(sys.argv[2])/'run-receipt.json').read_text(encoding='utf-8'))
assert receipt['forced_stop'] and receipt['process_exited'] and receipt['runtime_identity_verified']
assert receipt['pid']==receipt['runtime_identity']['pid']
with sqlite3.connect(Path(sys.argv[2])/'trial-budget.sqlite') as conn:
    assert conn.execute('SELECT count(*) FROM calls').fetchone()[0]==0
print(json.dumps(receipt))
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            str(CLI),
            str(output),
            str(trial_source[0]),
            str(request),
            trial_source[1],
        ],
        cwd=REPO,
        env=cli_module.isolated_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_worker_budget_unknown_usage_preserves_none_and_reserved_liability():
    account = {
        "model_calls": 1,
        "tool_actions": 0,
        "input_tokens": None,
        "output_tokens": None,
        "token_ledger": {
            "input_tokens": {"known": 0, "unknown_calls": 1, "reserved": 100},
            "output_tokens": {"known": 0, "unknown_calls": 1, "reserved": 20},
        },
        "usage_status": "unknown",
    }
    calls = [
        {
            "id": "unknown-call",
            "body": canonical(
                {
                    "kind": "model",
                    "usage": {"input_tokens": None, "output_tokens": None},
                    "usage_reserved": {"input_tokens": 100, "output_tokens": 20},
                }
            ),
        }
    ]
    entries = [
        {"review_id": "planning", "call_id": "unknown-call", "body": canonical({"model_calls": 1})}
    ]
    validate_worker_budget(account, calls, entries, "planning")
    wrong = json.loads(json.dumps(account))
    wrong["input_tokens"] = 0
    with pytest.raises(PlanningScoreError, match="CUMULATIVE_USAGE"):
        validate_worker_budget(wrong, calls, entries, "planning")
    body = json.loads(calls[0]["body"])
    body["usage_reserved"]["input_tokens"] = 0
    with pytest.raises(PlanningScoreError, match="LIABILITY_LOST"):
        validate_worker_budget(
            account, [{"id": "unknown-call", "body": canonical(body)}], entries, "planning"
        )


def test_guard_identity_checks_wrong_trial_and_instance_at_actual_transport(tmp_path, trial_source):
    observed = []

    def callback(ledger, call, wire, profile):
        for field in ("trial_id", "instance_id", "profile_hash"):
            with pytest.raises(ProviderFailure) as refused:
                ledger.reserve({**call["identity"], field: "wrong"}, wire, profile)
            assert refused.value.code == "PLANNING_CALL_IDENTITY_INVALID"
            observed.append(field)

    app, _, _, captures, sha = runtime(tmp_path, trial_source, on_transport=callback)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, state = submit_and_wait(client, trial_source[0], sha)
        assert state["status"] == "delivered", state
    assert len(observed) == len(captures) * 3


def test_two_invalid_actions_cannot_publish_and_correction_is_bounded(tmp_path, trial_source):
    class InvalidModel(ControlledTrialModel):
        def output(self, data):
            return {"action": "execute_code", "code": "forbidden"}

    app, _, ledger, captures, sha = runtime(tmp_path, trial_source, model=InvalidModel())
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        accepted, state = submit_and_wait(client, trial_source[0], sha)
        assert state["status"] == "failed" and state["error_code"] == "ACTION_SCHEMA_INVALID"
        assert (
            client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").status_code
            == 404
        )
    assert len(captures) == ledger.export()["summary"]["calls"] == 2


def test_wrong_reviewer_binding_cannot_publish_or_retry(tmp_path, trial_source):
    class WrongReviewModel(ControlledTrialModel):
        def output(self, data):
            value = super().output(data)
            if data["model_protocol"]["response_kind"] == "review":
                value["candidate_hash"] = "0" * 64
            return value

    app, _, _, captures, sha = runtime(tmp_path, trial_source, model=WrongReviewModel())
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        accepted, state = submit_and_wait(client, trial_source[0], sha)
        assert state["status"] == "failed" and state["error_code"] == "PLAN_REVIEW_INVALID"
        assert (
            client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").status_code
            == 404
        )
    assert (
        sum(
            json.loads(capture["wire"]["messages"][1]["content"])["model_protocol"]["response_kind"]
            == "review"
            for capture in captures
        )
        == 1
    )


def test_cancel_during_guarded_io_preserves_physical_cleanup_and_no_late_plan(
    tmp_path, trial_source
):
    entered, release = threading.Event(), threading.Event()

    def blocked(ledger, call, wire, profile):
        entered.set()
        assert release.wait(10)

    app, adapter, ledger, captures, sha = runtime(tmp_path, trial_source, on_transport=blocked)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        project = client.post(
            "/api/v1/projects", json={"name": "cancel", "repository_path": str(trial_source[0])}
        ).json()
        accepted = client.post(
            "/api/v1/planning-requests",
            json={
                "project_id": project["id"],
                "request": "只规划",
                "source": {"kind": "git_commit", "commit_sha": sha},
                "execution_profile_id": "new-s3",
            },
            headers={"Idempotency-Key": "cancel-create"},
        ).json()
        try:
            assert entered.wait(5)
            route = "/api/v1/planning-requests/" + accepted["planning_id"]
            state = client.get(route).json()
            response = client.post(
                route + "/cancel",
                json={
                    "expected_input_id": state["input_id"],
                    "expected_control_version": state["control_version"],
                    "reason": "受控取消",
                },
                headers={"Idempotency-Key": "cancel-io"},
            )
            assert response.status_code == 202, response.text
            assert client.get(route).json()["phase"] == "cancelled"
            assert adapter.lifecycle["active_calls"] == 1
            assert ledger.export()["summary"]["reserved_units"] > 0
        finally:
            release.set()
    assert len(captures) == 1
    assert adapter.lifecycle["phase"] == "closed"
    assert not app.state.contract_reviews.worker.thread.is_alive()
    with app.state.contract_reviews.store.read() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar_one() == 0
