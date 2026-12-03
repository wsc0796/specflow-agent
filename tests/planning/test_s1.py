"""Real API -> worker -> Git tools -> transactional checkpoint -> review -> publication."""

import json
import os
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import FrozenInstanceError

import pytest
from fastapi.testclient import TestClient

from specflow.api_security import ApiSecurity
from specflow.app_factory import create_app
from specflow.contract_review.common import ReviewError, canonical
from specflow.contract_review.worker import ReviewWorker
from specflow.planning.acceptance import ValidatedDelta, accept_result_in_tx
from specflow.planning.demo import ControlledPlanningAdapter
from specflow.planning.plans import publish_plan_in_tx
from specflow.planning.protocol import ACTION
from specflow.planning.runner import PlanningRunner

PROFILE = {"profile_id": "s1-test"}


@pytest.fixture
def fixed_git(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
        GIT_AUTHOR_DATE="2026-01-01T00:00:00Z",
        GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
    )

    def git(*arguments):
        return (
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "commit.gpgsign=false",
                    *arguments,
                ],
                env=env,
                capture_output=True,
                check=True,
                timeout=10,
            )
            .stdout.decode()
            .strip()
        )

    git("init", "-q")
    (root / "settings.ts").write_text(
        "export const settings = { adminRequired: true };\n", encoding="utf-8"
    )
    (root / "readme.md").write_text(
        "Open Settings with configuration permission.\n", encoding="utf-8"
    )
    (root / "binary.dat").write_bytes(b"\x00\x80data")
    (root / "large.txt").write_bytes(b"x" * (512 * 1024 + 1))
    (root / "many.txt").write_text("settings match\n" * 21, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "Fixed planning fixture")
    return root, git("rev-parse", "HEAD")


@pytest.fixture
def application(tmp_path, fixed_git):
    root, sha = fixed_git

    @contextmanager
    def start(adapter=None, *, profile=None, read_only=False):
        app = create_app(
            f"sqlite:///{(tmp_path / 'planning.sqlite').as_posix()}",
            tmp_path / "artifacts",
            ApiSecurity(api_key="test-key", allowed_repository_roots=(str(tmp_path),)),
            include_run_api=False,
            planning_profiles={"s1-test": {**PROFILE, **(profile or {})}},
            planning_read_only=read_only,
            contract_review_adapter=adapter,
        )
        with TestClient(app) as client:
            client.headers["X-API-Key"] = "test-key"
            yield client, app

    return start


def submit(client, root, sha, key="create"):
    project = client.post(
        "/api/v1/projects", json={"name": "S1 fixed Git", "repository_path": str(root)}
    )
    assert project.status_code == 201, project.text
    body = {
        "project_id": project.json()["id"],
        "request": "调查现有设置与权限，给出配置步骤及验收。",
        "source": {"kind": "git_commit", "commit_sha": sha},
        "execution_profile_id": "s1-test",
    }
    response = client.post("/api/v1/planning-requests", json=body, headers={"Idempotency-Key": key})
    assert response.status_code == 202, response.text
    return response.json(), body


def wait(client, planning_id):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        response = client.get("/api/v1/planning-requests/" + planning_id)
        assert response.status_code == 200, response.text
        value = response.json()
        if value["status"] in ("completed", "failed"):
            return value
        time.sleep(0.02)
    pytest.fail("Worker did not finish: " + canonical(value))


def test_api_to_plan_with_zero_work_items_and_type_isolation(application, fixed_git):
    adapter = ControlledPlanningAdapter()
    with application(adapter) as (client, app):
        accepted, body = submit(client, *fixed_git)
        planning_id = accepted["planning_id"]
        repeated = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "create"}
        )
        assert repeated.json() == accepted
        assert wait(client, planning_id)["status"] == "completed"
        envelope = client.get(f"/api/v1/planning-requests/{planning_id}/plan").json()
        assert envelope["payload"]["work_items"] == []
        assert any(item["path"] == "settings.ts" for item in envelope["evidence"])
        markdown = client.get(f"/api/v1/planning-requests/{planning_id}/plan?format=markdown")
        assert envelope["plan_id"] in markdown.text and "NOT_RUN" in markdown.text
        assert client.get(f"/api/v1/contract-reviews/{planning_id}").status_code == 404
        assert (
            client.post(f"/api/v1/planning-requests/{planning_id}/answers", json={}).status_code
            == 422
        )
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_source_blobs").scalar()
                > 0
            )
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_reviews").scalar() == 1
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_reports").scalar() == 0
            )


