"""Checkout-local S4 combination story with actual fixed local CPU embedding."""

import argparse
import json
import sys
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "planning"))
    from test_s2 import app_client, fixed_git
    from test_s4_integration import run_composed_story

    def blocked(*args, **kwargs):
        raise AssertionError("Remote HTTP forbidden in S4 engineering story")

    httpx.HTTPTransport.handle_request = blocked
    httpx.AsyncHTTPTransport.handle_async_request = blocked
    fixture = output / "source"
    fixture.mkdir()
    git = fixed_git.__wrapped__(fixture)
    result = run_composed_story(app_client.__wrapped__(output, git), git, output, args.model)
    result["boundaries"] = {
        "task_and_reviewer": "controlled substitutes",
        "embedding": "actual fixed local CPU",
        "business_semantics": "NOT_RUN",
        "ROI": "NOT_RUN",
        "remote_provider_calls": 0,
    }
    (output / "story.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "planning_id": result["planning_id"],
                "output": str(output),
                "snapshots": list(result["snapshots"]),
            }
        )
    )


if __name__ == "__main__":
    main()
