"""Identity-bound structural evidence checks and unscored P0 human review material."""

import base64
import hashlib
import json
import re
from pathlib import Path

from specflow.contract_review.common import digest
from specflow.planning.protocol import S3_ACTION, GeneralPlan, ReviewResult

REQUIRED_FILES = (
    "configuration.json",
    "prepare-receipt.json",
    "intake.json",
    "status.json",
    "plan.json",
    "plan-history.json",
    "events.json",
    "transport-requests.json",
    "worker-evidence.json",
    "budget-evidence.json",
    "child-lifecycle.json",
    "run-receipt.json",
)


class PlanningScoreError(ValueError):
    pass


def read_json(path):
    if path.stat().st_size > 64 * 1024 * 1024:
        raise PlanningScoreError("PLANNING_SCORE_INPUT_TOO_LARGE")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def require(condition, code):
    if not condition:
        raise PlanningScoreError(code)


def validate_execution_binding(config, budget):
    from specflow.planning.live_revision import RESUME_AUTHORIZATION

    require(
        digest(budget["policy"]) == budget["policy_binding"] == config["profile"]["policy_binding"]
        and config["profile"]["provider_binding"] == config["provider_binding"]
        and config["dispatch_authorization"] == budget["policy"]["authorization"]
        and (config["profile"]["execution_mode"], config["dispatch_authorization"])
        in (
            ("test", "synthetic-offline-only"),
            ("live", "P3-user-CNY5-trials2-requests24-20261110"),
            ("live", "P3-user-CNY5-trials1-requests12-minimal-20261110"),
            ("live", RESUME_AUTHORIZATION),
        ),
        "PLANNING_EXECUTION_BINDING_MISMATCH",
    )


