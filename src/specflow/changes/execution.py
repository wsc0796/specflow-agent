"""Execution-specific snapshot copies, atomic edits and read-only reconciliation."""

import hashlib
import io
import json
import os
import stat
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from specflow.changes.policy import safe_path
from specflow.changes.validation import run_validation
from specflow.contract_review.common import ReviewError, canonical, digest, identity, now


def no_links(path):
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ReviewError("CHANGE_ISOLATION_UNAVAILABLE", "执行目录不能穿越链接或联接。", 503)
        if part.exists() and getattr(part.stat(), "st_file_attributes", 0) & 0x400:
            raise ReviewError("CHANGE_ISOLATION_UNAVAILABLE", "执行目录不能穿越重解析点。", 503)


def directory(service, execution_id):
    if not execution_id.startswith("che_") or not execution_id[4:].isalnum():
        raise ReviewError("RESOURCE_NOT_FOUND", "执行身份无效。", 404)
    configured = Path(service.configuration.execution_root)
    no_links(configured)
    root = configured.resolve()
    target = root / execution_id
    no_links(target)
    if not target.is_relative_to(root):
        raise ReviewError("CHANGE_ISOLATION_UNAVAILABLE", "执行目录越界。", 503)
    with service.store.read() as conn:
        repositories = (
            service.store.execute(conn, "SELECT repository_path FROM projects").mappings().all()
        )
    for row in repositories:
        repository = Path(row["repository_path"]).resolve()
        if target.is_relative_to(repository) or repository.is_relative_to(target):
            raise ReviewError("CHANGE_ISOLATION_UNAVAILABLE", "执行目录不能与原仓库重叠。", 503)
    return target


def delivery_manifest(delivery):
    no_links(delivery)
    if not delivery.is_dir():
        raise ReviewError("CHANGE_DELIVERY_MISSING", "执行副本不存在。")
    result, total = {}, 0
    for current, dirs, files in os.walk(delivery, followlinks=False):
        for name in dirs + files:
            path = Path(current) / name
            no_links(path)
        for name in files:
            path = Path(current) / name
            if not stat.S_ISREG(path.stat().st_mode):
                raise ReviewError("CHANGE_UNEXPECTED_CONTENT", "交付目录包含非常规文件。")
            relative = path.relative_to(delivery).as_posix()
            safe_path(relative)
            size = path.stat().st_size
            total += size
            if total > 20 * 1024**2 or len(result) >= 30000:
                raise ReviewError("CHANGE_TOO_LARGE", "交付副本超出读取上限。", 413)
            result[relative] = digest(path.read_bytes())
    return result


def snapshot_files(service, proposal, context):
    with service.store.read() as conn:
        row = service.store.row(
            conn, "SELECT * FROM contract_review_snapshots WHERE id=:id", id=proposal["snapshot_id"]
        )
        manifest = json.loads(row["manifest"])
        project = service.store.row(
            conn, "SELECT repository_path FROM projects WHERE id=:id", id=row["project_id"]
        )
        blobs = (
            service.store.execute(
                conn,
                (
                    "SELECT `id`,`snapshot_id`,`path`,`roles`,"
                    "`raw_bytes`,`body_hash` FROM "
                    "contract_review_source_blobs WHERE "
                    "snapshot_id=:id"
                ),
                id=proposal["snapshot_id"],
            )
            .mappings()
            .all()
        )
        cached = {item["id"]: dict(item) for item in blobs}
    if digest(manifest) != proposal["snapshot_manifest_hash"]:
        raise ReviewError("CHANGE_BASELINE_CHANGED", "固定目录已变化。")
    objects, total, files = None, 0, {}
    folded = set()
    for item in manifest["files"]:
        path = safe_path(item["path"])
        if path.casefold() in folded:
            raise ReviewError("CHANGE_ISOLATION_UNAVAILABLE", "快照路径发生平台别名冲突。", 503)
        folded.add(path.casefold())
        if item.get("mode", "100644") not in ("100644", "100755"):
            raise ReviewError("CHANGE_ISOLATION_UNAVAILABLE", "不支持链接或子模块执行快照。", 503)
        blob = cached.get(item["source_id"])
        if blob:
            raw = bytes(blob["raw_bytes"])
            if digest(raw) != blob["body_hash"]:
                raise ReviewError("CHANGE_BASELINE_CHANGED", "冻结正文 hash 不符。")
        else:
            if not item.get("oid") or item.get("bytes", 0) > 1024**2:
                raise ReviewError(
                    "CHANGE_ISOLATION_UNAVAILABLE", "固定快照文件尚不可安全复制。", 503
                )
            if objects is None:
                from specflow.planning.sources import GitObjects

                objects = GitObjects(
                    project["repository_path"],
                    service.base.snapshot_reader.validate_path,
                    before_dispatch=lambda: service.dispatch_remaining(context),
                )
            raw = objects.git(["cat-file", "blob", item["oid"]], 1024**2)
        if item.get("body_hash") and digest(raw) != item["body_hash"]:
            raise ReviewError("CHANGE_BASELINE_CHANGED", "正文与批准快照 hash 不符。")
        if len(raw) != item.get("byte_count", item.get("bytes")):
            raise ReviewError("CHANGE_BASELINE_CHANGED", "正文与固定容量上界不符。")
        if item.get("oid"):
            calculated = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
            if calculated != item["oid"] or len(raw) != item["bytes"]:
                raise ReviewError("CHANGE_BASELINE_CHANGED", "固定 Git blob 不符。")
        total += len(raw)
        if total > 20 * 1024**2:
            raise ReviewError("CHANGE_TOO_LARGE", "执行快照超过 20 MiB。", 413)
        files[path] = raw
    return files