@pytest.mark.parametrize(
    "outcomes,expected,rounds",
    [
        (["revise", "accept"], "completed", 2),
        (["reject"], "failed", 1),
        (["revise", "revise"], "failed", 2),
    ],
)
def test_bounded_review(application, fixed_git, outcomes, expected, rounds):
    with application(ControlledPlanningAdapter(review_outcomes=outcomes)) as (client, app):
        accepted, _ = submit(client, *fixed_git)
        assert wait(client, accepted["planning_id"])["status"] == expected
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_reviews").scalar() == rounds
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == int(
                expected == "completed"
            )


def test_invalid_reference_cannot_publish(application, fixed_git):
    with application(ControlledPlanningAdapter(invalid_refs=True)) as (client, app):
        accepted, _ = submit(client, *fixed_git)
        value = wait(client, accepted["planning_id"])
        assert value["error_code"] == "PLAN_EVIDENCE_INVALID"
        assert value["current_plan_id"] is None


def test_review_budget_is_not_implicit_approval(application, fixed_git):
    with application(ControlledPlanningAdapter(), profile={"model_call_limit": 4}) as (client, app):
        accepted, _ = submit(client, *fixed_git)
        value = wait(client, accepted["planning_id"])
        assert value["error_code"] == "BUDGET_EXHAUSTED"
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_candidates").scalar() == 1
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_reviews").scalar() == 0


def test_auth_and_intake_reject_extra_scope(application, fixed_git):
    with application() as (client, app):
        client.headers.pop("X-API-Key")
        assert client.get("/api/v1/planning-requests/missing").status_code == 401
        client.headers["X-API-Key"] = "test-key"
        accepted, body = submit(client, *fixed_git)
        assert client.get("/api/v1/planning-requests/missing").status_code == 404
        extra = {**body, "answers": []}
        assert (
            client.post(
                "/api/v1/planning-requests", json=extra, headers={"Idempotency-Key": "extra"}
            ).status_code
            == 422
        )
        mismatch = {**body, "request": "other"}
        assert (
            client.post(
                "/api/v1/planning-requests", json=mismatch, headers={"Idempotency-Key": "create"}
            ).status_code
            == 409
        )


def test_source_limits_pagination_and_unknown_binary(application, fixed_git):
    with application() as (client, app):
        accepted, _ = submit(client, *fixed_git)
        domain = app.state.contract_reviews
        with domain.store.read() as conn:
            catalog = json.loads(
                conn.exec_driver_sql("SELECT manifest FROM contract_review_snapshots").scalar()
            )
        tool = domain.planning.sources
        page = tool.execute(catalog, {"tool": "list_tree", "cursor": 0, "limit": 1})
        assert page["total"] == 5 and page["next_cursor"] == 1 and page["truncated"]
        binary = tool.execute(
            catalog, {"tool": "read_file", "path": "binary.dat", "start_line": 1, "end_line": 5}
        )
        assert binary["status"] == "not_utf8" and not binary["evidence"]
        large = tool.execute(
            catalog, {"tool": "read_file", "path": "large.txt", "start_line": 1, "end_line": 5}
        )
        assert large["status"] == "oversized"
        search = tool.execute(
            catalog, {"tool": "search", "query": "settings", "cursor": 0, "limit": 1}
        )
        assert search["truncated"] and search["coverage_end"] == 1
        with pytest.raises(ReviewError, match="路径不在"):
            tool.execute(
                catalog, {"tool": "read_file", "path": "../outside", "start_line": 1, "end_line": 5}
            )


def pump(app, adapter):
    domain = app.state.contract_reviews
    worker = ReviewWorker(domain, adapter)
    domain.worker = worker
    worker.ledger.start()
    context = worker.ledger.claim()
    assert context is not None
    worker._run_job(context)
    return worker, context


