"""Offline trial controls and actual API wiring, never a paid model invocation."""

import copy
import importlib.util
import json
import os
import sys
import threading
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from specflow.contract_review.dynamic_runner import DynamicRunner
from specflow.contract_review.profiles import dynamic_profile
from specflow.contract_review.provider import ProviderFailure
from specflow.contract_review.report_validation import validate_report
from specflow.llm.providers.config import OpenAICompatibleConfig

REPO = Path(__file__).resolve().parents[2]
SCRIPT_ROOT = REPO / "scripts" / "contract_review"


def load_script(name, filename):
    loaded = sys.modules.get(name)
    if loaded is not None and Path(loaded.__file__).resolve() == SCRIPT_ROOT / filename:
        return loaded
    spec = importlib.util.spec_from_file_location(name, SCRIPT_ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = load_script("f01_trial_guard", "f01_trial_guard.py")
runtime = load_script("review_runtime", "review_runtime.py")
budget = load_script("sprint_budget", "sprint_budget.py")
pilot = load_script("f01_pilot", "run_f01_pilot.py")


@pytest.fixture(autouse=True)
def approved_execution_time(monkeypatch):
    monkeypatch.setattr(guard, "utc_now", lambda: datetime(2026, 11, 1, 10, 30, tzinfo=UTC))


@pytest.fixture
def live_preflight(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", guard.LAUNCHER_BASE)
    monkeypatch.setenv("ANTHROPIC_MODEL", guard.REQUEST_MODEL)
    ledger = budget.SprintBudget.initialize(tmp_path / "sprint.sqlite", opening_cny=Decimal("0"))
    return {"window": guard.DEFAULT_WINDOW, "sprint_ledger": ledger.path}


def response(*, usage=True, model="deepseek-flash"):
    body = {"model": model, "choices": [{"message": {"content": '{"ok": true}'}}]}
    if usage:
        body["usage"] = {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}
    return httpx.Response(200, json=body)


@pytest.fixture
def adapter_factory(tmp_path):
    ledgers = []

    def make(handler=None, *, policy=None, execution_mode="test"):
        if policy is None:
            policy = (
                guard.FlashPolicy()
                if execution_mode == "live"
                else guard.FlashPolicy(input_token_bound=128, evidence="controlled-offline-only")
            )
        ledger = guard.TrialLedger(policy, tmp_path / f"trial-{len(ledgers)}.jsonl")
        ledgers.append(ledger)
        calls = []

        def handle(request):
            calls.append(request)
            return handler(request) if handler else response()

        base_url = guard.PROVIDER_BASE if execution_mode == "live" else "https://offline.invalid"
        config = OpenAICompatibleConfig(base_url, "synthetic-trial-secret", guard.REQUEST_MODEL, 5)
        adapter = guard.GuardedFlashAdapter(
            config, ledger, transport=httpx.MockTransport(handle), execution_mode=execution_mode
        )
        profile = pilot.make_profile(adapter)
        wire = {
            "model": guard.REQUEST_MODEL,
            "temperature": 0.0,
            "max_tokens": 8000,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": "Return JSON."}],
        }
        return adapter, ledger, profile, wire, calls

    yield make
    for ledger in ledgers:
        ledger.close()


def test_cny_one_cannot_cover_the_demonstrated_context_bound():
    policy = guard.FlashPolicy(budget_cny=Decimal("1"))
    assert policy.quote() == Decimal("1.080576")
    assert policy.record()["currency"] == "CNY"
    assert policy.record()["billing_basis"].startswith("off-peak")
    with pytest.raises(guard.TrialStopped, match="BUDGET_PRECHECK_FAILED"):
        policy.require_first_dispatch()


def test_current_cny_two_grant_covers_first_off_peak_reservation():
    policy = guard.FlashPolicy()
    policy.require_first_dispatch()
    assert policy.budget_cny == Decimal("2")
    assert policy.quote() == Decimal("1.080576")


@pytest.mark.parametrize(
    ("instant", "allowed"),
    [
        (datetime(2026, 11, 1, 9, 59, 59, tzinfo=UTC), False),
        (datetime(2026, 11, 1, 10, tzinfo=UTC), True),
        (datetime(2026, 11, 1, 15, 59, 59, tzinfo=UTC), True),
        (datetime(2026, 11, 1, 16, tzinfo=UTC), False),
        (datetime(2026, 11, 2, 10, tzinfo=UTC), False),
        (datetime(2026, 11, 1, 10), False),
    ],
)
def test_off_peak_execution_window_boundaries(instant, allowed):
    if allowed:
        guard.require_execution_window(instant)
    else:
        with pytest.raises(guard.TrialStopped, match="TRIAL_OFF_PEAK_WINDOW_REQUIRED"):
            guard.require_execution_window(instant)


@pytest.mark.parametrize(
    "values",
    [
        {"budget_cny": Decimal("0")},
        {"budget_cny": Decimal("2.01")},
        {"budget_cny": Decimal("NaN")},
        {"call_limit": 13},
        {"call_limit": True},
        {"output_token_limit": 8001},
        {"input_token_bound": False},
    ],
)
def test_policy_cannot_expand_the_user_grant(values):
    with pytest.raises(ValueError):
        guard.FlashPolicy(**values)


def test_live_adapter_rejects_a_test_only_input_bound_and_other_channel(tmp_path):
    ledger = guard.TrialLedger(
        guard.FlashPolicy(input_token_bound=128, evidence="offline"), tmp_path / "test.jsonl"
    )
    try:
        config = OpenAICompatibleConfig(
            guard.PROVIDER_BASE, "synthetic-trial-secret", guard.REQUEST_MODEL, 5
        )
        with pytest.raises(ValueError, match="frozen official"):
            guard.GuardedFlashAdapter(config, ledger)
        config = OpenAICompatibleConfig(
            "https://another.invalid", "synthetic-trial-secret", guard.REQUEST_MODEL, 5
        )
        with pytest.raises(ValueError, match="frozen official"):
            guard.GuardedFlashAdapter(config, ledger)
    finally:
        ledger.close()


def test_currency_denial_occurs_before_any_transport(adapter_factory):
    adapter, ledger, profile, wire, calls = adapter_factory(
        policy=guard.FlashPolicy(budget_cny=Decimal("1"))
    )
    with pytest.raises(ProviderFailure) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "TRIAL_FEE_LIMIT"
    assert error.value.remote_outcome == "not_applicable"
    assert error.value.usage == {"input_tokens": 0, "output_tokens": 0}
    assert calls == []
    assert ledger.summary()["model_call_reservations"] == 0


def test_window_denial_precedes_reservation_and_http(adapter_factory, monkeypatch):
    adapter, ledger, profile, wire, calls = adapter_factory()
    monkeypatch.setattr(guard, "utc_now", lambda: datetime(2026, 11, 1, 9, 59, tzinfo=UTC))
    with pytest.raises(ProviderFailure) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "TRIAL_OFF_PEAK_WINDOW_REQUIRED"
    assert ledger.summary()["model_call_reservations"] == 0
    assert calls == []


def test_transport_rechecks_window_immediately_before_http(adapter_factory, monkeypatch):
    adapter, ledger, profile, wire, calls = adapter_factory()
    instants = iter(
        (datetime(2026, 11, 1, 15, 59, 59, tzinfo=UTC), datetime(2026, 11, 1, 16, tzinfo=UTC))
    )
    monkeypatch.setattr(guard, "utc_now", lambda: next(instants))
    with pytest.raises(ProviderFailure):
        adapter.complete(wire, profile=profile)
    assert ledger.summary()["model_call_reservations"] == 1
    assert ledger.summary()["business_model_http_attempts"] == 0
    assert calls == []


def test_transport_does_not_dispatch_if_durable_journal_flush_passes_deadline(
    adapter_factory, monkeypatch
):
    adapter, ledger, profile, wire, calls = adapter_factory()
    write = ledger._write

    def write_and_advance(event, **body):
        write(event, **body)
        if event == "http_transport_entered":
            monkeypatch.setattr(guard, "utc_now", lambda: guard.DEFAULT_WINDOW.expires)

    monkeypatch.setattr(ledger, "_write", write_and_advance)
    with pytest.raises(ProviderFailure):
        adapter.complete(wire, profile=profile)
    assert calls == []
    assert Decimal(ledger.summary()["unsettled_cny_reserved"]) > 0


def test_complete_usage_releases_only_its_reservation(adapter_factory):
    adapter, ledger, profile, wire, calls = adapter_factory()
    assert adapter.complete(wire, profile=profile)["model"] == "deepseek-flash"
    summary = ledger.summary()
    assert summary["business_model_http_attempts"] == 1
    assert summary["cost_cny_upper_accounted"] == "0.000019"
    assert Decimal(summary["unsettled_cny_reserved"]) == 0
    assert summary["provider_invoice_cost"] is None
    assert len(calls) == 1
    journal = ledger._stream.name
    assert "synthetic-trial-secret" not in Path(journal).read_text(encoding="utf-8")


def test_missing_usage_retains_occupancy_and_blocks_the_next_call(adapter_factory):
    adapter, ledger, profile, wire, calls = adapter_factory(lambda _: response(usage=False))
    assert adapter.complete(wire, profile=profile)["usage"] == {}
    assert ledger.summary()["halt_reason"] == "TRIAL_USAGE_UNKNOWN"
    assert Decimal(ledger.summary()["unsettled_cny_reserved"]) == ledger.policy.quote()
    with pytest.raises(ProviderFailure) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "TRIAL_USAGE_UNKNOWN"
    assert len(calls) == 1


def test_dependency_failure_has_no_automatic_retry(adapter_factory):
    adapter, ledger, profile, wire, calls = adapter_factory(
        lambda _: httpx.Response(429, text="untrusted upstream content")
    )
    with pytest.raises(ProviderFailure) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "PROVIDER_RATE_LIMITED"
    assert error.value.retryable is False
    assert Decimal(ledger.summary()["unsettled_cny_reserved"]) == ledger.policy.quote()
    with pytest.raises(ProviderFailure):
        adapter.complete(wire, profile=profile)
    assert len(calls) == 1


def test_wrong_provider_model_is_preserved_but_not_accepted(adapter_factory):
    adapter, ledger, profile, wire, calls = adapter_factory(
        lambda _: response(model="deepseek-v4-pro")
    )
    with pytest.raises(ProviderFailure) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "TRIAL_MODEL_MISMATCH"
    assert ledger.summary()["halt_reason"] == "TRIAL_MODEL_MISMATCH"
    assert len(calls) == 1
    assert "deepseek-v4-pro" in Path(ledger._stream.name).read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", ["missing", "empty"])
def test_response_model_identity_is_not_proved_by_adapter_fallback(adapter_factory, kind):
    def handle(_):
        body = response().json()
        if kind == "missing":
            del body["model"]
        else:
            body["model"] = ""
        return httpx.Response(200, json=body)

    adapter, ledger, profile, wire, calls = adapter_factory(handle)
    with pytest.raises(ProviderFailure) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "TRIAL_MODEL_UNKNOWN"
    assert ledger.summary()["halt_reason"] == "TRIAL_MODEL_UNKNOWN"
    assert Decimal(ledger.summary()["unsettled_cny_reserved"]) == ledger.policy.quote()
    assert Decimal(ledger.summary()["cost_cny_upper_accounted"]) == 0
    events = [json.loads(line) for line in Path(ledger._stream.name).read_text().splitlines()]
    identity = next(event for event in events if event["event"] == "http_response_identity")
    assert identity["model_field_present"] is (kind == "empty")
    assert identity["model_field_valid"] is False
    with pytest.raises(ProviderFailure):
        adapter.complete(wire, profile=profile)
    assert len(calls) == 1


def test_model_bound_violation_is_not_settled_as_a_valid_charge(adapter_factory):
    def handler(_):
        result = response().json()
        result["usage"] = {"prompt_tokens": 129, "completion_tokens": 4, "total_tokens": 133}
        return httpx.Response(200, json=result)

    adapter, ledger, profile, wire, _ = adapter_factory(handler)
    with pytest.raises(ProviderFailure, match="模型依赖"):
        adapter.complete(wire, profile=profile)
    assert ledger.summary()["halt_reason"] == "TRIAL_USAGE_BOUND_VIOLATION"
    assert Decimal(ledger.summary()["unsettled_cny_reserved"]) > 0


def test_physical_attempt_cap_covers_every_complete_call(adapter_factory):
    adapter, ledger, profile, wire, calls = adapter_factory()
    for _ in range(12):
        adapter.complete(wire, profile=profile)
    with pytest.raises(ProviderFailure) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "TRIAL_CALL_LIMIT"
    assert len(calls) == 12
    assert ledger.summary()["business_model_http_attempts"] == 12


def test_profile_mismatch_never_reaches_http_or_reservation(adapter_factory):
    adapter, ledger, profile, wire, calls = adapter_factory()
    wire["model"] = "unapproved-model"
    with pytest.raises(Exception) as error:
        adapter.complete(wire, profile=profile)
    assert error.value.code == "RETRY_PROFILE_UNAVAILABLE"
    assert calls == []
    assert ledger.summary()["model_call_reservations"] == 0


def test_original_case_copy_contains_four_sources_and_two_targets(tmp_path):
    case = pilot.load_case(REPO)
    case_root, body = pilot.prepare_case(REPO, tmp_path, case)
    assert (
        body["source"]["commit_sha"] == pilot._git(case_root, "rev-parse", "HEAD").decode().strip()
    )
    assert {item["source_path"] for item in body["targets"]} == {
        "docs/api.md",
        "examples/client.py",
    }
    for path, _, fixture in pilot.MATERIALS:
        original = pilot._git(
            REPO,
            "show",
            f"{pilot.BASELINE}:benchmarks/contract_review/materials/{fixture}",
        )
        assert (case_root / path).read_bytes() == original
    assert not (case_root / "oracles.json").exists()
    assert not (case_root / "human-scripts.json").exists()


def test_pilot_protocol_guidance_has_a_new_frozen_identity_only(adapter_factory):
    adapter, _, profile, _, _ = adapter_factory()
    original = dynamic_profile(
        "pilot-f01-deepseek-flash-v1",
        guard.REQUEST_MODEL,
        execution_mode=adapter.execution_mode,
        delegation=False,
        provider_binding=adapter.binding,
    )
    assert profile["profile_id"] == "pilot-f01-deepseek-flash-v4"
    assert profile["analysis_prompt"].startswith(original["analysis_prompt"])
    guidance = profile["analysis_prompt"][len(original["analysis_prompt"]) :]
    assert guidance
    for forbidden in (pilot.CASE, pilot.SOURCE_TRIAL, pilot.SAMPLE, "job_id", "oracle"):
        assert forbidden not in guidance
    assert all(path not in guidance for path, _, _ in pilot.MATERIALS)
    assert {
        key: value for key, value in profile.items() if key not in ("profile_id", "analysis_prompt")
    } == {
        key: value
        for key, value in original.items()
        if key not in ("profile_id", "analysis_prompt")
    }


@pytest.mark.parametrize(
    "mode",
    [
        "catalog_only",
        "unread_reference",
        "corrected_reference",
        "observation_as_acceptance",
        "observation_as_verification",
        "rule_as_acceptance",
        "rule_as_verification",
    ],
)
def test_pilot_evidence_visibility_through_worker(
    tmp_path, git_repo, controlled_adapter, adapter_factory, monkeypatch, mode
):
    fallback = controlled_adapter()
    requests, dispatched, before_projection = [], [], []
    original_tool = DynamicRunner._tool
    original_review = DynamicRunner._review

    def review_with_external_boundary_check(runner, report):
        # A synthetic external binding exercises the validator; no evidence is imported
        # into the API run and no tool observation is promoted to external evidence.
        reads, observations = runner.state.evidence()
        for collection, field in (
            ("findings", "verification_evidence_refs"),
            ("acceptance_items", "evidence_refs"),
        ):
            candidate = copy.deepcopy(report)
            candidate[collection][0][field] = ["external-test"]
            frozen = copy.deepcopy(runner.state.frozen)
            with pytest.raises(ValueError, match="Unknown adopted evidence"):
                validate_report(
                    candidate,
                    frozen,
                    runner.context["sources"],
                    reads,
                    observations=observations,
                    projected_evidence_ids=["external-test"],
                )
            frozen["verification_evidence_adoptions"] = [
                {
                    "evidence_id": "external-test",
                    "verification_adoption_id": "external-adoption-test",
                    "adopting_input_revision_id": frozen["input_revision_id"],
                    "target_checks": [
                        {"target_id": target["target_id"], "applicability": "applicable"}
                        for target in frozen["target_manifest"]
                    ],
                }
            ]
            with pytest.raises(ValueError, match="Unknown projected evidence"):
                validate_report(
                    candidate, frozen, runner.context["sources"], reads, observations=observations
                )
            accepted, _ = validate_report(
                candidate,
                frozen,
                runner.context["sources"],
                reads,
                observations=observations,
                projected_evidence_ids=["external-test"],
            )
            assert accepted[collection][0][field] == ["external-test"]
        return original_review(runner, report)

    monkeypatch.setattr(DynamicRunner, "_review", review_with_external_boundary_check)

    def tool_with_visibility_check(runner, state, action):
        dispatched.append(copy.deepcopy(action))
        original_tool(runner, state, action)
        observation = next(reversed(state.observations.values()))
        # An actual successful tool result is still not model-visible at this point.
        premature = copy.deepcopy(action)
        premature.pop("child_result_reviews", None)
        premature["reason"]["evidence_refs"] = [
            {"kind": "source", "source_ref": observation["source_refs"][0]}
        ]
        with pytest.raises(ValueError, match="Referenced body was not projected"):
            runner._parse(state, premature)
        premature["reason"]["evidence_refs"] = [
            {"kind": "observation", "observation_id": observation["observation_id"]}
        ]
        with pytest.raises(ValueError, match="Unknown accepted observation"):
            runner._parse(state, premature)
        before_projection.append(observation["observation_id"])

    monkeypatch.setattr(DynamicRunner, "_tool", tool_with_visibility_check)

    def handle(request):
        wire = json.loads(request.content)
        data = json.loads(wire["messages"][1]["content"])
        requests.append(data)
        assert wire["messages"][0]["content"] in (
            profile["analysis_prompt"],
            profile["review_prompt"],
        )
        if "candidate_report" in data or data["observations"]:
            action = json.loads(fallback.complete(wire)["content"])
            if "candidate_report" not in data:
                observation = data["observations"][0]
                action["reason"]["evidence_refs"] = [
                    {"kind": "source", "source_ref": observation["source_refs"][0]},
                    {"kind": "observation", "observation_id": observation["observation_id"]},
                ]
                report = action["report"]
                finding = report["findings"][0]
                finding["observation_refs"] = [observation["observation_id"]]
                finding["source_refs"] = observation["source_refs"]
                report["check_results"][0]["status"] = "evidence_missing"
                report["check_results"][0]["observation_refs"] = [observation["observation_id"]]
                target = data["targets"][0]
                report["work_items"] = [
                    {
                        "id": "w",
                        "title": "补齐受控案例证据",
                        "finding_ids": [finding["id"]],
                        "target_ids": finding["target_ids"],
                        "rule_refs": [],
                        "source_refs": [],
                        "handling_intent": {"kind": "obtain_evidence", "text": "保留未完成项"},
                        "proposed_scope": {
                            "include": [
                                {"artifact_role": "documentation", "paths": [target["source_path"]]}
                            ],
                            "exclude": [],
                        },
                        "depends_on": [],
                        "readiness": "not_ready",
                        "blockers": [
                            {
                                "code": "missing_evidence",
                                "reason": "受控替身不作语义判断",
                                "refs": [],
                            }
                        ],
                        "acceptance_ids": ["ac"],
                        "execution_authorized": False,
                    }
                ]
                report["acceptance_items"] = [
                    {
                        "id": "ac",
                        "work_item_id": "w",
                        "finding_ids": [finding["id"]],
                        "target_ids": finding["target_ids"],
                        "rule_refs": [],
                        "source_refs": observation["source_refs"],
                        "given": "冻结输入",
                        "when": "后续静态审查",
                        "then": "记录剩余缺口",
                        "verification_method": {
                            "kind": "static_review",
                            "procedure": "审查证据完整性",
                            "required_environment": "受控环境",
                        },
                        "expected_evidence": ["审查记录"],
                        "evidence_refs": [],
                        "execution_status": "NOT_RUN",
                    }
                ]
                assert not data.get("verification_evidence")
                assert not data.get("verification_evidence_adoptions")
                if "_as_" in mode:
                    identifier = (
                        observation["observation_id"]
                        if mode.startswith("observation")
                        else data["adoption_records"][0]["adoption_id"]
                    )
                    if mode.endswith("acceptance"):
                        report["acceptance_items"][0]["evidence_refs"] = [identifier]
                    else:
                        finding["verification_evidence_refs"] = [identifier]
                    if "protocol_feedback" in data:
                        assert "Unknown adopted evidence" in json.dumps(data["protocol_feedback"])
        else:
            source = next(
                item for item in data["source_catalog"]["items"] if "documentation" in item["roles"]
            )
            assert "body" not in source
            refs = []
            if mode == "unread_reference" or (
                mode == "corrected_reference" and "protocol_feedback" not in data
            ):
                refs = [
                    {
                        "kind": "source",
                        "source_ref": {
                            "source_id": source["source_id"],
                            "selector": {"kind": "full"},
                        },
                    }
                ]
            if "protocol_feedback" in data:
                assert "Referenced body was not projected" in json.dumps(data["protocol_feedback"])
                if mode == "unread_reference":
                    # Adding a valid contract citation does not cure the unread citation.
                    refs.append(
                        {"kind": "source", "source_ref": data["rule_materials"][0]["source_ref"]}
                    )
            action = {
                "schema_version": "contract-review-action.v2.1",
                "action": "tool_call",
                "reason": {
                    "gap": "读取目标正文",
                    "evidence_refs": refs,
                    "expected_information": "取得正文片段",
                },
                "tool": "read_source",
                "arguments": {
                    "source_id": source["source_id"],
                    "start_line": 1,
                    "end_line": source["line_count"],
                },
            }
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": json.dumps(action, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            },
        )

    adapter, _, profile, _, calls = adapter_factory(handle)
    root, _, body = git_repo
    body = copy.deepcopy(body)
    body.pop("project_id")
    body["execution_profile_id"] = pilot.PROFILE
    app = runtime.build_review_app(
        root=tmp_path / "visibility",
        profiles={pilot.PROFILE: profile},
        adapter=adapter,
        allowed_roots=(str(root),),
        api_key="synthetic-local-key",
        mode="offline",
    )
    with TestClient(app, headers={"X-API-Key": "synthetic-local-key"}) as client:
        result = pilot.submit_and_observe(client, root, body, seconds=10, interval=0.01)
    assert len(requests[0]["source_catalog"]["items"]) == 4
    assert len(requests[0]["targets"]) == 2
    if mode == "unread_reference" or "_as_" in mode:
        assert result["status"]["status"] == "failed"
        assert result["status"]["error_code"] == "ACTION_PROTOCOL_ERROR"
        assert len(calls) == (2 if mode == "unread_reference" else 3)
        assert all("candidate_report" not in data for data in requests)
        assert len(dispatched) == len(before_projection) == (0 if mode == "unread_reference" else 1)
        assert "report_json" not in result
    else:
        assert result["status"]["status"] == "completed_degraded"
        assert len(dispatched) == len(before_projection) == 1
        assert dispatched[0]["reason"]["evidence_refs"] == []
        assert len(calls) == (4 if mode == "corrected_reference" else 3)
        assert result["report_json"]
    assert result["semantic_verdict"] == "PENDING_EVIDENCE_REVIEW"


def test_public_run_is_blocked_before_auth_case_creation_and_api(
    tmp_path, monkeypatch, live_preflight
):
    class PublicEnvironment(dict):
        def get(self, name, default=None):
            assert name != "ANTHROPIC_AUTH_TOKEN", "Preflight must not read credentials"
            return super().get(name, default)

    public = PublicEnvironment(
        {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if key in os.environ}
    )
    public.update(ANTHROPIC_BASE_URL=guard.LAUNCHER_BASE, ANTHROPIC_MODEL=guard.REQUEST_MODEL)
    monkeypatch.setattr(pilot.os, "environ", public)
    monkeypatch.setattr(
        pilot, "FlashPolicy", lambda **kw: guard.FlashPolicy(budget_cny=Decimal("1"), **kw)
    )
    monkeypatch.setattr(pilot, "_run_api", lambda *_: pytest.fail("API must not start"))
    monkeypatch.setattr(pilot, "prepare_case", lambda *_: pytest.fail("Case must not be created"))
    output = tmp_path / "run"
    result = pilot.run_pilot(
        REPO, output, live=True, trial_id="TR02-F01-COMMON-03", **live_preflight
    )
    assert result["status"] == "BLOCKED_BEFORE_DISPATCH"
    assert result["reason"] == "BUDGET_PRECHECK_FAILED"
    assert result["business_model_http_attempts"] == 0
    assert result["trial_consumed"] is False
    assert result["semantic_verdict"] == "NOT_RUN"
    assert list(p.name for p in output.iterdir()) == ["run.json"]
    before = (output / "run.json").read_bytes()
    with pytest.raises(FileExistsError):
        pilot.run_pilot(REPO, output, live=True, trial_id="TR02-F01-COMMON-03", **live_preflight)
    assert (output / "run.json").read_bytes() == before


def test_channel_mismatch_does_not_fall_back(tmp_path, monkeypatch, live_preflight):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://different.invalid/anthropic")
    result = pilot.run_pilot(
        REPO, tmp_path / "run", live=True, trial_id="TR02-F01-COMMON-03", **live_preflight
    )
    assert result["reason"] == "AUTHORIZED_CHANNEL_METADATA_MISMATCH"
    assert result["business_model_http_attempts"] == 0


@pytest.mark.parametrize(
    "trial_id",
    [
        None,
        "TR02-F01-COMMON-01",
        "TR02-F01-COMMON-02",
        "TR02-F01-COMMON-00",
        "TR02-F02-COMMON-02",
        "bad",
        2,
    ],
)
def test_live_trial_identity_is_rejected_before_environment_and_api(
    tmp_path, monkeypatch, trial_id
):
    class UnreadableEnvironment(dict):
        def get(self, *args):
            pytest.fail("Invalid trial must not read environment or authentication")

    monkeypatch.setattr(pilot.os, "environ", UnreadableEnvironment())
    monkeypatch.setattr(pilot, "_run_api", lambda *a, **k: pytest.fail("API must not start"))
    output = tmp_path / "rejected"
    expected = (
        "NEW_F01_TRIAL_ID_REQUIRED"
        if trial_id is None or trial_id in pilot.HISTORICAL_TRIALS
        else "INVALID_F01_TRIAL_ID"
    )
    with pytest.raises(guard.TrialStopped, match=expected):
        pilot.run_pilot(REPO, output, live=True, trial_id=trial_id)
    assert not output.exists()


def test_new_execution_identity_preserves_source_and_reaches_idempotency_key(
    tmp_path, monkeypatch, live_preflight
):
    source_case = pilot.load_case(REPO)
    assert source_case["trial_id"] == pilot.SOURCE_TRIAL == "TR02-F01-COMMON-01"
    assert source_case["sample_id"] == pilot.SAMPLE == "SP02-F01-COMMON-01"
    submitted = []

    class Client:
        def post(self, path, **kwargs):
            if path.endswith("projects"):
                body, status = {"id": "project"}, 201
            else:
                submitted.append(copy.deepcopy(kwargs))
                body = {"review_id": "review", "job_id": "job", "input_revision_id": "input"}
                status = 202
            return httpx.Response(
                status, json=body, request=httpx.Request("POST", "http://local" + path)
            )

        def get(self, path):
            return httpx.Response(
                200, json={"status": "failed"}, request=httpx.Request("GET", "http://local" + path)
            )

    def fake_local_api(root, case_root, body, *, trial_id, window):
        assert window == live_preflight["window"]
        assert budget.SprintBudget(live_preflight["sprint_ledger"]).occupied() == Decimal("2")
        assert trial_id == "TR02-F01-COMMON-03"
        return pilot.submit_and_observe(Client(), case_root, body, trial_id=trial_id)

    monkeypatch.setenv("ANTHROPIC_BASE_URL", guard.LAUNCHER_BASE)
    monkeypatch.setenv("ANTHROPIC_MODEL", guard.REQUEST_MODEL)
    monkeypatch.setattr(pilot, "_run_api", fake_local_api)
    monkeypatch.setattr(pilot, "collect_review", lambda *_: {})
    result = pilot.run_pilot(
        REPO, tmp_path / "execution-03", live=True, trial_id="TR02-F01-COMMON-03", **live_preflight
    )
    saved = json.loads((tmp_path / "execution-03" / "run.json").read_text(encoding="utf-8"))
    assert saved == result
    assert saved["trial_id"] == "TR02-F01-COMMON-03"
    assert saved["source_trial_id"] == source_case["trial_id"]
    assert saved["sample_id"] == source_case["sample_id"]
    assert saved["business_model_http_attempts"] == 0
    assert len(submitted) == 1
    assert submitted[0]["headers"]["Idempotency-Key"] == saved["trial_id"]
    for key in ("target_api_version", "ruleset_usage"):
        assert submitted[0]["json"][key] == source_case["request"][key]
    assert [
        (t["source_path"], t["api_version"], t["endpoint"], t["checks"][0]["key"])
        for t in submitted[0]["json"]["targets"]
    ] == [
        (t["source_path"], t["api_version"], t["endpoint"], t["checks"][0]["key"])
        for t in source_case["request"]["targets"]
    ]
    assert saved["trial_id"] not in json.dumps(submitted[0]["json"])
    assert pilot.load_case(REPO) == source_case


@pytest.mark.parametrize(
    "mode", ["complete", "honest_gap", "directory_only", "partial", "omitted_citation", "corrected"]
)
def test_prepared_required_evidence_through_api_worker_and_archive(
    tmp_path, monkeypatch, adapter_factory, controlled_adapter, mode
):
    """Real snapshot reads/projection; synthetic responses prove no semantic verdict."""
    from specflow.contract_review.common import digest
    from specflow.contract_review.sources import select_text

    case = pilot.load_case(REPO)
    unchanged = copy.deepcopy(case)
    root, body = pilot.prepare_case(REPO, tmp_path, case)
    body.pop("project_id", None)
    assert case == unchanged
    requests, wires, dispatched, premature = [], [], [], []
    fallback = controlled_adapter()
    original_tool, original_review = DynamicRunner._tool, DynamicRunner._review

    def inspect_tool(runner, state, action):
        original_tool(runner, state, action)
        observation = next(reversed(state.observations.values()))
        ref = observation["source_refs"][0]
        dispatched.append(copy.deepcopy(observation))
        probe = copy.deepcopy(action)
        probe.pop("child_result_reviews", None)
        probe["reason"]["evidence_refs"] = [{"kind": "source", "source_ref": ref}]
        with pytest.raises(ValueError, match="Referenced body was not projected"):
            runner._parse(state, probe)
        premature.append(observation["observation_id"])

    def inspect_review(runner, report):
        if mode != "honest_gap":
            reads, observations = runner.state.evidence()
            assert (
                validate_report(
                    report, runner.state.frozen, runner.context["sources"], reads, observations
                )[1]["level"]
                == "complete"
            )
        return original_review(runner, report)

    monkeypatch.setattr(DynamicRunner, "_tool", inspect_tool)
    monkeypatch.setattr(DynamicRunner, "_review", inspect_review)

    def handle(request):
        wire = json.loads(request.content)
        data = json.loads(wire["messages"][1]["content"])
        requests.append(copy.deepcopy(data))
        wires.append(copy.deepcopy(wire))
        catalog = {item["path"]: item for item in data["source_catalog"]["items"]}
        assert len(data["targets"]) == 2
        assert data["request"] == body["request"]
        assert "实现对照结论" in data["request"] and "允许额外兼容字段" in data["request"]
        assert "human" not in data and "oracle" not in data
        assert all(len(check["required_source_refs"]) == 3 for check in data["check_manifest"])
        if "candidate_report" in data:
            action = json.loads(fallback.complete(wire)["content"])
        else:
            observed = {
                catalog_path
                for observation in data["observations"]
                for ref in observation["source_refs"]
                for catalog_path, item in catalog.items()
                if item["source_id"] == ref["source_id"]
            }
            order = ["docs/api.md", "examples/client.py"]
            if (
                mode in ("complete", "partial", "omitted_citation")
                or mode == "corrected"
                and "protocol_feedback" in data
            ):
                order.append("src/api.py")
            remaining = [path for path in order if path not in observed]
            if remaining:
                item = catalog[remaining[0]]
                action = {
                    "schema_version": "contract-review-action.v2.1",
                    "action": "tool_call",
                    "reason": {
                        "gap": "读取必读对照正文",
                        "evidence_refs": [],
                        "expected_information": "本次快照正文",
                    },
                    "tool": "read_source",
                    "arguments": {
                        "source_id": item["source_id"],
                        "start_line": 1,
                        "end_line": 1
                        if mode == "partial" and item["path"] == "src/api.py"
                        else item["line_count"],
                    },
                }
            else:
                action = json.loads(fallback.complete(wire)["content"])
                report = action["report"]
                report["summary"] = "离线合成报告，仅证明必读证据工程链。"
                by_id = {item["source_id"]: path for path, item in catalog.items()}
                projected = [item["source_ref"] for item in data["rule_materials"]]
                projected += [
                    ref
                    for observation in data["observations"]
                    for ref in observation["source_refs"]
                ]
                for index, check in enumerate(data["check_manifest"]):
                    target = next(
                        t for t in data["targets"] if t["target_id"] == check["target_id"]
                    )
                    selected = [
                        ref
                        for ref in projected
                        if by_id[ref["source_id"]]
                        in ("contracts/v2.json", "src/api.py", target["source_path"])
                        and not (
                            mode == "omitted_citation" and by_id[ref["source_id"]] == "src/api.py"
                        )
                    ]
                    result = report["check_results"][index]
                    finding = report["findings"][index]
                    result["source_refs"] = selected
                    finding["source_refs"] = selected
                    report["coverage"][index]["source_refs"] = selected
                    if mode == "honest_gap":
                        result.update(
                            status="evidence_missing", missing_information=["缺少实现完整正文"]
                        )
                        continue
                    result.update(status="checked", missing_information=[])
                    finding.update(
                        judgment_status="supported_deviation",
                        limitations=[],
                        claim="受控示例：对照契约与实现后，建议目标使用 job_id，允许兼容 id 共存。",
                        affected_artifacts=["documentation" if index == 0 else "example"],
                    )
                    adoption = next(
                        a
                        for a in data["adoption_records"]
                        if a["target_id"] == target["target_id"] and a["disposition"] == "adopted"
                    )
                    finding["rule_refs"] = [adoption["adoption_id"]]
                    report["rule_uses"].append(
                        {
                            "adoption_id": adoption["adoption_id"],
                            "usage": "support",
                            "explanation": "显式契约依据",
                        }
                    )
                    report["coverage"][index].update(status="covered", missing_information=[])
                    work_id, acceptance_id = f"w{index}", f"a{index}"
                    report["work_items"].append(
                        {
                            "id": work_id,
                            "title": "对齐目标响应字段",
                            "finding_ids": [finding["id"]],
                            "target_ids": [target["target_id"]],
                            "rule_refs": finding["rule_refs"],
                            "source_refs": selected,
                            "handling_intent": {
                                "kind": "align_documentation" if index == 0 else "align_example",
                                "text": "使用 job_id，允许兼容 id",
                            },
                            "proposed_scope": {
                                "include": [
                                    {
                                        "artifact_role": "documentation"
                                        if index == 0
                                        else "example",
                                        "paths": [target["source_path"]],
                                    }
                                ],
                                "exclude": [],
                            },
                            "depends_on": [],
                            "readiness": "ready",
                            "blockers": [],
                            "acceptance_ids": [acceptance_id],
                            "execution_authorized": False,
                        }
                    )
                    report["acceptance_items"].append(
                        {
                            "id": acceptance_id,
                            "work_item_id": work_id,
                            "finding_ids": [finding["id"]],
                            "target_ids": [target["target_id"]],
                            "rule_refs": finding["rule_refs"],
                            "source_refs": selected,
                            "given": "冻结契约及实现",
                            "when": "静态核对本目标",
                            "then": "响应包含 job_id，允许兼容 id 共存。",
                            "verification_method": {
                                "kind": "static_review",
                                "procedure": "对照正文",
                                "required_environment": "密封快照",
                            },
                            "expected_evidence": ["静态对照记录"],
                            "evidence_refs": [],
                            "execution_status": "NOT_RUN",
                        }
                    )
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": json.dumps(action, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            },
        )

    adapter, _, profile, _, calls = adapter_factory(handle)
    app = runtime.build_review_app(
        root=tmp_path / "runtime",
        profiles={pilot.PROFILE: profile},
        adapter=adapter,
        allowed_roots=(str(root),),
        api_key="synthetic-local-key",
        mode="offline",
    )
    with TestClient(app, headers={"X-API-Key": "synthetic-local-key"}) as client:
        result = pilot.submit_and_observe(client, root, body, seconds=15, interval=0.01)
        frozen = app.state.contract_reviews.verifications
        with app.state.contract_reviews.store.read() as conn:
            frozen = frozen.input(
                conn, result["accepted"]["review_id"], result["accepted"]["input_revision_id"]
            )
    assert len(calls) == len(requests)
    assert len(premature) == len(dispatched)
    assert all(
        o["origin"] == "snapshot_tool" and o["input_revision_id"] == frozen["input_revision_id"]
        for o in dispatched
    )
    assert frozen["original_request"]["request"] == body["request"]
    if mode in ("directory_only", "partial", "omitted_citation"):
        assert result["status"]["status"] == "failed", result["status"]
        assert result["status"]["error_code"] == "ACTION_PROTOCOL_ERROR"
        assert sum("protocol_feedback" in request for request in requests) == 1
        assert not any("candidate_report" in request for request in requests)
        assert "report_json" not in result
    else:
        assert result["status"]["status"] == (
            "completed_degraded" if mode == "honest_gap" else "completed"
        ), result["status"]
        review = next(data for data in requests if "candidate_report" in data)
        assert review["check_manifest"] == frozen["check_manifest"]
        assert review["request"] == requests[0]["request"]
        if mode != "honest_gap":
            assert {
                ref["source_id"]
                for c in review["check_manifest"]
                for ref in c["required_source_refs"]
            } <= {m["source_ref"]["source_id"] for m in review["cited_materials"]}
            assert all(
                "允许兼容 id" in item["then"]
                for item in result["report_json"]["payload"]["acceptance_items"]
            )
            assert {
                path
                for item in result["report_json"]["payload"]["work_items"]
                for scope in item["proposed_scope"]["include"]
                for path in scope["paths"]
            } == {"docs/api.md", "examples/client.py"}
    for path, _, fixture in pilot.MATERIALS:
        assert (root / path).read_bytes() == pilot._git(
            REPO, "show", f"{pilot.BASELINE}:benchmarks/contract_review/materials/{fixture}"
        )
    assert result["semantic_verdict"] == "PENDING_EVIDENCE_REVIEW"
    projected = [
        event["payload"]
        for event in result["events"]
        if event["event_type"] == "request_projected" and "messages" in event["payload"]["payload"]
    ]
    assert projected
    assert [p["payload"] for p in projected] == wires
    assert all(
        p["projection_hash"] == digest(p["payload"]) and p["input_hash"] == frozen["input_hash"]
        for p in projected
    )
    catalog = {item["source_id"]: item for item in requests[0]["source_catalog"]["items"]}
    for projection in projected:
        for entry in projection["material_entries"]:
            if "source_ref" in entry:
                source = catalog[entry["source_ref"]["source_id"]]
                assert entry["body_hash"] == source["body_hash"]
                assert entry["fragment_hash"] == digest(entry["body"].encode())
                assert entry["body"] == select_text(
                    (root / source["path"]).read_text(encoding="utf-8"),
                    entry["source_ref"]["selector"],
                )
    if mode in ("complete", "corrected"):
        assert {
            catalog[e["source_ref"]["source_id"]]["path"]
            for e in projected[-1]["material_entries"]
            if "source_ref" in e
        } == {path for path, _, _ in pilot.MATERIALS}
    archive = {
        "mode": mode,
        "request": body,
        "frozen_input": frozen,
        "captured_payloads": requests,
        "tool_observations": dispatched,
        "result": result,
        "semantic_verdict": "NOT_RUN",
        "provider_network_dispatches": 0,
    }
    (tmp_path / "required-evidence-archive.json").write_text(
        json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"REQUIRED_EVIDENCE_ARCHIVE={tmp_path / 'required-evidence-archive.json'}")


