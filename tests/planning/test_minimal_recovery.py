"""Replay actual P3 rejected actions through guarded HTTP/Worker acceptance, offline."""

import importlib.util
import json
import sqlite3
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_live_guard import reserve, settle
from test_runtime_evaluation import runtime, submit_and_wait
from test_runtime_evaluation import trial_source as trial_source
from test_s1 import fixed_git as fixed_git

from specflow.contract_review.common import ReviewError, canonical
from specflow.contract_review.provider import ProviderFailure
from specflow.llm.providers.config import OpenAICompatibleConfig
from specflow.planning.controlled_trial import ControlledTrialModel
from specflow.planning.live_guard import (
    AUTHORIZED_BATCH_ID,
    RECOVERY_AUTHORIZATION,
    RECOVERY_BATCH_ID,
    RECOVERY_TRIAL_ID,
    LiveGuardedPlanningAdapter,
    LivePlanningLedger,
    LivePlanningPolicy,
)
from specflow.planning.protocol import registered_profile
from specflow.planning.runtime import build_planning_app
from specflow.planning.scoring import validate_live_budget
from specflow.planning.service import ToolPreflightError

REPLAY = json.loads(
    (Path(__file__).parent / "fixtures/p3_rejected_actions.json").read_text(encoding="utf-8")
)


@pytest.fixture
def replay_source(trial_source):
    root, _ = trial_source
    (root / "src").mkdir()
    (root / "src/example.py").write_text("# authorized source\n", encoding="utf-8")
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
            "authorized directory",
        ],
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    return root, sha


class ReplayModel(ControlledTrialModel):
    def __init__(self, actions):
        super().__init__()
        self.actions = iter(actions)
        self.feedback = []

    def output(self, data):
        self.feedback.append(data.get("protocol_feedback"))
        return next(self.actions, None) or super().output(data)


def call_rows(domain):
    with domain.store.read() as conn:
        calls = [
            dict(row)
            for row in conn.exec_driver_sql("SELECT * FROM contract_review_calls").mappings()
        ]
        cp = domain.store.row(conn, "SELECT body FROM planning_checkpoints ORDER BY sequence DESC")
        candidates = list(conn.exec_driver_sql("SELECT * FROM planning_candidates").mappings())
        reviews = list(conn.exec_driver_sql("SELECT * FROM planning_reviews").mappings())
    return calls, json.loads(cp["body"]), candidates, reviews


@pytest.mark.parametrize("original", REPLAY, ids=["actual-retrieve-01", "actual-directory-L2-02"])
def test_actual_failed_action_corrects_before_tool_intent_then_complete_publication(
    tmp_path, replay_source, original
):
    model = ReplayModel([original["action"]])
    app, _, ledger, captures, sha = runtime(tmp_path, replay_source, model=model)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        accepted, status = submit_and_wait(client, replay_source[0], sha)
        assert status["status"] == "delivered", status
        calls, state, candidates, reviews = call_rows(app.state.contract_reviews.planning)
        model_calls = [r for r in calls if json.loads(r["body"])["kind"] == "model"]
        rejected = [
            r for r in model_calls if json.loads(r["body"])["acceptance"]["accepted"] is False
        ]
        assert len(rejected) == 1
        assert all(
            json.loads(row["body"])["projection"]["payload"].get("intent_call_id")
            != rejected[0]["id"]
            for row in calls
            if json.loads(row["body"])["kind"] == "tool"
        )
        assert state["pending_tool"] is None and state["observations"]
        assert len(candidates) == len(reviews) == 1
        assert json.loads(candidates[0]["body"])["delivery"] == "complete"
        verdict = json.loads(reviews[0]["body"])
        assert verdict["outcome"] == "accept" and verdict["candidate_id"] == candidates[0]["id"]
        plan = client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()
        assert plan["payload"]["execution_status"] == "NOT_RUN"
        assert model.feedback[1]["code"] in {"TOOL_NOT_READY", "TOOL_ARGUMENT_INVALID"}
        assert model.feedback[1]["field"].startswith("arguments.")
        assert model.feedback[1]["alternatives"] and model.feedback[1]["reason"]
        assert len(captures) <= 12
    assert ledger.export()["summary"]["reserved_units"] == 0