@pytest.mark.parametrize("failure_point", ["before_accept", "after_accept", "before_publish"])
def test_same_input_resume_preserves_calls_budget_and_atomic_progress(
    application, fixed_git, monkeypatch, failure_point
):
    adapter = ControlledPlanningAdapter()
    with application() as (client, app):
        accepted, _ = submit(client, *fixed_git)
        domain = app.state.contract_reviews
        original_event, original_accept = domain.store.event, PlanningRunner.accept
        fired = []

        def event(conn, review, input_id, job, event_type, payload, **links):
            if not fired and (
                failure_point == "before_accept"
                and event_type == "planning_result_accepted"
                and payload["kind"] == "tool"
                or failure_point == "before_publish"
                and event_type == "planning_published"
            ):
                fired.append(True)
                raise ReviewError("EVIDENCE_PERSISTENCE_FAILED", "Injected transaction failure")
            return original_event(conn, review, input_id, job, event_type, payload, **links)

        def after_accept(runner, call_id, result, kind, value, sequence):
            receipt = original_accept(runner, call_id, result, kind, value, sequence)
            if not fired and failure_point == "after_accept" and kind == "tool":
                fired.append(True)
                raise ReviewError("INTERRUPTED", "Injected after-commit interruption")
            return receipt

        with monkeypatch.context() as fault:
            fault.setattr(domain.store, "event", event)
            fault.setattr(PlanningRunner, "accept", after_accept)
            worker, context = pump(app, adapter)
        assert fired
        first = client.get("/api/v1/planning-requests/" + accepted["planning_id"]).json()
        assert first["status"] == "failed" and first["current_plan_id"] is None
        with domain.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 0
            cp, state = domain.planning.checkpoint(conn, accepted["planning_id"])
            if failure_point == "before_accept":
                assert cp["sequence"] == 1 and not state["observations"]
                assert (
                    conn.exec_driver_sql("SELECT count(*) FROM planning_acceptances").scalar() == 1
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT count(*) FROM contract_review_calls "
                        "WHERE status='response_recorded'"
                    ).scalar()
                    == 1
                )
            if failure_point == "after_accept":
                assert cp["sequence"] == 2 and len(state["observations"]) == 1
        response = client.post(
            f"/api/v1/planning-requests/{accepted['planning_id']}/resume",
            headers={"Idempotency-Key": "resume"},
        )
        assert response.status_code == 202, response.text
        assert response.json()["input_id"] == accepted["input_id"]
        worker, final_context = pump(app, adapter)
        final = client.get("/api/v1/planning-requests/" + accepted["planning_id"]).json()
        assert final["status"] == "completed", final
        assert final["budget"]["model_calls"] == 5
        assert final["budget"]["tool_actions"] == 3
        assert final["budget"]["model_calls"] >= first["budget"]["model_calls"]
        with domain.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM contract_review_calls").scalar() == 8
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_acceptances").scalar() == 8
            cp, state = domain.planning.checkpoint(conn, accepted["planning_id"])
            assert len(state["observations"]) == 3
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 1
            candidate, review_id = state["candidate_id"], state["review_id"]
            call = (
                conn.exec_driver_sql("SELECT * FROM contract_review_calls ORDER BY rowid LIMIT 1")
                .mappings()
                .one()
            )
            raw = json.loads(call["body"])["result"]
        with domain.store.transaction() as conn:
            duplicate = publish_plan_in_tx(
                conn,
                domain.planning,
                worker.ledger,
                final_context,
                "publish:" + candidate,
                candidate,
                review_id,
                cp["sequence"],
                0,
            )
            assert duplicate["duplicate"]
            receipt = accept_result_in_tx(
                conn,
                domain.planning,
                worker.ledger,
                context,
                {"call_id": call["id"], "result": raw},
                0,
                ValidatedDelta(
                    "action",
                    canonical(ACTION.validate_python(json.loads(raw["content"])).model_dump()),
                ),
            )
            assert receipt["duplicate"]
        with pytest.raises(ReviewError, match="同一发布身份"):
            with domain.store.transaction() as conn:
                publish_plan_in_tx(
                    conn,
                    domain.planning,
                    worker.ledger,
                    final_context,
                    "publish:" + candidate,
                    candidate,
                    "other-review",
                    cp["sequence"],
                    0,
                )


def test_context_is_immutable_and_claim_loader_failure_rolls_back(
    application, fixed_git, monkeypatch
):
    from specflow.contract_review.execution import ExecutionLedger
    from specflow.planning import context as context_module

    with application() as (client, app):
        accepted, _ = submit(client, *fixed_git)
        worker = ReviewWorker(app.state.contract_reviews, ControlledPlanningAdapter())
        worker.ledger.start()

        def broken(*args):
            raise ReviewError("PLANNING_CONTEXT_INVALID", "Injected invalid checkpoint")

        with monkeypatch.context() as fault:
            fault.setattr(context_module, "load_execution_context", broken)
            with pytest.raises(ReviewError, match="Injected"):
                ExecutionLedger.claim(worker.ledger)
        value = client.get("/api/v1/planning-requests/" + accepted["planning_id"]).json()
        assert value["status"] == "queued" and value["budget"]["execution_seconds_reserved"] == 0
        context = worker.ledger.claim()
        runtime = context["runtime"]
        assert not hasattr(runtime, "sources") and not hasattr(runtime, "service")
        with pytest.raises(FrozenInstanceError):
            runtime.checkpoint_sequence = 10
        worker.ledger.fail(context, "INTERRUPTED", 0)


