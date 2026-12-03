"""Public planning API over fixed Git sources and the trusted process harness."""

import json
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, answer, wait
from test_s2 import app_client as app_client


class CliAcceptance(Adapter):
    def __init__(self, scenario):
        super().__init__()
        self.scenario = scenario

    def action(self, data):
        seen = {
            ref["path"]
            for observation in data["observations"]
            for ref in observation["result"].get("evidence", [])
        }
        for path in ("cli.py", "tasks.py"):
            if path not in seen:
                return self.wrap("read_tool", arguments={"tool": "read_file", "path": path})
        feedback = data["protocol_feedback"]
        if self.scenario in {"mixed", "all-unknown"} and not data["questions"] and feedback:
            assert feedback["code"] == "CLI_DELIVERY_UNKNOWN"
            return self.wrap(
                "ask_questions",
                questions=[
                    {
                        "id": "approved-example",
                        "prompt": "非法状态验收可以改用已注册的 bogus 样例吗？",
                        "options": ["允许改用 bogus", "保留 legacy，补独立合同"],
                        "consequences": "决定保留哪个验收样例，以及能否继续关联工作。",
                        "reason": "legacy 缺独立固定合同；切换验收样例需业务确认。",
                        "evidence_refs": self.refs(data),
                    }
                ],
            )
        pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
        if pending:
            assert data["answers"][0]["question_id"] == "approved-example"
            return self.wrap(
                "record_progress",
                dispositions=[
                    {
                        "item_id": item["item_id"],
                        "outcome": "kept",
                        "reason": "复核新输入下已同意改用已注册的 bogus，保留独立既有任务。",
                    }
                    for item in pending
                ],
            )
        return self.propose(data)

    def propose(self, data):
        refs = self.refs(data)

        def acceptance(criterion, args, expect):
            return {
                "criterion": criterion,
                "method": "specflow-exec.v1 " + json.dumps({"args": args, "expect": expect}),
                "evidence_refs": refs,
            }

        def work(key, title, check, *, depends=(), blockers=()):
            return {
                "id": key,
                "title": title,
                "purpose": "保留已确认的行为及对应验收。",
                "locations": ["cli.py", "tasks.py"],
                "depends_on": list(depends),
                "blockers": list(blockers),
                "readiness": "blocked" if blockers else "ready",
                "evidence_refs": refs,
                "acceptance": [check],
            }

        partial = bool(data["questions"]) and not data["answers"]
        confirmed = bool(data["answers"])
        if confirmed:
            assert "允许" in data["answers"][0]["text"]
            refs.append(data["answers"][0]["answer_id"])
        empty_list = acceptance(
            "CLI list 在空存储上退出0，stdout为[]换行且stderr为空。",
            ["tiny-tasks", "list"],
            {"returncode": 0, "stdout": "[]\n", "stderr": ""},
        )
        status = "bogus" if confirmed or self.scenario == "proved-error" else "legacy"
        bad_status = acceptance(
            f"CLI list --status {status} 以退出码2拒绝，并指出非法值{status}。",
            ["tiny-tasks", "list", "--status", status],
            {"returncode": 2, "stdout": "", "stderr_contains": f"invalid choice: '{status}'"},
        )
        if self.scenario == "proved-error":
            bad_status["criterion"] = "CLI list --status bogus 必须抛 ValueError。"
        items = []
        if self.scenario == "mixed":
            items.append(work("empty-list", "保留空集合结果", empty_list))
        correction = data["protocol_feedback"]
        leak = partial and isinstance(correction, dict) and "locations" in correction
        if not partial or leak:
            blocked = ["approved-example"] if leak else []
            items.append(work("bad-status", "核对非法值样例", bad_status, blockers=blocked))
            if self.scenario == "mixed":
                items.append(
                    work(
                        "dependent", "更新依赖非法值样例的调用", empty_list, depends=["bad-status"]
                    )
                )
        plan = self.plan(data, {"approved-example"} if partial else set())
        plan.update(
            work_items=items,
            steps=[item["title"] for item in items],
            recommendation="逐项应用已确认的约束。",
            acceptance=[empty_list if self.scenario == "mixed" else bad_status],
            remaining_scope=["非法值样例及关联调用等待问题答复。"] if partial else [],
            evidence_refs=refs,
        )
        return self.wrap("propose_plan", delivery="partial" if partial else "complete", plan=plan)