def test_two_cny_preparation_does_not_load_auth_or_start_api(tmp_path, monkeypatch):
    class PublicEnvironment(dict):
        def get(self, name, default=None):
            assert name != "ANTHROPIC_AUTH_TOKEN"
            return super().get(name, default)

    public = PublicEnvironment(
        {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if key in os.environ}
    )
    public.update(ANTHROPIC_BASE_URL=guard.LAUNCHER_BASE, ANTHROPIC_MODEL=guard.REQUEST_MODEL)
    monkeypatch.setattr(pilot.os, "environ", public)
    monkeypatch.setattr(pilot, "_run_api", lambda *_: pytest.fail("Preparation cannot start API"))
    output = tmp_path / "prepare-only"
    result = pilot.run_pilot(REPO, output)
    assert result["status"] == "PREPARED_NOT_DISPATCHED"
    assert result["trial_policy"]["budget_cny"] == "2"
    assert result["trial_policy"]["reservation_cny"] == "1.080576"
    assert result["trial_consumed"] is False
    assert result["business_model_http_attempts"] == 0
    assert [p.name for p in output.iterdir()] == ["run.json"]


def test_trial_outputs_cannot_be_written_inside_the_product_checkout():
    with pytest.raises(guard.TrialStopped, match="OUTPUT_MUST_BE_OUTSIDE_CHECKOUT"):
        pilot.run_pilot(REPO, REPO / "unauthorized-pilot-output")


