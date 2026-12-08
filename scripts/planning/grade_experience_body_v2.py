"""Grade one external case: ALLOW=0, REJECT=1, UNKNOWN/invalid input=2.

Reads current task/source facts, never the case's oracle or identity fields.
"""

import argparse
import json
from pathlib import Path

from specflow.evaluation.experience_body_v2 import Clarification, assess_body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-file", type=Path, required=True)
    parser.add_argument("--source-file", type=Path, required=True)
    args = parser.parse_args()
    try:
        case = json.loads(args.case_file.read_text(encoding="utf-8-sig"))
        facts = json.loads(args.source_file.read_text(encoding="utf-8-sig"))
        result = assess_body(
            case["envelope"],
            request=case["request"],
            requirement_version=case["requirement_version"],
            old_suggestion=case["old_suggestion_context"],
            current_source=facts["current_source"],
            source_matches=case["source_matches"],
            clarifications=tuple(Clarification(**item) for item in case.get("clarifications", [])),
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"verdict": "UNKNOWN", "input_error": str(error)}, ensure_ascii=True))
        return 2
    print(json.dumps(result.as_dict(), ensure_ascii=True))
    return {"ALLOW": 0, "REJECT": 1, "UNKNOWN": 2}[result.verdict]


if __name__ == "__main__":
    raise SystemExit(main())
