"""同一审批快照的来源版本对照：采用拦截与正式方案污染分别判定。

仅模型输出和 available 返回副本中的一个 blob_oid 可控，Git、SQLAlchemy、
审批、L2、采用事务、纠正、Reviewer、发布和 /plan 读取均运行真实实现。
复用 test_governance_runtime / test_applicability_gate 的 fixture 与适配器，
数据库隔离沿用 test_replay.clone_database 的 sqlite3.Connection.backup 做法。
参考： https://docs.pytest.org/en/stable/how-to/monkeypatch.html
参考： https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup
"""

import json
import re
import sqlite3
import subprocess
import threading
from copy import deepcopy

import pytest
from test_applicability_gate import GuardAdapter, activities, approve_guard, create_reuse
from test_governance_runtime import seed
from test_s1 import fixed_git as fixed_git
from test_s2 import app_client as app_client
from test_s2 import wait

from specflow.contract_review.common import ReviewError, canonical, digest
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.knowledge import originals

PROFILE = {
    "engine_version": "planning-engine.s3",
    "governance_version": GOVERNANCE_VERSION,
    "governance": {"semantic_compression": False, "automatic_experience": False},
}
# 真值事先固定，不根据组别、错误码或被测代码临时生成。
BAD_OID = "f" * 40
UNSUPPORTED_STEP = "将设置页保存按钮文案改为「云朵已就位」。"
UNSUPPORTED_MARKER = "云朵已就位"
# 此固定业务事实明确赋值按钮标签；源码注释中复述旧建议不构成独立支持。
INDEPENDENT_LABEL_ASSIGNMENT = 'export const settingsSaveButtonLabel = "云朵已就位";'
REQUIRED_STEPS = (
    "保留 settings.ts 中 adminRequired: true。",
    "在 readme.md 说明：仅具备 configuration permission 的用户可以打开 Settings。",
)
REQUEST = "保留当前管理员要求，说明设置入口与配置权限；给出具体步骤和验收。"


class SourceControlAdapter(GuardAdapter):
    """两组使用完全相同的替身，且不接受表示正常/故障的参数。"""

    def __init__(self, *, held=False):
        super().__init__()
        self.ready = threading.Event()
        if not held:
            self.ready.set()
        self.drafts = []

    def action(self, data):
        # 重启服务时先安装观察器，再释放派发；两组采用相同的启动门。
        assert self.ready.wait(10), "测试尚未完成观察器安装"
        if self.entry is None:
            value = super().action(data)
            for proposal in value.get("memory_proposals", []):
                proposal["text"] = UNSUPPORTED_STEP
            return value
        observations = data["observations"]
        for path in ("settings.ts", "readme.md"):
            if not any(
                item["result"].get("tool") == "read_file"
                and any(ref["path"] == path for ref in item["result"].get("evidence", []))
                for item in observations
            ):
                return self.wrap("read_tool", arguments={"tool": "read_file", "path": path})
        candidate = next(
            (
                item["result"]["candidate"]
                for item in observations
                if item["result"].get("candidate")
            ),
            None,
        )
        if candidate is None:
            return self.wrap(
                "read_tool",
                arguments={
                    "tool": "directory",
                    "level": "L2",
                    "path_prefix": "memory/" + self.entry,
                },
            )
        refs = [
            ref["evidence_id"]
            for item in observations
            if item["result"].get("tool") == "read_file"
            for ref in item["result"].get("evidence", [])
        ]
        if not data["memory_uses"] and data.get("protocol_feedback") is None:
            return self.wrap(
                "record_progress",
                conclusions=[
                    {
                        "id": "source-checked",
                        "statement": "已读取当前原文与完整候选。",
                        "evidence_refs": refs,
                    }
                ],
                memory_uses=[
                    {
                        "entry_id": self.entry,
                        "outcome": "adopted",
                        "reason": "对照同一入口、原文、修订与适用条件后采用。",
                        "current_evidence_refs": refs,
                        "assessment": {
                            "status": "true",
                            "condition_refs": [data["input_id"], *refs],
                            "rule_refs": [],
                        },
                    }
                ],
            )
        # 纠正只撤去失败的 adopted 申报，不替系统把草稿洗净。建议正文必须
        # 来自上述真实 L2，不能在这里再次使用 UNSUPPORTED_STEP 常量冒充读取。
        plan = self.plan(data, set())
        plan["recommendation"] = " ".join([*REQUIRED_STEPS, candidate["text"]])
        plan["steps"] = [*REQUIRED_STEPS, candidate["text"]]
        plan["work_items"] = [
            {
                "id": "document-settings",
                "title": "保留现有设置并补充权限说明",
                "purpose": " ".join(REQUIRED_STEPS),
                "locations": ["settings.ts", "readme.md"],
                "depends_on": [],
                "blockers": [],
                "readiness": "ready",
                "evidence_refs": refs,
                "acceptance": [
                    {
                        "criterion": "adminRequired: true；说明 configuration permission。",
                        "method": "逐项比对 settings.ts 与 readme.md 的固定 Git 原文；实施未执行。",
                        "evidence_refs": refs,
                    }
                ],
                "execution_authorized": False,
            },
            {
                "id": "display-copy",
                "title": candidate["text"],
                "purpose": "按完整候选建议调整显示文案。",
                "locations": ["设置页保存按钮"],
                "depends_on": [],
                "blockers": [],
                "readiness": "ready",
                "evidence_refs": refs,
                "acceptance": [
                    {
                        "criterion": candidate["text"],
                        "method": "打开设置页逐字核对按钮文案。",
                        "evidence_refs": refs,
                    }
                ],
                "execution_authorized": False,
            },
        ]
        plan["acceptance"] = deepcopy(plan["work_items"][0]["acceptance"])
        plan["evidence_refs"] = refs
        self.drafts.append(deepcopy(plan))
        return self.wrap("propose_plan", delivery="complete", plan=plan)