@pytest.mark.parametrize("execution_mode", ("test", "live"))
def test_api_worker_report_and_request_evidence_remain_distinct_from_semantic_pass(
    tmp_path, git_repo, controlled_adapter, adapter_factory, execution_mode
):
    controlled = controlled_adapter()

    def handle(request):
        wire = json.loads(request.content)
        result = controlled.complete(wire)
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": result["content"]}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            },
        )

    adapter, ledger, profile, _, calls = adapter_factory(handle, execution_mode=execution_mode)
    root, _, body = git_repo
    body = copy.deepcopy(body)
    body.pop("project_id")
    body["execution_profile_id"] = pilot.PROFILE
    app = runtime.build_review_app(
        root=tmp_path / "pilot",
        profiles={pilot.PROFILE: profile},
        adapter=adapter,
        allowed_roots=(str(root),),
        api_key="synthetic-local-key",
        mode="live" if execution_mode == "live" else "offline",
    )
    accepted_records = []
    with TestClient(app, headers={"X-API-Key": "synthetic-local-key"}) as client:
        result = pilot.submit_and_observe(
            client, root, body, seconds=10, interval=0.01, on_accept=accepted_records.append
        )
    assert result["status"]["status"] == "completed_degraded"
    assert result["supervision_timeout"] is False
    assert accepted_records[0]["accepted"] == result["accepted"]
    assert result["semantic_verdict"] == "PENDING_EVIDENCE_REVIEW"
    assert len(result["status"]["check_manifest"]) == 2
    assert result["collection_complete"] is True
    assert result["report_json"] and result["report_markdown"]
    assert len(calls) == ledger.summary()["business_model_http_attempts"] == 2
    projections = [
        event for event in result["events"] if event["event_type"] == "request_projected"
    ]
    assert len(projections) == 2
    assert all(event["payload"]["payload"]["messages"] for event in projections)
    assert result["accepted_to_terminal_observed_seconds"] >= 0


