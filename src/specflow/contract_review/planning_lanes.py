"""SQLite-only opt-in planning I/O leases; all mutations use the existing writer fence.

Reference: Prefect 3.4.17 concurrency_limits_v2.bulk_increment_active_slots uses a
conditional SQL update; AnyIO 4.14.1 to_thread warns cancellation does not stop a
physical thread. We retain SpecFlow's call/instance and physical-quiescence proof.
No TTL expiry or restart alone releases a lease. Old/MySQL schemas are unchanged.
"""

import json

from specflow.contract_review.common import ReviewError

TABLE = "planning_retrieval_slot_v1"
DDL = (
    "CREATE TABLE planning_retrieval_slot_v1 (id INTEGER PRIMARY KEY CHECK(id=1), "
    "call_id TEXT REFERENCES contract_review_calls(id), execution_instance_id TEXT, "
    "owner_boot_id TEXT)"
)


def eligible(frozen):
    profile = frozen.get("execution_profile", {})
    return (
        frozen.get("work_kind") == "planning"
        and profile.get("sqlite_io_lanes") is True
        and profile.get("engine_version") == "planning-engine.s3"
        and profile.get("execution_mode") == "test"
        and "provider_binding" not in profile
    )


def retrieval_busy(store, conn):
    lanes = getattr(store, "planning_lanes", None)
    return bool(lanes is not None and lanes.occupied(conn))


class SQLitePlanningLanes:
    def __init__(self, store):
        self.store = store

    @classmethod
    def configure(cls, store, *, enable):
        if store.database.is_mysql:
            return None
        with store.transaction() as conn:
            row = store.row(
                conn, "SELECT sql FROM sqlite_master WHERE type='table' AND name=:name", name=TABLE
            )
            if row is None:
                if not enable:
                    return None
                conn.exec_driver_sql(DDL)
                conn.exec_driver_sql(
                    "INSERT INTO planning_retrieval_slot_v1 VALUES (1,NULL,NULL,NULL)"
                )
            elif " ".join(row["sql"].split()).lower() != " ".join(DDL.split()).lower():
                raise ReviewError("DEPENDENCY_UNAVAILABLE", "SQLite规划槽位结构不兼容。", 503)
            rows = store.rows(conn, "SELECT * FROM planning_retrieval_slot_v1")
            if len(rows) != 1 or rows[0]["id"] != 1:
                raise ReviewError("DEPENDENCY_UNAVAILABLE", "SQLite规划槽位记录不兼容。", 503)
        return cls(store)

    def row(self, conn):
        return self.store.row(conn, "SELECT * FROM planning_retrieval_slot_v1 WHERE id=1")

    def occupied(self, conn):
        row = self.row(conn)
        return any(
            row[key] is not None for key in ("call_id", "execution_instance_id", "owner_boot_id")
        )

    def enabled(self, context):
        return eligible(context.get("frozen", {})) and not context.get("purpose")

    def lane(self, context, kind, payload):
        if not self.enabled(context):
            return None
        if kind == "tool" and payload.get("arguments", {}).get("tool") == "retrieve":
            return "retrieval"
        return "model"

    def compatible_global(self, conn, runtime):
        if runtime.get("slot_discovery_call_id"):
            return False
        call_id = runtime.get("slot_call_id")
        if call_id is None:
            return runtime.get("slot_execution_instance_id") is None
        call = self.store.row(
            conn, "SELECT body FROM contract_review_calls WHERE id=:id", id=call_id
        )
        return (
            call is not None
            and json.loads(call["body"]).get("io_policy") == "sqlite-planning-lanes.v1"
        )

    def available(self, conn, runtime, lane):
        if lane is None:
            return not self.occupied(conn) and not any(
                runtime.get(key)
                for key in ("slot_call_id", "slot_discovery_call_id", "slot_execution_instance_id")
            )
        if not self.compatible_global(conn, runtime):
            return False
        return not self.occupied(conn) if lane == "retrieval" else runtime["slot_call_id"] is None

    def reserve(self, conn, call_id, instance_id, boot_id):
        result = self.store.execute(
            conn,
            "UPDATE planning_retrieval_slot_v1 SET call_id=:call,execution_instance_id=:instance,"
            "owner_boot_id=:boot WHERE id=1 AND call_id IS NULL AND execution_instance_id IS NULL "
            "AND owner_boot_id IS NULL",
            call=call_id,
            instance=instance_id,
            boot=boot_id,
        )
        if result.rowcount != 1:
            raise ReviewError("PLANNING_IO_LANE_BUSY", "检索物理槽仍被占用。")

    def held(self, conn, call_id, instance_id):
        row = self.row(conn)
        return row["call_id"] == call_id and row["execution_instance_id"] == instance_id

    def release(self, conn, call_id, instance_id):
        return (
            self.store.execute(
                conn,
                "UPDATE planning_retrieval_slot_v1 SET call_id=NULL,execution_instance_id=NULL,"
                "owner_boot_id=NULL WHERE id=1 AND call_id=:call "
                "AND execution_instance_id=:instance",
                call=call_id,
                instance=instance_id,
            ).rowcount
            == 1
        )