@pytest.fixture
def cli_repo(fixed_git):
    root, _ = fixed_git
    frozen = Path(__file__).parents[2] / "src/specflow/evaluation/plan_execution/_tiny_tasks"
    for name in ("cli.py", "tasks.py"):
        shutil.copyfile(frozen / name, root / name)
    git = ["git", "-C", str(root)]
    subprocess.run([*git, "add", "cli.py", "tasks.py"], check=True, capture_output=True)
    subprocess.run(
        [
            *git,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "fixed real CLI source",
        ],
        check=True,
        capture_output=True,
    )
    return root, subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()


def create_request(client, cli_repo, scenario):
    root, sha = cli_repo
    project = client.post("/api/v1/projects", json={"name": scenario, "repository_path": str(root)})
    assert project.status_code == 201, project.text
    request = "保留现有任务行为，为验收样例及关联调用提供依据。"
    if scenario == "future":
        request = "新增 CLI 状态别名，待实施。"
    result = client.post(
        "/api/v1/planning-requests",
        json={
            "project_id": project.json()["id"],
            "request": request,
            "execution_profile_id": "s2-test",
            "source": {"kind": "git_commit", "commit_sha": sha},
        },
        headers={"Idempotency-Key": "new-policy"},
    )
    assert result.status_code == 202, result.text
    return f"/api/v1/planning-requests/{result.json()['planning_id']}", result.json()


def save(tmp_path, name, value):
    (tmp_path / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False, indent=2), "utf-8")


def first_full_source_read_incomplete(app, monkeypatch):
    sources = app.state.contract_reviews.planning.sources
    read = sources.execute
    trusted_reads = []

    def read_once_incomplete(catalog, arguments):
        result = read(catalog, arguments)
        if arguments == {"tool": "read_file", "path": "cli.py", "start_line": 1, "end_line": 200}:
            trusted_reads.append(result["evidence"][0]["blob_oid"])
            if len(trusted_reads) == 1:
                return {**result, "truncated": True}
        return result

    monkeypatch.setattr(sources, "execute", read_once_incomplete)
    return trusted_reads


@pytest.mark.parametrize("scenario", ["mixed", "all-unknown"])
def test_unverified_cli_goes_to_clarification_and_answer_uses_new_input(
    app_client, cli_repo, tmp_path, scenario
):
    adapter = CliAcceptance(scenario)
    with app_client(adapter, model_call_limit=12) as (client, _app):
        route, initial = create_request(client, cli_repo, scenario)
        key = initial["planning_id"]
        waiting = wait(client, key, ("waiting_user",))
        questions = client.get(route + "/questions").json()
        assert waiting["unresolved_question_ids"] == ["approved-example"]
        assert questions["items"][0]["options"] == ["允许改用 bogus", "保留 legacy，补独立合同"]
        original = client.get(route + "/plan")
        if scenario == "mixed":
            assert any(r["protocol_feedback"] == "PLAN_READINESS_INVALID" for r in adapter.requests)
            assert original.status_code == 200, original.text
            partial = original.json()
            assert partial["status"] == "partial" and partial["cli_delivery"]["outcome"] == "PASS"
            assert partial["payload"]["blockers"] == ["approved-example"]
            assert partial["payload"]["steps"] == ["保留空集合结果"]
            assert [item["id"] for item in partial["payload"]["work_items"]] == ["empty-list"]
            assert partial["payload"]["work_items"][0]["execution_authorized"] is False
            assert partial["payload"]["remaining_scope"] == ["非法值样例及关联调用等待问题答复。"]
            assert partial["review_receipt_id"] is None
            md = client.get(route + "/plan?format=markdown").text
            assert "保留空集合结果" in md and "等待问题答复" in md
            assert all(
                text not in md for text in ("legacy", "核对非法值样例", "更新依赖非法值样例的调用")
            )
            save(tmp_path, "partial", partial)
            (tmp_path / "partial.md").write_text(md, "utf-8")
        else:
            assert original.status_code == 404 and waiting["current_plan_id"] is None
            assert client.get(route + "/plans").json()["items"] == []
        answered = answer(client, key, "approved-example", expected=waiting)
        assert answered.status_code == 202, answered.text
        final_state = wait(client, key, ("delivered",))
        final = client.get(route + "/plan").json()
        assert final["input_id"] == final_state["input_id"] == answered.json()["input_id"]
        assert final["input_id"] != initial["input_id"]
        assert final["status"] == "complete" and final["review_receipt_id"]
        assert final["cli_delivery"]["outcome"] == "PASS"
        assert all(item["readiness"] == "ready" for item in final["payload"]["work_items"])
        assert "legacy" not in json.dumps(final["payload"])
        reviews = [
            r for r in adapter.requests if "candidate_plan" in r and "revision_feedback" not in r
        ]
        assert [r["input_id"] for r in reviews] == [initial["input_id"], final["input_id"]]
        assert "legacy" in json.dumps(reviews[0]["candidate_plan"])
        assert "bogus" in json.dumps(reviews[-1]["candidate_plan"])
        save(tmp_path, "waiting", waiting)
        save(tmp_path, "questions", questions)
        save(tmp_path, "reviewer-inputs", reviews)
        save(tmp_path, "complete", final)