def test_pilot_server_uses_shared_factory_and_closes_ledger(tmp_path, monkeypatch):
    import uvicorn

    assembled = []
    observed = {}
    stop = threading.Event()
    stop.set()
    (tmp_path / "case-repo").mkdir()

    def build(**kwargs):
        assembled.append(kwargs)
        return runtime.build_review_app(**kwargs)

    class Listener:
        def bind(self, address):
            assert address == ("127.0.0.1", 0)

        def listen(self, backlog):
            assert backlog == 128

        def getsockname(self):
            return "127.0.0.1", 12345

    class Server:
        def __init__(self, config):
            self.app = config.app

        def run(self, *, sockets):
            assert len(sockets) == 1
            with TestClient(self.app) as client:
                assert client.get("/health").status_code == 200
                worker = self.app.state.contract_reviews.worker
                assert worker.thread.is_alive()
                observed["adapter"] = worker.adapter
                observed["worker"] = worker

    class Connection:
        def __init__(self):
            self.messages = []
            self.closed = False

        def send(self, message):
            self.messages.append(message)

        def close(self):
            self.closed = True

    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "synthetic-pilot-credential")
    monkeypatch.setattr(pilot, "build_review_app", build)
    monkeypatch.setattr(pilot, "socket", SimpleNamespace(socket=Listener))
    monkeypatch.setattr(uvicorn, "Server", Server)
    connection = Connection()

    pilot._serve(str(tmp_path), "synthetic-api-key", stop, connection, guard.DEFAULT_WINDOW)

    assert connection.messages == [{"port": 12345}]
    assert connection.closed is True
    assert len(assembled) == 1
    assert assembled[0]["mode"] == "live"
    assert isinstance(observed["adapter"], guard.GuardedFlashAdapter)
    assert observed["adapter"].execution_mode == "live"
    assert observed["adapter"].trial_ledger._stream.closed is True
    assert not observed["worker"].thread.is_alive()
    assert pilot.trial_account(tmp_path)["business_model_http_attempts"] == 0