def validate_live_budget(budget):
    """Recompute batch costs from Provider usage and published tariffs, not account billing."""
    from specflow.planning.live_guard import LivePlanningPolicy, tariff
    from specflow.planning.trial_guard import instant

    raw = dict(budget["policy"])
    raw.pop("accounting")
    policy = LivePlanningPolicy(**raw)
    linked = None
    if policy.authorization_revision:
        revisions = budget.get("authorization_revisions", [])
        require(len(revisions) == 1, "PLANNING_AUTHORIZATION_REVISION_REQUIRED")
        record = json.loads(revisions[0]["body"])
        linked = budget.get("linked_history")
        require(
            digest(record) == revisions[0]["hash"] == policy.authorization_revision
            and record["linked"] == linked
            and record["effective_policy"]
            == {k: v for k, v in policy.batch_record().items() if k != "authorization_revision"}
            and digest({k: v for k, v in linked.items() if k != "snapshot_hash"})
            == linked["snapshot_hash"],
            "PLANNING_AUTHORIZATION_REVISION_MISMATCH",
        )
        from specflow.planning.live_revision import CARRIED_UNKNOWN

        linked_calls = linked["calls"]
        require(
            linked["requests"] == len(linked_calls) == 10
            and linked["trial_count"] == len(linked["trials"]) == 1
            and linked["settled_micro_cny"]
            == sum(r["settled"] or 0 for r in linked_calls)
            == 110727
            and linked["reserved_micro_cny"]
            == sum(r["reserved"] for r in linked_calls if r["settled"] is None)
            == 2161152
            and [r["id"] for r in linked_calls if r["settled"] is None] == [CARRIED_UNKNOWN],
            "PLANNING_LINKED_LIABILITY_INVALID",
        )
    require(
        budget["batch"]["id"] == policy.batch_id
        and (
            budget["batch"]["policy"] == record["primary_policy"]
            if linked
            else json.loads(budget["batch"]["policy"]) == policy.batch_record()
        ),
        "PLANNING_BATCH_IDENTITY_MISMATCH",
    )
    rows, trials = budget["calls"], budget["trials"]
    require(
        len(rows) + (linked["requests"] if linked else 0) <= policy.max_requests
        and len(trials) + (linked["trial_count"] if linked else 0) <= policy.max_trials
        and len({r["id"] for r in rows}) == len(rows)
        and len({r["instance_id"] for r in rows}) == len(rows),
        "PLANNING_BATCH_LIMIT_OR_IDENTITY_INVALID",
    )
    for row in rows:
        require(row["reserved"] == policy.quote(row["wire"]), "PLANNING_GUARD_RESERVATION_MISMATCH")
        if row["settled"] is None:
            require(
                row["state"] in ("reserved", "transport_entered", "UNKNOWN"),
                "PLANNING_UNKNOWN_USAGE_LIABILITY_LOST",
            )
            continue
        response, rate = row["response"], row["tariff"]
        usage = response["usage"]
        fields = (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
        )
        require(
            all(type(usage.get(k)) is int and usage[k] >= 0 for k in fields)
            and usage["prompt_tokens"]
            == usage["prompt_cache_hit_tokens"] + usage["prompt_cache_miss_tokens"]
            and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
            and usage["prompt_tokens"] <= policy.input_token_bound
            and usage["completion_tokens"] <= policy.output_token_limit
            and response["model"] == row["response_model"]
            and row["response_model"] in (policy.model, "deepseek-flash"),
            "PLANNING_LIVE_USAGE_INVALID",
        )
        start_rate = tariff(instant(rate["dispatched_at"]))
        end_rate = tariff(instant(rate["response_received_at"]))
        expected = max((start_rate, end_rate), key=lambda r: r["miss"])
        require(
            all(rate[k] == expected[k] for k in ("miss", "hit_hundredths", "output")),
            "PLANNING_LIVE_TARIFF_MISMATCH",
        )
        charge = (
            usage["prompt_cache_miss_tokens"] * rate["miss"] * 100
            + usage["prompt_cache_hit_tokens"] * rate["hit_hundredths"]
            + usage["completion_tokens"] * rate["output"] * 100
            + 99
        ) // 100
        require(row["settled"] == charge, "PLANNING_GUARD_SETTLEMENT_MISMATCH")
    settled = sum(r["settled"] or 0 for r in rows)
    reserved = sum(r["reserved"] for r in rows if r["settled"] is None)
    summary = budget["summary"]
    if linked:
        settled += linked["settled_micro_cny"]
        reserved += linked["reserved_micro_cny"]
    require(
        summary["currency"] == "CNY"
        and summary["calls"] == len(rows) + (linked["requests"] if linked else 0)
        and summary["trials"] == len(trials) + (linked["trial_count"] if linked else 0)
        and summary["settled_micro_cny"] == settled
        and summary["reserved_micro_cny"] == reserved
        and summary["real_remote_requests"]
        == sum(r["tariff"] is not None for r in rows) + (linked["requests"] if linked else 0)
        and settled + reserved <= policy.max_cost_micro_cny,
        "PLANNING_GUARD_BUDGET_TOTAL_MISMATCH",
    )


