"""Additive S1 upgrade, failure rollback, backup and legacy-history preservation."""

import sqlite3
from contextlib import closing

import pytest

from specflow.contract_review import store as store_module
from specflow.contract_review.common import ReviewError
from specflow.contract_review.schemas import CreateReview
from specflow.contract_review.service import ReviewService
from specflow.contract_review.sources import GitSnapshotReader
from specflow.contract_review.store import ReviewStore
from specflow.db import Database, Project


@pytest.mark.parametrize("fail_first", [False, True])
def test_v7_to_planning_is_atomic_and_retains_old_history(
    tmp_path, git_repo, test_profile, monkeypatch, fail_first
):
    root, _, body = git_repo
    database = Database(f"sqlite:///{(tmp_path / 'migration.sqlite').as_posix()}")
    try:
        database.create_schema()
        with database.factory() as session:
            session.add(Project(id=body["project_id"], name="History", repository_path=str(root)))
            session.commit()
        store = ReviewStore(database)
        with monkeypatch.context() as previous:
            previous.setattr(store_module, "MIGRATIONS", store_module.MIGRATIONS[:7])
            store.migrate()
        domain = ReviewService(
            store, GitSnapshotReader(lambda path: path), {test_profile["profile_id"]: test_profile}
        )
        _, accepted = domain.create(CreateReview.model_validate(body), "legacy")
        before = domain.get(accepted["review_id"])
        with store.read() as conn:
            checksums = conn.exec_driver_sql(
                "SELECT version,checksum FROM contract_review_schema_migrations ORDER BY version"
            ).all()
        if fail_first:
            with monkeypatch.context() as broken:
                broken.setattr(
                    store_module,
                    "MIGRATIONS",
                    (
                        *store_module.MIGRATIONS[:7],
                        (8, (*store_module.PLANNING_DDL, "INVALID SQL")),
                    ),
                )
                with pytest.raises(ReviewError):
                    store.migrate()
            with store.read() as conn:
                assert (
                    conn.exec_driver_sql(
                        "SELECT max(version) FROM contract_review_schema_migrations"
                    ).scalar()
                    == 7
                )
                assert (
                    conn.exec_driver_sql(
                        "SELECT name FROM sqlite_master WHERE name='planning_requests'"
                    ).first()
                    is None
                )
        store.migrate()
        backup = store.migration_backup_path
        with closing(sqlite3.connect(backup)) as saved:
            assert saved.execute(
                "SELECT max(version) FROM contract_review_schema_migrations"
            ).fetchone() == (7,)
            assert saved.execute("SELECT id FROM contract_reviews").fetchone() == (
                accepted["review_id"],
            )
        assert domain.get(accepted["review_id"])["input_hash"] == before["input_hash"]
        assert domain.get(accepted["review_id"])["job_id"] == before["job_id"]
        with store.read() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT version,checksum FROM contract_review_schema_migrations "
                    "WHERE version<=7 "
                    "ORDER BY version"
                ).all()
                == checksums
            )
        # An unmodified pre-v8 binary is explicitly incompatible; it must not
        # overwrite the activity DB with the pre-upgrade backup.
        with monkeypatch.context() as old_binary:
            old_binary.setattr(store_module, "MIGRATIONS", store_module.MIGRATIONS[:7])
            with pytest.raises(ReviewError, match="版本不兼容"):
                store.migrate()
        store.migrate()
        assert domain.get(accepted["review_id"])["input_hash"] == before["input_hash"]
    finally:
        database.engine.dispose()
