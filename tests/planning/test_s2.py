"""S2 through actual HTTP routes and background Worker; only model I/O is controlled."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from test_s1 import fixed_git as fixed_git

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import ReviewError, canonical
from specflow.contract_review.provider import ProviderFailure
from specflow.contract_review.worker import ReviewWorker

PROFILE = {
    "profile_id": "s2-test",
    "engine_version": "planning-engine.s2",
    "protocol_version": "planning.s2.v1",
}


class Adapter:
    execution_mode = "test"

    def __init__(self):
        self.requests = []
        self.before_response = None

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        self.requests.append(data)
        if self.before_response:
            self.before_response(data)
        if "candidate_plan" in data and "revision_feedback" not in data:
            value = {
                "schema_version": "planning-review.s1.v1",
                "candidate_id": data["candidate_id"],
                "candidate_hash": data["candidate_hash"],
                "input_id": data["input_id"],
                "rules_version": data["rules_version"],
                "basis_sequence": data["basis_sequence"],
                "outcome": "accept",
                "issues": [],
            }
        else:
            value = self.action(data)
        return {"content": canonical(value), "usage": {"input_tokens": 3, "output_tokens": 4}}

    @staticmethod
    def wrap(action, **values):
        return {"schema_version": "planning.s2.v1", "action": action, **values}

    def action(self, data):
        if not data["observations"]:
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "read_file",
                    "path": "settings.ts",
                    "start_line": 1,
                    "end_line": 10,
                },
            )
        if not data["questions"]:
            return self.wrap(
                "ask_questions",
                questions=[
                    {
                        "id": "policy",
                        "prompt": "是否补齐已有用户？",
                        "consequences": "决定已有用户处理范围。",
                        "options": ["补齐", "不补齐"],
                        "reason": "源码不能代替本次业务范围决定。",
                    },
                    {
                        "id": "exception",
                        "prompt": "是否允许管理员例外？",
                        "consequences": "决定例外任务边界。",
                        "options": ["允许", "禁止"],
                        "reason": "需要明确政策。",
                    },
                ],
                todos=[
                    self.todo("independent"),
                    self.todo("policy_work", ["policy"]),
                    self.todo("exception_work", ["exception"]),
                ],
            )
        answers = {item["question_id"] for item in data["answers"]}
        unknown = {item["id"] for item in data["questions"] if item["status"] == "open"} - answers
        if unknown and not data["published_plan_id"]:
            return self.wrap("propose_plan", delivery="partial", plan=self.plan(data, unknown))
        pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
        if data["ready_todo_ids"] or pending:
            return self.wrap(
                "record_progress",
                conclusions=[
                    {
                        "id": "c1",
                        "statement": "独立源码调查与政策决定分开处理。",
                        "evidence_refs": self.refs(data),
                    }
                ],
                todos=[
                    {**item, "status": "done"}
                    for item in data["todos"]
                    if item["id"] in data["ready_todo_ids"]
                ],
                dispositions=[
                    {
                        "item_id": item["item_id"],
                        "outcome": "cancelled"
                        if "取消第二项" in data["request"] and item["item_id"] == "work_item:w2"
                        else "kept",
                        "reason": "按当前需求和已答政策复核；明确取消项不再实施。",
                    }
                    for item in pending
                ],
            )
        return self.wrap("propose_plan", delivery="complete", plan=self.plan(data, set()))

    @staticmethod
    def todo(key, questions=()):
        return {
            "id": key,
            "objective": "调查" + key,
            "finish_condition": "读到依据并给出外显结论。",
            "question_ids": list(questions),
            "status": "pending",
        }

    @staticmethod
    def refs(data):
        return [
            data["input_id"],
            *[
                item["evidence_id"]
                for observation in data["observations"]
                for item in observation["result"].get("evidence", [])
            ],
        ]

    def plan(self, data, unknown):
        refs = self.refs(data)
        acceptance = {
            "criterion": "需求范围、现有值与权限边界符合已确认政策。",
            "method": "实现后执行对应正反例；当前未执行。",
            "evidence_refs": refs,
        }
        items = []
        for key, question in (("w1", "policy"), ("w2", "exception")):
            if key == "w2" and "取消第二项" in data["request"]:
                continue
            blocked = [question] if question in unknown else []
            items.append(
                {
                    "id": key,
                    "title": "实施" + key,
                    "purpose": "满足当前已确认范围。",
                    "locations": ["拟修改：settings.ts"],
                    "depends_on": ["w1"] if key == "w2" else [],
                    "blockers": blocked,
                    "readiness": "blocked" if blocked else "ready",
                    "evidence_refs": refs,
                    "acceptance": [acceptance],
                    "execution_authorized": False,
                }
            )
        return {
            "schema_version": "planning-plan.s2.v1",
            "goal": data["request"],
            "constraints": ["不改变未授权对象权限，不实际执行任务。"],
            "existing_behavior": ["固定Git正文已通过工具读取。"],
            "recommendation": "按当前答案确定范围后实施。",
            "scope": ["当前请求及逐项复核后的实施任务。"],
            "failure_and_rollback": ["失败保留原值并记录待处理项。"],
            "steps": [],
            "work_items": items,
            "blockers": sorted(unknown),
            "remaining_scope": ["等待尚未回答的政策。"] if unknown else [],
            "changes": ["依据当前input整体复核；" + data["request"]],
            "evidence_refs": refs,
            "acceptance": [acceptance],
            "limitations": ["可控替身仅验证工程合同，业务验证NOT_RUN。"],
        }


@pytest.fixture
def app_client(tmp_path, fixed_git):
    @contextmanager
    def start(adapter=None, **profile):
        app = create_app(
            f"sqlite:///{(tmp_path / 's2.sqlite').as_posix()}",
            tmp_path / "artifacts",
            ApiSecurity(api_key="s2-key", allowed_repository_roots=(str(tmp_path),)),
            include_run_api=False,
            planning_profiles={"s2-test": {**PROFILE, **profile}},
            contract_review_adapter=adapter,
        )
        with TestClient(app) as client:
            client.headers["X-API-Key"] = "s2-key"
            yield client, app

    return start


def create(client, fixed_git):
    root, sha = fixed_git
    project = client.post("/api/v1/projects", json={"name": "S2", "repository_path": str(root)})
    assert project.status_code == 201, project.text
    body = {
        "project_id": project.json()["id"],
        "request": "设计新增功能，已有用户与管理员例外待澄清。",
        "execution_profile_id": "s2-test",
        "source": {"kind": "git_commit", "commit_sha": sha},
    }
    result = client.post(
        "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "create"}
    )
    assert result.status_code == 202, result.text
    return result.json(), body


def get(client, key):
    response = client.get("/api/v1/planning-requests/" + key)
    assert response.status_code == 200, response.text
    return response.json()


def wait(client, key, phases=("waiting_user", "delivered")):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        value = get(client, key)
        if value["phase"] in phases:
            return value
        if value["phase"] in ("blocked_runtime", "failed") and value["phase"] not in phases:
            pytest.fail(canonical(value))
        time.sleep(0.02)
    pytest.fail(canonical(value))


def command(client, key, operation, payload, idempotency):
    return client.post(
        f"/api/v1/planning-requests/{key}/{operation}",
        json=payload,
        headers={"Idempotency-Key": idempotency},
    )


def answer(client, key, question, *, expected=None, idempotency=None):
    value = expected or get(client, key)
    response = command(
        client,
        key,
        "answers",
        {
            "expected_input_id": value["input_id"],
            "expected_control_version": value["control_version"],
            "answers": [
                {"question_id": question, "question_revision": 1, "text": "明确允许本项。"}
            ],
        },
        idempotency or question,
    )
    return response


def test_partial_answers_to_general_plan_through_api_worker(app_client, fixed_git):
    adapter = Adapter()
    with app_client(adapter) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        first = wait(client, key)
        assert first["phase"] == "waiting_user" and first["unresolved_question_ids"] == [
            "exception",
            "policy",
        ]
        questions = client.get(f"/api/v1/planning-requests/{key}/questions").json()
        assert len(questions["items"]) == 2
        initial_plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
        assert initial_plan["status"] == "partial" and not initial_plan["job_finished"]
        assert any(item["ready_todo_ids"] == ["independent"] for item in adapter.requests)
        response = answer(client, key, "policy", expected=first)
        assert response.status_code == 202, response.text
        assert answer(client, key, "policy", expected=first).json() == response.json()
        second = wait(client, key)
        assert second["input_id"] != first["input_id"] and second["unresolved_question_ids"] == [
            "exception"
        ]
        assert (
            answer(client, key, "exception", expected=first, idempotency="stale").status_code == 409
        )
        assert answer(client, key, "exception", expected=second).status_code == 202
        final = wait(client, key, ("delivered",))
        plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
        assert plan["status"] == "complete" and all(
            item["readiness"] == "ready" for item in plan["payload"]["work_items"]
        )
        assert "settings_entry" not in plan["payload"]
        rendered = client.get(f"/api/v1/planning-requests/{key}/plan?format=markdown")
        assert plan["plan_id"] in rendered.text and "execution_authorized=false" in rendered.text
        history = client.get(f"/api/v1/planning-requests/{key}/plans").json()
        assert len(history["items"]) == 3 and history["items"][0]["applicability"] == "historical"
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_answers").scalar() == 2
            assert conn.exec_driver_sql("SELECT count(*) FROM contract_review_inputs").scalar() == 3
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_reviews").scalar() == 1
        assert final["budget"]["model_calls"] > first["budget"]["model_calls"]


def test_running_revision_keeps_late_original_result_out_of_new_checkpoint(app_client, fixed_git):
    adapter = Adapter()
    entered, release = threading.Event(), threading.Event()
    original_input = []

    def blocked(data):
        if not original_input:
            original_input.append(data["input_id"])
            entered.set()
            assert release.wait(8)

    adapter.before_response = blocked
    with app_client(adapter) as (client, app):
        try:
            accepted, _ = create(client, fixed_git)
            key = accepted["planning_id"]
            assert entered.wait(5)
            value = get(client, key)
            revision = command(
                client,
                key,
                "revisions",
                {
                    "expected_input_id": value["input_id"],
                    "expected_control_version": value["control_version"],
                    "request": "新的需求范围。",
                    "reason": "范围变化",
                },
                "revision",
            )
            assert revision.status_code == 202, revision.text
            assert (
                revision.json()["continuation"] == "pending" and revision.json()["job_id"] is None
            )
            assert get(client, key)["current_plan_id"] is None
            release.set()
            latest = wait(client, key)
            assert (
                latest["phase"] == "waiting_user"
                and latest["input_id"] == revision.json()["input_id"]
            )
            with app.state.contract_reviews.store.read() as conn:
                old = (
                    conn.exec_driver_sql(
                        "SELECT * FROM contract_review_calls ORDER BY rowid LIMIT 1"
                    )
                    .mappings()
                    .one()
                )
                assert (
                    old["status"] == "response_recorded"
                    and json.loads(old["body"])["acceptance"] is None
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM contract_review_jobs WHERE status "
                        "IN ('queued','running')"
                    ).scalar()
                    == 0
                )
                cp, state = app.state.contract_reviews.planning.checkpoint(conn, key)
                assert old["id"] not in [item["call_id"] for item in state["observations"]]
            assert latest["budget"]["model_calls"] == len(adapter.requests)
        finally:
            release.set()


def test_concurrent_answers_have_one_winner_and_do_not_lose_other_question(app_client, fixed_git):
    with app_client(Adapter()) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        previous = wait(client, key)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    lambda args: answer(
                        client, key, args[0], expected=previous, idempotency=args[1]
                    ),
                    [("policy", "a"), ("exception", "b")],
                )
            )
        assert sorted(item.status_code for item in results) == [202, 409]
        latest = wait(client, key)
        assert len(latest["unresolved_question_ids"]) == 1
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_answers").scalar() == 1


def test_persistent_pending_and_pause_survive_worker_restart(app_client, fixed_git):
    with app_client() as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        value = get(client, key)
        pause = command(
            client,
            key,
            "pause",
            {
                "expected_input_id": value["input_id"],
                "expected_control_version": value["control_version"],
                "reason": "暂存后再执行",
            },
            "pause",
        )
        assert pause.status_code == 202
        value = get(client, key)
        revision = command(
            client,
            key,
            "revisions",
            {
                "expected_input_id": value["input_id"],
                "expected_control_version": value["control_version"],
                "request": "暂停中已保存的新需求。",
                "reason": "修订",
            },
            "paused-revision",
        )
        assert revision.status_code == 202 and revision.json()["job_id"] is None
        saved = revision.json()
    with app_client(Adapter()) as (client, app):
        value = get(client, key)
        assert value["phase"] == "paused" and value["pending_input_id"] == saved["input_id"]
        resume = command(
            client,
            key,
            "resume",
            {
                "expected_input_id": value["input_id"],
                "expected_control_version": value["control_version"],
                "reason": "明确继续",
            },
            "resume",
        )
        assert resume.status_code == 202
        final = wait(client, key)
        assert final["input_id"] == saved["input_id"] and final["phase"] == "waiting_user"


def test_continuous_inputs_inherit_processed_and_unprocessed_responsibilities(
    app_client, fixed_git
):
    entered, release = threading.Event(), threading.Event()

    class HalfReview(Adapter):
        def action(self, data):
            if data["answers"] and "第三版" not in data["request"]:
                pending = [item for item in data["inheritance"] if item["outcome"] == "pending"]
                kept = [item for item in data["inheritance"] if item["outcome"] == "kept"]
                if kept and pending:
                    entered.set()
                    assert release.wait(8)
                elif pending:
                    return self.wrap(
                        "record_progress",
                        dispositions=[
                            {
                                "item_id": pending[0]["item_id"],
                                "outcome": "kept",
                                "reason": "已复核第一项，其他尚待复核。",
                            }
                        ],
                    )
            return super().action(data)

    with app_client(HalfReview()) as (client, app):
        try:
            accepted, _ = create(client, fixed_git)
            key = accepted["planning_id"]
            first = wait(client, key)
            assert answer(client, key, "policy", expected=first).status_code == 202
            assert entered.wait(5)
            middle = get(client, key)
            assert any(item["outcome"] == "pending" for item in middle["inheritance"].values())
            assert any(item["outcome"] == "kept" for item in middle["inheritance"].values())
            changed = command(
                client,
                key,
                "revisions",
                {
                    "expected_input_id": middle["input_id"],
                    "expected_control_version": middle["control_version"],
                    "request": "第三版要求整体重审。",
                    "reason": "连续变更",
                },
                "third",
            )
            assert changed.status_code == 202
            latest = get(client, key)
            assert set(latest["inheritance"]) == set(middle["inheritance"])
            assert any(
                item.get("previous_outcome") == "kept" for item in latest["inheritance"].values()
            )
            assert any(
                item.get("previous_outcome") == "pending" for item in latest["inheritance"].values()
            )
            release.set()
            assert wait(client, key)["input_id"] == changed.json()["input_id"]
        finally:
            release.set()


@pytest.mark.parametrize("failure", [False, True])
def test_old_unknown_or_failed_call_never_replaces_new_phase(app_client, fixed_git, failure):
    entered, release = threading.Event(), threading.Event()
    adapter = Adapter()
    old_input = []

    def blocked(data):
        if not old_input:
            old_input.append(data["input_id"])
        if data["input_id"] == old_input[0]:
            entered.set()
            assert release.wait(8)
            if failure:
                raise ProviderFailure("CONTROLLED_OLD_FAILURE", remote_outcome="known")

    adapter.before_response = blocked
    with app_client(adapter, model_timeout_seconds=0.05 if not failure else 5.0) as (client, app):
        try:
            accepted, _ = create(client, fixed_git)
            key = accepted["planning_id"]
            assert entered.wait(5)
            if not failure:
                old = wait(client, key, ("blocked_runtime",))
                assert old["reason"] == "CALL_RESULT_UNKNOWN"
                with app.state.contract_reviews.store.read() as conn:
                    slot = conn.exec_driver_sql(
                        "SELECT slot_call_id FROM contract_review_runtime"
                    ).scalar()
                    assert (
                        slot
                        and conn.exec_driver_sql(
                            "SELECT status FROM contract_review_calls WHERE id=?", (slot,)
                        ).scalar()
                        == "UNKNOWN"
                    )
            current = get(client, key)
            changed = command(
                client,
                key,
                "revisions",
                {
                    "expected_input_id": current["input_id"],
                    "expected_control_version": current["control_version"],
                    "request": "新的输入仍需政策澄清。",
                    "reason": "替代旧输入",
                },
                "change",
            )
            assert changed.status_code == 202 and changed.json()["job_id"] is None
            assert get(client, key)["budget"]["model_calls"] == 1
            release.set()
            latest = wait(client, key)
            assert (
                latest["phase"] == "waiting_user" and latest["reason"] != "CONTROLLED_OLD_FAILURE"
            )
            with app.state.contract_reviews.store.read() as conn:
                old_call = (
                    conn.exec_driver_sql(
                        "SELECT * FROM contract_review_calls ORDER BY rowid LIMIT 1"
                    )
                    .mappings()
                    .one()
                )
                body = json.loads(old_call["body"])
                assert body["acceptance"] is None
                if failure:
                    assert (
                        old_call["status"] == "failed"
                        and body["failure"]["code"] == "CONTROLLED_OLD_FAILURE"
                    )
                else:
                    assert body["was_unknown"] and body["result"] is not None
            assert latest["budget"]["model_calls"] == len(adapter.requests)
        finally:
            release.set()


def test_cancel_rejects_changes_and_restart_preserves_budget_and_history(app_client, fixed_git):
    with app_client(Adapter()) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        previous = wait(client, key)
        restart = command(
            client,
            key,
            "restart",
            {
                "expected_input_id": previous["input_id"],
                "expected_control_version": previous["control_version"],
                "reason": "明确从当前合法输入重做调查。",
            },
            "restart",
        )
        assert restart.status_code == 202, restart.text
        assert (
            restart.json()["restart_of_input_id"] == previous["input_id"]
            and restart.json()["restart_id"]
        )
        current = wait(client, key)
        assert current["input_id"] != previous["input_id"]
        assert current["budget"]["model_calls"] > previous["budget"]["model_calls"]
        cancel_body = {
            "expected_input_id": current["input_id"],
            "expected_control_version": current["control_version"],
            "reason": "取消本需求。",
        }
        cancelled = command(client, key, "cancel", cancel_body, "cancel")
        assert cancelled.status_code == 202 and cancelled.json()["continuation"] == "none"
        assert command(client, key, "cancel", cancel_body, "cancel").json() == cancelled.json()
        value = get(client, key)
        assert value["phase"] == "cancelled" and value["pending_input_id"] is None
        assert (
            answer(client, key, "policy", expected=value).json()["error"]["code"]
            == "PLANNING_CANCELLED"
        )
        assert (
            command(
                client,
                key,
                "restart",
                {
                    "expected_input_id": value["input_id"],
                    "expected_control_version": value["control_version"],
                    "reason": "尝试复活",
                },
                "revive",
            ).status_code
            == 409
        )
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM contract_review_inputs").scalar() == 2


def test_revision_invalidates_current_and_cancelled_work_does_not_revive(app_client, fixed_git):
    with app_client(Adapter()) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        wait(client, key)
        assert answer(client, key, "policy").status_code == 202
        wait(client, key)
        assert answer(client, key, "exception").status_code == 202
        previous = wait(client, key, ("delivered",))
        plan_id = previous["current_plan_id"]
        changed = command(
            client,
            key,
            "revisions",
            {
                "expected_input_id": previous["input_id"],
                "expected_control_version": previous["control_version"],
                "request": "取消第二项，其他要求整体复核。",
                "reason": "同SHA新范围",
            },
            "remove",
        )
        assert changed.status_code == 202
        final = wait(client, key, ("delivered",))
        payload = client.get(f"/api/v1/planning-requests/{key}/plan").json()["payload"]
        assert [item["id"] for item in payload["work_items"]] == ["w1"]
        assert final["inheritance"]["work_item:w2"]["outcome"] == "cancelled"
        assert client.get(f"/api/v1/planning-requests/{key}/plans/{plan_id}").status_code == 200
        another = command(
            client,
            key,
            "revisions",
            {
                "expected_input_id": final["input_id"],
                "expected_control_version": final["control_version"],
                "request": "再次改变其他描述。",
                "reason": "连续变化",
            },
            "another",
        )
        assert another.status_code == 202
        blocked = wait(client, key, ("blocked_runtime",))
        assert blocked["reason"] == "CANCELLED_ITEM_REVIVED" and blocked["current_plan_id"] is None


def test_publication_failure_rolls_back_plan_checkpoint_and_pointer(
    app_client, fixed_git, monkeypatch
):
    with app_client() as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        domain = app.state.contract_reviews
        original = domain.store.event
        fired = []

        def injected(conn, review, input_id, job, event_type, payload, **links):
            if event_type == "planning_published" and not fired:
                fired.append(True)
                raise ReviewError(
                    "EVIDENCE_PERSISTENCE_FAILED", "Injected publication transaction rollback"
                )
            return original(conn, review, input_id, job, event_type, payload, **links)

        worker = ReviewWorker(domain, Adapter())
        domain.worker = worker
        try:
            with monkeypatch.context() as fault:
                fault.setattr(domain.store, "event", injected)
                worker.start()
                failed = wait(client, key, ("blocked_runtime",))
                assert fired and failed["current_plan_id"] is None
                with domain.store.read() as conn:
                    assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 0
                    cp, state = domain.planning.checkpoint(conn, key)
                    assert state["candidate_id"] and not state.get("last_plan_id")
            resume = command(
                client,
                key,
                "resume",
                {
                    "expected_input_id": failed["input_id"],
                    "expected_control_version": failed["control_version"],
                    "reason": "事务故障排除后恢复。",
                },
                "resume",
            )
            assert resume.status_code == 202
            assert wait(client, key)["phase"] == "waiting_user"
            with domain.store.read() as conn:
                assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 1
        finally:
            worker.close()
