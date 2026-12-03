"""Checkout-local S2 engineering story using the controlled test driver and fixed Git fixture."""

import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "planning"))
    from test_s2 import Adapter, answer, app_client, command, create, fixed_git, get, wait

    from specflow.planning.plans import markdown

    def save(name, value):
        (output / name).write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    fixture_root = output / "source"
    fixture_root.mkdir()
    git = fixed_git.__wrapped__(fixture_root)
    save(
        "manifest.json",
        {
            "scope": "S2 engineering fixture; not a Paperless business trial",
            "commit_sha": git[1],
            "repository": str(git[0]),
            "controlled_model": True,
            "real_provider": "NOT_RUN",
            "business_semantics": "NOT_RUN",
            "ROI": "NOT_RUN",
        },
    )
    adapter = Adapter()
    with app_client.__wrapped__(output, git)(adapter) as (client, app):
        accepted, original_input = create(client, git)
        key = accepted["planning_id"]
        save("input.json", original_input)
        save("accepted.json", accepted)

        def snapshot(name):
            status = get(client, key)
            plan = client.get(f"/api/v1/planning-requests/{key}/plan")
            save(
                name + ".json",
                {
                    "status": status,
                    "questions": client.get(f"/api/v1/planning-requests/{key}/questions").json(),
                    "plan_status_code": plan.status_code,
                    "plan": plan.json(),
                    "history": client.get(f"/api/v1/planning-requests/{key}/plans").json(),
                },
            )
            return status

        wait(client, key)
        snapshot("01-initial-partial-waiting")
        result = answer(client, key, "policy")
        result.raise_for_status()
        save("02-partial-answer-accepted.json", result.json())
        wait(client, key)
        snapshot("02-partial-answer-waiting")
        result = answer(client, key, "exception")
        result.raise_for_status()
        save("03-last-answer-accepted.json", result.json())
        wait(client, key, ("delivered",))
        previous = snapshot("03-complete")
        revision = {
            "expected_input_id": previous["input_id"],
            "expected_control_version": previous["control_version"],
            "request": "取消第二项，其他要求整体复核。",
            "reason": "同固定SHA的需求范围变化。",
        }
        save("04-revision-input.json", revision)
        result = command(client, key, "revisions", revision, "story-revision")
        result.raise_for_status()
        save("04-revision-accepted.json", result.json())
        wait(client, key, ("delivered",))
        final = snapshot("04-revised-complete")
        events, cursor = [], 0
        while True:
            response = client.get(
                f"/api/v1/planning-requests/{key}/events?after={cursor}&limit=100"
            )
            response.raise_for_status()
            page = response.json()
            events.extend(page["items"])
            if page["next_cursor"] is None:
                break
            cursor = page["next_cursor"]
        save("events.json", events)
        save("model-projections.json", adapter.requests)
        plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
        (output / "plan.md").write_text(markdown(plan), encoding="utf-8")
        with app.state.contract_reviews.store.read() as conn:
            for table in (
                "contract_review_inputs",
                "contract_review_jobs",
                "contract_review_calls",
                "planning_acceptances",
                "planning_checkpoints",
                "planning_questions",
                "planning_answers",
                "planning_candidates",
                "planning_reviews",
                "planning_plans",
            ):
                save(
                    table + ".json",
                    [
                        dict(row)
                        for row in conn.exec_driver_sql("SELECT * FROM " + table).mappings()
                    ],
                )
        save(
            "result.json",
            {
                "phase": final["phase"],
                "input_id": final["input_id"],
                "plan_id": final["current_plan_id"],
                "events": len(events),
                "model_calls": final["budget"]["model_calls"],
                "tool_actions": final["budget"]["tool_actions"],
                "business_semantics": "NOT_RUN",
            },
        )
        print(json.dumps({"phase": final["phase"], "output": str(output), "events": len(events)}))


if __name__ == "__main__":
    main()
