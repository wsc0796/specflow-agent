"""Prepare identity-bound planning evidence and P0 rubric; never self-score business semantics."""

import argparse
from pathlib import Path

from specflow.planning.scoring import score_archive
from specflow.planning.trial_archive import write_json

P0 = Path("C:/Users/50469/Documents/Codex/2026-11-08/specflow-p0-paperless/review-v0.2")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-manifest", type=Path, default=P0 / "case-manifest.json")
    parser.add_argument("--template", type=Path, default=P0 / "scoring-template.json")
    parser.add_argument("--review-packet", type=Path, default=P0 / "P0_REVIEW_PACKET_v0.2.md")
    parser.add_argument("--plan-id")
    parser.add_argument("--input-id")
    parser.add_argument("--plan-hash")
    args = parser.parse_args()
    result = score_archive(
        args.archive,
        case_manifest=args.case_manifest,
        template=args.template,
        review_packet=args.review_packet,
        expected_plan_id=args.plan_id,
        expected_input_id=args.input_id,
        expected_plan_hash=args.plan_hash,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, result)
    print(result["structural_verdict"] + "; business=PENDING; human=NOT_RUN")


if __name__ == "__main__":
    main()
