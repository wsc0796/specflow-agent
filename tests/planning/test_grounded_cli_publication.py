"""The external CLI receipt binds the same corrected candidate that the reviewer sees."""

import json
import shutil
import subprocess
from pathlib import Path

from test_applicability_gate import activities, create_reuse
from test_governance_runtime import seed
from test_plan_action_sources import CURRENT_ACTION, OLD_ACTION, RejectedActionAdapter
from test_s1 import fixed_git as fixed_git
from test_s2 import answer, wait
from test_s2 import app_client as app_client

from specflow.contract_review.common import digest
from specflow.planning.governance_protocol import GOVERNANCE_VERSION


class MixedCandidate(RejectedActionAdapter):
    def __init__(self):
        super().__init__()
        self.feedback = None

    def action(self, data):
        if self.entry:
            seen = {
                r["path"] for o in data["observations"] for r in o["result"].get("evidence", [])
            }
            for path in ("settings.ts", "tasks.py", "cli.py"):
                if path not in seen:
                    return self.wrap("read_tool", arguments={"tool": "read_file", "path": path})
            if not data["questions"] and not data["answers"]:
                return self.wrap(
                    "ask_questions",
                    questions=[
                        {
                            "id": "keep-compat",
                            "prompt": "保留已有公开入口吗？",
                            "consequences": "决定调用方兼容范围。",
                            "options": ["保留", "更改"],
                            "reason": "目标行为由当前需求方确认。",
                            "evidence_refs": [data["input_id"]],
                        }
                    ],
                )
            pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
            if pending:
                return self.wrap(
                    "record_progress",
                    dispositions=[
                        {
                            "item_id": item["item_id"],
                            "outcome": "kept",
                            "reason": "当前澄清已确认保留公开入口，并逐项复核继承的工作。",
                        }
                        for item in pending
                    ],
                )
        value = super().action(data)
        if self.entry and value["action"] == "propose_plan":
            feedback = data.get("protocol_feedback")
            if isinstance(feedback, dict) and feedback.get("code") == "CLI_DELIVERY_FAILED":
                self.feedback = feedback
            criterion = "CLI list --status bogus 必须抛 ValueError。"
            if self.feedback:
                observed = self.feedback["diagnostics"][0]["actual"]
                assert observed["returncode"] == 2 and "bogus" in observed["stderr"]
                criterion = "CLI list --status bogus 以退出码2拒绝，并指出非法值bogus。"
            plan = value["plan"]
            plan["work_items"][0]["locations"] = ["tasks.py", "cli.py"]
            plan["work_items"][0]["purpose"] = "保留现有状态过滤和调用方的参数传递。"
            plan["acceptance"][0].update(
                criterion=criterion,
                method="specflow-exec.v1 "
                + json.dumps(
                    {
                        "args": ["tiny-tasks", "list", "--status", "bogus"],
                        "expect": {
                            "returncode": 2,
                            "stdout": "",
                            "stderr_contains": "invalid choice: 'bogus'",
                        },
                    }
                ),
            )
        return value


def test_investigate_clarify_and_verify_rebuilt_candidate(app_client, fixed_git, tmp_path):
    root, _ = fixed_git
    fixture = (
        Path(__file__).resolve().parents[2] / "src/specflow/evaluation/plan_execution/_tiny_tasks"
    )
    for name in ("cli.py", "tasks.py"):
        shutil.copyfile(fixture / name, root / name)
    cmd = ["git", "-C", str(root)]
    subprocess.run([*cmd, "add", "cli.py", "tasks.py"], check=True, capture_output=True)
    subprocess.run(
        [
            *cmd,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "fixed CLI and settings",
        ],
        check=True,
        capture_output=True,
    )
    sha = subprocess.check_output([*cmd, "rev-parse", "HEAD"], text=True).strip()
    adapter = MixedCandidate()
    with app_client(
        adapter,
        engine_version="planning-engine.s3",
        governance_version=GOVERNANCE_VERSION,
        governance={"semantic_compression": False, "automatic_experience": False},
    ) as (client, app):
        _, body, entry = seed(client, app, (root, sha))
        adapter.entry = entry["id"]
        body["request"] = "保留已有任务行为与管理员要求，调查过滤实现和调用方，给出实施与验收。"
        created = create_reuse(client, body, activities("investigate"), "combined-boundaries")
        key = created["planning_id"]
        first = wait(client, key, ("waiting_user",))
        clarified = answer(client, key, "keep-compat", expected=first)
        assert clarified.status_code == 202, clarified.text
        done = wait(client, key, ("delivered",))
        route = f"/api/v1/planning-requests/{key}/plan"
        plan = client.get(route).json()
        md = client.get(route + "?format=markdown").text
        assert done["input_id"] == plan["input_id"] != created["input_id"]
        assert plan["status"] == "complete" and plan["plan_id"] == done["current_plan_id"]
        assert (
            CURRENT_ACTION in plan["payload"]["steps"]
            and OLD_ACTION not in plan["payload"]["steps"]
        )
        assert plan["payload"]["recommendation"] == CURRENT_ACTION
        assert adapter.feedback and plan["cli_delivery"]["outcome"] == "PASS"
        assert "以退出码2拒绝" in md and "必须抛 ValueError" not in md
        evidence = {v["path"]: v for v in plan["evidence"]}
        for path, needle in (("tasks.py", "def list("), ("cli.py", "store.list(args.status)")):
            ref = evidence[path]
            source = (
                subprocess.check_output([*cmd, "show", f"{sha}:{path}"])
                .decode()
                .splitlines(keepends=True)
            )
            assert "".join(source[ref["start_line"] - 1 : ref["end_line"]]) == ref["excerpt"]
            assert needle in ref["excerpt"]
        with app.state.contract_reviews.store.read() as conn:
            candidate = json.loads(
                conn.exec_driver_sql(
                    "SELECT body FROM planning_candidates WHERE id=?", (plan["candidate_id"],)
                ).scalar_one()
            )
        receipt = candidate["cli_delivery_receipt"]
        assert receipt["binding"]["plan_hash"] == digest(plan["payload"])
        assert (
            candidate["plan"] == plan["payload"]
            and receipt["receipt_hash"] == plan["cli_delivery"]["receipt_hash"]
        )
        (tmp_path / "combined-plan.json").write_text(
            json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (tmp_path / "combined-plan.md").write_text(md, encoding="utf-8")