@pytest.mark.parametrize(
    "actions,reason",
    [
        ([REPLAY[0]["action"], REPLAY[0]["action"]], "TOOL_NOT_READY"),
        ([REPLAY[0]["action"], REPLAY[1]["action"]], "TOOL_ARGUMENT_INVALID"),
        (
            [ControlledTrialModel.action("read_tool", arguments={"tool": "build_index"})] * 2,
            "TOOL_NOT_READY",
        ),
        (
            [
                ControlledTrialModel.action(
                    "read_tool",
                    arguments={"tool": "directory", "level": "L2", "path_prefix": "unknown"},
                )
            ],
            "SOURCE_OUT_OF_SCOPE",
        ),
    ],
)
def test_again_invalid_or_unknown_path_stops_without_any_physical_tool(
    tmp_path, replay_source, actions, reason
):
    app, _, _, captures, sha = runtime(tmp_path, replay_source, model=ReplayModel(actions))
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, replay_source[0], sha)
        assert status["status"] == "failed" and status["error_code"] == reason, status
        calls, state, candidates, reviews = call_rows(app.state.contract_reviews.planning)
        assert len(captures) == len(actions)
        assert not any(json.loads(row["body"])["kind"] == "tool" for row in calls)
        assert state["pending_tool"] is None and not candidates and not reviews
        assert status["budget"]["tool_actions"] == 0


@pytest.mark.parametrize(
    "code",
    [
        "SOURCE_OUT_OF_SCOPE",
        "CALL_RESULT_UNKNOWN",
        "INTERRUPTED",
        "DEADLINE_EXCEEDED",
        "STALE_EXECUTION",
        "DATABASE_BUSY",
        "UNRECOGNIZED_FAILURE",
    ],
)
def test_non_allowlisted_preflight_errors_cannot_trigger_another_http(
    tmp_path, replay_source, monkeypatch, code
):
    app, _, _, captures, sha = runtime(tmp_path, replay_source)

    def blocked(*_):
        raise ReviewError(code, "injected stop boundary")

    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        monkeypatch.setattr(app.state.contract_reviews.planning, "preflight_tool_in_tx", blocked)
        _, status = submit_and_wait(client, replay_source[0], sha)
        assert status["error_code"] == code, status
    assert len(captures) == 1


def test_tool_budget_exhaustion_stops_at_acceptance_without_correction_http(
    tmp_path, replay_source
):
    def exhaust(ledger, call, *_):
        with sqlite3.connect(ledger.worker_database) as conn:
            row = conn.execute(
                "SELECT body FROM contract_review_budget_accounts WHERE review_id=?",
                (call["identity"]["planning_id"],),
            ).fetchone()
            body = json.loads(row[0])
            body["grant"]["tool_actions"] = 0
            conn.execute(
                "UPDATE contract_review_budget_accounts SET body=? WHERE review_id=?",
                (canonical(body), call["identity"]["planning_id"]),
            )

    app, _, _, captures, sha = runtime(tmp_path, replay_source, on_transport=exhaust)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, replay_source[0], sha)
        assert status["error_code"] == "BUDGET_EXHAUSTED", status
        calls, state, _, _ = call_rows(app.state.contract_reviews.planning)
        assert len(calls) == 1 and state["pending_tool"] is None
    assert len(captures) == 1


def recovery_record():
    return {
        "new_authorization_dispatch_not_started": True,
        "authorization": RECOVERY_AUTHORIZATION,
        "prior_batch": {
            "id": AUTHORIZED_BATCH_ID,
            "trials": 2,
            "provider_requests": 8,
            "computed_cost_micro_cny": 163937,
            "unknown_calls": 0,
        },
    }


def recovery_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "specflow.planning.live_guard.RECOVERY_LEDGER_PATH", tmp_path / "batch.sqlite"
    )
    now = datetime.now(UTC)
    return LivePlanningPolicy(
        batch_id=RECOVERY_BATCH_ID,
        ledger_path=str(tmp_path / "batch.sqlite"),
        trial_id=RECOVERY_TRIAL_ID,
        not_before=(now - timedelta(minutes=1)).isoformat(),
        expires=(now + timedelta(minutes=10)).isoformat(),
        authorization=RECOVERY_AUTHORIZATION,
        max_trials=1,
        max_requests=12,
    )


