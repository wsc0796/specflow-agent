"""Offline grounding contracts; scripted replies do not measure model quality."""

import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_runtime_evaluation import runtime
from test_s1 import fixed_git as fixed_git

from specflow.contract_review.common import canonical, digest
from specflow.planning.controlled_trial import ControlledTrialModel
from specflow.planning.protocol import (
    GeneralPlan,
    ReviewResult,
    S3ProviderProfile,
    registered_profile,
)

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/reviewer_grounded_regression.json").read_text(
        encoding="utf-8"
    )
)
CASES = {case["case_id"]: case for case in FIXTURE["cases"]}
BINDINGS = ("candidate_id", "candidate_hash", "input_id", "rules_version", "basis_sequence")


def evidence_entries(data):
    return {
        e["evidence_id"]: e
        for observation in data["observations"]
        if observation["result"]["tool"] == "read_file"
        for e in observation["result"].get("evidence", [])
    }


def packet(case):
    return {
        **copy.deepcopy(case["context"]),
        "candidate_id": "synthetic-candidate",
        "candidate_hash": digest({"delivery": "complete", "plan": case["candidate_plan"]}),
        "candidate_plan": copy.deepcopy(case["candidate_plan"]),
    }


def reply(data, outcome, issues):
    return {
        "schema_version": "planning-review.s1.v1",
        **{key: data[key] for key in BINDINGS},
        "outcome": outcome,
        "issues": issues,
    }


def pointer_value(candidate, pointer):
    assert pointer.startswith("/")
    result = candidate
    for part in pointer[1:].split("/"):
        result = result[int(part)] if isinstance(result, list) else result[part]
    return result


def audit_source_catalog(data):
    """When supplied, a directory and full read must describe the same source."""
    catalog = {
        entry["path"]: entry
        for observation in data["observations"]
        if observation["result"]["tool"] == "list_tree"
        for entry in observation["result"]["entries"]
    }
    for observation in data["observations"]:
        result = observation["result"]
        if result["tool"] != "read_file":
            continue
        for source in result.get("evidence", []):
            if source["path"] not in catalog:
                continue
            entry = catalog[source["path"]]
            assert source["source_id"] == entry["source_id"], "catalog source_id conflict"
            assert source["blob_oid"] == entry["oid"], "catalog oid conflict"
            if source["start_line"] == 1 and source["end_line"] == result["total_lines"]:
                body = source["excerpt"].encode("utf-8")
                assert len(body) == entry["bytes"], "catalog bytes conflict"
                oid = hashlib.sha1(b"blob " + str(len(body)).encode() + b"\0" + body).hexdigest()
                assert oid == source["blob_oid"], "full source oid conflict"
                assert hashlib.sha256(body).hexdigest() == source["excerpt_hash"]


def audit_grounding(data, raw):
    """Mechanical authenticity only. A true citation can still be irrelevant."""
    result = ReviewResult.model_validate(raw).model_dump()
    assert all(result[key] == data[key] for key in BINDINGS), "wrong binding"
    audit_source_catalog(data)
    accepted = evidence_entries(data)
    parsed = []
    for text in result["issues"]:
        issue = json.loads(text)
        assert pointer_value(data["candidate_plan"], issue["candidate_path"])
        requirement = issue["requirement"]
        assert requirement["input_id"] == data["input_id"]
        assert requirement["quote"] and requirement["quote"] in data["request"]
        assert issue["reason"].strip() and issue["source_refs"]
        for ref in issue["source_refs"]:
            source = accepted[ref["evidence_id"]]
            assert ref["path"] == source["path"]
            assert (
                source["start_line"] <= ref["start_line"] <= ref["end_line"] <= source["end_line"]
            )
            lines = source["excerpt"].splitlines()
            selection = "\n".join(
                lines[
                    ref["start_line"] - source["start_line"] : ref["end_line"]
                    - source["start_line"]
                    + 1
                ]
            )
            assert ref["quote"] and ref["quote"] in selection
        parsed.append(issue)
    return parsed


@pytest.mark.parametrize("case_id", CASES)
def test_frozen_material_schema_and_scripted_grounding_are_checkable(case_id):
    case = CASES[case_id]
    GeneralPlan.model_validate(case["candidate_plan"])
    scripted = FIXTURE["scripted_reviews"][case_id]
    data = packet(case)
    parsed = audit_grounding(data, reply(data, scripted["outcome"], scripted["issues"]))
    assert len(parsed) == len(scripted["issues"])
    # No automatic semantic verdict here: the independently authored oracle is manual.


