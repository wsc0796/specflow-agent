"""Product chunking contracts; character budgets are explicit test substitutes."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s3 import s3_create
from test_s3_faults import ContractEncoder

from specflow.contract_review.common import ReviewError, canonical
from specflow.planning import embeddings, retrieval
from specflow.planning.questions import check_refs


class CharacterBudget:
    max_tokens = 128

    def count_tokens(self, text):
        return len(text) + 2


class BudgetEncoder(ContractEncoder):
    token_budget = CharacterBudget()

    def encode_documents(self, texts):
        assert all(self.token_budget.count_tokens(value) <= 128 for value in texts)
        return self.encode(texts)


def stored_units(domain, input_id):
    with domain.store.read() as conn:
        return [
            json.loads(row[0])
            for row in conn.exec_driver_sql(
                "SELECT body FROM planning_retrieval_units WHERE input_id=?",
                (input_id,),
            )
        ]


@pytest.mark.parametrize(
    "prefix",
    ["", " " * 300, "\n"],
    ids=["plain-first-line", "blank-prefix-same-line", "blank-first-line"],
)
def test_directory_overview_keeps_earliest_first_line_chunk(
    app_client, fixed_git, tmp_path, prefix
):
    document = tmp_path / "long-first-line.md"
    original = prefix + "OPENING_REQUIRED_CONTEXT " + "middle_content " * 60 + "TAIL_ONLY"
    document.write_bytes(original.encode())
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git, document)
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = BudgetEncoder()
        base = f"/api/v1/planning-requests/{accepted['planning_id']}"
        built = client.post(base + "/index")
        assert built.status_code == 200, built.text
        units = sorted(
            (
                unit
                for unit in stored_units(domain, accepted["input_id"])
                if unit["path"] == "guide/policy.md"
            ),
            key=lambda unit: unit["start_offset"],
        )
        assert len(units) > 1
        # Make the bad overwrite deterministic instead of relying on random
        # project/input identities and their hashed unit-ID ordering.
        with domain.store.transaction() as conn:
            for position, unit in enumerate(units):
                previous = unit["id"]
                unit["id"] = f"pu_directory_order_{position:04d}"
                domain.store.execute(
                    conn,
                    "UPDATE planning_retrieval_units SET id=:id,body=:body WHERE id=:previous",
                    id=unit["id"],
                    body=canonical(unit),
                    previous=previous,
                )
        eligible = [unit for unit in units if unit["start_line"] == 1]
        if prefix == "\n":
            # Pure blank first-line chunks are omitted. Keep the existing
            # missing-overview contract instead of expanding to later lines.
            assert not eligible
        else:
            assert len(eligible) > 1
            if prefix:
                assert 0 < eligible[0]["start_offset"] <= len(prefix)
                assert original[: eligible[0]["start_offset"]].isspace()
            else:
                assert eligible[0]["start_offset"] == 0
        directory = client.get(base + "/directory", params={"level": "L1"})
        assert directory.status_code == 200, directory.text
        value = directory.json()
        entry = next(row for row in value["entries"] if row["path"] == "guide/policy.md")
        expected = eligible[0]["text"][:240] if eligible else None
        assert entry["overview"] == expected
        if eligible:
            assert entry["summary_version"] == retrieval.digest(eligible[0])
        assert value["summary_is_evidence"] is False and value["evidence"] == []


def test_old_index_requires_explicit_rebuild_after_strategy_change(app_client, fixed_git):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = BudgetEncoder()
        base = f"/api/v1/planning-requests/{accepted['planning_id']}"
        built = client.post(base + "/index")
        assert built.status_code == 200, built.text
        assert built.json()["chunking_version"] == "planning-chunks.v2"
        legacy = {key: value for key, value in built.json().items() if key != "chunking_version"}
        with domain.store.transaction() as conn:
            domain.store.execute(
                conn,
                "UPDATE planning_retrieval_indexes SET body=:body WHERE input_id=:input",
                body=canonical(legacy),
                input=accepted["input_id"],
            )
        assert client.get(base + "/directory").json()["summary_status"] == "stale"
        refused = client.post(
            base + "/retrieval",
            json={"tool": "retrieve", "query": "settings", "mode": "keyword"},
        )
        assert refused.status_code == 409
        assert client.post(base + "/index").json()["status"] == "stale"
        rebuilt = client.post(base + "/index?rebuild=true")
        assert rebuilt.status_code == 200, rebuilt.text
        assert rebuilt.json()["chunking_version"] == "planning-chunks.v2"


def test_preview_never_encodes_and_chunks_remain_candidates(
    app_client, fixed_git, tmp_path, monkeypatch
):
    document = tmp_path / "policy.md"
    original = "# Rules\r\n\r\n" + "Explicit approval is required. 中文权限。\r\n" * 40
    document.write_bytes(original.encode())
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git, document)
        domain = app.state.contract_reviews.planning
        actual_chunks, observed = retrieval.iter_chunks, []

        def inspected_chunks(*args, **kwargs):
            observed.append((kwargs["max_units"], kwargs["deadline"]))
            yield from actual_chunks(*args, **kwargs)

        monkeypatch.setattr(retrieval, "iter_chunks", inspected_chunks)

        class PreviewEncoder(BudgetEncoder):
            def encode(self, texts):
                pytest.fail("Preview must not run query inference")

            def encode_documents(self, texts):
                pytest.fail("Preview must not run document inference")

        domain.retrieval._encoder = PreviewEncoder()
        preview = domain.retrieval.build(accepted["planning_id"], preview=True)
        assert preview["encoder_called"] is False
        assert preview["chunking_version"] == "planning-chunks.v2"
        assert not stored_units(domain, accepted["input_id"])
        assert len(observed) > 1
        assert observed[0][0] == 10000 and observed[-1][0] < 10000
        assert len({deadline for _, deadline in observed}) == 1
        for unit in preview["units"]:
            assert unit["token_count"] <= 128
            if unit["source_kind"] == "local_document":
                assert original[unit["start_offset"] : unit["end_offset"]] == unit["text"]
        base = f"/api/v1/planning-requests/{accepted['planning_id']}"
        domain.retrieval._encoder = BudgetEncoder()
        assert client.post(base + "/index").status_code == 200
        response = client.post(
            base + "/retrieval",
            json={"tool": "retrieve", "query": "Explicit approval", "mode": "keyword"},
        )
        assert response.status_code == 200, response.text
        value = response.json()
        assert value["evidence"] == [] and value["automatic_adoption"] is False
        assert value["candidates"]
        assert all(
            unit["usage"] == "candidate_requires_current_original_read"
            and unit["input_id"] == accepted["input_id"]
            for unit in value["candidates"]
        )
        with pytest.raises(ReviewError):
            check_refs(
                [value["candidates"][0]["id"]],
                {
                    "input_id": accepted["input_id"],
                    "frozen": {"execution_profile": {"engine_version": "planning-engine.s3"}},
                },
                {"observations": [], "answers": {}, "questions": {}},
            )


def extend_fixture(root):
    wide = "permission_scope = 'current_project_only' " * 11 + "\n"
    body = wide * 180
    (root / "wide_lines.txt").write_bytes(body.encode())
    (root / "giant_line.txt").write_bytes(
        b"x" * (64 * 1024 + 1) + b"\nTAIL_MUST_BE_EXPLICITLY_MISSING\n"
    )
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
    )

    def git(*args):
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
                    *args,
                ],
                env=env,
                capture_output=True,
                check=True,
                timeout=10,
            )
            .stdout.decode()
            .strip()
        )

    git("add", "wide_lines.txt", "giant_line.txt")
    git("commit", "-qm", "Synthetic chunk paging bounds")
    return git("rev-parse", "HEAD"), body


def test_large_pages_shrink_but_unreadable_single_line_is_explicit_missing(app_client, fixed_git):
    root, _ = fixed_git
    sha, original = extend_fixture(root)
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, (root, sha))
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = BudgetEncoder()
        base = f"/api/v1/planning-requests/{accepted['planning_id']}"
        response = client.post(base + "/index")
        assert response.status_code == 200, response.text
        value = response.json()
        assert value["coverage_complete"] is False
        assert any(
            item["path"] == "giant_line.txt" and item["unindexed_scope"] == "whole_file"
            for item in value["missing"]
        )
        units = stored_units(domain, accepted["input_id"])
        wide = sorted(
            (unit for unit in units if unit["path"] == "wide_lines.txt"),
            key=lambda unit: unit["start_offset"],
        )
        assert "".join(unit["text"] for unit in wide) == original
        assert not any(unit["path"] == "giant_line.txt" for unit in units)
        assert all(unit["token_count"] <= 128 for unit in units)


def test_middle_page_missing_discards_whole_file_without_joining_across_gap(
    app_client, fixed_git, monkeypatch
):
    root, _ = fixed_git
    sha, _ = extend_fixture(root)
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, (root, sha))
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = BudgetEncoder()
        execute = domain.sources.execute

        def missing_middle(catalog, arguments):
            if arguments.get("path") == "wide_lines.txt" and arguments["start_line"] > 1:
                return {"evidence": [], "status": "injected_middle_page_missing"}
            return execute(catalog, arguments)

        monkeypatch.setattr(domain.sources, "execute", missing_middle)
        response = client.post(f"/api/v1/planning-requests/{accepted['planning_id']}/index")
        assert response.status_code == 200, response.text
        assert response.json()["coverage_complete"] is False
        assert any(
            row["path"] == "wide_lines.txt"
            and row["start_line"] > 1
            and row["unindexed_scope"] == "whole_file"
            for row in response.json()["missing"]
        )
        assert not any(
            unit["path"] == "wide_lines.txt" for unit in stored_units(domain, accepted["input_id"])
        )


def test_document_encoding_uses_existing_physical_encoder_lock(app_client, fixed_git):
    with app_client(engine_version="planning-engine.s3") as (client, app):
        domain = app.state.contract_reviews.planning
        domain.retrieval._encoder = BudgetEncoder()
        assert domain.retrieval._encoder_lock.acquire(blocking=False)
        try:
            with pytest.raises(ReviewError) as error:
                domain.retrieval.encode(["document body"], documents=True)
            assert error.value.code == "LOCAL_ENCODER_BUSY"
        finally:
            domain.retrieval._encoder_lock.release()
        assert domain.retrieval.encode(["document body"], documents=True) == [[1.0, 0.0]]


def test_real_preview_initializes_only_token_budget(app_client, fixed_git, monkeypatch):
    pytest.importorskip("tokenizers")
    directory = Path(
        os.environ.get(
            "SPECFLOW_TEST_EMBEDDING_DIRECTORY",
            "C:/Users/50469/Documents/Codex/2026-11-08/"
            "specflow-s3-implementation/models/minilm-e8f8c211",
        )
    )
    if not directory.is_dir():
        pytest.skip("Fixed local tokenizer unavailable")

    def forbidden_encoder(*args, **kwargs):
        pytest.fail("Preview may only initialize the tokenizer, never LocalEncoder/ONNX")

    monkeypatch.setattr(embeddings.LocalEncoder, "__init__", forbidden_encoder)
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        domain = app.state.contract_reviews.planning
        domain.embedding_directory = directory
        preview = domain.retrieval.build(accepted["planning_id"], preview=True)
        assert preview["encoder_called"] is False
        assert domain.retrieval._encoder is None
        assert isinstance(domain.retrieval._token_budget, embeddings.LocalTokenBudget)
        assert all(unit["token_count"] <= 128 for unit in preview["units"])


def test_unit_limit_fails_before_encoding_without_ready_partial_index(
    app_client, fixed_git, tmp_path
):
    document = tmp_path / "many.md"
    document.write_text("x" * 10001, encoding="utf-8")
    with app_client(engine_version="planning-engine.s3") as (client, app):
        accepted, _ = s3_create(client, fixed_git, document)
        domain = app.state.contract_reviews.planning

        class TinyBudget(CharacterBudget):
            max_tokens = 3

        class ForbiddenEncoder(BudgetEncoder):
            token_budget = TinyBudget()

            def encode_documents(self, texts):
                pytest.fail("Over-limit index must stop before inference")

        domain.retrieval._encoder = ForbiddenEncoder()
        response = client.post(f"/api/v1/planning-requests/{accepted['planning_id']}/index")
        assert response.status_code == 413, response.text
        assert response.json()["error"]["code"] == "RETRIEVAL_INDEX_TOO_LARGE"
        assert not stored_units(domain, accepted["input_id"])