def test_new_fixed_authorization_requires_prior_history_and_12_requests_one_trial(
    tmp_path, monkeypatch
):
    policy = recovery_policy(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="RECONCILIATION_REQUIRED"):
        LivePlanningLedger.initialize_batch(policy, {"assigned_p3_dispatch_not_started": True})
    for changed in [
        {"batch_id": "arbitrary"},
        {"trial_id": "second"},
        {"max_requests": 24},
        {"max_trials": 2},
        {"ledger_path": str(tmp_path / "other.sqlite")},
    ]:
        with pytest.raises(ValueError, match="POLICY_INVALID"):
            replace(policy, **changed)
    LivePlanningLedger.initialize_batch(policy, recovery_record())
    ledger = LivePlanningLedger(policy.ledger_path, policy, tmp_path / "worker.sqlite")
    monkeypatch.setattr(ledger, "verify_worker", lambda *_: None)
    for number in range(12):
        identity, wire, _ = reserve(ledger, number)
        settle(ledger, identity, wire)
    with pytest.raises(ProviderFailure) as failure:
        reserve(ledger, 13)
    assert failure.value.code == "PLANNING_BATCH_REQUEST_LIMIT"
    validate_live_budget(ledger.export())
    ledger.finish(physically_drained=True)
    with pytest.raises(ValueError, match="IDENTITY_ALREADY_USED"):
        LivePlanningLedger(policy.ledger_path, policy, tmp_path / "second-worker.sqlite")
    # The one-way marker still denies accidental reinitialization after DB relocation.
    Path(policy.ledger_path).rename(tmp_path / "preserved-batch.sqlite")
    with pytest.raises(FileExistsError):
        LivePlanningLedger.initialize_batch(policy, recovery_record())


def test_new_prepare_dispatches_zero_and_live_worker_grant_matches_profile(
    tmp_path, trial_source, monkeypatch
):
    policy = recovery_policy(tmp_path, monkeypatch)
    LivePlanningLedger.initialize_batch(policy, recovery_record())
    script = Path(__file__).parents[2] / "scripts/planning/run_paperless_trial.py"
    spec = importlib.util.spec_from_file_location("minimal_trial_cli", script)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    input_file = tmp_path / "request.md"
    input_file.write_text("controlled request", encoding="utf-8")
    config = cli.prepare_live(
        tmp_path / "prepared",
        trial_source[0],
        input_file,
        trial_source[1],
        policy.trial_id,
        policy.batch_record(),
    )
    assert config["dispatch_authorization"] == RECOVERY_AUTHORIZATION
    with sqlite3.connect(policy.ledger_path) as conn:
        assert conn.execute("SELECT count(*) FROM calls").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM trials").fetchone()[0] == 0
    ledger = LivePlanningLedger(policy.ledger_path, policy, tmp_path / "planning.sqlite")
    model = ControlledTrialModel()

    def handle(request):
        response = model.handle(request)
        response["model"] = "deepseek-flash"
        response["usage"] = {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 100,
        }
        return httpx.Response(200, json=response)

    adapter = LiveGuardedPlanningAdapter(
        OpenAICompatibleConfig(
            base_url=policy.base_url, model=policy.model, api_key="synthetic", timeout_seconds=45
        ),
        ledger,
        transport=httpx.MockTransport(handle),
    )
    profile = registered_profile({**config["profile"], "profile_id": "new-s3"})
    app = build_planning_app(
        root=tmp_path,
        profiles={"new-s3": profile},
        adapter=adapter,
        allowed_roots=[trial_source[0]],
        api_key="synthetic-only",
        mode="live",
    )
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        _, status = submit_and_wait(client, trial_source[0], trial_source[1])
        assert status["status"] == "delivered", status
        assert status["budget"]["grant"] == {
            "model_calls": 12,
            "tool_actions": 20,
            "execution_seconds": 300.0,
        }
    validate_live_budget(ledger.export())


def test_typed_preflight_allowlist_does_not_accept_a_spoofed_budget_code(
    tmp_path, replay_source, monkeypatch
):
    app, _, _, captures, sha = runtime(tmp_path, replay_source)

    def blocked(*_):
        raise ToolPreflightError("BUDGET_EXHAUSTED", "not a correctable argument")

    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        monkeypatch.setattr(app.state.contract_reviews.planning, "preflight_tool_in_tx", blocked)
        _, status = submit_and_wait(client, replay_source[0], sha)
        assert status["error_code"] == "BUDGET_EXHAUSTED", status
    assert len(captures) == 1