def test_reviewer_binding_tamper_is_rejected(application, fixed_git):
    class BadReview(ControlledPlanningAdapter):
        def complete(self, payload):
            result = super().complete(payload)
            value = json.loads(result["content"])
            if "candidate_hash" in value:
                value["basis_sequence"] += 1
            result["content"] = canonical(value)
            return result

    with application(BadReview()) as (client, app):
        accepted, _ = submit(client, *fixed_git)
        final = wait(client, accepted["planning_id"])
        assert final["error_code"] == "PLAN_REVIEW_INVALID" and final["current_plan_id"] is None


def test_read_only_compatible_build_preserves_new_records(application, fixed_git):
    with application(ControlledPlanningAdapter()) as (client, app):
        accepted, body = submit(client, *fixed_git)
        assert wait(client, accepted["planning_id"])["status"] == "completed"
        plan_id = client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()[
            "plan_id"
        ]
    with application(read_only=True) as (client, app):
        assert (
            client.get(f"/api/v1/planning-requests/{accepted['planning_id']}/plan").json()[
                "plan_id"
            ]
            == plan_id
        )
        response = client.post(
            "/api/v1/planning-requests", json=body, headers={"Idempotency-Key": "readonly"}
        )
        assert response.json()["error"]["code"] == "PLANNING_READ_ONLY"
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 1


def test_unknown_tool_keeps_original_slot_call_and_budget(application, fixed_git, monkeypatch):
    with application() as (client, app):
        accepted, _ = submit(client, *fixed_git)
        domain = app.state.contract_reviews
        worker = ReviewWorker(domain, ControlledPlanningAdapter())
        domain.worker = worker
        worker.ledger.start()
        context = worker.ledger.claim()
        entered, release = threading.Event(), threading.Event()
        execute = domain.planning.sources.execute

        def blocked(*arguments):
            entered.set()
            assert release.wait(8)
            return execute(*arguments)

        try:
            with monkeypatch.context() as fault:
                fault.setattr(domain.planning.sources, "execute", blocked)
                # The frozen profile in DB stays authoritative; control the clock boundary
                # at the physical wrapper, without changing dispatched parameters.
                original_io = worker.perform_io

                def timeout_tool(ctx, call_id, instance, operation, timeout, **keywords):
                    return original_io(
                        ctx,
                        call_id,
                        instance,
                        operation,
                        0.05 if keywords.get("kind") == "tool" else timeout,
                        **keywords,
                    )

                fault.setattr(worker, "perform_io", timeout_tool)
                worker._run_job(context)
            assert entered.is_set()
            value = client.get("/api/v1/planning-requests/" + accepted["planning_id"]).json()
            assert value["error_code"] == "CALL_RESULT_UNKNOWN"
            with domain.store.read() as conn:
                slot = conn.exec_driver_sql(
                    "SELECT slot_call_id FROM contract_review_runtime"
                ).scalar()
                assert slot
                call = domain.store.row(
                    conn, "SELECT * FROM contract_review_calls WHERE id=:id", id=slot
                )
                assert call["status"] == "UNKNOWN"
                assert json.loads(call["body"])["acceptance"] is None
                first_budget = value["budget"]
            resume = client.post(
                f"/api/v1/planning-requests/{accepted['planning_id']}/resume",
                headers={"Idempotency-Key": "unknown-resume"},
            )
            assert resume.status_code == 202
            assert worker.ledger.claim() is None
        finally:
            release.set()
            if worker.pending:
                worker.pending[0].join()
                worker._maintain_pending()
        # Physical settlement releases only the slot. UNKNOWN does not become
        # "not executed" and the pending business result is never dispatched twice.
        resumed = worker.ledger.claim()
        assert resumed is not None
        worker._run_job(resumed)
        final = client.get("/api/v1/planning-requests/" + accepted["planning_id"]).json()
        assert final["error_code"] == "CALL_RESULT_UNKNOWN"
        assert final["budget"]["model_calls"] == first_budget["model_calls"] == 1
        assert final["budget"]["tool_actions"] == first_budget["tool_actions"] == 1
        with domain.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM contract_review_calls").scalar() == 2
            assert (
                conn.exec_driver_sql(
                    "SELECT status FROM contract_review_calls WHERE id=?", (slot,)
                ).scalar()
                == "UNKNOWN"
            )


