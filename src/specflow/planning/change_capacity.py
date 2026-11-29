"""Cumulative owned-copy/output storage accounting, reserved before filesystem effects."""

import json

from specflow.contract_review.common import ReviewError

DEFAULT_CHANGE_STORAGE_BYTES = 256 * 1024**2

CHANGE_CAPACITY_DDL = (
    "CREATE TABLE change_storage_capacity (id INTEGER PRIMARY KEY CHECK(id=1), "
    "reserved_bytes INTEGER NOT NULL CHECK(reserved_bytes>=0), "
    "used_bytes INTEGER NOT NULL CHECK(used_bytes>=0))",
    "INSERT INTO change_storage_capacity VALUES (1,0,0)",
    "CREATE TABLE change_storage_reservations (execution_id TEXT PRIMARY KEY "
    "REFERENCES change_executions(id), reserved_bytes INTEGER NOT NULL CHECK(reserved_bytes>0), "
    "used_bytes INTEGER NOT NULL DEFAULT 0 CHECK(used_bytes>=0), "
    "status TEXT NOT NULL CHECK(status IN ('reserved','settled')))",
)


class ChangeStorageBudget:
    def __init__(self, store, capacity_bytes=DEFAULT_CHANGE_STORAGE_BYTES):
        if type(capacity_bytes) is not int or not 0 < capacity_bytes < 2**63:
            raise ValueError("Change storage capacity must be a positive integer")
        self.store, self.capacity_bytes = store, capacity_bytes

    def availability(self, conn):
        value = self.store.row(conn, "SELECT * FROM change_storage_capacity WHERE id=1")
        return {
            "capacity_bytes": self.capacity_bytes,
            "reserved_bytes": value["reserved_bytes"],
            "used_bytes": value["used_bytes"],
            "remaining_bytes": max(
                0, self.capacity_bytes - value["reserved_bytes"] - value["used_bytes"]
            ),
        }

    def reservation_in_tx(self, conn, execution_id):
        return self.store.row(
            conn,
            "SELECT * FROM change_storage_reservations WHERE execution_id=:id",
            id=execution_id,
        )

    def reserve_in_tx(self, conn, execution_id, estimated_upper_bytes):
        if type(estimated_upper_bytes) is not int or not 0 < estimated_upper_bytes < 2**63:
            raise ReviewError("CHANGE_CAPACITY_INVALID", "副本容量上界无效。", 422)
        prior = self.reservation_in_tx(conn, execution_id)
        if prior is not None:
            if prior["reserved_bytes"] != estimated_upper_bytes:
                raise ReviewError("CHANGE_CAPACITY_CONFLICT", "同执行身份容量预留不同。")
            return dict(prior)
        changed = self.store.execute(
            conn,
            (
                "UPDATE change_storage_capacity SET "
                "reserved_bytes=reserved_bytes+:amount WHERE "
                "id=1 AND used_bytes+reserved_bytes+:amount<=:cap"
                "acity"
            ),
            amount=estimated_upper_bytes,
            capacity=self.capacity_bytes,
        )
        if changed.rowcount != 1:
            raise ReviewError("CHANGE_STORAGE_CAPACITY_EXCEEDED", "隔离副本累计容量不足。", 503)
        self.store.execute(
            conn,
            (
                "INSERT INTO change_storage_reservations "
                "(execution_id,reserved_bytes,used_bytes,status) "
                "VALUES (:id,:amount,0,'reserved')"
            ),
            id=execution_id,
            amount=estimated_upper_bytes,
        )
        return dict(self.reservation_in_tx(conn, execution_id))

    def settle_in_tx(self, conn, execution_id, observed_bytes):
        if type(observed_bytes) is not int or not 0 <= observed_bytes < 2**63:
            raise ReviewError("CHANGE_CAPACITY_INVALID", "实际副本容量无效。", 422)
        reservation = self.reservation_in_tx(conn, execution_id)
        if reservation is None:
            raise ReviewError("CHANGE_CAPACITY_MISSING", "执行没有已提交容量预留。")
        if reservation["status"] == "settled":
            if reservation["used_bytes"] != observed_bytes:
                raise ReviewError("CHANGE_CAPACITY_CONFLICT", "已结算容量与新观察不同。")
            return dict(reservation)
        execution = self.store.row(
            conn, "SELECT status,body FROM change_executions WHERE id=:id", id=execution_id
        )
        if (
            execution is None
            or execution["status"] not in ("completed", "failed")
            or not json.loads(execution["body"]).get("process_tree_quiesced", False)
        ):
            raise ReviewError("CHANGE_CAPACITY_UNCONFIRMED", "未知执行或未收尾进程保留容量预留。")
        # Retained directories continue to consume actual capacity. If a foreign
        # mutation exceeded the estimate, retain the observed debt; never hide it.
        self.store.execute(
            conn,
            (
                "UPDATE change_storage_capacity SET "
                "reserved_bytes=reserved_bytes-:reserved,"
                "used_bytes=used_bytes+:used WHERE id=1"
            ),
            reserved=reservation["reserved_bytes"],
            used=observed_bytes,
        )
        self.store.execute(
            conn,
            (
                "UPDATE change_storage_reservations SET "
                "status='settled',used_bytes=:used WHERE "
                "execution_id=:id AND status='reserved'"
            ),
            id=execution_id,
            used=observed_bytes,
        )
        return dict(self.reservation_in_tx(conn, execution_id))