def test_journal_export_retains_uncleared_occupancy(tmp_path, adapter_factory):
    adapter, ledger, profile, wire, _ = adapter_factory(lambda _: response(usage=False))
    adapter.complete(wire, profile=profile)
    ledger.close()
    summary = pilot.trial_account(Path(ledger._stream.name).parent)
    # This helper uses the fixed runtime filename, not arbitrary trial test files.
    assert summary["ledger_available"] is False
    source = Path(ledger._stream.name)
    (tmp_path / "trial-ledger.jsonl").write_bytes(source.read_bytes())
    summary = pilot.trial_account(tmp_path)
    assert summary["business_model_http_attempts"] == 1
    assert Decimal(summary["unsettled_cny_reserved"]) > 0
    assert summary["provider_invoice_cost"] is None


def test_failed_child_is_joined_and_cleanup_is_recorded(tmp_path, monkeypatch):
    class FakeProcess:
        pid = 123
        exitcode = 0

        def start(self):
            pass

        def join(self, timeout):
            self.joined = True

        def is_alive(self):
            return False

    class FakeConnection:
        def poll(self, timeout):
            return True

        def recv(self):
            return {"error_code": "SYNTHETIC_START_FAILURE"}

        def close(self):
            pass

    class FakeContext:
        def Pipe(self, duplex):
            return FakeConnection(), FakeConnection()

        def Event(self):
            class Event:
                def set(self):
                    pass

            return Event()

        def Process(self, **kwargs):
            return FakeProcess()

    monkeypatch.setattr(pilot.multiprocessing, "get_context", lambda _: FakeContext())
    with pytest.raises(guard.TrialStopped, match="SYNTHETIC_START_FAILURE"):
        pilot._run_api(tmp_path, tmp_path / "case-repo", {})
    cleanup = json.loads((tmp_path / "cleanup.json").read_text(encoding="utf-8"))
    assert cleanup["local_process_exited"] is True
    assert cleanup["forced_stop"] is False