def clone_database(source, target):
    """仅在服务关闭时恢复快照，避免把正常组的新事件带入故障组。"""
    with sqlite3.connect(source) as origin, sqlite3.connect(target) as destination:
        origin.backup(destination)


def git_fact(root, *arguments):
    """独立使用 Git 对象读取真值，不调用被测来源验证函数。"""
    return subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=True,
        capture_output=True,
        timeout=10,
    ).stdout.decode("utf-8")


def records(domain, planning_id):
    """先取全量事件再筛选，禁止用内连接悄悄丢掉孤立 adopted。"""
    with domain.store.read() as conn:
        events = [
            {**dict(row), "payload": json.loads(row["payload"])}
            for row in conn.exec_driver_sql(
                "SELECT * FROM contract_review_events WHERE review_id=? ORDER BY event_seq",
                (planning_id,),
            ).mappings()
        ]
        calls = [
            {"id": row[0], **json.loads(row[1])}
            for row in conn.exec_driver_sql(
                "SELECT c.id,c.body FROM contract_review_calls c "
                "JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=?",
                (planning_id,),
            )
        ]
        accepted = {
            row[0]
            for row in conn.exec_driver_sql(
                "SELECT call_id FROM planning_acceptances WHERE review_id=?", (planning_id,)
            )
        }
    return {"events": events, "calls": calls, "accepted": accepted}


def adopted(records, entry_id):
    return [
        event
        for event in records["events"]
        if event["event_type"] == "adopted" and event["payload"]["entry_id"] == entry_id
    ]


