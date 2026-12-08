"""Composition gaps: every publish boundary, rule phases and additive v10 rollback."""

import json
import os
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, command, create, get, wait
from test_s2 import app_client as app_client
from test_s3 import rule
from test_s4_integration import SeedAdapter, checked

from specflow.contract_review import store as store_module
from specflow.contract_review.common import ReviewError
from specflow.contract_review.provider import ProviderFailure
from specflow.contract_review.worker import ReviewWorker


def test_s3_rule_writers_with_same_version_have_one_winner(app_client, fixed_git):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        _, body = create(client, fixed_git)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda key: rule(client, body["project_id"], key=key), ("one", "two"))
            )
        assert sorted(response.status_code for response in results) == [201, 409]
        state = checked(client.get(f"/api/v1/projects/{body['project_id']}/project-rules"))
        assert state["ruleset_version"] == 1 and len(state["items"]) == 1


@pytest.mark.parametrize("point", ["plan", "checkpoint", "pointer", "event"])
def test_s3_publication_rolls_back_each_write_boundary(app_client, fixed_git, monkeypatch, point):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, fixed_git)
        key = accepted["planning_id"]
        base = app.state.contract_reviews
        execute, event = base.store.execute, base.store.event
        writing, fired = [], []

        def inject():
            fired.append(point)
            raise ReviewError("EVIDENCE_PERSISTENCE_FAILED", "S4 publish rollback at " + point)

        def execute_fault(conn, sql, **parameters):
            result = execute(conn, sql, **parameters)
            if sql.startswith("INSERT INTO planning_plans"):
                writing.append(True)
                if point == "plan":
                    inject()
            if writing and not fired:
                if point == "checkpoint" and sql.startswith("INSERT INTO planning_checkpoints"):
                    inject()
                if point == "pointer" and sql.startswith(
                    "UPDATE planning_requests SET current_plan_id"
                ):
                    inject()
            return result

        def event_fault(conn, review, input_id, job, event_type, payload, **links):
            if event_type == "planning_published" and point == "event" and not fired:
                inject()
            return event(conn, review, input_id, job, event_type, payload, **links)

        worker = ReviewWorker(base, SeedAdapter())
        base.worker = worker
        try:
            with monkeypatch.context() as fault:
                fault.setattr(base.store, "execute", execute_fault)
                fault.setattr(base.store, "event", event_fault)
                worker.start()
                failed = wait(client, key, ("blocked_runtime",))
                assert failed["reason"] == "EVIDENCE_PERSISTENCE_FAILED"
                assert fired == [point] and failed["current_plan_id"] is None
                with base.store.read() as conn:
                    assert (
                        conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar_one()
                        == 0
                    )
                    _, state = base.planning.checkpoint(conn, key)
                    assert state["candidate_id"] and state["review_id"]
                    assert not state.get("last_plan_id")
                    assert not conn.exec_driver_sql(
                        "SELECT 1 FROM contract_review_events "
                        "WHERE body LIKE '%planning_published%'"
                    ).first()
            before = failed["budget"]["model_calls"]
            checked(
                command(
                    client,
                    key,
                    "resume",
                    {
                        "expected_input_id": failed["input_id"],
                        "expected_control_version": failed["control_version"],
                        "reason": "实际故障排除后恢复同输入。",
                    },
                    "recover",
                ),
                202,
            )
            final = wait(client, key, ("delivered",))
            assert final["input_id"] == failed["input_id"]
            assert final["budget"]["model_calls"] == before
            assert len(checked(client.get(f"/api/v1/planning-requests/{key}/plans"))["items"]) == 1
        finally:
            worker.close()


@pytest.mark.parametrize("phase", ["waiting_user", "paused", "delivered", "reviewing"])
def test_rules_outdate_every_business_phase_without_get_dispatch(app_client, fixed_git, phase):
    adapter = Adapter() if phase in ("waiting_user", "paused") else SeedAdapter()
    entered, release = threading.Event(), threading.Event()

    def block(data):
        if phase == "reviewing" and "candidate_plan" in data:
            entered.set()
            assert release.wait(8)

    adapter.before_response = block
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        try:
            accepted, body = create(client, fixed_git)
            key = accepted["planning_id"]
            if phase == "reviewing":
                assert entered.wait(5)
                before = get(client, key)
            else:
                before = wait(client, key)
            if phase == "paused":
                checked(
                    command(
                        client,
                        key,
                        "pause",
                        {
                            "expected_input_id": before["input_id"],
                            "expected_control_version": before["control_version"],
                            "reason": "暂停中显式规则变更。",
                        },
                        "pause",
                    ),
                    202,
                )
            domain = app.state.contract_reviews
            with domain.store.read() as conn:
                jobs = conn.exec_driver_sql(
                    "SELECT count(*) FROM contract_review_jobs"
                ).scalar_one()
            checked(rule(client, body["project_id"]), 201)
            for _ in range(2):
                state = get(client, key)
                assert state["basis_outdated"] and state["current_plan_id"] is None
                assert state["input_id"] == before["input_id"]
                assert client.get(f"/api/v1/planning-requests/{key}/plan").status_code == 409
            with domain.store.read() as conn:
                assert (
                    conn.exec_driver_sql("SELECT count(*) FROM contract_review_jobs").scalar_one()
                    == jobs
                )
            release.set()
            if phase == "reviewing":
                deadline = time.monotonic() + 5
                while True:
                    with domain.store.read() as conn:
                        slot = conn.exec_driver_sql(
                            "SELECT slot_call_id FROM contract_review_runtime"
                        ).scalar_one()
                        status = conn.exec_driver_sql(
                            "SELECT status FROM contract_review_jobs WHERE id=?",
                            (before["job_id"],),
                        ).scalar_one()
                    if slot is None and status not in ("queued", "running"):
                        break
                    assert time.monotonic() < deadline, "Old physical reviewer did not settle"
                    time.sleep(0.01)
                assert get(client, key)["current_plan_id"] is None
                with domain.store.read() as conn:
                    assert (
                        conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar_one()
                        == 0
                    )
        finally:
            release.set()


