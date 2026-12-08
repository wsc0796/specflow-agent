"""Offline contract tests for batch aggregation of draft review scores."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "contract_review"


@pytest.fixture
def summarize(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from summarize_eval_batch import summarize_scores

    return summarize_scores


@pytest.fixture
def scores():
    return [
        {
            "schema_version": "cr02-draft-score.v1",
            "case_id": "synthetic-complete",
            "case_id_source": "archive",
            "assertion_authorship": "synthetic",
            "subject": {
                "review_id": "review_1",
                "job_id": "job_1",
                "input_revision_id": "input_1",
            },
            "protocol": {
                "verdict": "PASS",
                "reason": "REPORT_PRESENT",
                "report_revision_id": "report_1",
            },
            "structure": {
                "results": [
                    {
                        "id": "finding-present",
                        "kind": "finding_exists",
                        "verdict": "PASS",
                        "reason": "FINDING_MATCHED",
                    },
                    {
                        "id": "finding-absent",
                        "kind": "finding_exists",
                        "verdict": "FAIL",
                        "reason": "FINDING_ABSENT",
                    },
                    {
                        "id": "no-work",
                        "kind": "no_work_item_on",
                        "verdict": "PASS",
                        "reason": "FORBIDDEN_PATH_ABSENT",
                    },
                    {
                        "id": "sources",
                        "kind": "sources_delivered",
                        "verdict": "PASS",
                        "reason": "REQUIRED_BODIES_DELIVERED",
                    },
                ],
            },
            "semantic": {
                "verdict": "PASS",
                "source": "supplied_manual",
                "report_revision_id": "report_1",
                "reviewer": "synthetic-reviewer",
                "criteria_version": "draft-v1",
                "reason": "Synthetic manual judgment",
            },
        },
        {
            "schema_version": "cr02-draft-score.v1",
            "case_id": "synthetic-failed",
            "case_id_source": "caller_assertion_pack",
            "assertion_authorship": "assistant_draft",
            "subject": {
                "review_id": "review_2",
                "job_id": "job_2",
                "input_revision_id": "input_2",
            },
            "protocol": {
                "verdict": "FAIL",
                "reason": "JOB_FAILED",
                "error_code": "ACTION_PROTOCOL_ERROR",
            },
            "structure": {
                "results": [
                    {
                        "id": "finding-present",
                        "kind": "finding_exists",
                        "verdict": "NOT_RUN",
                        "reason": "FINDINGS_OR_TARGET_MAPPING_UNAVAILABLE",
                    },
                    {
                        "id": "no-work",
                        "kind": "no_work_item_on",
                        "verdict": "NOT_RUN",
                        "reason": "WORK_ITEMS_UNAVAILABLE",
                    },
                    {
                        "id": "sources",
                        "kind": "sources_delivered",
                        "verdict": "NOT_RUN",
                        "reason": "MODEL_DELIVERY_UNVERIFIED",
                    },
                ],
            },
            "semantic": {"verdict": "NOT_RUN", "reason": "MANUAL_JUDGMENT_MISSING"},
        },
    ]


def test_batch_counts_layers_separately_and_preserves_job_provenance(summarize, scores):
    summary = summarize(scores)

    assert summary["schema_version"] == "cr02-draft-batch-summary.v1"
    assert summary["job_count"] == 2
    assert summary["protocol"] == {"PASS": 1, "FAIL": 1, "NOT_RUN": 0}
    assert summary["protocol_error_codes"] == {"ACTION_PROTOCOL_ERROR": 1}
    assert summary["structure"] == {
        "finding_exists": {"PASS": 1, "FAIL": 1, "NOT_RUN": 1},
        "no_work_item_on": {"PASS": 1, "FAIL": 0, "NOT_RUN": 1},
        "sources_delivered": {"PASS": 1, "FAIL": 0, "NOT_RUN": 1},
    }
    assert summary["semantic"] == {"PASS": 1, "FAIL": 0, "NOT_RUN": 1}
    jobs = {job["subject"]["job_id"]: job for job in summary["jobs"]}
    for score in scores:
        job = jobs[score["subject"]["job_id"]]
        for field in ("case_id", "case_id_source", "assertion_authorship", "subject"):
            assert job[field] == score[field]
    assert jobs["job_1"]["protocol"] == {"verdict": "PASS"}
    assert jobs["job_1"]["structure"] == {"PASS": 3, "FAIL": 1, "NOT_RUN": 0}
    assert jobs["job_1"]["semantic"] == "PASS"
    assert jobs["job_1"]["semantic_basis"] == {
        "source": "supplied_manual",
        "report_revision_id": "report_1",
        "reviewer": "synthetic-reviewer",
        "criteria_version": "draft-v1",
        "reason": "Synthetic manual judgment",
    }
    assert jobs["job_2"]["protocol"] == {"verdict": "FAIL", "error_code": "ACTION_PROTOCOL_ERROR"}
    assert jobs["job_2"]["structure"] == {"PASS": 0, "FAIL": 0, "NOT_RUN": 3}
    assert jobs["job_2"]["semantic"] == "NOT_RUN"


def test_duplicate_job_id_is_rejected_even_with_a_different_review_and_input(summarize, scores):
    scores[1]["subject"]["job_id"] = scores[0]["subject"]["job_id"]

    with pytest.raises(ValueError, match="DUPLICATE_JOB_ID"):
        summarize(scores)


@pytest.mark.parametrize(
    ("field_path", "invalid_value"),
    [
        (("schema_version",), "unrecognized.v1"),
        (("case_id",), "../synthetic"),
        (("case_id_source",), "unverified"),
        (("assertion_authorship",), "user_reviewed"),
        (("subject",), {"job_id": "job_1"}),
        (("subject", "review_id"), "review.1"),
        (("subject", "job_id"), None),
        (("subject", "input_revision_id"), ""),
        (("protocol", "verdict"), "SKIPPED"),
        (("protocol",), {"verdict": "FAIL", "reason": "JOB_FAILED"}),
        (("structure", "results"), []),
        (("structure", "results", 1, "id"), "finding-present"),
        (("structure", "results", 0, "id"), "finding present"),
        (("structure", "results", 0, "kind"), "unknown"),
        (("structure", "results", 0, "verdict"), "SKIPPED"),
        (("semantic", "verdict"), "SKIPPED"),
        (("protocol",), {"verdict": "PASS"}),
        (("protocol",), {"verdict": "NOT_RUN"}),
        (("semantic",), {"verdict": "PASS"}),
        (("semantic", "report_revision_id"), "different_report"),
        (("semantic", "criteria_version"), None),
        (("semantic", "reviewer"), " "),
    ],
)
def test_invalid_score_is_rejected(summarize, scores, field_path, invalid_value):
    field = scores[0]
    for key in field_path[:-1]:
        field = field[key]
    field[field_path[-1]] = invalid_value

    with pytest.raises(ValueError):
        summarize(scores)


def test_cli_writes_both_summaries_and_refuses_overwrite(tmp_path, summarize, scores):
    first_score = tmp_path / "first.json"
    second_score = tmp_path / "second.json"
    for path, score in zip((first_score, second_score), scores, strict=True):
        path.write_text(json.dumps(score), encoding="utf-8")
    output = tmp_path / "batch"
    command = [
        sys.executable,
        str(SCRIPTS / "summarize_eval_batch.py"),
        "--output",
        str(output),
        "--score",
        str(first_score),
    ]

    created = subprocess.run(
        [*command, "--score", str(second_score)],
        cwd=tmp_path,
        capture_output=True,
        timeout=20,
        check=False,
    )

    assert created.returncode == 0, created.stderr
    json_summary = output / "summary.json"
    markdown_summary = output / "summary.md"
    assert json.loads(json_summary.read_text(encoding="utf-8")) == summarize(scores)
    markdown = markdown_summary.read_text(encoding="utf-8")
    for expected in ("NOT_RUN", "ACTION_PROTOCOL_ERROR", "synthetic-complete", "synthetic-failed"):
        assert expected in markdown
    previous_json = json_summary.read_bytes()
    previous_markdown = markdown_summary.read_bytes()

    rejected = subprocess.run(
        command,
        cwd=tmp_path,
        capture_output=True,
        timeout=20,
        check=False,
    )

    assert rejected.returncode != 0
    assert json_summary.read_bytes() == previous_json
    assert markdown_summary.read_bytes() == previous_markdown


def test_cli_invalid_input_leaves_no_output_directory(tmp_path):
    invalid_score = tmp_path / "invalid.json"
    invalid_score.write_text('{"schema_version": "cr02-draft-score.v1"}', encoding="utf-8")
    output = tmp_path / "batch"

    rejected = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "summarize_eval_batch.py"),
            "--score",
            str(invalid_score),
            "--output",
            str(output),
        ],
        cwd=tmp_path,
        capture_output=True,
        timeout=20,
        check=False,
    )

    assert rejected.returncode != 0
    assert not output.exists()