def test_cached_source_body_survives_git_unavailability_without_implicit_acceptance(
    application, fixed_git, monkeypatch
):
    from specflow.planning.sources import GitObjects

    with application() as (client, app):
        accepted, _ = submit(client, *fixed_git)
        domain = app.state.contract_reviews
        with domain.store.read() as conn:
            catalog = json.loads(
                conn.exec_driver_sql("SELECT manifest FROM contract_review_snapshots").scalar()
            )
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_source_blobs").scalar()
                == 0
            )
        arguments = {"tool": "read_file", "path": "settings.ts", "start_line": 1, "end_line": 10}
        first = domain.planning.sources.execute(catalog, arguments)

        def unavailable(*args):
            raise AssertionError("Cached source must not access Git")

        monkeypatch.setattr(GitObjects, "__init__", unavailable)
        assert domain.planning.sources.execute(catalog, arguments) == first
        with domain.store.read() as conn:
            cp, state = domain.planning.checkpoint(conn, accepted["planning_id"])
            assert cp["sequence"] == 0 and not state["observations"]
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_acceptances").scalar() == 0


def test_review_revision_budget_cannot_be_reset_by_additional_read(application, fixed_git):
    class ReadsDuringRevision(ControlledPlanningAdapter):
        def complete(self, payload):
            data = json.loads(payload["messages"][1]["content"])
            if data.get("revision_feedback"):
                self.requests.append(payload)
                return {
                    "content": canonical(self.tool("read_file", path="settings.ts")),
                    "usage": {"input_tokens": 3, "output_tokens": 4},
                }
            return super().complete(payload)

    with application(ReadsDuringRevision(review_outcomes=["revise", "revise"])) as (client, app):
        accepted, _ = submit(client, *fixed_git)
        value = wait(client, accepted["planning_id"])
        assert value["error_code"] == "PLAN_REVIEW_FAILED"
        with app.state.contract_reviews.store.read() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_candidates").scalar() == 2
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_reviews").scalar() == 2
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 0


def test_events_are_bounded_and_unknown_query_rejected(application, fixed_git):
    with application(ControlledPlanningAdapter()) as (client, app):
        accepted, _ = submit(client, *fixed_git)
        assert wait(client, accepted["planning_id"])["status"] == "completed"
        path = f"/api/v1/planning-requests/{accepted['planning_id']}/events"
        first = client.get(path + "?limit=2").json()
        assert len(first["items"]) == 2 and first["next_cursor"]
        second = client.get(path + f"?limit=2&after={first['next_cursor']}").json()
        assert first["items"][-1]["event_seq"] < second["items"][0]["event_seq"]
        assert client.get(path + "?limit=1000").status_code == 422
        assert client.get(path + "?unexpected=1").status_code == 422


@pytest.mark.parametrize("phase", ["analysis", "review"])
def test_unknown_model_cannot_be_replaced_after_slot_settlement(application, fixed_git, phase):
    entered, release = threading.Event(), threading.Event()
    adapter = ControlledPlanningAdapter()

    def blocked(data):
        matches = ("candidate_plan" in data) if phase == "review" else not data["observations"]
        if matches:
            entered.set()
            assert release.wait(8)

    adapter.before_response = blocked
    with application(adapter, profile={"model_timeout_seconds": 0.05}) as (client, app):
        try:
            accepted, _ = submit(client, *fixed_git)
            value = wait(client, accepted["planning_id"])
            assert entered.is_set() and value["error_code"] == "CALL_RESULT_UNKNOWN"
            count = len(adapter.requests)
            budget_calls = value["budget"]["model_calls"]
            store = app.state.contract_reviews.store
            with store.read() as conn:
                slot = conn.exec_driver_sql(
                    "SELECT slot_call_id FROM contract_review_runtime"
                ).scalar()
                assert slot
                call_count = conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_calls"
                ).scalar()
            response = client.post(
                f"/api/v1/planning-requests/{accepted['planning_id']}/resume",
                headers={"Idempotency-Key": "resume-unknown-model"},
            )
            assert response.status_code == 202
            release.set()
            final = wait(client, accepted["planning_id"])
            assert final["error_code"] == "CALL_RESULT_UNKNOWN"
            assert len(adapter.requests) == count
            assert final["budget"]["model_calls"] == budget_calls
            with store.read() as conn:
                assert (
                    conn.exec_driver_sql("SELECT count(*) FROM contract_review_calls").scalar()
                    == call_count
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT status FROM contract_review_calls WHERE id=?", (slot,)
                    ).scalar()
                    == "UNKNOWN"
                )
                assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar() == 0
        finally:
            release.set()