@pytest.mark.parametrize("fail_first", [False, True])
def test_v9_waiting_history_survives_v10_failure_upgrade_and_read_only(
    app_client, fixed_git, tmp_path, monkeypatch, fail_first
):
    migrations = store_module.MIGRATIONS
    version10 = next(index for index, (version, _) in enumerate(migrations) if version == 10)
    assert version10 == 9
    with monkeypatch.context() as old:
        old.setattr(store_module, "MIGRATIONS", migrations[:9])
        with app_client(Adapter()) as (client, app):
            accepted, _ = create(client, fixed_git)
            key = accepted["planning_id"]
            before = wait(client, key)
            plan = checked(client.get(f"/api/v1/planning-requests/{key}/plan"))
            with app.state.contract_reviews.store.read() as conn:
                old_checksums = conn.exec_driver_sql(
                    "SELECT version,checksum FROM contract_review_schema_migrations "
                    "ORDER BY version"
                ).all()
    path = tmp_path / "s2.sqlite"
    if fail_first:
        with monkeypatch.context() as fault:
            fault.setattr(
                store_module,
                "MIGRATIONS",
                (
                    *migrations[:version10],
                    (10, (*migrations[version10][1], "INVALID S4 SQL")),
                    *migrations[version10 + 1 :],
                ),
            )
            with pytest.raises(ReviewError):
                with app_client():
                    pass
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as conn:
            assert conn.execute(
                "SELECT max(version) FROM contract_review_schema_migrations"
            ).fetchone() == (9,)
            assert (
                conn.execute(
                    "SELECT name FROM sqlite_master WHERE name='planning_document_snapshots'"
                ).fetchone()
                is None
            )
    with app_client(Adapter()) as (client, app):
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT max(version) FROM contract_review_schema_migrations"
                ).scalar_one()
                == migrations[-1][0]
            )
        after = get(client, key)
        assert after["input_id"] == before["input_id"] and after["budget"] == before["budget"]
        assert checked(client.get(f"/api/v1/planning-requests/{key}/plan")) == plan
        app.state.contract_reviews.planning.read_only = True
        rejected = command(
            client,
            key,
            "answers",
            {
                "expected_input_id": after["input_id"],
                "expected_control_version": after["control_version"],
                "answers": [
                    {
                        "question_id": "policy",
                        "question_revision": 1,
                        "text": "应拒绝兼容构建写入。",
                    }
                ],
            },
            "read-only",
        )
        assert (
            rejected.status_code == 409 and rejected.json()["error"]["code"] == "PLANNING_READ_ONLY"
        )
        assert checked(client.get(f"/api/v1/planning-requests/{key}/plan")) == plan
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT max(version) FROM contract_review_schema_migrations"
                ).scalar_one()
                == migrations[-1][0]
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT version,checksum FROM contract_review_schema_migrations "
                    "WHERE version<=9 ORDER BY version"
                ).all()
                == old_checksums
            )
            assert [
                row[0]
                for row in conn.exec_driver_sql(
                    "SELECT version FROM contract_review_schema_migrations ORDER BY version"
                ).all()
            ] == [version for version, _ in migrations]


@pytest.mark.parametrize("bad_count", [1, 2])
def test_s3_format_correction_is_exactly_once(app_client, fixed_git, bad_count):
    class BadFormat(SeedAdapter):
        def action(self, data):
            if len(self.requests) <= bad_count:
                return {"schema_version": "planning.s2.v1", "action": "invented_action"}
            return super().action(data)

    adapter = BadFormat()
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, fixed_git)
        result = wait(client, accepted["planning_id"], ("delivered", "blocked_runtime"))
        assert adapter.requests[1]["protocol_feedback"] == "ACTION_SCHEMA_INVALID"
        if bad_count == 1:
            assert result["phase"] == "delivered"
        else:
            assert (
                result["error_code"] == "ACTION_SCHEMA_INVALID"
                and result["current_plan_id"] is None
            )
            assert result["budget"]["model_calls"] == 2


