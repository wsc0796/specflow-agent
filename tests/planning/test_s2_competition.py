"""Durable queue recovery, reviewer competition and question version conflicts."""

import json
import threading

from test_s2 import Adapter, answer, command, create, get, wait
from test_s2 import app_client as app_client
from test_s2 import fixed_git as fixed_git


def test_unpaused_latest_pending_is_dispatched_after_actual_worker_restart(app_client, fixed_git):
    from specflow.contract_review.worker import ReviewWorker

    entered, release = threading.Event(), threading.Event()
    adapter = Adapter()
    old = []

    def block(data):
        if not old:
            old.append(data["input_id"])
        if data["input_id"] == old[0]:
            entered.set()
            assert release.wait(8)

    adapter.before_response = block
    with app_client() as (client, app):
        domain = app.state.contract_reviews
        worker = ReviewWorker(domain, adapter)
        domain.worker = worker
        worker.start()
        try:
            accepted, _ = create(client, fixed_git)
            key = accepted["planning_id"]
            assert entered.wait(5)
            for index in (2, 3):
                value = get(client, key)
                result = command(
                    client,
                    key,
                    "revisions",
                    {
                        "expected_input_id": value["input_id"],
                        "expected_control_version": value["control_version"],
                        "request": f"持久pending第{index}版。",
                        "reason": "连续保存",
                    },
                    f"pending-{index}",
                )
                assert result.status_code == 202 and result.json()["continuation"] == "pending"
            latest_input = result.json()["input_id"]
            worker.stop_event.set()
        finally:
            release.set()
            worker.close()
        assert get(client, key)["pending_input_id"] == latest_input
    resumed_adapter = Adapter()
    with app_client(resumed_adapter) as (client, app):
        result = wait(client, key)
        assert result["phase"] == "waiting_user" and result["input_id"] == latest_input
        assert all(item["request"] == "持久pending第3版。" for item in resumed_adapter.requests)
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM contract_review_inputs").scalar() == 3
            assert conn.exec_driver_sql("SELECT count(*) FROM contract_review_jobs").scalar() == 2


def test_old_reviewer_accept_is_only_history_after_requirement_changes(app_client, fixed_git):
    adapter = Adapter()
    entered, release = threading.Event(), threading.Event()

    def block_review(data):
        if "candidate_plan" in data and not entered.is_set():
            entered.set()
            assert release.wait(8)

    adapter.before_response = block_review
    with app_client(adapter) as (client, app):
        try:
            accepted, _ = create(client, fixed_git)
            key = accepted["planning_id"]
            wait(client, key)
            assert answer(client, key, "policy").status_code == 202
            wait(client, key)
            assert answer(client, key, "exception").status_code == 202
            assert entered.wait(5)
            previous = get(client, key)
            changed = command(
                client,
                key,
                "revisions",
                {
                    "expected_input_id": previous["input_id"],
                    "expected_control_version": previous["control_version"],
                    "request": "复核中收到新需求。",
                    "reason": "旧批准不能覆盖新要求",
                },
                "review-change",
            )
            assert changed.status_code == 202 and changed.json()["continuation"] == "pending"
            assert client.get(f"/api/v1/planning-requests/{key}/plan").status_code == 404
            release.set()
            latest = wait(client, key, ("delivered",))
            plan = client.get(f"/api/v1/planning-requests/{key}/plan").json()
            assert plan["input_id"] == latest["input_id"] == changed.json()["input_id"]
            assert plan["payload"]["goal"] == "复核中收到新需求。"
            with app.state.contract_reviews.store.read() as conn:
                reviews = list(
                    conn.exec_driver_sql(
                        "SELECT c.status,c.body,j.input_id FROM contract_review_calls c "
                        "JOIN contract_review_steps s ON s.id=c.step_id JOIN con"
                        "tract_review_jobs j ON j.id=c.job_id "
                        "WHERE s.role='review' ORDER BY c.rowid"
                    ).mappings()
                )
                assert len(reviews) == 2 and reviews[0]["status"] == "response_recorded"
                assert json.loads(reviews[0]["body"])["acceptance"] is None
                assert reviews[0]["input_id"] != reviews[1]["input_id"]
                assert conn.exec_driver_sql("SELECT count(*) FROM planning_reviews").scalar() == 1
        finally:
            release.set()


def test_question_revision_conflict_and_idempotency_precede_view_checks(app_client, fixed_git):
    class ChangedQuestion(Adapter):
        def action(self, data):
            question = next((item for item in data["questions"] if item["id"] == "policy"), None)
            if question and question["revision"] == 1:
                value = {key: value for key, value in question.items() if key != "revision"}
                value["prompt"] = "是否只对指定已有用户补齐？"
                return self.wrap("ask_questions", questions=[value])
            return super().action(data)

    with app_client(ChangedQuestion()) as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        previous = wait(client, key)
        questions = client.get(f"/api/v1/planning-requests/{key}/questions").json()
        assert next(item for item in questions["items"] if item["id"] == "policy")["revision"] == 2
        assert (
            answer(client, key, "policy", expected=previous).json()["error"]["code"]
            == "QUESTION_VERSION_CONFLICT"
        )
        body = {
            "expected_input_id": previous["input_id"],
            "expected_control_version": previous["control_version"],
            "answers": [
                {"question_id": "policy", "question_revision": 2, "text": "只补指定用户。"}
            ],
        }
        first = command(client, key, "answers", body, "correct-revision")
        assert first.status_code == 202
        assert command(client, key, "answers", body, "correct-revision").json() == first.json()
        body["answers"][0]["text"] = "不同内容"
        assert (
            command(client, key, "answers", body, "correct-revision").json()["error"]["code"]
            == "IDEMPOTENCY_KEY_REUSED"
        )


def test_full_dispatch_queue_keeps_valid_partial_answer_as_pending(app_client, fixed_git):
    with app_client(Adapter()) as (client, app):
        accepted, body = create(client, fixed_git)
        key = accepted["planning_id"]
        previous = wait(client, key)
        app.state.contract_reviews.worker.close()
        for index in range(20):
            result = client.post(
                "/api/v1/planning-requests",
                json=body,
                headers={"Idempotency-Key": "queued-" + str(index)},
            )
            assert result.status_code == 202, result.text
        response = answer(client, key, "policy", expected=previous)
        assert response.status_code == 202, response.text
        assert response.json()["continuation"] == "pending" and response.json()["job_id"] is None
        current = get(client, key)
        assert current["pending_input_id"] == response.json()["input_id"]
        assert current["input_id"] != previous["input_id"]
