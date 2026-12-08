"""普通公开请求经真实Worker纠正正文，模型替身只在收到实际诊断后修订。"""

import copy
import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import canonical


class FeedbackOnlyAdapter:
    execution_mode = "test"

    def __init__(self, *, cli=True):
        self.cli = cli
        self.requests = []
        self.drafts = []
        self.diagnostics = []

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        self.requests.append(copy.deepcopy(data))
        if "candidate_plan" in data and "revision_feedback" not in data:
            value = {
                "schema_version": "planning-review.s1.v1",
                **{
                    key: data[key]
                    for key in (
                        "candidate_id",
                        "candidate_hash",
                        "input_id",
                        "rules_version",
                        "basis_sequence",
                    )
                },
                "outcome": "accept",
                "issues": [],
            }
        else:
            value = self.action(data)
        return {"content": canonical(value), "usage": {"input_tokens": 3, "output_tokens": 4}}

    def action(self, data):
        observed = {
            ref["path"]
            for item in data["observations"]
            for ref in item["result"].get("evidence", [])
        }
        for path in ("cli.py", "tasks.py"):
            if path not in observed:
                return {
                    "schema_version": "planning.s2.v1",
                    "action": "read_tool",
                    "arguments": {
                        "tool": "read_file",
                        "path": path,
                        "start_line": 1,
                        "end_line": 200,
                    },
                }
        refs = [
            ref["evidence_id"]
            for item in data["observations"]
            for ref in item["result"].get("evidence", [])
        ]
        criterion = "保留现有任务数据格式与接口。"
        method = "核对已接受的固定源码原文；实施与新功能验证仍未执行。"
        if self.cli:
            criterion = "CLI list --status bogus 必须抛 ValueError。"
            method = "specflow-exec.v1 " + json.dumps(
                {
                    "args": ["tiny-tasks", "list", "--status", "bogus"],
                    "expect": {
                        "returncode": 2,
                        "stdout": "",
                        "stderr_contains": "invalid choice: 'bogus'",
                    },
                }
            )
            feedback = data.get("protocol_feedback")
            if feedback:
                assert feedback["code"] == "CLI_DELIVERY_FAILED", canonical(feedback)
                diagnostics = feedback.get("diagnostics") or feedback.get("details", {}).get(
                    "diagnostics"
                )
                assert diagnostics, "必须实际给出可核对诊断，不能只按错误码预塞答案"
                observation = diagnostics[0]["actual"]
                assert observation["returncode"] == 2 and observation["exception"] is None
                assert any("criterion" in issue for issue in diagnostics[0]["issues"])
                invalid = re.search(r"invalid choice: '([^']+)'", observation["stderr"])
                assert invalid is not None
                status = invalid.group(1)
                criterion = (
                    f"CLI list --status {status} 以退出码{observation['returncode']}拒绝，"
                    f"并指出非法值{status}。"
                )
                self.diagnostics.append(copy.deepcopy(diagnostics))
        acceptance = {"criterion": criterion, "method": method, "evidence_refs": refs}
        plan = {
            "schema_version": "planning-plan.s2.v1",
            "goal": "保留现有行为并修正非法状态验收的层级表述。",
            "constraints": ["保留ID、标题校验、完成状态和未知ID行为。"],
            "existing_behavior": ["已读取固定原文，保留既有数据结构与调用约定。"],
            "recommendation": "保留现有任务接口；按实际观测修正验收说明。",
            "scope": ["现有输入边界与存储接口。"],
            "failure_and_rollback": ["未实施；将来改动失败时保留原文件与数据。"],
            "steps": ["保留原有任务数据与接口。", "纠正非法状态验收的层级表述。"],
            "work_items": [
                {
                    "id": "preserve-existing",
                    "title": "保留原有行为并修正验收说明",
                    "purpose": "同一入口使用正确且可复查的判据。",
                    "locations": ["cli.py", "tasks.py"],
                    "depends_on": [],
                    "blockers": [],
                    "readiness": "ready",
                    "evidence_refs": refs,
                    "acceptance": [acceptance],
                    "execution_authorized": False,
                }
            ],
            "blockers": [],
            "remaining_scope": [],
            "changes": ["只修正验收层级，保留原任务。"],
            "evidence_refs": refs,
            "acceptance": [acceptance],
            "limitations": ["规划与实施授权分开，目标仓库未执行，新功能验证未执行。"],
        }
        self.drafts.append(copy.deepcopy(plan))
        return {
            "schema_version": "planning.s2.v1",
            "action": "propose_plan",
            "delivery": "complete",
            "plan": plan,
        }