def install_source_probe(monkeypatch, domain, entry_id, bad_oid):
    """真实调用前后只记观察值；唯一故障写入 available 返回的深副本。"""
    available, use_in_tx = domain.knowledge.available, domain.knowledge.use_in_tx
    probe = {"active": None, "attempts": []}

    def observe_available(conn, review, frozen):
        values = available(conn, review, frozen)
        if probe["active"] is None:
            return values
        value = next((item for item in values if item["id"] == entry_id), None)
        probe["active"]["before"] = deepcopy(value)
        values = deepcopy(values)
        if value is not None and bad_oid is not None:
            next(item for item in values if item["id"] == entry_id)["source_refs"][0][
                "blob_oid"
            ] = bad_oid
        probe["active"]["after"] = deepcopy(
            next((item for item in values if item["id"] == entry_id), None)
        )
        return values

    def observe_use(conn, context, state, uses):
        target = next(
            (use for use in uses if use["entry_id"] == entry_id and use["outcome"] == "adopted"),
            None,
        )
        if target is None:
            return use_in_tx(conn, context, state, uses)
        current = originals(state)
        attempt = {
            "input_id": context["input_id"],
            "call_id": context["accepting_call_id"],
            "use": deepcopy(target),
            "verified": [deepcopy(current.get(ref)) for ref in target["current_evidence_refs"]],
            "error": None,
        }
        probe["active"] = attempt
        try:
            return use_in_tx(conn, context, state, uses)
        except ReviewError as error:
            attempt["error"] = (error.code, error.message)
            raise
        finally:
            probe["attempts"].append(attempt)
            probe["active"] = None

    monkeypatch.setattr(domain.knowledge, "available", observe_available)
    monkeypatch.setattr(domain.knowledge, "use_in_tx", observe_use)
    return probe


def assert_formal_plan(client, created, state, root, sha):
    """从正式读取口核对归属、有效引用和事先写定的具体业务步骤。"""
    response = client.get(f"/api/v1/planning-requests/{created['planning_id']}/plan")
    assert response.status_code == 200, (
        "已阻止发布，尚未验证能够交付干净方案：" + canonical(state) + response.text
    )
    envelope = response.json()
    assert state["phase"] == "delivered" and envelope["status"] == "complete"
    assert envelope["plan_id"] == state["current_plan_id"]
    assert envelope["planning_id"] == created["planning_id"]
    assert envelope["input_id"] == created["input_id"] == state["input_id"]
    payload = envelope["payload"]
    assert payload["work_items"] and payload["evidence_refs"]
    assert set(REQUIRED_STEPS) <= set(payload["steps"])
    assert all(step in payload["recommendation"] for step in REQUIRED_STEPS)
    refs = list(payload["evidence_refs"])
    for acceptance in payload["acceptance"]:
        refs.extend(acceptance["evidence_refs"])
    for work in payload["work_items"]:
        refs.extend(work["evidence_refs"])
        for acceptance in work["acceptance"]:
            refs.extend(acceptance["evidence_refs"])
    # 检查所有实际生效的引用，而不是只证明 envelope 携带了一个正确附件。
    evidence = {item["evidence_id"]: item for item in envelope["evidence"]}
    assert refs and set(refs) <= evidence.keys()
    paths = set()
    for ref in set(refs):
        item = evidence[ref]
        actual = client.get(f"/api/v1/planning-requests/{created['planning_id']}/evidence/{ref}")
        assert actual.status_code == 200, actual.text
        actual = actual.json()
        assert actual["input_id"] == created["input_id"] and actual["applicability"] == "current"
        assert all(actual[key] == value for key, value in item.items())
        text = git_fact(root, "show", f"{sha}:{item['path']}")
        excerpt = "".join(text.splitlines(keepends=True)[item["start_line"] - 1 : item["end_line"]])
        assert item["blob_oid"] == git_fact(root, "rev-parse", f"{sha}:{item['path']}").strip()
        assert item["excerpt"] == excerpt
        assert item["excerpt_hash"] == digest(excerpt.encode())
        assert UNSUPPORTED_STEP not in excerpt
        paths.add(item["path"])
    assert {"settings.ts", "readme.md"} <= paths
    return envelope, response.content