def test_call_identity_is_preserved_before_polling_can_fail():
    class Client:
        def post(self, path, **kwargs):
            if path.endswith("projects"):
                return httpx.Response(
                    201,
                    json={"id": "project"},
                    request=httpx.Request("POST", "http://local" + path),
                )
            return httpx.Response(
                202,
                json={"review_id": "review", "job_id": "job", "input_revision_id": "input"},
                request=httpx.Request("POST", "http://local" + path),
            )

        def get(self, path):
            raise httpx.ConnectError("controlled local polling failure")

    saved = []
    with pytest.raises(httpx.ConnectError):
        pilot.submit_and_observe(Client(), Path("unused"), {}, on_accept=saved.append)
    assert saved[0]["accepted"]["review_id"] == "review"
    assert saved[0]["submitted_body"]["project_id"] == "project"


def test_accepted_latency_excludes_the_submission_request(tmp_path, monkeypatch):
    clock = {"value": 100.0}

    class Client:
        def post(self, path, **kwargs):
            if path.endswith("projects"):
                body, status = {"id": "project"}, 201
            else:
                clock["value"] = 104.0
                body = {"review_id": "review", "job_id": "job", "input_revision_id": "input"}
                status = 202
            return httpx.Response(
                status, json=body, request=httpx.Request("POST", "http://local" + path)
            )

        def get(self, path):
            clock["value"] = 105.0
            return httpx.Response(
                200,
                json={"status": "completed"},
                request=httpx.Request("GET", "http://local" + path),
            )

    monkeypatch.setattr(pilot.time, "monotonic", lambda: clock["value"])
    monkeypatch.setattr(pilot, "collect_review", lambda *_: {})
    result = pilot.submit_and_observe(Client(), tmp_path, {})
    assert result["accepted_response_monotonic"] == 104
    assert result["submission_to_accepted_response_seconds"] == 4
    assert result["accepted_to_terminal_observed_seconds"] == 1
    assert result["submit_to_terminal_observed_seconds"] == 5


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-11-06T17:59:59+08:00", "2026-11-06T20:00+08:00"),
        ("2026-11-06T18:00+08:00", "2026-11-07T00:00:01+08:00"),
        ("2026-11-06T20:00+08:00", "2026-11-06T20:00+08:00"),
        ("2026-11-06T18:00", "2026-11-06T20:00+08:00"),
        ("2026-11-06T20:00+08:00", "2026-11-07T20:00+08:00"),
    ],
)
def test_parameterized_window_requires_one_offset_aware_off_peak_period(start, end):
    with pytest.raises(ValueError):
        guard.TrialWindow(datetime.fromisoformat(start), datetime.fromisoformat(end))


