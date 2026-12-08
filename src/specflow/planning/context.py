"""Immutable lease references loaded inside the caller's claim transaction."""

import json
from dataclasses import dataclass

from specflow.contract_review.common import ReviewError, digest


@dataclass(frozen=True)
class LeaseIdentity:
    review_id: str
    job_id: str
    input_id: str
    boot_id: str
    attempt_token: str


@dataclass(frozen=True)
class RuntimeContext:
    review_id: str
    project_id: str
    job_id: str
    input_id: str
    boot_id: str
    attempt_token: str
    workflow: str
    protocol_version: str
    profile_id: str
    profile_hash: str
    profile_json: str
    deadline: str
    budget_account_ref: str
    source_bundle_ref: str
    source_catalog_hash: str
    checkpoint_id: str
    checkpoint_sequence: int
    rules_version: str


def load_execution_context(conn, lease_identity, service):
    store = service.store
    row = store.row(
        conn,
        "SELECT r.project_id,r.current_input_id,r.active_job_id,j.*,i.body AS input_body, "
        "p.protocol_version,p.current_checkpoint_id,c.sequence,c.body AS checkpoint_body "
        "FROM contract_reviews r JOIN contract_review_jobs j ON j.review_id=r.id "
        "JOIN contract_review_inputs i ON i.id=j.input_id "
        "JOIN planning_requests p ON p.review_id=r.id "
        "JOIN planning_checkpoints c ON c.id=p.current_checkpoint_id "
        "WHERE r.id=:review AND j.id=:job",
        review=lease_identity.review_id,
        job=lease_identity.job_id,
    )
    if row is None:
        raise ReviewError("PLANNING_CONTEXT_INVALID", "规划输入或检查点引用缺失。")
    if (
        row["status"] != "running"
        or row["input_id"] != lease_identity.input_id
        or row["current_input_id"] != lease_identity.input_id
        or row["active_job_id"] != lease_identity.job_id
        or row["owner_boot_id"] != lease_identity.boot_id
        or row["attempt_token"] != lease_identity.attempt_token
    ):
        raise ReviewError("STALE_EXECUTION", "配置方案领取身份已变化。")
    frozen, checkpoint = json.loads(row["input_body"]), json.loads(row["checkpoint_body"])
    profile = frozen["execution_profile"]
    snapshot = store.row(
        conn,
        "SELECT manifest FROM contract_review_snapshots WHERE id=:id",
        id=frozen["snapshot_id"],
    )
    if (
        frozen.get("work_kind") != "planning"
        or row["protocol_version"] not in ("planning.s1.v1", "planning.s2.v1")
        or checkpoint.get("schema_version")
        != (
            "planning-checkpoint.s2.v1"
            if row["protocol_version"] == "planning.s2.v1"
            else "planning-checkpoint.s1.v1"
        )
        or service.profiles.get(profile["profile_id"]) != profile
        or snapshot is None
        or digest(json.loads(snapshot["manifest"])) != frozen["catalog_hash"]
    ):
        raise ReviewError("PLANNING_CONTEXT_INVALID", "规划协议、profile或资料目录不兼容。")
    if row["protocol_version"] == "planning.s2.v1":
        service.rules.fence(conn, lease_identity.review_id, frozen)
        for document in frozen.get("source_bundle", []):
            service.documents.require(conn, row["project_id"], document)
        planning = service.require(conn, lease_identity.review_id)
        if planning["paused"] or planning["phase"] == "cancelled":
            raise ReviewError("STALE_EXECUTION", "暂停或取消的需求不能领取。")
        service.inputs.verify_checkpoint(conn, row, checkpoint)
    return RuntimeContext(
        lease_identity.review_id,
        row["project_id"],
        lease_identity.job_id,
        lease_identity.input_id,
        lease_identity.boot_id,
        lease_identity.attempt_token,
        "planning",
        row["protocol_version"],
        profile["profile_id"],
        frozen["profile_hash"],
        json.dumps(profile, sort_keys=True),
        row["deadline"],
        lease_identity.review_id,
        frozen["snapshot_id"],
        frozen["catalog_hash"],
        row["current_checkpoint_id"],
        row["sequence"],
        frozen["rules_version"],
    )