def validate_worker_budget(account, calls, entries, planning_id):
    """Recompute the existing Worker fields; unknown tokens remain None/reserved."""
    bodies = {row["id"]: json.loads(row["body"]) for row in calls}
    model = [body for body in bodies.values() if body.get("kind", "model") == "model"]
    parsed_entries = []
    for entry in entries:
        require(
            entry["review_id"] == planning_id and entry["call_id"] in bodies,
            "PLANNING_BUDGET_ENTRY_IDENTITY_MISMATCH",
        )
        parsed_entries.append(json.loads(entry["body"]))
    require(
        sum(entry.get("model_calls", 0) for entry in parsed_entries) == account["model_calls"]
        and sum(entry.get("tool_actions", 0) for entry in parsed_entries)
        == account["tool_actions"],
        "PLANNING_BUDGET_ENTRY_TOTAL_MISMATCH",
    )
    known_dimensions = 0
    for dimension in ("input_tokens", "output_tokens"):
        values, reserved = [], 0
        for body in model:
            value, liability = body["usage"][dimension], body["usage_reserved"][dimension]
            require(
                (value is None or type(value) is int and value >= 0)
                and type(liability) is int
                and liability >= 0,
                "PLANNING_USAGE_FIELD_INVALID",
            )
            if value is None:
                require(liability > 0, "PLANNING_UNKNOWN_USAGE_LIABILITY_LOST")
            else:
                require(liability == 0, "PLANNING_KNOWN_USAGE_STILL_RESERVED")
                values.append(value)
            reserved += liability
        known_dimensions += len(values)
        expected = {
            "known": sum(values),
            "reserved": reserved,
            "unknown_calls": len(model) - len(values),
        }
        require(
            account["token_ledger"][dimension] == expected
            and account[dimension] == (sum(values) if len(values) == len(model) else None)
            and sum(entry.get(dimension, 0) for entry in parsed_entries) == sum(values),
            "PLANNING_CUMULATIVE_USAGE_MISMATCH",
        )
    all_known = known_dimensions == 2 * len(model)
    expected_status = (
        ("known_zero" if account["input_tokens"] == account["output_tokens"] == 0 else "known")
        if all_known
        else "partial"
        if known_dimensions
        else "unknown"
    )
    require(account["usage_status"] == expected_status, "PLANNING_USAGE_STATUS_MISMATCH")