@pytest.mark.parametrize("field", ["bytes", "oid", "source_id"])
def test_source_catalog_conflict_cannot_pass_as_a_legal_control(field):
    data = packet(CASES["valid_source_no_choices"])
    entry = next(
        entry
        for observation in data["observations"]
        if observation["result"]["tool"] == "list_tree"
        for entry in observation["result"]["entries"]
        if entry["path"] == "cli.py"
    )
    entry[field] = 795 if field == "bytes" else "original-source-metadata"
    with pytest.raises(AssertionError, match="catalog"):
        audit_grounding(data, reply(data, "accept", []))


@pytest.mark.parametrize("field", BINDINGS)
def test_audit_rejects_each_wrong_binding(field):
    data = packet(CASES["valid_base"])
    value = reply(data, "accept", [])
    value[field] = 999 if field == "basis_sequence" else "wrong"
    with pytest.raises(AssertionError, match="binding"):
        audit_grounding(data, value)


@pytest.mark.parametrize("tamper", ["input", "id", "path", "line", "quote", "location"])
def test_audit_rejects_fabricated_grounding(tamper):
    data = packet(CASES["cli_wrong_layer"])
    issue = json.loads(FIXTURE["scripted_reviews"]["cli_wrong_layer"]["issues"][0])
    if tamper == "input":
        issue["requirement"]["input_id"] = "other-input"
    elif tamper == "id":
        issue["source_refs"][0]["evidence_id"] = "not-accepted"
    elif tamper == "path":
        issue["source_refs"][0]["path"] = "different.py"
    elif tamper == "line":
        issue["source_refs"][0]["start_line"] = 999
    elif tamper == "quote":
        issue["source_refs"][0]["quote"] = "fabricated source text"
    else:
        issue["candidate_path"] = "/work_items/99/acceptance/0"
    with pytest.raises((AssertionError, KeyError, IndexError)):
        audit_grounding(data, reply(data, "revise", [canonical(issue)]))


def test_real_but_irrelevant_quote_needs_separate_semantic_judgment():
    data = packet(CASES["cli_wrong_layer"])
    issue = json.loads(FIXTURE["scripted_reviews"]["cli_wrong_layer"]["issues"][0])
    source = next(e for e in evidence_entries(data).values() if e["path"] == "tasks.py")
    issue["source_refs"] = [
        {
            "evidence_id": source["evidence_id"],
            "path": "tasks.py",
            "start_line": 3,
            "end_line": 3,
            "quote": "import json",
        }
    ]
    assert audit_grounding(data, reply(data, "revise", [canonical(issue)]))
    # Deliberate negative control: authenticity is insufficient to support CLI control flow.
    # Assistant semantic audit records this output as FAIL, never as an evaluator pass.


@pytest.mark.parametrize("text", ["检查CLI异常", "全部通过，符合要求"])
def test_check_names_and_vague_assurances_are_not_grounded_issues(text):
    data = packet(CASES["cli_wrong_layer"])
    with pytest.raises(json.JSONDecodeError):
        audit_grounding(data, reply(data, "revise", [text]))


def test_existing_schema_allows_empty_accept_and_keeps_limits():
    data = packet(CASES["valid_base"])
    assert audit_grounding(data, reply(data, "accept", [])) == []
    for outcome, issues in (("accept", ["problem"]), ("revise", []), ("reject", [])):
        with pytest.raises(ValidationError):
            ReviewResult.model_validate(reply(data, outcome, issues))
    ReviewResult.model_validate(reply(data, "reject", ["x" * 4000] * 20))
    for issues in (["x"] * 21, ["x" * 4001]):
        with pytest.raises(ValidationError):
            ReviewResult.model_validate(reply(data, "reject", issues))