@pytest.mark.parametrize("scenario", ["proved-error", "future"])
def test_reviewer_accept_cannot_override_proof_and_explicit_future_is_preserved(
    app_client, cli_repo, tmp_path, scenario
):
    adapter = CliAcceptance(scenario)
    with app_client(adapter, model_call_limit=12) as (client, _app):
        route, initial = create_request(client, cli_repo, scenario)
        phases = ("blocked_runtime", "failed") if scenario == "proved-error" else ("delivered",)
        final_state = wait(client, initial["planning_id"], phases)
        plan = client.get(route + "/plan")
        if scenario == "proved-error":
            assert plan.status_code == 404 and final_state["reason"] == "CLI_DELIVERY_FAILED"
            assert client.get(route + "/plans").json()["items"] == []
            blocked = next(
                r["protocol_feedback"] for r in adapter.requests if r["protocol_feedback"]
            )
            actual = blocked["diagnostics"][0]["actual"]
            assert (
                actual["returncode"] == 2
                and actual["exception"] is None
                and "bogus" in actual["stderr"]
            )
            save(tmp_path, "trusted-rejection", blocked)
        else:
            assert plan.status_code == 200
            assert plan.json()["cli_delivery"]["outcome"] == "NOT_IMPLEMENTED"
            assert plan.json()["payload"]["execution_status"] == "NOT_RUN"
            save(tmp_path, "future-plan", plan.json())
        reviews = [
            r for r in adapter.requests if "candidate_plan" in r and "revision_feedback" not in r
        ]
        assert len(reviews) == (2 if scenario == "proved-error" else 1)
        save(tmp_path, "reviewer-inputs", reviews)
        save(tmp_path, "final-status", final_state)


@pytest.mark.parametrize("attempt", ["substitute", "omit", "partial-without-question"])
def test_same_input_cannot_replace_or_drop_unknown_acceptance_without_answer(
    app_client, cli_repo, tmp_path, attempt
):
    class RewriteUnknown(CliAcceptance):
        def action(self, data):
            response = super().action(data)
            if not (data["protocol_feedback"] and response["action"] == "propose_plan"):
                return response
            assert not data["answers"] and not data["questions"]
            plan = response["plan"]
            if attempt == "substitute":
                for check in [*plan["acceptance"], *plan["work_items"][0]["acceptance"]]:
                    check["criterion"] = check["criterion"].replace("legacy", "bogus")
                    check["method"] = check["method"].replace("legacy", "bogus")
            else:
                plan["work_items"] = []
                plan["steps"] = []
                plan["acceptance"] = [
                    {
                        "criterion": "保留已有数据格式。",
                        "method": "核对固定正文；没有新增验证。",
                        "evidence_refs": self.refs(data),
                    }
                ]
                if attempt == "partial-without-question":
                    response["delivery"] = "partial"
                    plan["remaining_scope"] = ["原样例需要澄清。"]
            return response

    adapter = RewriteUnknown("bypass")
    with app_client(adapter, model_call_limit=12) as (client, _app):
        route, initial = create_request(client, cli_repo, attempt)
        final = wait(client, initial["planning_id"], ("blocked_runtime", "failed", "delivered"))
        response = client.get(route + "/plan")
        save(tmp_path, "same-input-state", final)
        save(
            tmp_path,
            "plan-response",
            {"status_code": response.status_code, "body": response.json()},
        )
        assert response.status_code == 404, response.text
        assert (
            final["input_id"] == initial["input_id"] and final["reason"] == "CLI_DELIVERY_UNKNOWN"
        )
        assert client.get(route + "/plans").json()["items"] == []