def test_parameterized_window_is_checked_again_at_transport(adapter_factory, monkeypatch):
    start = datetime.fromisoformat("2026-11-06T18:00+08:00")
    end = datetime.fromisoformat("2026-11-07T00:00+08:00")
    window = guard.TrialWindow(start, end)
    policy = guard.FlashPolicy(window=window)
    adapter, _, profile, wire, calls = adapter_factory(policy=policy, execution_mode="live")
    assert policy.record()["not_before_utc"] == "2026-11-06T10:00:00+00:00"
    assert policy.record()["expires_utc"] == "2026-11-06T16:00:00+00:00"
    monkeypatch.setattr(guard, "utc_now", lambda: start)
    policy.require_first_dispatch()
    adapter.complete(wire, profile=profile)

    instants = iter((start, end))
    monkeypatch.setattr(guard, "utc_now", lambda: next(instants))
    with pytest.raises(ProviderFailure):
        adapter.complete(wire, profile=profile)
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("override", "code"),
    [
        ({"window": None}, "TRIAL_WINDOW_REQUIRED"),
        ({"sprint_ledger": None}, "SPRINT_LEDGER_REQUIRED"),
        ({"sprint_ledger": REPO / "not-a-sprint.sqlite"}, "SPRINT_LEDGER_MUST_BE_OUTSIDE_CHECKOUT"),
    ],
)
def test_live_requires_explicit_window_and_external_ledger(
    tmp_path, monkeypatch, live_preflight, override, code
):
    monkeypatch.setattr(pilot, "_run_api", lambda *a, **k: pytest.fail("API must not start"))
    output = tmp_path / "rejected"
    with pytest.raises(guard.TrialStopped, match=code):
        pilot.run_pilot(
            REPO, output, live=True, trial_id="TR02-F01-COMMON-03", **(live_preflight | override)
        )
    assert not output.exists()


