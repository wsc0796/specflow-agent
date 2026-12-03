"""All slow branches share the app gate while unchanged/record-only branches remain light."""

import copy

from test_impact_discovery import REVIEW, URL, adoption, discover, post, terminal
from test_impact_discovery import impact_app as impact_app

from specflow.planning.service import PlanningService


def test_real_mixed_app_routes_select_preparation_capacity_correctly(
    impact_app, git_repo, monkeypatch
):
    with impact_app() as (client, service, body, adapter, original):
        gate = client.app.state.preparations
        run = gate.run
        calls = []

        async def record(operation):
            calls.append((type(operation.func.__self__).__name__, operation.func.__name__))
            return await run(operation)

        monkeypatch.setattr(gate, "run", record)
        discovery_id, state = discover(client, body)
        assert calls == [("ImpactService", "create")]
        exclusions = {
            "catalog_hash": state["catalog"]["catalog_hash"],
            "dispositions": [
                {
                    "candidate_id": item["candidate_id"],
                    "disposition": "exclude",
                    "reason": "仅记录本次排除。",
                }
                for item in state["catalog"]["candidates"]
            ],
        }
        assert (
            post(client, f"{URL}/{discovery_id}/adoptions", exclusions, "record-only").status_code
            == 201
        )
        assert len(calls) == 1
        selected = adoption(state, original)
        accepted = post(client, f"{URL}/{discovery_id}/adoptions", selected, "adopt-create")
        assert accepted.status_code == 202, accepted.text
        terminal(client, f"{REVIEW}/{accepted.json()['review_id']}")
        assert calls[-1] == ("ImpactService", "adopt") and len(calls) == 2
        created = post(client, REVIEW, original, "review")
        assert created.status_code == 202, created.text
        key = created.json()["review_id"]
        value = terminal(client, f"{REVIEW}/{key}")
        assert calls[-1] == ("ReviewService", "create") and len(calls) == 3
        unchanged = {
            "expected_version": value["version"],
            "base_input_revision_id": created.json()["input_revision_id"],
            "change_reason": "只改需求，不重新准备来源。",
            "request": "新的离线说明要求。",
        }
        revised = post(client, f"{REVIEW}/{key}/revisions", unchanged, "light-revision")
        assert revised.status_code == 202, revised.text
        value = terminal(client, f"{REVIEW}/{key}")
        assert len(calls) == 3
        _, git, _ = git_repo
        git("commit", "--allow-empty", "-qm", "New fixed source identity")
        source = {**original["source"], "commit_sha": git("rev-parse", "HEAD")}
        changed = {
            "expected_version": value["version"],
            "base_input_revision_id": revised.json()["input_revision_id"],
            "change_reason": "显式更换固定来源。",
            "source": source,
        }
        result = post(client, f"{REVIEW}/{key}/revisions", changed, "slow-revision")
        assert result.status_code == 202, result.text
        value = terminal(client, f"{REVIEW}/{key}")
        assert calls[-1] == ("CheckpointService", "revise") and len(calls) == 4
        selected = adoption(state, original)
        targets = copy.deepcopy(selected["destination"]["request"]["targets"])
        selected["destination"] = {
            "kind": "revise",
            "review_id": key,
            "request": {
                "expected_version": value["version"],
                "base_input_revision_id": result.json()["input_revision_id"],
                "change_reason": "从发现固定来源明确采用到修订。",
                "source": original["source"],
                "targets": targets,
            },
        }
        adopted = post(client, f"{URL}/{discovery_id}/adoptions", selected, "adopt-revise")
        assert adopted.status_code == 202, adopted.text
        terminal(client, f"{REVIEW}/{key}")
        assert calls[-1] == ("ImpactService", "adopt") and len(calls) == 5
        service.worker.close()
        service.planning = PlanningService(service, {"p": {"profile_id": "p"}})
        planned = post(
            client,
            "/api/v1/planning-requests",
            {
                "project_id": original["project_id"],
                "request": "普通需求通过同一app接纳。",
                "execution_profile_id": "p",
                "source": {"kind": "git_commit", "commit_sha": original["source"]["commit_sha"]},
            },
            "planning",
        )
        assert planned.status_code == 202, planned.text
        assert calls[-1] == ("PlanningService", "create") and len(calls) == 6