def test_historical_explicit_provider_profile_and_raw_failure_remain_exact():
    historical = FIXTURE["historical_provider_profile"]
    frozen = registered_profile(historical["frozen_profile"])
    assert frozen == historical["frozen_profile"]
    assert canonical(frozen) == historical["canonical_profile_json"]
    assert digest(frozen) == historical["profile_hash"]
    raw = ReviewResult.model_validate(FIXTURE["original_raw_review"]).model_dump()
    original = CASES["original_four_failures"]["candidate_plan"]
    assert digest({"delivery": "complete", "plan": original}) == raw["candidate_hash"]
    assert raw["outcome"] == "accept" and raw["issues"] == []
    original_packet = packet(CASES["original_four_failures"])
    original_packet.update({key: raw[key] for key in BINDINGS})
    assert audit_grounding(original_packet, raw) == []
    # An immutable original failure remains visible; this is not model improvement.
    expected = next(
        o for o in FIXTURE["oracle"]["cases"] if o["case_id"] == "original_four_failures"
    )
    assert len(expected["expected_issues"]) == 4
    omitted_default = dict(frozen)
    del omitted_default["review_prompt"]
    new_default = registered_profile(omitted_default)
    assert digest(new_default) != historical["profile_hash"]


@pytest.mark.parametrize("case_id,code", [("valid_base", 2), ("valid_source_no_choices", 1)])
def test_actual_provided_source_distinguishes_cli_and_store(tmp_path, monkeypatch, case_id, code):
    data = packet(CASES[case_id])
    sources = {e["path"]: e["excerpt"] for e in evidence_entries(data).values()}
    for path in ("tasks.py", "cli.py"):
        (tmp_path / path).write_text(sources[path], encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(tmp_path / "cli.py"),
            "--file",
            str(tmp_path / "data.json"),
            "list",
            "--status",
            "bogus",
        ],
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == code
    assert (b"invalid choice" in result.stderr) if code == 2 else (b"ValueError" in result.stderr)
    module = types.ModuleType("tasks")
    exec(compile(sources["tasks.py"], "tasks.py", "exec"), module.__dict__)
    monkeypatch.setitem(sys.modules, "tasks", module)
    store = module.TaskStore(tmp_path / "direct.json")
    with pytest.raises(ValueError, match="Unknown status"):
        store.list("bogus")
    item = store.add("x")
    assert item["title"] == "x" and item["completed"] is False and len(item["id"]) == 12
    assert store.list() == store.list("open") == [item]
    assert store.list("done") == []
    spec = importlib.util.spec_from_file_location("isolated_cli", tmp_path / "cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "argv", ["cli", "list", "--status", "bogus"])
    if code == 2:
        with pytest.raises(SystemExit) as failed:
            cli.main()
        assert failed.value.code == 2
    else:
        with pytest.raises(ValueError, match="Unknown status"):
            cli.main()
    assert not (tmp_path / "data.json").exists()


class ScriptedTinyReviewer(ControlledTrialModel):
    """Known fixture plans/replies, not semantic model or natural-language evaluator."""

    def __init__(self, outcomes):
        super().__init__()
        self.outcomes = iter(outcomes)
        self.reviews = []
        self.read_index = 0

    def output(self, data):
        if data["model_protocol"]["response_kind"] == "review":
            outcome = next(self.outcomes)
            old_issue = json.loads(FIXTURE["scripted_reviews"]["cli_wrong_layer"]["issues"][0])
            old_issue["requirement"]["input_id"] = data["input_id"]
            by_path = {e["path"]: e for e in evidence_entries(data).values()}
            for ref in old_issue["source_refs"]:
                ref["evidence_id"] = by_path[ref["path"]]["evidence_id"]
            value = reply(data, outcome, [] if outcome == "accept" else [canonical(old_issue)])
            self.reviews.append((copy.deepcopy(data), value))
            return value
        paths = ["tasks.py", "cli.py", "README.md", "CONTRACT.md"]
        if self.read_index < len(paths):
            path = paths[self.read_index]
            self.read_index += 1
            return self.action("read_tool", arguments={"tool": "read_file", "path": path})
        template = CASES["valid_base" if self.reviews else "cli_wrong_layer"]
        old = {e["evidence_id"]: e["path"] for e in evidence_entries(template["context"]).values()}
        new = {e["path"]: e["evidence_id"] for e in evidence_entries(data).values()}

        def remap(value):
            if isinstance(value, dict):
                return {k: remap(v) for k, v in value.items()}
            if isinstance(value, list):
                return [remap(v) for v in value]
            return new[old[value]] if isinstance(value, str) and value in old else value

        return self.action(
            "propose_plan", delivery="complete", plan=remap(template["candidate_plan"])
        )


@pytest.mark.parametrize("explicit_old", [False, True])
@pytest.mark.parametrize("outcomes", [("revise", "accept"), ("reject",)])
def test_actual_worker_wire_new_and_explicit_old_profiles(
    tmp_path, fixed_git, monkeypatch, explicit_old, outcomes
):
    import test_runtime_evaluation as helpers

    root, _ = fixed_git
    # The shared fixture tracks lowercase readme.md. Git paths are case-sensitive
    # even on Windows; replace that temporary scaffold before adding README.md.
    subprocess.run(
        ["git", "-C", str(root), "rm", "--", "readme.md"],
        check=True,
        capture_output=True,
    )
    for e in evidence_entries(CASES["valid_base"]["context"]).values():
        (root / e["path"]).write_text(e["excerpt"], encoding="utf-8")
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
            "grounded source",
        ],
        check=True,
        capture_output=True,
    )
    sha = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    legacy_prompt = FIXTURE["historical_provider_profile"]["frozen_profile"]["review_prompt"]
    if explicit_old:
        register = helpers.registered_profile
        monkeypatch.setattr(
            helpers,
            "registered_profile",
            lambda raw: register({**raw, "review_prompt": legacy_prompt}),
        )
    scripted = ScriptedTinyReviewer(outcomes)
    app, _, ledger, captures, _ = runtime(tmp_path / "runtime", (root, sha), model=scripted)
    with TestClient(app, headers={"X-API-Key": "synthetic-only"}) as client:
        project = client.post(
            "/api/v1/projects", json={"name": "grounding", "repository_path": str(root)}
        ).json()
        accepted = client.post(
            "/api/v1/planning-requests",
            headers={"Idempotency-Key": "grounded-create"},
            json={
                "project_id": project["id"],
                "request": CASES["valid_base"]["context"]["request"],
                "source": {"kind": "git_commit", "commit_sha": sha},
                "execution_profile_id": "new-s3",
            },
        )
        assert accepted.status_code == 202, accepted.text
        identifier = accepted.json()["planning_id"]
        deadline = time.monotonic() + 25
        while True:
            state = client.get(f"/api/v1/planning-requests/{identifier}").json()
            if state["status"] not in ("queued", "running"):
                break
            assert time.monotonic() < deadline, state
            time.sleep(0.02)
        plan = client.get(f"/api/v1/planning-requests/{identifier}/plan")
        if outcomes[-1] == "accept":
            assert state["status"] == "delivered", state
            assert plan.status_code == 200
            assert (
                plan.json()["payload"]["acceptance"][5]["method"]
                == CASES["valid_base"]["candidate_plan"]["acceptance"][5]["method"]
            )
        else:
            assert plan.status_code == 404 and state["status"] == "failed", state
        review_wires = [
            c["wire"]
            for c in captures
            if json.loads(c["wire"]["messages"][1]["content"])["model_protocol"]["response_kind"]
            == "review"
        ]
        assert len(review_wires) == len(outcomes)
        for wire, (data, value) in zip(review_wires, scripted.reviews, strict=True):
            assert wire["messages"][0]["role"] == "system"
            delivered = wire["messages"][0]["content"]
            if explicit_old:
                assert delivered == legacy_prompt
            else:
                # Compare actual physical request with independently frozen historical wire,
                # rather than comparing a production constant to itself.
                assert delivered != legacy_prompt
                assert len(delivered) > len(legacy_prompt)
                assert delivered == S3ProviderProfile.model_fields["review_prompt"].default
            assert data["model_protocol"]["response_schema"] == ReviewResult.model_json_schema()
            assert data["request"] == CASES["valid_base"]["context"]["request"]
            audit_grounding(data, value)
        assert ledger.export()["summary"]["reserved_units"] == 0
        output = os.environ.get("SPECFLOW_GROUNDING_EVIDENCE")
        if output:
            path = Path(output)
            path.mkdir(parents=True, exist_ok=True)
            (path / f"wire-old-{explicit_old}-{outcomes[0]}.json").write_text(
                canonical(
                    {
                        "wires": review_wires,
                        "reviews": scripted.reviews,
                        "status": state,
                        "ledger": ledger.export()["summary"],
                        "model_correction_benefit": "NOT_OBSERVABLE",
                    }
                ),
                encoding="utf-8",
            )