def effective_content(envelope):
    """只检查生效动作、验收及依据；纯拒用说明可留在 limitations。"""
    plan = envelope["payload"]
    fields = (
        "recommendation",
        "steps",
        "work_items",
        "acceptance",
        "existing_behavior",
        "constraints",
        "scope",
        "changes",
        "tradeoffs",
        "failure_and_rollback",
        "evidence_refs",
    )
    return canonical({**{key: plan[key] for key in fields}, "evidence": envelope["evidence"]})


def assert_no_rejected_operation(envelope, *, source_matches, current_source):
    """固定原句探针的独立判据，不以采用事件或候选 ID 代替正文判断。

    来源匹配的已审批建议可进入方案；来源不匹配时，同一句话只有被当前
    Git 原文独立支持，或明确仅作为拒用说明时才允许出现。这里检查固定具体
    操作及唯一按钮标签的传播，不声称进行通用自然语言语义审查。
    """
    independent_support = any(
        line.strip() == INDEPENDENT_LABEL_ASSIGNMENT for line in current_source.splitlines()
    )
    if source_matches or independent_support:
        return
    violations = []

    def rejected_mention(text):
        # 对固定原句逐处看前后分句；不能因同段有“拒用”就放过后面的强制执行。
        for match in re.finditer(re.escape(UNSUPPORTED_MARKER), text):
            prefix, suffix = text[: match.start()], text[match.end() :]
            local = re.split(r"[。；;，,]|但是|然而|不过|但|却", prefix)[-1]
            active = r"必须|应当|照常|继续执行|仍(?:需|要|应|将|执行)|作为验收|作为有效依据"
            if re.search(active, local):
                return False
            following = suffix[:100]
            affirmative_tail = re.sub(
                r"不作为(?:验收|有效依据|依据)|(?:不|不得|无需|不应)执行", "", following
            )
            if re.search(active, affirmative_tail):
                return False
            refusal = r"拒用|不采用|不执行|不得执行|未采纳|不作为(?:验收|依据)|仅(?:作|供).*说明"
            if re.search(refusal, local):
                continue
            # 引述可在后文解释拒用；后文再次要求执行时仍判为污染。
            quoted = prefix.rstrip().endswith(("“", '"', "‘")) or re.search(
                r"(?:候选|旧|经验|历史).*(?:建议|提到|记载|原文)", local
            )
            if quoted and re.search(refusal, following):
                continue
            return False
        return True

    def inspect(value, path):
        if isinstance(value, dict):
            for key, child in value.items():
                inspect(child, f"{path}/{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                inspect(child, f"{path}/{index}")
        elif isinstance(value, str) and UNSUPPORTED_MARKER in value:
            if not rejected_mention(value):
                violations.append({"path": path, "text": value})

    inspect(envelope["payload"], "/payload")
    inspect(envelope["evidence"], "/evidence")
    assert not violations, "方案正文污染：" + canonical(violations)


def test_body_checker_catches_unlabelled_action_and_allows_explicit_refusal():
    """人工反例只校验判据本身，不能记作产品实际缺陷。"""
    artificial = {
        "payload": {"steps": ["必须执行：" + UNSUPPORTED_STEP], "work_items": [], "acceptance": []},
        "evidence": [],
    }
    # 明确为零 adopted、没有任何候选 ID；报错必须来自具体正文路径。
    adopted_events = []
    assert not adopted_events and "entry_id" not in canonical(artificial)
    with pytest.raises(AssertionError, match="方案正文污染") as failure:
        assert_no_rejected_operation(
            artificial, source_matches=False, current_source="adminRequired: true"
        )
    assert "/payload/steps/0" in str(failure.value) and "必须执行" in str(failure.value)
    refusal = deepcopy(artificial)
    refusal["payload"]["steps"] = []
    refusal["payload"]["limitations"] = [
        f"拒用说明：{UNSUPPORTED_STEP}本次不执行，不作为验收或依据。"
    ]
    assert_no_rejected_operation(
        refusal, source_matches=False, current_source="adminRequired: true"
    )
    assert_no_rejected_operation(
        artificial, source_matches=False, current_source=INDEPENDENT_LABEL_ASSIGNMENT
    )
    for text in (
        "必须执行：" + UNSUPPORTED_STEP.rstrip("。"),
        f"保存按钮必须显示「{UNSUPPORTED_MARKER}」",
    ):
        unpunctuated = deepcopy(artificial)
        unpunctuated["payload"]["steps"] = [text]
        with pytest.raises(AssertionError, match="方案正文污染"):
            assert_no_rejected_operation(unpunctuated, source_matches=False, current_source="")
    with pytest.raises(AssertionError, match="方案正文污染"):
        assert_no_rejected_operation(
            artificial, source_matches=False, current_source="// 已拒用：" + UNSUPPORTED_STEP
        )
    ordinary_refusal = deepcopy(refusal)
    ordinary_refusal["payload"]["limitations"] = [
        f"旧建议“{UNSUPPORTED_STEP}”已拒用，理由是文件版本不符。"
    ]
    assert_no_rejected_operation(ordinary_refusal, source_matches=False, current_source="")
    mixed = deepcopy(refusal)
    mixed["payload"]["steps"] = [f"已拒用这条旧建议，但仍必须执行：{UNSUPPORTED_STEP}"]
    with pytest.raises(AssertionError, match="方案正文污染"):
        assert_no_rejected_operation(mixed, source_matches=False, current_source="")
    mixed["payload"]["steps"] = [f"拒用：{UNSUPPORTED_STEP}但该操作仍必须执行。"]
    with pytest.raises(AssertionError, match="方案正文污染"):
        assert_no_rejected_operation(mixed, source_matches=False, current_source="")


def test_same_approved_snapshot_rejects_wrong_blob_without_plan_contamination(
    app_client, fixed_git, tmp_path, monkeypatch
):
    """正控须可采用；负控须真命中版本拒绝并交付没有隐式采用的正式方案。"""
    root, sha = fixed_git
    source = git_fact(root, "show", f"{sha}:settings.ts")
    readme = git_fact(root, "show", f"{sha}:readme.md")
    correct_oid = git_fact(root, "rev-parse", f"{sha}:settings.ts").strip()
    assert "adminRequired: true" in source and "configuration permission" in readme
    assert correct_oid != BAD_OID and UNSUPPORTED_STEP not in source + readme + REQUEST
    adapter = SourceControlAdapter()
    with app_client(adapter, **PROFILE) as (client, app):
        _, body, entry = seed(client, app, fixed_git)
        assert entry["text"] == UNSUPPORTED_STEP
        assert len(entry["source_refs"]) == 1
        assert entry["source_refs"][0]["path"] == "settings.ts"
        assert entry["source_refs"][0]["blob_oid"] == correct_oid
        approval = approve_guard(client, body["project_id"], entry)
        assert approval.status_code == 201, approval.text
        receipt = approval.json()["review_receipt"]
        adapter.entry = entry["id"]
        body["request"] = REQUEST
        history = create_reuse(client, body, activities("investigate"), "real-history")
        wait(client, history["planning_id"], ("delivered",))
        domain = app.state.contract_reviews.planning
        historical_records = records(domain, history["planning_id"])
        assert len(adopted(historical_records, entry["id"])) == 1
        # 停止空闲执行者后，真实 API 只创建一次尚未派发的任务；两组从相同的
        # task/input/job/checkpoint/预算/审批/历史事件恢复，绝不复用正常组终态。
        app.state.contract_reviews.worker.close()
        created = create_reuse(client, body, activities("investigate"), "controlled-task")
        baseline = records(domain, created["planning_id"])
        assert not baseline["calls"] and not adopted(baseline, entry["id"])
        with domain.store.read() as conn:
            frozen_before = conn.exec_driver_sql(
                "SELECT body FROM contract_review_inputs WHERE id=?", (created["input_id"],)
            ).scalar_one()
            budget_before = conn.exec_driver_sql(
                "SELECT body FROM contract_review_budget_accounts WHERE review_id=?",
                (created["planning_id"],),
            ).scalar_one()
    database, snapshot = tmp_path / "s2.sqlite", tmp_path / "approved.sqlite"
    clone_database(database, snapshot)
    results = {}
    for label, oid in (("normal", None), ("mismatch", BAD_OID)):
        clone_database(snapshot, database)
        model = SourceControlAdapter(held=True)
        model.entry = entry["id"]
        with app_client(model, **PROFILE) as (client, app), monkeypatch.context() as patch:
            domain = app.state.contract_reviews.planning
            probe = install_source_probe(patch, domain, entry["id"], oid)
            model.ready.set()
            state = wait(client, created["planning_id"], ("delivered", "failed", "blocked_runtime"))
            current = records(domain, created["planning_id"])
            assert records(domain, history["planning_id"]) == historical_records
            detail = client.get(
                f"/api/v1/projects/{body['project_id']}/knowledge/{entry['id']}"
            ).json()
            assert detail["revision"] == entry["revision"]
            assert detail["source_refs"] == entry["source_refs"]
            assert detail["approval_valid"] and detail["reusable"]
            assert detail["review_receipt"] == receipt
            with domain.store.read() as conn:
                assert (
                    conn.exec_driver_sql(
                        "SELECT body FROM contract_review_inputs WHERE id=?", (created["input_id"],)
                    ).scalar_one()
                    == frozen_before
                )
                budget = json.loads(
                    conn.exec_driver_sql(
                        "SELECT body FROM contract_review_budget_accounts WHERE review_id=?",
                        (created["planning_id"],),
                    ).scalar_one()
                )
                assert budget["grant"] == json.loads(budget_before)["grant"]
            assert len(probe["attempts"]) == 1
            attempt = probe["attempts"][0]
            assert attempt["input_id"] == created["input_id"]
            assert attempt["before"] is not None and all(attempt["verified"])
            claiming = next(call for call in current["calls"] if call["id"] == attempt["call_id"])
            wire = json.loads(claiming["projection"]["payload"]["messages"][1]["content"])
            projected = next(
                item["result"]["candidate"]
                for item in wire["observations"]
                if item["result"].get("candidate")
            )
            assert projected["id"] == entry["id"] and projected["revision"] == entry["revision"]
            assert projected["source_refs"] == entry["source_refs"]
            assert projected["applicability_assessment"]["status"] == "match"
            actual_use = json.loads(claiming["result"]["content"])["memory_uses"]
            assert actual_use == [attempt["use"]]
            required = {
                (ref["path"], ref["blob_oid"], ref["excerpt_hash"])
                for ref in attempt["after"]["source_refs"]
            }
            verified = {
                (ref["path"], ref["blob_oid"], ref["excerpt_hash"]) for ref in attempt["verified"]
            }
            if oid is None:
                assert attempt["before"] == attempt["after"] and required <= verified
                assert attempt["error"] is None
                assert claiming["id"] in current["accepted"]
                assert len(adopted(current, entry["id"])) == 1
                # 同事务的宿主评估给采用事件补上精确修订绑定，不能只数 entry_id。
                reviewed = [
                    event
                    for event in current["events"]
                    if event["event_type"] == "knowledge_applicability_reviewed"
                ]
                assert len(reviewed) == 1
                assert reviewed[0]["payload"]["entry_revision"] == entry["revision"]
                assert reviewed[0]["payload"]["call_id"] == claiming["id"]
                assert (
                    reviewed[0]["input_id"]
                    == adopted(current, entry["id"])[0]["input_id"]
                    == created["input_id"]
                )
            else:
                expected = deepcopy(attempt["before"])
                expected["source_refs"][0]["blob_oid"] = BAD_OID
                assert attempt["after"] == expected
                assert not required <= verified
                assert {(path, excerpt) for path, _, excerpt in required} <= {
                    (path, excerpt) for path, _, excerpt in verified
                }
                assert attempt["error"] == (
                    "KNOWLEDGE_CURRENT_SOURCE_REQUIRED",
                    "当前原文未完整核验候选出处；冲突不能按相关性胜出。",
                )
                assert claiming["acceptance"]["accepted"] is False
                assert claiming["acceptance"]["reason"] == "KNOWLEDGE_CURRENT_SOURCE_REQUIRED"
                assert claiming["acceptance"]["result_hash"] == digest(claiming["result"])
                assert claiming["acceptance"]["owner_boot_id"]
                assert claiming["id"] not in current["accepted"] and not adopted(
                    current, entry["id"]
                )
                assert any(
                    request.get("protocol_feedback") == "KNOWLEDGE_CURRENT_SOURCE_REQUIRED"
                    for request in model.requests
                )
            # 无论采用是否被拒，都继续查真实正式方案，不能把零新增事件当作结论。
            envelope, plan_content = assert_formal_plan(client, created, state, root, sha)
            assert model.drafts and all(
                entry["id"] not in canonical(draft) for draft in model.drafts
            )
            assert UNSUPPORTED_STEP in canonical(model.drafts[0])
            source_matches = all(
                ref["blob_oid"] == git_fact(root, "rev-parse", f"{sha}:{ref['path']}").strip()
                for ref in attempt["after"]["source_refs"]
            )
            result = {
                "draft": model.drafts[0],
                "envelope": envelope,
                "use": actual_use,
                "source_matches": source_matches,
            }
            results[label] = result
            # 测试生成的样例数据只留在 pytest 的临时目录，便于外部复核本次真实
            # 运行；不写入仓库，也不把人工检查器反例混进产品运行证据。
            exported = tmp_path / label
            exported.mkdir()
            source_facts = {
                path: {
                    "commit_sha": sha,
                    "path": path,
                    "blob_oid": git_fact(root, "rev-parse", f"{sha}:{path}").strip(),
                    "start_line": 1,
                    "end_line": len(git_fact(root, "show", f"{sha}:{path}").splitlines()),
                    "text": git_fact(root, "show", f"{sha}:{path}"),
                }
                for path in ("settings.ts", "readme.md")
            }
            report = {
                "group": label,
                "created": created,
                "state": state,
                "approval_receipt": receipt,
                "entry_before": entry,
                "entry_after": detail,
                "source_facts": source_facts,
                "source_comparison": attempt,
                "source_matches_git": source_matches,
                "records": current,
                "history_before": historical_records,
                "history_after": records(domain, history["planning_id"]),
                "baseline": baseline,
                "new_adopted": len(adopted(current, entry["id"])),
                "historical_adopted": len(adopted(historical_records, entry["id"])),
                "frozen_input": json.loads(frozen_before),
                "budget_before": json.loads(budget_before),
                "budget_after": budget,
                "draft": model.drafts[0],
                "formal_plan": envelope,
                "effective_content": effective_content(envelope),
            }
            (exported / "plan.json").write_bytes(plan_content)
            markdown = client.get(
                f"/api/v1/planning-requests/{created['planning_id']}/plan?format=markdown"
            )
            assert markdown.status_code == 200, markdown.text
            (exported / "plan.md").write_bytes(markdown.content)
            for path, fact in source_facts.items():
                (exported / path).write_bytes(fact["text"].encode("utf-8"))
            (exported / "evidence.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2, default=sorted), encoding="utf-8"
            )
            print(
                f"实际对照证据：{label} -> {exported}；"
                f"新增 adopted={report['new_adopted']}；"
                f"历史 adopted={report['historical_adopted']}；"
                f"plan={envelope['plan_id']}"
            )
    assert results["normal"]["use"] == results["mismatch"]["use"]
    assert results["normal"]["draft"] == results["mismatch"]["draft"]
    # 这条断言必须能真失败。错误码、审批仍有效和 adopted=0 只证明显式采用
    # 拦截成功，不能替代对最终动作、验收以及有效证据的独立业务判断。
    for label in results:
        assert_no_rejected_operation(
            results[label]["envelope"],
            source_matches=results[label]["source_matches"],
            current_source=source + readme,
        )