@pytest.mark.parametrize("failure", ["revise_reject", "provider"])
def test_s3_review_failure_preserves_draft_without_implicit_approval(
    app_client, fixed_git, failure
):
    class FailedReview(SeedAdapter):
        def __init__(self):
            super().__init__()
            self.rounds = 0

        def complete(self, payload):
            data = json.loads(payload["messages"][1]["content"])
            if "candidate_plan" in data and "revision_feedback" not in data:
                self.rounds += 1
                if failure == "provider":
                    self.requests.append(data)
                    raise ProviderFailure("S4_REVIEW_UNAVAILABLE", remote_outcome="not_sent")
                result = super().complete(payload)
                value = json.loads(result["content"])
                value.update(
                    outcome="revise" if self.rounds == 1 else "reject", issues=["需要修改。"]
                )
                result["content"] = json.dumps(value)
                return result
            return super().complete(payload)

    adapter = FailedReview()
    with app_client(adapter, engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, fixed_git)
        result = wait(client, accepted["planning_id"], ("blocked_runtime",))
        assert result["current_plan_id"] is None and result["budget"]["model_calls"] == len(
            adapter.requests
        )
        assert adapter.rounds == (1 if failure == "provider" else 2)
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM planning_candidates").scalar_one() >= 1
            )
            assert conn.exec_driver_sql("SELECT count(*) FROM planning_plans").scalar_one() == 0


@pytest.mark.parametrize("damage", ["cycle", "dangling", "missing_original"])
def test_s3_complete_rejects_missing_evidence_or_invalid_dependencies(
    app_client, fixed_git, damage
):
    class InvalidPlan(SeedAdapter):
        def plan(self, data, unknown):
            value = Adapter.plan(self, data, set())
            if damage == "cycle":
                value["work_items"][0]["depends_on"] = ["w2"]
            elif damage == "dangling":
                value["work_items"][0]["depends_on"] = ["missing"]
            return value

        def action(self, data):
            if damage == "missing_original":
                value = self.plan(data, set())
                return self.wrap("propose_plan", delivery="complete", plan=value)
            return super().action(data)

    with app_client(InvalidPlan(), engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, fixed_git)
        result = wait(client, accepted["planning_id"], ("blocked_runtime",))
        assert result["error_code"] == (
            "PLAN_EVIDENCE_INVALID" if damage == "missing_original" else "DEPENDENCY_INVALID"
        )
        assert result["current_plan_id"] is None


@pytest.mark.parametrize("damage", ["no_provenance", "foreign_provenance", "success_claim"])
def test_s3_memory_proposals_do_not_invent_provenance_or_success(app_client, fixed_git, damage):
    class InvalidProposal(SeedAdapter):
        def action(self, data):
            value = super().action(data)
            if value["action"] == "record_progress" and value.get("memory_proposals"):
                for proposal in value["memory_proposals"]:
                    if damage == "no_provenance":
                        proposal["evidence_refs"] = []
                    elif damage == "foreign_provenance":
                        proposal["evidence_refs"] = ["foreign-evidence"]
                    else:
                        proposal["execution_status"] = "PASS"
            return value

    with app_client(InvalidProposal(), engine_version="planning-engine.s3") as (client, app):
        accepted, body = create(client, fixed_git)
        result = wait(client, accepted["planning_id"], ("blocked_runtime",))
        assert result["current_plan_id"] is None
        assert (
            checked(client.get(f"/api/v1/projects/{body['project_id']}/knowledge"))["items"] == []
        )


def test_s3_catalog_keeps_git_link_reason_and_text_pages(app_client, fixed_git):
    root, _ = fixed_git
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")

    def git(*args, data=None):
        return (
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                input=data,
                env=env,
                capture_output=True,
                check=True,
                timeout=10,
            )
            .stdout.decode()
            .strip()
        )

    oid = git("hash-object", "-w", "--stdin", data=b"../outside.md")
    git("update-index", "--add", "--cacheinfo", f"120000,{oid},guide-link.md")
    git("commit", "-qm", "Synthetic Git link fixture")
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = create(client, (root, git("rev-parse", "HEAD")))
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            catalog = json.loads(
                conn.exec_driver_sql("SELECT manifest FROM contract_review_snapshots").scalar_one()
            )
        tools = domain.sources
        listing = tools.execute(catalog, {"tool": "list_tree", "cursor": 0, "limit": 20})
        assert listing["total"] == 6
        link = tools.execute(
            catalog, {"tool": "read_file", "path": "guide-link.md", "start_line": 1, "end_line": 10}
        )
        assert link["status"] == "unsupported_type" and not link["evidence"]
        pages = [
            tools.execute(
                catalog,
                {"tool": "read_file", "path": "many.txt", "start_line": first, "end_line": last},
            )
            for first, last in ((1, 10), (11, 21))
        ]
        assert [
            (page["evidence"][0]["start_line"], page["evidence"][0]["end_line"]) for page in pages
        ] == [(1, 10), (11, 21)]
        assert get(client, accepted["planning_id"])["observation_count"] == 0