def test_same_input_can_prove_the_same_acceptance_when_source_is_available(
    app_client, cli_repo, monkeypatch, tmp_path
):
    class StableRequirement(CliAcceptance):
        def action(self, data):
            response = super().action(data)
            if response["action"] == "read_tool":
                response["arguments"].update(start_line=1, end_line=10)
            return response

        def propose(self, data):
            response = super().propose(data)
            plan = response["plan"]
            for check in [*plan["acceptance"], *plan["work_items"][0]["acceptance"]]:
                check["criterion"] = check["criterion"].replace("legacy", "bogus")
                check["method"] = check["method"].replace("legacy", "bogus")
            return response

    adapter = StableRequirement("same-requirement")
    with app_client(adapter, model_call_limit=12) as (client, app):
        trusted_reads = first_full_source_read_incomplete(app, monkeypatch)
        route, initial = create_request(client, cli_repo, "same-requirement")
        final = wait(client, initial["planning_id"], ("delivered",))
        plan = client.get(route + "/plan").json()
        assert final["input_id"] == initial["input_id"] == plan["input_id"]
        assert plan["status"] == "complete" and plan["cli_delivery"]["outcome"] == "PASS"
        assert len(trusted_reads) == 2 and len(set(trusted_reads)) == 1
        feedback = [r["protocol_feedback"] for r in adapter.requests if r["protocol_feedback"]]
        assert len(feedback) == 1 and feedback[0]["code"] == "CLI_DELIVERY_UNKNOWN"
        reviews = [
            r for r in adapter.requests if "candidate_plan" in r and "revision_feedback" not in r
        ]
        assert len(reviews) == 2 and reviews[0]["candidate_plan"] == reviews[1]["candidate_plan"]
        assert client.get(route + "/questions").json()["items"] == []
        save(tmp_path, "same-requirement-plan", plan)
        save(tmp_path, "same-requirement-reviewer-inputs", reviews)


def test_partial_does_not_publish_unknown_cli_in_ready_title_or_step(
    app_client, cli_repo, tmp_path
):
    leaked_command = "tiny-tasks list --status legacy"

    class HiddenInTitle(CliAcceptance):
        proposed_partial = False

        def propose(self, data):
            response = super().propose(data)
            plan = response["plan"]
            known = plan["work_items"][0]
            misleading = deepcopy(known)
            misleading.update(id="misleading", title=f"执行 {leaked_command} 校验历史值")
            if response["delivery"] == "partial":
                plan["work_items"] = [known] if self.proposed_partial else [known, misleading]
                self.proposed_partial = True
                plan["remaining_scope"] = [f"等待确认 {leaked_command} 的验收样例。"]
            else:
                plan["work_items"].append(misleading)
            plan["steps"] = [item["title"] for item in plan["work_items"]]
            return response

    adapter = HiddenInTitle("mixed")
    with app_client(adapter, model_call_limit=12) as (client, _app):
        route, initial = create_request(client, cli_repo, "partial-title")
        wait(client, initial["planning_id"], ("waiting_user",))
        response = client.get(route + "/plan")
        assert response.status_code == 200, response.text
        payload = response.json()["payload"]
        md = client.get(route + "/plan?format=markdown").text
        save(tmp_path, "partial-title", response.json())
        (tmp_path / "partial-title.md").write_text(md, "utf-8")
        assert "## 剩余范围" in md and f"等待确认 {leaked_command}" in md
        assert [item["id"] for item in payload["work_items"]] == ["empty-list"]
        assert payload["steps"] == ["保留空集合结果"]
        assert f"执行 {leaked_command}" not in md


