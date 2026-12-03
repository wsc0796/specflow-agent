"""Same-job F01 evidence from the pilot budget gate through offline batch scoring."""

import importlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from specflow.contract_review.common import digest
from specflow.llm.providers.config import OpenAICompatibleConfig

REPO = Path(__file__).resolve().parents[2]
SUBJECT = ("review_id", "job_id", "input_revision_id")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def reservation(path, trial_id):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        return connection.execute(
            "SELECT reserved, settled FROM trials WHERE trial_id = ?", (trial_id,)
        ).fetchone()


@pytest.fixture
def pilot_entry(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts" / "contract_review"))
    guard = importlib.import_module("f01_trial_guard")
    pilot = importlib.import_module("run_f01_pilot")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", guard.LAUNCHER_BASE)
    monkeypatch.setenv("ANTHROPIC_MODEL", guard.REQUEST_MODEL)
    monkeypatch.setattr(guard, "utc_now", lambda: datetime(2026, 11, 1, 10, 30, tzinfo=UTC))
    ledger_path = tmp_path / "sprint.sqlite"

    def run(trial_id, directory):
        return pilot.run_pilot(
            REPO,
            directory,
            live=True,
            trial_id=trial_id,
            window=guard.DEFAULT_WINDOW,
            sprint_ledger=ledger_path,
        )

    return pilot, guard, ledger_path, run


@pytest.mark.parametrize(
    ("usage_known", "trial_id"),
    [(True, "TR02-F01-COMMON-91"), (False, "TR02-F01-COMMON-92")],
    ids=["known-usage", "unknown-usage"],
)
def test_pilot_job_reaches_report_and_summary(
    tmp_path, monkeypatch, capsys, pilot_entry, usage_known, trial_id
):
    pilot, guard, path, run = pilot_entry
    demo = importlib.import_module("demo_offline_review")
    scorer = importlib.import_module("score_review")
    summarizer = importlib.import_module("summarize_eval_batch")
    ledger = pilot.SprintBudget.initialize(path, opening_cny=Decimal("0"))
    observed_requests = []

    def run_in_process(root, case_root, body, *, trial_id, window):
        def receive(request):
            wire = json.loads(request.content)
            occupied = reservation(path, trial_id)
            observed_requests.append({"wire_hash": digest(wire), "reservation_microyuan": occupied})
            content = demo.OfflineDemoAdapter().complete(wire)["content"]
            reply = {"model": guard.REQUEST_MODEL, "choices": [{"message": {"content": content}}]}
            # The report can still complete if the last response lacks billing metadata.
            if usage_known or len(observed_requests) == 1:
                reply["usage"] = {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}
            return httpx.Response(200, json=reply)

        journal = guard.TrialLedger(guard.FlashPolicy(window=window), root / "trial-ledger.jsonl")
        transport = httpx.MockTransport(receive)
        try:
            adapter = guard.GuardedFlashAdapter(
                OpenAICompatibleConfig(
                    guard.PROVIDER_BASE, "synthetic-provider", guard.REQUEST_MODEL, 5
                ),
                journal,
                transport=transport,
            )
            app = pilot.build_review_app(
                root=root,
                profiles={pilot.PROFILE: pilot.make_profile(adapter)},
                adapter=adapter,
                allowed_roots=(str(case_root),),
                api_key="synthetic-local-api",
                mode="live",
            )
            with TestClient(app, headers={"X-API-Key": "synthetic-local-api"}) as client:
                worker = app.state.contract_reviews.worker
                assert worker.thread.is_alive()
                evidence = pilot.submit_and_observe(
                    client,
                    case_root,
                    body,
                    trial_id=trial_id,
                    seconds=15,
                    interval=0.01,
                    on_accept=lambda value: pilot._save(root / "accepted.json", value),
                )
                pilot._save(root / "review-evidence.json", evidence)
        finally:
            transport.close()
            journal.close()

        assert not worker.thread.is_alive()
        assert journal._stream.closed
        # Supply the subprocess-equivalent cleanup fields only after TestClient shutdown.
        pilot._save(
            root / "cleanup.json",
            {
                "boundary": "in_process_testclient",
                "worker_stopped": True,
                "journal_closed": True,
                "local_process_exited": True,
                "forced_stop": False,
                "exit_code": 0,
            },
        )
        return evidence

    monkeypatch.setattr(pilot, "_run_api", run_in_process)
    output = tmp_path / "pilot"
    record = run(trial_id, output)
    assert record["status"] == "OBSERVED", record
    assert (record["case_id"], record["trial_id"]) == ("CR02-F01", trial_id)
    evidence_path = output / "review-evidence.json"
    evidence = read_json(evidence_path)
    subject = {key: evidence["accepted"][key] for key in SUBJECT}
    assert all(subject.values())
    assert {key: record[key] for key in SUBJECT} == subject
    assert evidence["collection_complete"] and not evidence["supervision_timeout"]
    assert evidence["status"]["status"] == "completed_degraded"
    report = evidence["report_json"]
    assert {key: report[key] for key in SUBJECT} == subject
    assert report["payload"]["findings"]
    assert all(
        finding["judgment_status"] == "insufficient_evidence"
        and finding["execution_verification"] == "NOT_RUN"
        for finding in report["payload"]["findings"]
    )
    assert demo.DEMO_MESSAGE in evidence["report_markdown"]
    (output / "report.md").write_text(evidence["report_markdown"], encoding="utf-8")

    assert record["business_model_http_attempts"] == len(observed_requests) == 2
    projections = [
        event for event in evidence["events"] if event["event_type"] == "request_projected"
    ]
    assert [event["payload"]["role"] for event in projections] == ["analysis", "review"]
    journal_events = [
        json.loads(line)
        for line in (output / "trial-ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    reserved = [
        event for event in journal_events if event["event"] == "reserved_before_adapter_http"
    ]
    entered = [event for event in journal_events if event["event"] == "http_transport_entered"]
    for request, projection, reserve, entry in zip(
        observed_requests, projections, reserved, entered, strict=True
    ):
        assert request["reservation_microyuan"] == (2_000_000, None)
        assert {key: projection[key] for key in SUBJECT} == subject
        assert (
            request["wire_hash"] == projection["payload"]["projection_hash"] == reserve["wire_hash"]
        )
        assert reserve["trial_call_id"] == entry["trial_call_id"]
        request.update(
            event_id=projection["event_id"],
            call_id=projection["call_id"],
            trial_call_id=entry["trial_call_id"],
        )
    pilot._save(
        output / "dispatch-observations.json",
        {
            "trial_id": trial_id,
            "subject": subject,
            "transport": "httpx.MockTransport",
            "real_provider_http_attempts": 0,
            "requests": observed_requests,
        },
    )

    expected = (2_000_000, 38 if usage_known else None)
    assert record["sprint_reservation_status"] == ("settled" if usage_known else "reserved")
    assert record["ledger_close_verified"] is usage_known
    assert Decimal(record["cost_cny_upper_accounted"]) == Decimal(
        "0.000038" if usage_known else "0.000019"
    )
    assert Decimal(record["unsettled_cny_reserved"]) == Decimal("0" if usage_known else "1.080576")
    assert reservation(path, trial_id) == expected
    assert ledger.occupied() == Decimal("0.000038" if usage_known else "2")

    repeated = run(trial_id, tmp_path / "duplicate")
    assert repeated["status"] == "BLOCKED_BEFORE_DISPATCH"
    assert repeated["reason"] == "SPRINT_TRIAL_ALREADY_RESERVED"
    assert repeated["business_model_http_attempts"] == 0
    assert len(observed_requests) == 2
    assert reservation(path, trial_id) == expected

    assertions = output / "synthetic-assertions.json"
    pilot._save(
        assertions,
        {
            "case_id": "CR02-F01",
            "authorship": "synthetic",
            "assertions": [
                {
                    "id": "implementation-out-of-scope",
                    "kind": "no_work_item_on",
                    "source_path": "src/api.py",
                },
                {
                    "id": "doc-body-delivered",
                    "kind": "sources_delivered",
                    "source_paths": ["docs/api.md"],
                },
            ],
        },
    )
    capsys.readouterr()
    assert scorer.main(["--evidence", str(evidence_path), "--assertions", str(assertions)]) == 0
    score = json.loads(capsys.readouterr().out)
    assert score["subject"] == subject
    assert score["protocol"]["verdict"] == "PASS"
    assert score["protocol"]["report_revision_id"] == report["report_revision_id"]
    assert [(item["verdict"], item["reason"]) for item in score["structure"]["results"]] == [
        ("PASS", "FORBIDDEN_PATH_ABSENT"),
        ("FAIL", "REQUIRED_BODY_NOT_DELIVERED"),
    ]
    assert score["semantic"] == {"verdict": "NOT_RUN", "reason": "MANUAL_JUDGMENT_MISSING"}
    score_path = output / "score.json"
    pilot._save(score_path, score)

    summary_dir = output / "batch"
    assert summarizer.main(["--score", str(score_path), "--output", str(summary_dir)]) == 0
    summary = read_json(summary_dir / "summary.json")
    assert summary["job_count"] == 1
    assert summary["jobs"][0]["subject"] == subject
    assert summary["jobs"][0]["assertion_authorship"] == "synthetic"
    assert summary["protocol"] == {"PASS": 1, "FAIL": 0, "NOT_RUN": 0}
    assert summary["jobs"][0]["structure"] == {"PASS": 1, "FAIL": 1, "NOT_RUN": 0}
    assert summary["semantic"] == {"PASS": 0, "FAIL": 0, "NOT_RUN": 1}
    assert subject["job_id"] in (summary_dir / "summary.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("opening", "expired", "trial_id", "reason"),
    [
        ("18.000001", False, "TR02-F01-COMMON-93", "SPRINT_BUDGET_EXHAUSTED"),
        ("18", True, "TR02-F01-COMMON-94", "TRIAL_OFF_PEAK_WINDOW_REQUIRED"),
    ],
    ids=["over-limit", "expired-window"],
)
def test_pilot_rejects_before_provider_dispatch(
    tmp_path, monkeypatch, pilot_entry, opening, expired, trial_id, reason
):
    pilot, guard, path, run = pilot_entry
    ledger = pilot.SprintBudget.initialize(path, opening_cny=Decimal(opening))
    if expired:
        monkeypatch.setattr(guard, "utc_now", lambda: guard.DEFAULT_WINDOW.expires)

    def unexpected_api(*args, **kwargs):
        pytest.fail("Rejected trial must not start the API")

    monkeypatch.setattr(pilot, "_run_api", unexpected_api)
    output = tmp_path / "blocked"
    result = run(trial_id, output)
    assert result["status"] == "BLOCKED_BEFORE_DISPATCH"
    assert result["reason"] == reason
    assert result["trial_consumed"] is False
    assert result["business_model_http_attempts"] == 0
    assert reservation(path, trial_id) is None
    assert ledger.occupied() == Decimal(opening)
    assert not (output / "case-repo").exists()
