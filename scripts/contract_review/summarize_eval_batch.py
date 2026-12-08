"""Summarize existing CR02 draft scores without running a review."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from diagnose_review import DiagnosisError, parse, read_bytes
from review_evidence import identifier
from score_review import AUTHORSHIP, KINDS, SUBJECT

VERDICTS = ("PASS", "FAIL", "NOT_RUN")
SCORE_SCHEMA = "cr02-draft-score.v1"
SUMMARY_SCHEMA = "cr02-draft-batch-summary.v1"


def _counts():
    return dict.fromkeys(VERDICTS, 0)


def _verdict(value):
    if value not in VERDICTS:
        raise ValueError("INVALID_SCORE_VERDICT")
    return value


def _read_score(score):
    try:
        if (
            score["schema_version"] != SCORE_SCHEMA
            or score["assertion_authorship"] not in AUTHORSHIP
            or score["case_id_source"] not in ("archive", "caller_assertion_pack")
        ):
            raise ValueError("INVALID_DRAFT_SCORE")
        subject = {field: identifier(score["subject"][field]) for field in SUBJECT}
        protocol_record = score["protocol"]
        protocol = {"verdict": _verdict(protocol_record["verdict"])}
        report_id = None
        if protocol["verdict"] == "PASS":
            report_id = identifier(protocol_record["report_revision_id"])
        elif protocol["verdict"] == "FAIL":
            protocol["error_code"] = identifier(protocol_record["error_code"])
        results = score["structure"]["results"]
        if not isinstance(results, list) or not results:
            raise ValueError("INVALID_STRUCTURAL_RESULTS")
        seen = set()
        structure = []
        for result in results:
            key = identifier(result["id"])
            kind = result["kind"]
            if key in seen or kind not in KINDS:
                raise ValueError("INVALID_STRUCTURAL_RESULTS")
            seen.add(key)
            structure.append((kind, _verdict(result["verdict"])))
        job = {
            "case_id": identifier(score["case_id"]),
            "case_id_source": score["case_id_source"],
            "assertion_authorship": score["assertion_authorship"],
            "subject": subject,
            "protocol": protocol,
            "structure": _counts(),
            "semantic": _verdict(score["semantic"]["verdict"]),
        }
        if job["semantic"] != "NOT_RUN":
            manual = score["semantic"]
            fields = ("reviewer", "criteria_version", "reason")
            if (
                report_id is None
                or manual.get("source") != "supplied_manual"
                or manual.get("report_revision_id") != report_id
                or any(
                    not isinstance(manual.get(field), str) or not manual[field].strip()
                    for field in fields
                )
            ):
                raise ValueError("INVALID_MANUAL_JUDGMENT")
            job["semantic_basis"] = {
                "source": "supplied_manual",
                "report_revision_id": report_id,
                **{field: manual[field] for field in fields},
            }
    except (KeyError, TypeError):
        raise ValueError("INVALID_DRAFT_SCORE") from None
    return job, structure


def summarize_scores(scores: list[dict]) -> dict:
    if not scores:
        raise ValueError("NO_SCORES")
    jobs, job_ids = [], set()
    protocol, semantic = _counts(), _counts()
    structure = {kind: _counts() for kind in KINDS}
    errors = Counter()
    for score in scores:
        job, decisions = _read_score(score)
        job_id = job["subject"]["job_id"]
        if job_id in job_ids:
            raise ValueError("DUPLICATE_JOB_ID")
        job_ids.add(job_id)
        protocol[job["protocol"]["verdict"]] += 1
        if "error_code" in job["protocol"]:
            errors[job["protocol"]["error_code"]] += 1
        for kind, verdict in decisions:
            structure[kind][verdict] += 1
            job["structure"][verdict] += 1
        semantic[job["semantic"]] += 1
        jobs.append(job)

    return {
        "schema_version": SUMMARY_SCHEMA,
        "job_count": len(jobs),
        "protocol": protocol,
        "protocol_error_codes": dict(sorted(errors.items())),
        "structure": structure,
        "semantic": semantic,
        "jobs": jobs,
    }


def _markdown(summary):
    rows = [
        "# CR02 离线批次汇总",
        "",
        f"纳入 {summary['job_count']} 个不同 job，断言来源为合成或助手草案。",
        "",
        "| 判分项 | PASS | FAIL | NOT_RUN |",
        "|---|---:|---:|---:|",
    ]
    dimensions = [
        ("协议", summary["protocol"]),
        *summary["structure"].items(),
        ("语义", summary["semantic"]),
    ]
    for name, counts in dimensions:
        values = " | ".join(str(counts[verdict]) for verdict in VERDICTS)
        rows.append(f"| {name} | {values} |")
    if summary["protocol_error_codes"]:
        rows.extend(("", "| 协议错误码 | 数量 |", "|---|---:|"))
        rows.extend(
            f"| {code} | {count} |" for code, count in summary["protocol_error_codes"].items()
        )
    rows.extend(
        (
            "",
            "| 用例 | 用例身份来源 | Job | 断言来源 | 协议 | 结构 PASS/FAIL/NOT_RUN | 语义 |",
            "|---|---|---|---|---|---|---|",
        )
    )
    for job in summary["jobs"]:
        counts = "/".join(str(job["structure"][verdict]) for verdict in VERDICTS)
        rows.append(
            f"| {job['case_id']} | {job['case_id_source']} | {job['subject']['job_id']} | "
            f"{job['assertion_authorship']} | {job['protocol']['verdict']} | {counts} | "
            f"{job['semantic']} |"
        )
    return "\n".join(rows) + "\n"


def _export(summary, output):
    output = output.resolve()
    if output.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("OUTPUT_MUST_BE_OUTSIDE_CHECKOUT")
    if output.exists():
        raise ValueError("OUTPUT_ALREADY_EXISTS")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".cr02-summary-", dir=output.parent) as staging:
        root = Path(staging)
        (root / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (root / "summary.md").write_text(_markdown(summary), encoding="utf-8")
        root.rename(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--score", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        scores = [parse(read_bytes(path, 2 * 1024**2)) for path in args.score]
        summary = summarize_scores(scores)
        _export(summary, args.output)
    except DiagnosisError as error:
        print(json.dumps({"error": error.code}))
        return error.exit_code
    except (OSError, ValueError) as error:
        code = "SUMMARY_OUTPUT_ERROR" if isinstance(error, OSError) else str(error)
        print(json.dumps({"error": code}))
        return 3
    print(json.dumps({"job_count": summary["job_count"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