@pytest.fixture
def fixed_api_repository(tmp_path):
    source = Path(__file__).parent / "planning/fixtures/reviewer_grounded_regression.json"
    case = json.loads(source.read_text(encoding="utf-8"))["cases"][0]
    root = tmp_path / "repo"
    root.mkdir()
    for observation in case["context"]["observations"]:
        for evidence in observation["result"].get("evidence", []):
            if evidence["path"] in {"cli.py", "tasks.py"}:
                (root / evidence["path"]).write_text(evidence["excerpt"], encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")

    def git(*args):
        return subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "-c",
                "core.autocrlf=false",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()

    git("init", "-q")
    git("add", ".")
    git(
        "-c",
        "user.name=Offline Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "frozen source",
    )
    return root, git("rev-parse", "HEAD")


@pytest.mark.parametrize("cli", [True, False], ids=["criterion-correction", "old-profile-no-cli"])
def test_public_api_publishes_new_nonempty_plan_only_after_real_feedback(
    tmp_path, fixed_api_repository, cli
):
    root, sha = fixed_api_repository
    adapter = FeedbackOnlyAdapter(cli=cli)
    app = create_app(
        f"sqlite:///{(tmp_path / 'api.sqlite').as_posix()}",
        tmp_path / "artifacts",
        ApiSecurity(api_key="offline-key", allowed_repository_roots=(str(tmp_path),)),
        include_run_api=False,
        planning_profiles={
            "ordinary-s2": {
                "profile_id": "ordinary-s2",
                "engine_version": "planning-engine.s2",
                "protocol_version": "planning.s2.v1",
                "model_call_limit": 8,
            }
        },
        contract_review_adapter=adapter,
    )
    with TestClient(app) as client:
        client.headers["X-API-Key"] = "offline-key"
        project = client.post(
            "/api/v1/projects", json={"name": "ordinary", "repository_path": str(root)}
        )
        assert project.status_code == 201, project.text
        created = client.post(
            "/api/v1/planning-requests",
            json={
                "project_id": project.json()["id"],
                "request": "保留现有任务行为，给出具体输入、操作和期望的验收。",
                "source": {"kind": "git_commit", "commit_sha": sha},
                "execution_profile_id": "ordinary-s2",
            },
            headers={"Idempotency-Key": "ordinary-create"},
        )
        assert created.status_code == 202, created.text
        key = created.json()["planning_id"]
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            status = client.get(f"/api/v1/planning-requests/{key}").json()
            if status["phase"] in {"delivered", "failed", "blocked_runtime"}:
                break
            time.sleep(0.02)
        assert status["phase"] == "delivered", canonical(status)
        response = client.get(f"/api/v1/planning-requests/{key}/plan")
        assert response.status_code == 200, response.text
        envelope = response.json()
        published = envelope["payload"]
        assert envelope["status"] == "complete"
        assert published["execution_status"] == "NOT_RUN"
        assert published["work_items"][0]["id"] == "preserve-existing"
        assert published["steps"] == adapter.drafts[0]["steps"]
        assert published["work_items"][0]["title"] == adapter.drafts[0]["work_items"][0]["title"]
        markdown = client.get(f"/api/v1/planning-requests/{key}/plan?format=markdown")
        assert markdown.status_code == 200
        assert "preserve-existing" in markdown.text or "保留原有行为并修正验收说明" in markdown.text
        assert "NOT_RUN" in markdown.text
        # 保留实际公开输出，方便将pytest临时目录作为离线证据交付。
        (tmp_path / "published-plan.json").write_text(
            json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (tmp_path / "published-plan.md").write_text(markdown.text, encoding="utf-8")
        (tmp_path / "drafts-and-diagnostics.json").write_text(
            json.dumps(
                {"drafts": adapter.drafts, "diagnostics": adapter.diagnostics},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        if cli:
            assert envelope["cli_delivery"]["outcome"] == "PASS"
            assert "其余自然语言" in envelope["cli_delivery"]["scope"]
            assert len(adapter.drafts) == 2 and len(adapter.diagnostics) == 1
            assert adapter.drafts[0]["acceptance"][0]["criterion"].endswith("必须抛 ValueError。")
            assert "ValueError" not in published["acceptance"][0]["criterion"]
            assert "以退出码2拒绝" in published["acceptance"][0]["criterion"]
            assert "必须抛 ValueError" not in markdown.text
            assert "以退出码2拒绝" in markdown.text
            assert adapter.requests[-1]["candidate_plan"]["acceptance"] == published["acceptance"]
            domain = app.state.contract_reviews.planning
            with domain.store.read() as conn:
                calls = domain.store.rows(
                    conn,
                    "SELECT c.body FROM contract_review_calls c JOIN contract_review_jobs j "
                    "ON j.id=c.job_id WHERE j.review_id=:review",
                    review=key,
                )
            saved = [json.loads(row["body"]) for row in calls]
            failed = [
                row
                for row in saved
                if (row.get("cli_delivery_receipt") or {}).get("report", {}).get("outcome")
                == "FAIL"
            ]
            assert len(failed) == 1
            original = json.loads(failed[0]["result"]["content"])["plan"]
            assert original["acceptance"][0]["criterion"].endswith("必须抛 ValueError。")
            assert (
                failed[0]["cli_delivery_receipt"]["report"]["checks"][0]["actual"]["returncode"]
                == 2
            )
            (tmp_path / "failed-call-original.json").write_text(
                json.dumps(failed[0], ensure_ascii=False, indent=2), encoding="utf-8"
            )
        else:
            assert "cli_delivery" not in envelope
            assert len(adapter.drafts) == 1 and not adapter.diagnostics
            assert published["acceptance"][0]["criterion"] == "保留现有任务数据格式与接口。"