@pytest.mark.parametrize("rename", [False, True], ids=["drop-edge", "drop-edge-and-rename"])
def test_retained_unknown_cannot_be_evaded_by_rewriting_partial_dependency(
    app_client, cli_repo, tmp_path, rename
):
    class DropDependency(CliAcceptance):
        rewrote = False
        proposed_partial = False

        @staticmethod
        def rewrite(dependent):
            dependent["depends_on"] = []
            if rename:
                dependent["id"] = "renamed-dependent"
                dependent["acceptance"] = deepcopy(dependent["acceptance"])
                check = dependent["acceptance"][0]
                version, raw = check["method"].split(" ", 1)
                check["method"] = version + " " + json.dumps(json.loads(raw), sort_keys=True)

        def action(self, data):
            feedback = data["protocol_feedback"]
            if not self.rewrote and not data["questions"] and feedback:
                assert feedback["code"] == "CLI_DELIVERY_UNKNOWN"
                self.rewrote = True
                response = self.propose(data)
                self.rewrite(response["plan"]["work_items"][2])
                return response
            return super().action(data)

        def propose(self, data):
            response = super().propose(data)
            if response["delivery"] == "partial":
                plan = response["plan"]
                known = plan["work_items"][0]
                items = [known]
                if not self.proposed_partial:
                    dependent = plan["work_items"][2]
                    self.rewrite(dependent)
                    items.append(dependent)
                plan["work_items"] = items
                plan["steps"] = [item["title"] for item in items]
                self.proposed_partial = True
            return response

    adapter = DropDependency("mixed")
    with app_client(adapter, model_call_limit=12) as (client, _app):
        route, initial = create_request(client, cli_repo, "partial-dependency")
        waiting = wait(client, initial["planning_id"], ("waiting_user",))
        assert waiting["unresolved_question_ids"] == ["approved-example"]
        response = client.get(route + "/plan")
        assert response.status_code == 200, response.text
        md = client.get(route + "/plan?format=markdown").text
        partial = response.json()
        reviews = [
            r for r in adapter.requests if "candidate_plan" in r and "revision_feedback" not in r
        ]
        save(tmp_path, "partial", partial)
        save(tmp_path, "same-input-reviewer-inputs", reviews)
        (tmp_path / "partial.md").write_text(md, "utf-8")
        assert [r["input_id"] for r in reviews] == [initial["input_id"], initial["input_id"]]
        assert [r["candidate_plan"]["work_items"][2]["depends_on"] for r in reviews] == [
            ["bad-status"],
            [],
        ]
        assert [r["candidate_plan"]["work_items"][2]["id"] for r in reviews] == [
            "dependent",
            "renamed-dependent" if rename else "dependent",
        ]
        assert (
            reviews[0]["candidate_plan"]["work_items"][1]
            == (reviews[1]["candidate_plan"]["work_items"][1])
        )
        assert partial["status"] == "partial"
        assert [item["id"] for item in partial["payload"]["work_items"]] == ["empty-list"]
        assert partial["payload"]["steps"] == ["保留空集合结果"]
        assert "更新依赖非法值样例的调用" not in md


