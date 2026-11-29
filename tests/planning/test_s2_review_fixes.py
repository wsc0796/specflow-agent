"""Counterexamples from the independent S2 review, driven through API/Worker."""

import threading

from test_s2 import Adapter, answer, command, create, get, wait
from test_s2 import app_client as app_client
from test_s2 import fixed_git as fixed_git


def test_complete_rejects_a_blocked_work_item_even_for_nonblocking_question(app_client, fixed_git):
    class BlockedTask(Adapter):
        def action(self, data):
            if not data["observations"]:
                return super().action(data)
            if not data["questions"]:
                return self.wrap(
                    "ask_questions",
                    questions=[
                        {
                            "id": "advisory",
                            "prompt": "该任务需要哪种例外政策？",
                            "consequences": "影响该任务实现。",
                            "options": ["A", "B"],
                            "blocking": False,
                            "reason": "局部问题，不阻断其他调查。",
                        }
                    ],
                    todos=[self.todo("independent")],
                )
            if data["ready_todo_ids"]:
                return self.wrap(
                    "record_progress", todos=[{**item, "status": "done"} for item in data["todos"]]
                )
            plan = self.plan(data, set())
            plan["work_items"][0].update(blockers=["advisory"], readiness="blocked")
            return self.wrap("propose_plan", delivery="complete", plan=plan)

    with app_client(BlockedTask()) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        result = wait(client, key, ("delivered", "blocked_runtime"))
        assert result["phase"] == "blocked_runtime" and result["reason"] == "PLAN_NOT_READY"
        assert result["current_plan_id"] is None


def extra_task(adapter, data, plan):
    item = {**plan["work_items"][0], "id": "w_new", "title": "候选新增任务", "depends_on": []}
    plan["work_items"].append(item)
    return plan


def test_accepted_unpublished_candidate_tasks_are_inherited_on_revision(app_client, fixed_git):
    class DraftTask(Adapter):
        def plan(self, data, unknown):
            plan = super().plan(data, unknown)
            return extra_task(self, data, plan) if not unknown else plan

    adapter = DraftTask()
    entered, release = threading.Event(), threading.Event()

    def blocked(data):
        if "candidate_plan" in data and not entered.is_set():
            entered.set()
            assert release.wait(8)

    adapter.before_response = blocked
    with app_client(adapter) as (client, app):
        try:
            accepted, _ = create(client, fixed_git)
            key = accepted["planning_id"]
            wait(client, key)
            assert answer(client, key, "policy").status_code == 202
            wait(client, key)
            assert answer(client, key, "exception").status_code == 202
            assert entered.wait(5)
            value = get(client, key)
            response = command(
                client,
                key,
                "revisions",
                {
                    "expected_input_id": value["input_id"],
                    "expected_control_version": value["control_version"],
                    "request": "变更后仍须复核草稿新增项。",
                    "reason": "复核中改变需求",
                },
                "draft-change",
            )
            assert response.status_code == 202
            current = get(client, key)
            assert current["inheritance"]["work_item:w_new"]["outcome"] == "pending"
            release.set()
            assert wait(client, key, ("delivered",))["input_id"] == response.json()["input_id"]
        finally:
            release.set()


def test_earlier_partial_task_is_not_lost_when_later_partial_omits_it(app_client, fixed_git):
    class PartialTask(Adapter):
        def __init__(self):
            super().__init__()
            self.extra_partial = set()

        def action(self, data):
            if (
                data["published_plan_id"]
                and data["ready_todo_ids"]
                and data["input_id"] not in self.extra_partial
            ):
                self.extra_partial.add(data["input_id"])
                unknown = {item["id"] for item in data["questions"]} - {
                    item["question_id"] for item in data["answers"]
                }
                return self.wrap(
                    "propose_plan", delivery="partial", plan=super().plan(data, unknown)
                )
            return super().action(data)

        def plan(self, data, unknown):
            plan = super().plan(data, unknown)
            return (
                extra_task(self, data, plan) if unknown and not data["published_plan_id"] else plan
            )

    with app_client(PartialTask()) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        value = wait(client, key)
        assert len(client.get(f"/api/v1/planning-requests/{key}/plans").json()["items"]) == 2
        assert answer(client, key, "policy", expected=value).status_code == 202
        latest = wait(client, key, ("waiting_user", "blocked_runtime"))
        assert "work_item:w_new" in latest["inheritance"]