@pytest.mark.parametrize(
    ("condition", "code"),
    [
        ("expired", "TRIAL_OFF_PEAK_WINDOW_REQUIRED"),
        ("missing", "SPRINT_LEDGER_UNAVAILABLE"),
        ("corrupt", "SPRINT_LEDGER_UNAVAILABLE"),
        ("over_limit", "SPRINT_BUDGET_EXHAUSTED"),
        ("duplicate", "SPRINT_TRIAL_ALREADY_RESERVED"),
    ],
)
def test_live_refuses_before_case_creation_and_api(
    tmp_path, monkeypatch, live_preflight, condition, code
):
    trial_id = "TR02-F01-COMMON-03"
    if condition == "expired":
        monkeypatch.setattr(guard, "utc_now", lambda: guard.DEFAULT_WINDOW.expires)
    elif condition in ("missing", "corrupt"):
        live_preflight["sprint_ledger"] = tmp_path / "unusable.sqlite"
        if condition == "corrupt":
            live_preflight["sprint_ledger"].write_bytes(b"broken SQLite")
    elif condition == "over_limit":
        live_preflight["sprint_ledger"] = budget.SprintBudget.initialize(
            tmp_path / "nearly-full.sqlite", opening_cny=Decimal("18.000001")
        ).path
    else:
        assert budget.SprintBudget(live_preflight["sprint_ledger"]).reserve(trial_id, Decimal("2"))

    monkeypatch.setattr(pilot, "prepare_case", lambda *a: pytest.fail("Case must not be created"))
    monkeypatch.setattr(pilot, "_run_api", lambda *a, **k: pytest.fail("API must not start"))
    result = pilot.run_pilot(
        REPO, tmp_path / "blocked", live=True, trial_id=trial_id, **live_preflight
    )
    assert result["status"] == "BLOCKED_BEFORE_DISPATCH"
    assert result["reason"] == code
    assert result["trial_consumed"] is False
    assert result["business_model_http_attempts"] == 0


@pytest.mark.parametrize("outcome", ["known", "unknown", "interrupted", "forced", "corrupt"])
def test_pilot_budget_reservation_precedes_mock_http_and_retains_uncertainty(
    tmp_path, monkeypatch, live_preflight, outcome
):
    path = live_preflight["sprint_ledger"]
    trial_id = "TR02-F01-COMMON-03"
    calls = []

    def run_controlled_api(root, case_root, body, *, trial_id, window):
        assert trial_id == "TR02-F01-COMMON-03"
        assert case_root.is_dir()
        policy = guard.FlashPolicy(window=window)
        journal = root / "trial-ledger.jsonl"
        ledger = guard.TrialLedger(policy, journal)

        def receive(request):
            assert budget.SprintBudget(path).occupied() == Decimal("2")
            calls.append(request)
            return response(usage=outcome != "unknown")

        adapter = guard.GuardedFlashAdapter(
            OpenAICompatibleConfig(guard.PROVIDER_BASE, "synthetic-only", guard.REQUEST_MODEL, 5),
            ledger,
            transport=httpx.MockTransport(receive),
        )
        adapter.complete(
            {
                "model": guard.REQUEST_MODEL,
                "temperature": 0.0,
                "max_tokens": 8000,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": "Return JSON."}],
            },
            profile=pilot.make_profile(adapter),
        )
        ledger.close()
        if outcome == "interrupted":
            raise guard.TrialStopped("SYNTHETIC_INTERRUPTION")
        if outcome == "corrupt":
            with journal.open("a", encoding="utf-8") as stream:
                stream.write("truncated")
        pilot._save(
            root / "cleanup.json",
            {"local_process_exited": True, "forced_stop": outcome == "forced", "exit_code": 0},
        )
        return {"accepted": {"review_id": "r", "job_id": "j", "input_revision_id": "i"}}

    monkeypatch.setattr(pilot, "_run_api", run_controlled_api)
    result = pilot.run_pilot(REPO, tmp_path / "run", live=True, trial_id=trial_id, **live_preflight)
    assert len(calls) == result["business_model_http_attempts"] == 1
    assert result["sprint_reservation_status"] == ("settled" if outcome == "known" else "reserved")
    assert budget.SprintBudget(path).occupied() == Decimal(
        "0.000019" if outcome == "known" else "2"
    )