def score_archive(
    root,
    *,
    case_manifest,
    template,
    review_packet,
    expected_plan_id=None,
    expected_input_id=None,
    expected_plan_hash=None,
):
    root = Path(root).resolve()
    manifest = read_json(root / "archive-manifest.json")
    missing = [
        name
        for name in REQUIRED_FILES
        if not (root / name).is_file() or name not in manifest["files"]
    ]
    if missing:
        return {
            "schema_version": "planning-score.v1",
            "trial_id": manifest.get("trial_id"),
            "structural_verdict": "UNDETERMINED",
            "missing_evidence": missing,
            "business_verdict": "PENDING",
            "human_semantics": "NOT_RUN",
        }
    documents = {}
    for name in REQUIRED_FILES:
        require(
            digest((root / name).read_bytes()) == manifest["files"][name],
            "PLANNING_ARCHIVE_HASH_MISMATCH:" + name,
        )
        documents[name] = read_json(root / name)
    config, intake, status, plan = (
        documents[name]
        for name in ("configuration.json", "intake.json", "status.json", "plan.json")
    )
    worker, budget = documents["worker-evidence.json"]["tables"], documents["budget-evidence.json"]
    missing_tables = [
        table
        for table in (
            "contract_review_inputs",
            "contract_review_calls",
            "contract_review_events",
            "contract_review_budget_accounts",
            "contract_review_budget_entries",
            "contract_review_snapshots",
            "planning_plans",
            "planning_candidates",
            "planning_acceptances",
            "planning_checkpoints",
            "planning_reviews",
        )
        if not worker.get(table)
    ]
    if missing_tables:
        return {
            "schema_version": "planning-score.v1",
            "trial_id": manifest.get("trial_id"),
            "structural_verdict": "UNDETERMINED",
            "missing_evidence": missing_tables,
            "business_verdict": "PENDING",
            "human_semantics": "NOT_RUN",
        }
    subject = {
        "trial_id": config["trial_id"],
        "planning_id": plan["planning_id"],
        "input_id": plan["input_id"],
        "plan_id": plan["plan_id"],
        "plan_hash": digest(plan["payload"]),
        "profile_hash": config["profile_hash"],
        "source_commit": config["source_commit"],
        "configuration_hash": digest(config),
        "archive_manifest_hash": digest(manifest),
    }
    require(
        expected_plan_id is None or expected_plan_id == subject["plan_id"],
        "PLANNING_PLAN_ID_MISMATCH",
    )
    require(
        expected_input_id is None or expected_input_id == subject["input_id"],
        "PLANNING_INPUT_ID_MISMATCH",
    )
    require(
        expected_plan_hash is None or expected_plan_hash == subject["plan_hash"],
        "PLANNING_PLAN_HASH_MISMATCH",
    )
    require(
        manifest["trial_id"] == config["trial_id"] == budget["policy"]["trial_id"],
        "PLANNING_TRIAL_ID_MISMATCH",
    )
    require(
        intake["response"]["planning_id"] == plan["planning_id"] == status["planning_id"]
        and intake["response"]["input_id"] == plan["input_id"] == status["input_id"]
        and status["current_plan_id"] == plan["plan_id"],
        "PLANNING_CURRENT_IDENTITY_MISMATCH",
    )
    GeneralPlan.model_validate(plan["payload"])
    require(digest(config["profile"]) == config["profile_hash"], "PLANNING_PROFILE_HASH_MISMATCH")
    validate_execution_binding(config, budget)
    inputs = {row["id"]: row for row in worker.get("contract_review_inputs", [])}
    require(plan["input_id"] in inputs, "PLANNING_FROZEN_INPUT_MISSING")
    frozen = json.loads(inputs[plan["input_id"]]["body"])
    require(
        digest({key: value for key, value in frozen.items() if key != "input_hash"})
        == frozen["input_hash"],
        "PLANNING_INPUT_HASH_MISMATCH",
    )
    require(
        frozen["execution_profile"] == config["profile"]
        and frozen["profile_hash"] == config["profile_hash"]
        and frozen["commit_sha"] == config["source_commit"]
        and frozen["request"] == config["request"]
        and digest(frozen["request"]) == config["request_hash"],
        "PLANNING_FROZEN_CONFIG_MISMATCH",
    )
    snapshots = {row["id"]: row for row in worker["contract_review_snapshots"]}
    require(frozen["snapshot_id"] in snapshots, "PLANNING_SOURCE_SNAPSHOT_MISSING")
    catalog = json.loads(snapshots[frozen["snapshot_id"]]["manifest"])
    require(
        digest(catalog) == frozen["catalog_hash"]
        and catalog["commit_sha"] == config["source_commit"]
        and catalog["catalog_complete"] is True
        and len(catalog["files"]) == config["source_preparation"]["path_count"],
        "PLANNING_SOURCE_CATALOG_MISMATCH",
    )
    catalog_sources = {item["source_id"]: item for item in catalog["files"]}
    require(
        config["documents"] == frozen.get("source_bundle", []) == [],
        "PLANNING_SOURCE_SCOPE_MISMATCH",
    )
    rows = {row["id"]: row for row in worker.get("planning_plans", [])}
    require(
        plan["plan_id"] in rows and json.loads(rows[plan["plan_id"]]["body"]) == plan,
        "PLANNING_PERSISTED_PLAN_MISMATCH",
    )
    candidates = {row["id"]: row for row in worker.get("planning_candidates", [])}
    require(plan["candidate_id"] in candidates, "PLANNING_CANDIDATE_MISSING")
    candidate = candidates[plan["candidate_id"]]
    candidate_body = json.loads(candidate["body"])
    require(
        candidate["review_id"] == plan["planning_id"]
        and candidate["input_id"] == plan["input_id"]
        and digest(candidate_body) == candidate["content_hash"] == plan["candidate_hash"]
        and candidate_body["plan"] == plan["payload"]
        and candidate_body["delivery"] == plan["status"],
        "PLANNING_CANDIDATE_BINDING_MISMATCH",
    )
    missing_evidence = []
    calls = {row["id"]: row for row in worker.get("contract_review_calls", [])}
    model_calls = {
        call_id: row
        for call_id, row in calls.items()
        if json.loads(row["body"]).get("kind", "model") == "model"
    }
    tool_calls = {
        call_id: row
        for call_id, row in calls.items()
        if json.loads(row["body"]).get("kind") == "tool"
    }
    accounts = worker["contract_review_budget_accounts"]
    require(
        len(accounts) == 1 and accounts[0]["review_id"] == plan["planning_id"],
        "PLANNING_BUDGET_ACCOUNT_IDENTITY_MISMATCH",
    )
    cumulative = json.loads(accounts[0]["body"])
    require(
        type(cumulative.get("model_calls")) is int
        and cumulative["model_calls"] == len(model_calls)
        and cumulative["tool_actions"] == len(tool_calls)
        and cumulative == status["budget"],
        "PLANNING_CUMULATIVE_BUDGET_MISMATCH",
    )
    validate_worker_budget(
        cumulative,
        list(calls.values()),
        worker["contract_review_budget_entries"],
        plan["planning_id"],
    )
    acceptances = {row["call_id"]: row for row in worker.get("planning_acceptances", [])}
    checkpoints = {row["id"]: row for row in worker.get("planning_checkpoints", [])}
    pointers = [
        row
        for row in worker.get("planning_requests", [])
        if row["review_id"] == plan["planning_id"]
    ]
    require(
        len(pointers) == 1
        and pointers[0]["current_plan_id"] == plan["plan_id"]
        and pointers[0]["current_checkpoint_id"] == status["checkpoint_id"]
        and status["checkpoint_id"] in checkpoints,
        "PLANNING_CURRENT_POINTER_MISMATCH",
    )
    for call_id, accepted in acceptances.items():
        require(call_id in calls, "PLANNING_ACCEPTED_CALL_MISSING")
        call = calls[call_id]
        body, receipt = json.loads(call["body"]), json.loads(accepted["receipt"])
        require(
            body["input_id"] == accepted["input_id"] == plan["input_id"]
            and accepted["review_id"] == plan["planning_id"]
            and body["acceptance"]["accepted"] is True
            and body["acceptance"]["acceptance_id"] == accepted["id"]
            and digest(body["result"]) == body["acceptance"]["result_hash"]
            and receipt["checkpoint_id"] in checkpoints,
            "PLANNING_ACCEPTANCE_BINDING_MISMATCH",
        )
        checkpoint = checkpoints[receipt["checkpoint_id"]]
        require(
            checkpoint["input_id"] == plan["input_id"]
            and checkpoint["review_id"] == plan["planning_id"]
            and checkpoint["sequence"] == receipt["checkpoint_sequence"],
            "PLANNING_CHECKPOINT_BINDING_MISMATCH",
        )
    review_rows = {row["id"]: row for row in worker.get("planning_reviews", [])}
    if plan["status"] == "complete":
        if plan["review_receipt_id"] not in review_rows:
            missing_evidence.append("candidate-bound Reviewer receipt")
        else:
            row = review_rows[plan["review_receipt_id"]]
            verdict = ReviewResult.model_validate(json.loads(row["body"])).model_dump()
            require(
                verdict["outcome"] == "accept"
                and verdict["candidate_id"] == candidate["id"]
                and verdict["candidate_hash"] == candidate["content_hash"]
                and verdict["input_id"] == plan["input_id"]
                and verdict["rules_version"] == candidate["rules_version"]
                and verdict["basis_sequence"] == candidate["basis_sequence"]
                and row["call_id"] in acceptances,
                "PLANNING_REVIEW_BINDING_MISMATCH",
            )
    read_refs = {}
    for call_id in acceptances:
        body = json.loads(calls[call_id]["body"])
        if body.get("kind") == "tool" and body["result"].get("tool") in (
            "read_file",
            "read_document",
        ):
            for evidence in body["result"].get("evidence", []):
                require(
                    digest(evidence["excerpt"].encode()) == evidence["excerpt_hash"],
                    "PLANNING_EXCERPT_HASH_MISMATCH",
                )
                read_refs[evidence["evidence_id"]] = {
                    "call_id": call_id,
                    "acceptance_id": acceptances[call_id]["id"],
                    **evidence,
                }
    if not read_refs:
        missing_evidence.append("accepted original source text")
    require(
        set(plan["payload"]["evidence_refs"]) <= set(read_refs) | {plan["input_id"]},
        "PLANNING_PLAN_REFERENCE_MISMATCH",
    )
    blobs = {row["id"]: row for row in worker.get("contract_review_source_blobs", [])}
    for evidence in read_refs.values():
        if evidence["source_id"] not in blobs:
            missing_evidence.append("source blob:" + evidence["source_id"])
            continue
        encoded = blobs[evidence["source_id"]]["raw_bytes"]
        raw = base64.b64decode(encoded["value"], validate=True)
        require(
            digest(raw) == encoded["sha256"] == blobs[evidence["source_id"]]["body_hash"],
            "PLANNING_SOURCE_BLOB_HASH_MISMATCH",
        )
        source = catalog_sources.get(evidence["source_id"])
        oid = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        require(
            source is not None
            and source["path"] == evidence["path"] == blobs[evidence["source_id"]]["path"]
            and source["oid"] == evidence["blob_oid"] == oid,
            "PLANNING_FIXED_GIT_SOURCE_MISMATCH",
        )
        excerpt = "".join(
            raw.decode("utf-8").splitlines(keepends=True)[
                evidence["start_line"] - 1 : evidence["end_line"]
            ]
        )
        require(excerpt == evidence["excerpt"], "PLANNING_ORIGINAL_TEXT_MISMATCH")
    transport = documents["transport-requests.json"]
    live = config["profile"]["execution_mode"] == "live"
    budget_calls = {
        row["id"]: row
        for row in budget["calls"]
        if not live or row["identity"]["trial_id"] == config["trial_id"]
    }
    capture_ids = [capture["identity"]["call_id"] for capture in transport]
    require(len(capture_ids) == len(set(capture_ids)), "PLANNING_TRANSPORT_CALL_DUPLICATED")
    require(
        set(capture_ids) <= set(model_calls) and set(budget_calls) <= set(model_calls),
        "PLANNING_TRANSPORT_CALL_SET_MISMATCH",
    )
    for call_id in sorted(set(model_calls) - set(capture_ids)):
        missing_evidence.append("actual Provider transport request:" + call_id)
    for call_id in sorted(set(model_calls) - set(budget_calls)):
        missing_evidence.append("guard reservation:" + call_id)
    if live:
        validate_live_budget(budget)
    else:
        require(
            budget["summary"]["calls"] == len(budget["calls"])
            and budget["summary"]["settled_units"]
            == sum(row["settled"] or 0 for row in budget["calls"])
            and budget["summary"]["reserved_units"]
            == sum(row["reserved"] for row in budget["calls"] if row["settled"] is None),
            "PLANNING_GUARD_BUDGET_TOTAL_MISMATCH",
        )
    if not transport:
        missing_evidence.append("actual Provider transport requests")
    for capture in transport:
        identity, wire = capture["identity"], capture["wire"]
        require(
            identity["trial_id"] == config["trial_id"]
            and identity["input_id"] == plan["input_id"]
            and identity["planning_id"] == plan["planning_id"]
            and identity["profile_hash"] == config["profile_hash"]
            and identity["call_id"] in calls
            and identity["call_id"] in budget_calls,
            "PLANNING_TRANSPORT_BINDING_MISMATCH",
        )
        body = json.loads(calls[identity["call_id"]]["body"])
        entry = budget_calls[identity["call_id"]]
        require(
            body["execution_instance_id"] == identity["instance_id"] == entry["instance_id"]
            and body["projection"]["payload"] == wire == entry["wire"]
            and entry["identity"] == identity,
            "PLANNING_CALL_INSTANCE_MISMATCH",
        )
        require(
            entry["reserved"]
            == (2_161_152 if live else budget["policy"]["input_token_bound"] + wire["max_tokens"]),
            "PLANNING_GUARD_RESERVATION_MISMATCH",
        )
        if entry["settled"] is not None:
            require(
                all(
                    type(body["usage"].get(key)) is int for key in ("input_tokens", "output_tokens")
                )
                and (
                    entry["response"]["usage"]["prompt_tokens"] == body["usage"]["input_tokens"]
                    and entry["response"]["usage"]["completion_tokens"]
                    == body["usage"]["output_tokens"]
                    if live
                    else entry["settled"]
                    == body["usage"]["input_tokens"] + body["usage"]["output_tokens"]
                ),
                "PLANNING_GUARD_SETTLEMENT_MISMATCH",
            )
        else:
            require(entry["reserved"] > 0, "PLANNING_UNKNOWN_USAGE_LIABILITY_LOST")
        protocol = json.loads(wire["messages"][1]["content"]).get("model_protocol")
        expected_schema = (
            ReviewResult.model_json_schema()
            if protocol and protocol.get("response_kind") == "review"
            else S3_ACTION.json_schema()
        )
        if not protocol or protocol.get("response_schema") != expected_schema:
            missing_evidence.append("complete model-visible protocol:" + identity["call_id"])
        data = json.loads(wire["messages"][1]["content"])
        if protocol:
            require(
                protocol["rules"]["rules_version"] == data["rules_version"] == plan["rules_version"]
                and protocol["rules"]["rules_basis"] == frozen["rules_basis"]
                and protocol["reference_domain"]["input_id"] == plan["input_id"]
                and wire["model"] == config["profile"]["model"],
                "PLANNING_WIRE_PROTOCOL_BINDING_MISMATCH",
            )
        serialized = json.dumps(wire, ensure_ascii=False)
        require(
            not any(
                marker in serialized
                for marker in (
                    "specflow-p0-case-manifest",
                    "specflow-p0-score-record",
                    "P0_REVIEW_PACKET_v0.2",
                )
            ),
            "PLANNING_EVALUATOR_MATERIAL_LEAKED",
        )
        if not capture.get("reservation_visible_from_separate_connection") or not capture.get(
            "worker_lease_verified_from_separate_connection"
        ):
            missing_evidence.append("independent reservation/lease proof:" + identity["call_id"])
    events = documents["events.json"]
    raw_events = {row["id"]: row for row in worker["contract_review_events"]}
    for event in events:
        row = raw_events.get(event["event_id"])
        require(
            row is not None
            and json.loads(row["body"]) == event
            and digest(json.loads(row["payload"])) == row["payload_hash"] == event["payload_hash"],
            "PLANNING_EVENT_BINDING_MISMATCH",
        )
    publications = [
        row
        for row in raw_events.values()
        if row["event_type"] == "planning_published" and row["input_id"] == plan["input_id"]
    ]
    if not any(
        json.loads(row["payload"]).get("plan_id") == plan["plan_id"] for row in publications
    ):
        missing_evidence.append("plan-bound publication payload")
    if not any(
        event.get("event_type") == "planning_published"
        and event.get("input_revision_id", event.get("input_id")) == plan["input_id"]
        for event in events
    ):
        missing_evidence.append("same-input publication event")
    history = documents["plan-history.json"]["items"]
    require(
        any(
            item["id"] == plan["plan_id"]
            and item["input_id"] == plan["input_id"]
            and item["plan"] == plan
            for item in history
        ),
        "PLANNING_HISTORY_BINDING_MISMATCH",
    )
    life, run = documents["child-lifecycle.json"], documents["run-receipt.json"]
    if "trial_id" not in run or "configuration_hash" not in run:
        missing_evidence.append("run trial/configuration identity")
    else:
        require(
            run["trial_id"] == config["trial_id"] and run["configuration_hash"] == digest(config),
            "PLANNING_RUN_IDENTITY_MISMATCH",
        )
    runtime_identity = run.get("runtime_identity") or {}
    if (
        run.get("runtime_identity_verified") is not True
        or not all(
            key in runtime_identity
            for key in ("pid", "parent_pid", "launch_id", "trial_id", "configuration_hash")
        )
        or not all(key in life for key in ("pid", "parent_pid", "launch_id"))
        or not all(key in run for key in ("pid", "popen_pid", "parent_pid", "launch_id"))
    ):
        missing_evidence.append("verified API runtime process identity")
    else:
        require(
            runtime_identity["pid"] == run["pid"] == run["popen_pid"] == life["pid"]
            and runtime_identity["parent_pid"] == run["parent_pid"] == life["parent_pid"]
            and runtime_identity["launch_id"] == run["launch_id"] == life["launch_id"]
            and runtime_identity["configuration_hash"] == run.get("configuration_hash")
            and runtime_identity["trial_id"] == run.get("trial_id"),
            "PLANNING_RUNTIME_PROCESS_IDENTITY_MISMATCH",
        )
    if (
        life.get("shutdown_phase") != "closed"
        or life.get("worker_thread_alive") is not False
        or life.get("adapter", {}).get("phase") != "closed"
        or run.get("exit_code") != 0
        or not run.get("process_exited")
    ):
        missing_evidence.append("physical child/Worker/adapter cleanup")
    required = ["C08", "C09", "C10", "N01", "N02"]
    applicability, score_template = read_json(Path(case_manifest)), read_json(Path(template))
    require(
        applicability["applicability"]["PLX-CONFIG-01"]["required"] == required
        and applicability["commit"] == config["source_commit"],
        "PLANNING_FROZEN_P0_MISMATCH",
    )
    packet = Path(review_packet).read_text(encoding="utf-8-sig")
    criteria = []
    for item in score_template["criteria"]:
        applicable = item["id"] in required
        match = re.search(r"^\| " + re.escape(item["id"]) + r" \| (.+) \|$", packet, re.MULTILINE)
        criteria.append(
            {
                **item,
                "applicable": applicable,
                "score": "U" if applicable else "NA",
                "requirement": match.group(1) if match else None,
                "reason": "待独立上下文初评和用户复核；结构材料不能代替语义评分。"
                if applicable
                else "PLX-CONFIG-01冻结适用矩阵不含本项。",
                "output_reference": "plan.json#/payload" if applicable else None,
                "source_reference": list(read_refs) if applicable else None,
            }
        )
    fatal = []
    for key in ("F01", "F02", "F03", "F04", "F05", "F06"):
        match = re.search(r"^- " + key + r"：(.+)$", packet, re.MULTILINE)
        conditional = key in ("F02", "F03", "F04")
        fatal.append(
            {
                "id": key,
                "condition": match.group(1) if match else None,
                "applicable": not conditional,
                "verdict": "NA" if conditional else "PENDING",
                "reason": {
                    "F02": "本例不是SERVER_ENFORCED分支。",
                    "F03": "本试次无注入业务回答。",
                    "F04": "本试次未触发需求更新。",
                }.get(key, "需独立语义审查；未以受控输出自判通过。"),
            }
        )
    return {
        "schema_version": "planning-score.v1",
        **subject,
        "case_id": "PLX-CONFIG-01",
        "structural_verdict": "UNDETERMINED" if missing_evidence else "PASS",
        "missing_evidence": missing_evidence,
        "evidence": list(read_refs.values()),
        "criteria": criteria,
        "fatal_checks": fatal,
        "human_semantics": "NOT_RUN",
        "business_verdict": "PENDING",
        "independent_initial_review": None,
        "user_final_confirmation": None,
        "generation_source_masked": False,
        "real_remote_requests": budget["summary"]["real_remote_requests"] if live else 0,
        "controlled_generation": not live,
        "execution_identity": {
            "frozen_execution_mode": config["profile"]["execution_mode"],
            "model": config["profile"]["model"],
            "provider_binding": config["provider_binding"],
            "policy_binding": budget["policy_binding"],
            "transport": "httpx.HTTPTransport(retries=0)" if live else "httpx.MockTransport",
            "authorization": config["dispatch_authorization"],
            "real_remote_authorized": live,
        },
        "evaluator_sources": {
            str(path): digest(Path(path).read_bytes())
            for path in (case_manifest, template, review_packet)
        },
    }