def prepare(service, execution_id, proposal, *, context=None):
    if context is None:
        with service.store.read() as conn:
            row = service.store.row(
                conn,
                (
                    "SELECT `id`,`review_id`,`proposal_id`,"
                    "`approval_id`,`status`,`owner_boot_id`,"
                    "`attempt_token`,`body`,`created_at` FROM "
                    "change_executions WHERE id=:id"
                ),
                id=execution_id,
            )
        context = {
            "execution_id": execution_id,
            "review_id": row["review_id"],
            "origin_kind": proposal["origin_kind"],
            "owner_boot_id": row["owner_boot_id"],
            "attempt_token": row["attempt_token"],
        }
    service.dispatch_remaining(context)
    files = snapshot_files(service, proposal, context)
    service.dispatch_remaining(context)
    root = directory(service, execution_id)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.mkdir(exist_ok=False)
    delivery = root / "delivery"
    delivery.mkdir()
    before = {name: digest(raw) for name, raw in files.items()}
    for name, raw in files.items():
        service.dispatch_remaining(context)
        target = delivery / name
        target.parent.mkdir(parents=True, exist_ok=True)
        no_links(target)
        with target.open("xb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    (root / "baseline.json").write_text(canonical(before), encoding="utf-8")
    if delivery_manifest(delivery) != before:
        raise ReviewError("CHANGE_BASELINE_CHANGED", "执行副本与固定快照不一致。")
    return delivery


def owned_bytes(service, execution_id):
    root = directory(service, execution_id)
    if not root.exists():
        return 0
    total = 0
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            no_links(Path(current) / name)
        for name in files:
            path = Path(current) / name
            if not stat.S_ISREG(path.stat().st_mode):
                raise ReviewError("CHANGE_UNEXPECTED_CONTENT", "执行目录包含非常规文件。")
            total += path.stat().st_size
    return total


def apply_edit(delivery, edit):
    target = delivery / safe_path(edit["path"])
    no_links(target)
    if not target.resolve().is_relative_to(delivery.resolve()):
        raise ReviewError("CHANGE_SCOPE_FORBIDDEN", "目标文件越界。", 403)
    if edit["before_hash"] is None:
        if target.exists():
            raise ReviewError("CHANGE_BEFORE_MISMATCH", "create 目标已存在。")
    elif not target.is_file() or digest(target.read_bytes()) != edit["before_hash"]:
        raise ReviewError("CHANGE_BEFORE_MISMATCH", "逐文件 before 不符。")
    target.parent.mkdir(parents=True, exist_ok=True)
    no_links(target.parent)
    temporary = target.with_name(".specflow-" + identity("tmp"))
    with temporary.open("xb") as handle:
        handle.write(edit["new_text"].encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
    if edit["before_hash"] is None:
        os.link(temporary, target)
        temporary.unlink()
    else:
        os.replace(temporary, target)
    actual = digest(target.read_bytes())
    if actual != edit["after_hash"]:
        raise ReviewError("CHANGE_AFTER_MISMATCH", "逐文件 after 不符。")
    return {
        "path": edit["path"],
        "before_hash": edit["before_hash"],
        "after_hash": actual,
        "status": "applied",
        "completed_at": now(),
    }


def inspect_delivery(service, execution_id, proposal):
    root = directory(service, execution_id)
    try:
        no_links(root / "baseline.json")
        before = json.loads((root / "baseline.json").read_text(encoding="utf-8"))
        with service.store.read() as conn:
            prepared = service.store.row(
                conn,
                (
                    "SELECT body FROM change_operations WHERE "
                    "execution_id=:id AND kind='prepare' AND "
                    "status='completed'"
                ),
                id=execution_id,
            )
        if prepared is None or json.loads(prepared["body"]).get("result", {}).get(
            "baseline_manifest_hash"
        ) != digest(before):
            raise ReviewError("CHANGE_BASELINE_CHANGED", "本地基线与已提交准备记录不符。")
        current = delivery_manifest(root / "delivery")
    except (OSError, ValueError, ReviewError) as error:
        return {"result": "unknown", "reason": getattr(error, "code", type(error).__name__)}
    expected = {**before, **{item["path"]: item["after_hash"] for item in proposal["edits"]}}
    changes = sorted(
        name for name in set(before) | set(current) if before.get(name) != current.get(name)
    )
    return {
        "result": "after"
        if current == expected
        else "before"
        if current == before
        else "mixed_or_foreign",
        "current_manifest_hash": digest(current),
        "expected_manifest_hash": digest(expected),
        "changed_paths": changes,
        "files": current,
    }


def finish_execution(service, context, status, *, error_code=None, artifact=None):
    # Physical observation is outside BEGIN IMMEDIATE. Unknown/active processes
    # keep their complete reservation and are never inferred quiescent here.
    with service.store.read() as conn:
        _, observed_body, _ = service.fence_in_tx(conn, context)
    observed_bytes = (
        owned_bytes(service, context["execution_id"])
        if status != "unknown" and observed_body["process_tree_quiesced"]
        else None
    )
    with service.store.transaction() as conn:
        row, body, proposal = service.fence_in_tx(conn, context)
        body.update(error_code=error_code, finished_at=now(), db_owner_terminated=True)
        if error_code in {
            "CHANGE_UNEXPECTED_CONTENT",
            "CHANGE_AFTER_MISMATCH",
            "CHANGE_BEFORE_MISMATCH",
            "CHANGE_BASELINE_CHANGED",
        }:
            body["validation_result"] = "FAIL"
            body["delivery_integrity"] = {
                "result": "FAIL",
                "error_code": error_code,
                "observed_at": now(),
            }
        if status != "unknown" and body["process_tree_quiesced"] and not body["time_settled"]:
            account = service.account_in_tx(conn, row["review_id"])
            elapsed = max(
                0,
                (
                    datetime.now(UTC)
                    - datetime.fromisoformat(body["started_at"].replace("Z", "+00:00"))
                ).total_seconds(),
            )
            account["execution_seconds_reserved"] -= body["execution_seconds_reserved"]
            account["execution_seconds_charged"] += elapsed
            service.save_account_in_tx(conn, row["review_id"], account)
            body.update(time_settled=True, execution_seconds_charged=elapsed)
        if artifact:
            service._insert(
                conn,
                "change_artifacts",
                artifact,
                id=artifact["artifact_id"],
                execution_id=row["id"],
                created_at=now(),
            )
            body["artifact_id"] = artifact["artifact_id"]
        service._save_execution(conn, row["id"], body, status=status)
        if observed_bytes is not None and status != "unknown" and body["process_tree_quiesced"]:
            service.storage_budget().settle_in_tx(conn, row["id"], observed_bytes)
        if status != "unknown" and body["process_tree_quiesced"]:
            service.store.execute(
                conn,
                (
                    "UPDATE contract_review_runtime SET "
                    "slot_execution_instance_id=NULL WHERE id=1 AND "
                    "slot_execution_instance_id=:id"
                ),
                id=row["id"],
            )
        service.store.execute(
            conn,
            ("UPDATE contract_reviews SET version=version+1,updated_at=:at WHERE id=:id"),
            id=row["review_id"],
            at=now(),
        )
        service.store.event(
            conn,
            row["review_id"],
            proposal["input_revision_id"],
            None,
            "change_execution_unknown" if status == "unknown" else "change_execution_finished",
            {
                "execution_id": row["id"],
                "operation_id": body["active_operation_id"],
                "status": status,
                "validation_result": body["validation_result"],
                "artifact_id": body["artifact_id"],
                "error_code": error_code,
            },
            execution_id=row["id"],
            operation_id=body["active_operation_id"],
        )


def process(service, context):
    execution_id = context["execution_id"]
    try:
        operation, proposal = service.authorize(context, "prepare")
        delivery = prepare(service, execution_id, proposal, context=context)
        service.finish_operation(
            context,
            operation,
            {
                "snapshot_id": proposal["snapshot_id"],
                "prepared": True,
                "baseline_manifest_hash": digest(delivery_manifest(delivery)),
            },
        )
        for edit in proposal["edits"]:
            operation, proposal = service.authorize(context, "apply", edit["path"])
            result = apply_edit(delivery, edit)
            service.finish_operation(context, operation, result)
        operation, proposal = service.authorize(context, "validate")
        root = directory(service, execution_id)
        observed = inspect_delivery(service, execution_id, proposal)
        if observed["result"] != "after":
            raise ReviewError("CHANGE_UNEXPECTED_CONTENT", "验证前完整副本与批准目标不一致。")

        def record_process(pid):
            with service.store.transaction() as conn:
                row, body, _ = service.fence_in_tx(conn, context)
                body.update(process_id=pid, process_tree_quiesced=False)
                service._save_execution(conn, row["id"], body)

        with service.store.read() as conn:
            _, execution_body, _ = service.fence_in_tx(conn, context)
        elapsed = (
            datetime.now(UTC)
            - datetime.fromisoformat(execution_body["started_at"].replace("Z", "+00:00"))
        ).total_seconds()
        validation = run_validation(
            delivery,
            root / "output",
            proposal["validation_profile"],
            observed["files"],
            [item["path"] for item in proposal["edits"]],
            record_process,
            timeout_seconds=max(0, execution_body["execution_seconds_reserved"] - elapsed),
            before_dispatch=lambda: service.dispatch_remaining(context, "validate"),
        )
        service.finish_operation(context, operation, validation)
        operation, proposal = service.authorize(context, "seal")
        final = inspect_delivery(service, execution_id, proposal)
        if final["result"] != "after":
            raise ReviewError("CHANGE_UNEXPECTED_CONTENT", "验证后完整副本发生额外变化。")
        artifact = None
        if validation["result"] == "PASS" and validation["process_tree_quiesced"]:
            artifact_id = identity("cha")
            artifact = {
                "artifact_id": artifact_id,
                "execution_id": execution_id,
                "proposal_hash": proposal["proposal_hash"],
                "manifest_hash": final["current_manifest_hash"],
                "files": final["files"],
                "changed_paths": final["changed_paths"],
                "validation_hash": digest(validation),
                "validation_result": "PASS",
                "created_at": now(),
            }
        service.finish_operation(
            context,
            operation,
            {"sealed": artifact is not None, "manifest_hash": final["current_manifest_hash"]},
        )
        finish_execution(service, context, "completed", artifact=artifact)
    except Exception as error:
        # An authorized action whose result was not persisted is always UNKNOWN,
        # including a known exception after an atomic replace. Never replay it.
        with service.store.read() as conn:
            try:
                _, body, _ = service.fence_in_tx(conn, context)
            except ReviewError:
                raise error
        status = (
            "unknown"
            if body["active_operation_id"] or not body["process_tree_quiesced"]
            else "failed"
        )
        finish_execution(
            service, context, status, error_code=getattr(error, "code", "CHANGE_INTERNAL_ERROR")
        )


def artifact_bytes(service, artifact_id):
    with service.store.read() as conn:
        row = service.store.row(conn, "SELECT * FROM change_artifacts WHERE id=:id", id=artifact_id)
        if row is None:
            raise ReviewError("RESOURCE_NOT_FOUND", "交付产物不存在。", 404)
        artifact = json.loads(row["body"])
        execution = service.store.row(
            conn,
            (
                "SELECT `id`,`review_id`,`proposal_id`,"
                "`approval_id`,`status`,`owner_boot_id`,"
                "`attempt_token`,`body`,`created_at` FROM "
                "change_executions WHERE id=:id"
            ),
            id=row["execution_id"],
        )
        if (
            execution["status"] != "completed"
            or json.loads(execution["body"])["validation_result"] != "PASS"
        ):
            raise ReviewError("CHANGE_ARTIFACT_UNAVAILABLE", "执行未形成合格封存。")
    delivery = directory(service, row["execution_id"]) / "delivery"
    if delivery_manifest(delivery) != artifact["files"]:
        raise ReviewError("CHANGE_ARTIFACT_CHANGED", "封存副本已变化。")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("SPECFlow-RECEIPT.json", canonical(artifact))
        for name in sorted(artifact["files"]):
            data = (delivery / name).read_bytes()
            if digest(data) != artifact["files"][name]:
                raise ReviewError("CHANGE_ARTIFACT_CHANGED", "下载时文件发生变化。")
            archive.writestr("delivery/" + name, data)
    return output.getvalue(), artifact
