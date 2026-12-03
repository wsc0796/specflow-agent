"""Local SQLite budget for the F01 sprint's shared, pre-dispatch admission."""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path

from f01_trial_guard import TrialStopped

LIMIT_MICROYUAN = 20_000_000
MICROYUAN_PER_YUAN = 1_000_000
APPLICATION_ID = 0x43523032  # CR02


def _microyuan(amount: Decimal) -> int:
    if not amount.is_finite() or not 0 <= amount <= 20:
        raise TrialStopped("SPRINT_AMOUNT_INVALID")
    units = int(amount * MICROYUAN_PER_YUAN)
    if Decimal(units) / MICROYUAN_PER_YUAN != amount:
        raise TrialStopped("SPRINT_AMOUNT_INVALID")
    return units


class SprintBudget:
    """A committed reservation grants one dispatch, even across processes."""

    def __init__(self, path: Path):
        self.path = path.resolve()

    @classmethod
    def initialize(cls, path: Path, *, opening_cny: Decimal) -> SprintBudget:
        """Create once with explicit occupancy for any earlier trials."""
        opening = _microyuan(opening_cny)
        ledger = cls(path)
        try:
            with ledger.path.open("xb"):
                pass
        except FileExistsError:
            raise TrialStopped("SPRINT_LEDGER_EXISTS") from None
        except OSError:
            raise TrialStopped("SPRINT_LEDGER_UNAVAILABLE") from None

        with ledger._transaction(initializing=True) as connection:
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(
                f"""CREATE TABLE opening (
                        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                        occupied INTEGER NOT NULL CHECK (occupied BETWEEN 0 AND {LIMIT_MICROYUAN})
                    ) STRICT"""
            )
            connection.execute("INSERT INTO opening VALUES (1, ?)", (opening,))
            connection.execute(
                f"""CREATE TABLE trials (
                        trial_id TEXT PRIMARY KEY CHECK (length(trial_id) > 0),
                        reserved INTEGER NOT NULL CHECK (reserved BETWEEN 1 AND {LIMIT_MICROYUAN}),
                        settled INTEGER CHECK (settled BETWEEN 0 AND reserved)
                    ) STRICT"""
            )
        return ledger

    @contextmanager
    def _transaction(self, *, initializing=False, write=True):
        try:
            # mode=rw prevents silently opening a fresh ledger after a lost file.
            with (
                closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as connection,
                connection,
            ):
                connection.execute("PRAGMA synchronous = FULL")
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if not initializing and (
                    connection.execute("PRAGMA application_id").fetchone() != (APPLICATION_ID,)
                    or connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]
                ):
                    raise TrialStopped("SPRINT_LEDGER_UNAVAILABLE")
                yield connection
        except (OSError, sqlite3.Error):
            raise TrialStopped("SPRINT_LEDGER_UNAVAILABLE") from None

    @staticmethod
    def _occupied(connection) -> int:
        opening = connection.execute("SELECT occupied FROM opening WHERE singleton = 1").fetchone()
        if opening is None:
            raise TrialStopped("SPRINT_LEDGER_UNAVAILABLE")
        trials = connection.execute(
            "SELECT COALESCE(SUM(COALESCE(settled, reserved)), 0) FROM trials"
        )
        return opening[0] + trials.fetchone()[0]

    def occupied(self) -> Decimal:
        with self._transaction(write=False) as connection:
            return Decimal(self._occupied(connection)) / MICROYUAN_PER_YUAN

    def reserve(self, trial_id: str, ceiling: Decimal) -> bool:
        amount = _microyuan(ceiling)
        if not trial_id or amount == 0:
            raise TrialStopped("SPRINT_RESERVATION_INVALID")
        with self._transaction() as connection:
            occupied = self._occupied(connection)
            existing = connection.execute(
                "SELECT reserved FROM trials WHERE trial_id = ?", (trial_id,)
            ).fetchone()
            if existing is not None:
                if existing[0] != amount:
                    raise TrialStopped("SPRINT_TRIAL_CONFLICT")
                return False
            if occupied + amount > LIMIT_MICROYUAN:
                raise TrialStopped("SPRINT_BUDGET_EXHAUSTED")
            connection.execute("INSERT INTO trials VALUES (?, ?, NULL)", (trial_id, amount))
        return True

    def settle(self, trial_id: str, fee: Decimal) -> bool:
        """Replace the ceiling only after the caller establishes the complete charge."""
        amount = _microyuan(fee)
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT reserved, settled FROM trials WHERE trial_id = ?", (trial_id,)
            ).fetchone()
            if existing is None:
                raise TrialStopped("SPRINT_TRIAL_NOT_RESERVED")
            reserved, settled = existing
            if amount > reserved or (settled is not None and settled != amount):
                raise TrialStopped("SPRINT_SETTLEMENT_CONFLICT")
            if settled is not None:
                return False
            connection.execute(
                "UPDATE trials SET settled = ? WHERE trial_id = ?", (amount, trial_id)
            )
        return True


def main():
    parser = argparse.ArgumentParser(
        description="Initialize a single sprint ledger outside checkout"
    )
    parser.add_argument("path", type=Path)
    parser.add_argument("--opening-cny", required=True)
    args = parser.parse_args()
    checkout = Path(__file__).resolve().parents[2]
    path = args.path.resolve()
    if path == checkout or checkout in path.parents:
        parser.exit(3, "SPRINT_LEDGER_MUST_BE_OUTSIDE_CHECKOUT\n")
    try:
        SprintBudget.initialize(path, opening_cny=Decimal(args.opening_cny))
    except InvalidOperation:
        parser.exit(3, "SPRINT_AMOUNT_INVALID\n")
    except TrialStopped as error:
        parser.exit(3, f"{error.code}\n")


if __name__ == "__main__":
    raise SystemExit(main())