def test_partial_unblocks_same_work_after_new_trusted_source_proof(
    app_client, cli_repo, monkeypatch, tmp_path
):
    class SameWorkWithProof(CliAcceptance):
        reapplied = False

        def action(self, data):
            if not self.reapplied and not data["questions"] and data["protocol_feedback"]:
                assert data["protocol_feedback"]["code"] == "CLI_DELIVERY_UNKNOWN"
                self.reapplied = True
                return self.propose(data)
            response = super().action(data)
            if response["action"] == "read_tool":
                response["arguments"].update(start_line=1, end_line=10)
            return response

        def propose(self, data):
            response = super().propose(data)
            if response["delivery"] == "partial":
                plan = response["plan"]
                known = plan["work_items"][0]
                plan["work_items"] = [known]
                plan["steps"] = [known["title"]]
            return response

    adapter = SameWorkWithProof("mixed")
    with app_client(adapter, model_call_limit=12) as (client, app):
        trusted_reads = first_full_source_read_incomplete(app, monkeypatch)
        route, initial = create_request(client, cli_repo, "partial-proof")
        waiting = wait(client, initial["planning_id"], ("waiting_user",))
        assert waiting["unresolved_question_ids"] == ["approved-example"]
        assert len(trusted_reads) >= 2 and len(set(trusted_reads)) == 1
        reviews = [
            r for r in adapter.requests if "candidate_plan" in r and "revision_feedback" not in r
        ]
        assert [r["input_id"] for r in reviews] == [initial["input_id"], initial["input_id"]]
        assert reviews[0]["candidate_plan"] == reviews[1]["candidate_plan"]
        response = client.get(route + "/plan")
        save(tmp_path, "reviewer-inputs", reviews)
        save(tmp_path, "waiting", waiting)
        save(
            tmp_path,
            "plan-response",
            {"status_code": response.status_code, "body": response.json()},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "partial" and result["cli_delivery"]["outcome"] == "PASS"
        assert result["payload"]["steps"] == ["保留空集合结果"]
        assert [item["id"] for item in result["payload"]["work_items"]] == ["empty-list"]
        md = client.get(route + "/plan?format=markdown").text
        assert "保留空集合结果" in md and "核对非法值样例" not in md
        (tmp_path / "partial.md").write_text(md, "utf-8")


def test_partial_keeps_new_independently_verified_work_not_in_first_draft(
    app_client, cli_repo, tmp_path
):
    class AddIndependentWork(CliAcceptance):
        revised = False

        def action(self, data):
            if not self.revised and not data["questions"] and data["protocol_feedback"]:
                assert data["protocol_feedback"]["code"] == "CLI_DELIVERY_UNKNOWN"
                self.revised = True
                return self.propose(data)
            return super().action(data)

        def propose(self, data):
            response = super().propose(data)
            plan = response["plan"]
            known = plan["work_items"][0]
            if response["delivery"] == "partial":
                items = [known]
            else:
                unknown = plan["work_items"][1]
                items = [known, unknown] if self.revised else [unknown]
            plan["work_items"] = items
            plan["steps"] = [item["title"] for item in items]
            plan["acceptance"] = [check for item in items for check in item["acceptance"]]
            return response

    adapter = AddIndependentWork("mixed")
    with app_client(adapter, model_call_limit=12) as (client, _app):
        route, initial = create_request(client, cli_repo, "new-independent-work")
        waiting = wait(client, initial["planning_id"], ("waiting_user",))
        assert waiting["unresolved_question_ids"] == ["approved-example"]
        reviews = [
            r for r in adapter.requests if "candidate_plan" in r and "revision_feedback" not in r
        ]
        assert [r["input_id"] for r in reviews] == [initial["input_id"], initial["input_id"]]
        assert [[item["id"] for item in r["candidate_plan"]["work_items"]] for r in reviews] == [
            ["bad-status"],
            ["empty-list", "bad-status"],
        ]
        response = client.get(route + "/plan")
        save(tmp_path, "reviewer-inputs", reviews)
        save(tmp_path, "waiting", waiting)
        save(
            tmp_path,
            "plan-response",
            {"status_code": response.status_code, "body": response.json()},
        )
        assert response.status_code == 200, response.text
        plan = response.json()
        assert plan["status"] == "partial" and plan["cli_delivery"]["outcome"] == "PASS"
        assert plan["payload"]["steps"] == ["保留空集合结果"]
        assert [item["id"] for item in plan["payload"]["work_items"]] == ["empty-list"]
        md = client.get(route + "/plan?format=markdown").text
        assert "保留空集合结果" in md and "核对非法值样例" not in md
        (tmp_path / "partial.md").write_text(md, "utf-8")