def test_missing_source_is_a_classified_failure(application, fixed_git, monkeypatch):
    with application() as (client, app):
        accepted, _ = submit(client, *fixed_git)

        def unavailable(*args):
            raise ReviewError("SOURCE_UNAVAILABLE", "Source is not available")

        monkeypatch.setattr(app.state.contract_reviews.planning.sources, "execute", unavailable)
        pump(app, ControlledPlanningAdapter())
        value = client.get("/api/v1/planning-requests/" + accepted["planning_id"]).json()
        assert value["error_code"] == "SOURCE_UNAVAILABLE"
        assert value["observation_count"] == 0 and value["current_plan_id"] is None


@pytest.mark.parametrize("profile", [{"model_call_limit": 3}, {"context_characters": 1000}])
def test_repeated_uninformative_actions_and_context_overflow_stop(application, fixed_git, profile):
    class Repeated(ControlledPlanningAdapter):
        def complete(self, payload):
            self.requests.append(payload)
            return {
                "content": canonical(self.tool("list_tree")),
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }

    with application(Repeated(), profile=profile) as (client, app):
        accepted, _ = submit(client, *fixed_git)
        value = wait(client, accepted["planning_id"])
        assert value["error_code"] == "BUDGET_EXHAUSTED" and value["current_plan_id"] is None
        assert value["budget"]["model_calls"] <= profile.get("model_call_limit", 12)


def test_search_match_cap_advances_and_exposes_unsearched_file_suffix(application, fixed_git):
    with application() as (client, app):
        submit(client, *fixed_git)
        domain = app.state.contract_reviews
        with domain.store.read() as conn:
            catalog = json.loads(
                conn.exec_driver_sql("SELECT manifest FROM contract_review_snapshots").scalar()
            )
        tool = domain.planning.sources
        first = tool.execute(
            catalog, {"tool": "search", "query": "settings", "cursor": 0, "limit": 100}
        )
        assert len(first["evidence"]) == 20
        assert first["unsearched_file_remainders"] == [
            {
                "path": "many.txt",
                "start_line": 21,
                "reason": "match_limit",
                "continuation_tool": "read_file",
            }
        ]
        assert first["next_cursor"] > first["coverage_start"]
        second = tool.execute(
            catalog,
            {"tool": "search", "query": "settings", "cursor": first["next_cursor"], "limit": 100},
        )
        assert any(item["path"] == "settings.ts" for item in second["evidence"])
        assert second["next_cursor"] is None
        remainder = tool.execute(
            catalog, {"tool": "read_file", "path": "many.txt", "start_line": 21, "end_line": 21}
        )
        assert len(remainder["evidence"]) == 1


def test_incompatible_checkpoint_fails_visibly_without_stalling_other_job(application, fixed_git):
    with application() as (client, app):
        accepted, body = submit(client, *fixed_git)
        domain = app.state.contract_reviews
        with domain.store.transaction() as conn:
            cp, state = domain.planning.checkpoint(conn, accepted["planning_id"])
            state["schema_version"] = "incompatible-checkpoint.v99"
            domain.store.execute(
                conn,
                "UPDATE planning_checkpoints SET body=:body WHERE id=:id",
                id=cp["id"],
                body=canonical(state),
            )
        other = client.post(
            "/api/v1/planning-requests",
            json={**body, "request": "another valid request"},
            headers={"Idempotency-Key": "other"},
        )
        assert other.status_code == 202
        worker = ReviewWorker(domain, ControlledPlanningAdapter())
        domain.worker = worker
        try:
            worker.start()
            failed = wait(client, accepted["planning_id"])
            assert (
                failed["status"] == "failed" and failed["error_code"] == "PLANNING_CONTEXT_INVALID"
            )
            assert failed["budget"]["execution_seconds_reserved"] == 0
            assert failed["budget"]["model_calls"] == 0
            assert wait(client, other.json()["planning_id"])["status"] == "completed"
        finally:
            worker.close()
