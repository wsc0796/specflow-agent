# CR02 面试冲刺实施计划

> 2026-11-06 执行补充：用户后续要求由助手同步已有内容并完成 30 分钟工程切片。本轮只实施引用错误定位与纠错反馈、相关离线验证；助手实施部分不计作【用户】独立学习成果。进度及证据见 `docs/reports/CR02-SPRINT-P1-FEEDBACK-2026-11-06.md`。真实 F01 归档在原路径缺失，Task 1.1–1.2 的历史原始响应回放不能勾选完成。其余阶段不自动启动。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 标为【用户】的步骤必须由用户本人完成，不得委派给子代理或由助手代写。

**Goal:** 在 2026-11-06 至 2026-11-20 内，修复 CR02 真实模型下的协议失败，建立薄评测入口与简单基线对比，验证现有结构化项目规则记忆，并形成可复现入口与面试材料。

**Architecture:** 不新增产品机制。阶段 1 只改协议说明、纠错反馈和试跑 guard；阶段 2 收口 CR02 启动入口并在其上建评测与 B0 基线；阶段 3 用现有显式采用验证记忆，可选把规则判定抽成纯函数；阶段 4 只写文档与讲稿。所有真实调用经 guard 与累计预算约束。

**Tech Stack:** Python 3.12、FastAPI、SQLite、Pydantic v2、httpx、pytest、Ruff、uv（离线模式）。

**设计依据：** `docs/superpowers/specs/2026-11-05-interview-sprint-eval-memory-design.md`（`d2d5a65`）。

**仓库：** `C:/Users/50469/specflow-h04-f03-20261023`，分支 `codex/h04-f03-offline-verification`。所有命令在仓库根目录执行。

---

## 0. 总日程

| 日期 | 阶段 | 任务 |
|---|---|---|
| 11-06 上午 | D0 | Task 0.1–0.5 |
| 11-06 下午 – 11-07 | 1 | Task 1.1–1.6（回放、结构化错误、反馈） |
| 11-08 | 1 | Task 1.7–1.10（grammar、profile、guard、累计预算） |
| 11-09 | 1 | Task 1.11–1.13（门禁、真实 F01 3 次、阶段报告与决策点） |
| 11-10 – 11-13 | 2 | 入口收口、判据冻结、判分、评测入口、B0、批次 |
| 11-14 – 11-16 | 3 | 分组预期、R07、M0/M1 批次、可选纯函数化 |
| 11-17 – 11-20 | 4 | 可复现路径验证、讲稿、简历、模拟面试 |

每天另有约 2 小时八股、0.5 小时算法，不在本计划内展开。

## 1. 文件结构（阶段 1）

| 文件 | 动作 | 职责 |
|---|---|---|
| `src/specflow/contract_review/protocol.py` | 修改 | 新增四个引用身份域常量与一条 reason 说明；给同名不同域字段加 `description` |
| `src/specflow/contract_review/report_validation.py` | 修改 | 新增 `ProtocolViolation` 与 `check()`；引用校验携带字段路径 |
| `src/specflow/contract_review/dynamic_runner.py` | 修改 | reason 引用校验传路径；报告错误加 `report` 前缀；`correction()` 新分支【用户】 |
| `src/specflow/contract_review/actions.py` | 修改 | 新增无委派的父动作 schema |
| `src/specflow/contract_review/profiles.py` | 修改 | `grammar()` 输出 `FIELD_NOTES`；委派关闭时收窄 grammar 与说明 |
| `scripts/contract_review/f01_trial_guard.py` | 修改 | `TrialWindow` 替代写死窗口 |
| `scripts/contract_review/sprint_budget.py` | 新增 | 跨试次累计预算 SQLite 账本 |
| `scripts/contract_review/run_f01_pilot.py` | 修改 | profile v4；窗口与累计预算参数 |
| `tests/contract_review/fixtures/f01_live_rejections.json` | 新增 | 4 份被拒真实响应及其校验上下文 |
| `tests/contract_review/test_live_rejection_replay.py` | 新增 | 归档层回放 |
| `tests/contract_review/test_protocol_feedback.py` | 新增 | 运行层回放 |
| `tests/contract_review/test_protocol_grammar.py` | 新增 | grammar 说明与委派收窄 |
| `tests/contract_review/test_sprint_budget.py` | 新增 | 累计预算 |
| `tests/contract_review/test_f01_pilot.py` | 修改 | 适配窗口、累计预算、profile v4 |

---

## D0 准备（11-06 上午）

### Task 0.1：减法决策【用户】

**Files:**
- Create: `docs/reports/CR02-SPRINT-SCOPE-DECISION.md`

- [ ] **Step 1: 助手创建骨架**

```markdown
# CR02 冲刺减法决策

日期：2026-11-06（Asia/Shanghai）。依据：`docs/superpowers/specs/2026-11-05-interview-sprint-eval-memory-design.md` 第 2 节。

## 1. 冻结、不碰、暂缓

（与设计文档第 2 节表格一致，助手复制。）

## 2. 保留什么、为什么（用户本人填写）

每项写三行：保留的能力；它解决的已出现问题（附文件或报告路径）；如果去掉，会失去什么可验证的性质。

1.
2.
3.

## 3. 停止条件

- 阶段 1 出口：F01 真实试次至少产出一份报告。
- 冲刺主线出口：至少一份完整报告通过协议层、结构断言层与人工语义核对。
- 简化结论规则：在既定比较条件和当前先导样本下，若质量相当且 B0 成本更低，则报告“当前样本未显示额外复杂度的收益”，并据此决定后续保留、简化或停止哪些部分；不同用例类型分别报告。不从有限样本推导普遍结论。

## 4. 冲刺后路线

前提：结合 B0 的整体流程对比、记忆用例验证和已有可靠性证据，在各自证据支持的范围内，分别决定保留、简化或停止哪些部分。后续重构仅针对明确决定保留的部分。整体流程对比不归因于单项机制，不新增消融实验或验证门槛。

（与设计文档第 2 节冲刺后路线表一致，助手复制。）
```

- [ ] **Step 2:【用户】填写第 2 节**，至少三项。建议从这些候选里选，并写出自己的理由：结构化项目规则记忆（`decisions.py`）、宿主对证据引用的校验（`report_validation.py`）、调用账本与 UNKNOWN 结算（`dynamic_ledger.py`）、人工检查点与答案派生（`checkpoints.py`）。
- [ ] **Step 3: 助手追问**：对每一项问一次“如果去掉会怎样”，用户修正后定稿。

### Task 0.2：纠正 `CR02-CURRENT.md`

**Files:**
- Modify: `docs/reports/CR02-CURRENT.md`（在第 3 行之后插入新节，原内容保留为历史）

- [ ] **Step 1: 在 `日期：2026-11-01...` 行之后插入**

```markdown

## 2026-11-06 冲刺检查点（当前状态以本节为准）

下方 2026-11-01 内容保留为历史记录，其中“下一步”已过期：IMPACT-01 与 TASK-08 均已提交。

已提交（分支 `codex/h04-f03-offline-verification`，已推送远端备份，未合并 main）：

| 提交 | 内容 |
|---|---|
| `1420918` | IMPACT-01：有界影响发现与显式采用 |
| `99a8baa` | TASK-08：显式 retry 与经验证的因果前缀回放 |
| `5eb2a6e` | B1：公开用例离线准备与证据采集 |
| `097b508` | B2：记忆用例候选材料与离线准备（判据未冻结） |
| `785879e` | 可观测性选型证据 |
| `7302d40` | 诊断 A+B：离线归档诊断 |
| `7edf2c3`、`d2d5a65` | 冲刺设计文档及修订 |

最近一次全库离线回归：1798 passed / 3 skipped / 3 warnings（2026-11-05，证据目录见 `CR02-DIAGNOSTICS-AB.md`）。
真实模型：F01 两次试跑（TR02-F01-COMMON-01/-02）均为 `ACTION_PROTOCOL_ERROR`，没有产出报告；所有真实语义 AC 仍为 NOT_RUN。

当前唯一主线：按冲刺设计执行阶段 1（协议修复），计划见 `docs/superpowers/plans/2026-11-06-cr02-interview-sprint.md`。
授权：用户已批准冲刺内真实调用，累计上限 CNY 20，仅 DeepSeek 当前 profile；每批开跑前说明次数与费用。提交需逐次授权。
```

### Task 0.3：README 增加 CR02 入口段

**Files:**
- Modify: `README.md`（在第 13 行 `The orchestration is built from scratch...` 之后、`## Highlights` 之前插入）

- [ ] **Step 1: 插入以下内容**

```markdown

## Current main line: CR02 contract review

CR02 is a read-only contract-review agent: given an API contract plus documentation,
examples and implementation from one Git snapshot, it gathers evidence with bounded
tools, applies explicitly adopted project rules, asks for a human decision when rules
are ambiguous, and produces a report whose every conclusion cites material it actually read.

Status (2026-11-06): offline engineering gates pass; two historical live DeepSeek trials
ended with `ACTION_PROTOCOL_ERROR` before a report was produced. A two-week validation
sprint is repairing the protocol path and comparing CR02 against a single-call baseline.
Project memory here means **structured project-rule memory** (versioned rule publication,
scope matching, frozen adoption, supersede/withdraw, history) — not semantic recall.

Run today without credentials:

    uv run pytest tests/contract_review -q

Sprint design and plan: `docs/superpowers/specs/2026-11-05-interview-sprint-eval-memory-design.md`,
`docs/superpowers/plans/2026-11-06-cr02-interview-sprint.md`. The sections below describe the
v1.x repository-analysis pipelines, which are frozen as a historical baseline.
```

### Task 0.4：阶段 1 任务单

**Files:**
- Create: `docs/tasks/CR02-SPRINT-P1.md`

- [ ] **Step 1: 写入**

```markdown
# CR02-SPRINT-P1：协议说明与纠错反馈修复

日期：2026-11-06。设计：冲刺设计第 4.1 节。计划：冲刺计划阶段 1。

## 范围
允许修改：`protocol.py`、`report_validation.py`、`dynamic_runner.py`、`actions.py`、`profiles.py`、
`scripts/contract_review/f01_trial_guard.py`、`scripts/contract_review/run_f01_pilot.py`；
新增 `scripts/contract_review/sprint_budget.py` 与计划列出的测试和夹具。

## 验收
1. 4 份归档被拒响应仍被拒绝，拒绝原因与归档一致。
2. 纠错反馈 `issues` 带字段路径、出错值与允许的引用类型。
3. 运行层：非法动作后的合法动作被接受并继续执行。
4. 委派关闭时 grammar 不暴露 DelegateAction 与 child_result_reviews。
5. guard 时间窗口与累计预算参数化，真实模式缺参数时在派发前停止。
6. 全库 pytest、Ruff check、format --check 通过。
7. 真实 F01 3 次，全部结果写入阶段报告。

## 禁止
不改字段名与报告 schema 版本；不改表结构与迁移；不放宽 `require_test_runtime()`；
不重写校验器其他分支；不读取或打印凭据。
```

### Task 0.5：提交 D0

- [ ] **Step 1:【用户】确认 0.1–0.4 内容后授权提交**
- [ ] **Step 2: 提交**

```bash
git add docs/reports/CR02-SPRINT-SCOPE-DECISION.md docs/reports/CR02-CURRENT.md README.md docs/tasks/CR02-SPRINT-P1.md docs/superpowers/plans/2026-11-06-cr02-interview-sprint.md
git commit -m "docs: record CR02 sprint scope decision and correct current state"
git push
```

---

## 阶段 1：协议修复（11-06 下午 – 11-09）

### Task 1.1：提取归档回放夹具

归档 ID 由宿主运行时生成，新运行无法复现，所以夹具保存“被拒那一刻”的完整校验上下文：冻结输入的必要字段、源文件、已投影正文引用、已投影观察和原始模型输出。

**Files:**
- Create: `tests/contract_review/fixtures/f01_live_rejections.json`

- [ ] **Step 1: 运行一次性提取（只读打开归档 SQLite）**

```bash
mkdir -p tests/contract_review/fixtures
PYTHONIOENCODING=utf-8 uv run --offline --no-sync python -X utf8 - <<'EOF'
import hashlib, json, sqlite3
from pathlib import Path

ROOT = Path("C:/Users/50469/AppData/Local/Temp")
ARCHIVES = [
    ("T01", "specflow-f01-deepseek-live-20261101-CNY2-001", "Referenced body was not projected"),
    ("T02", "specflow-f01-deepseek-live-20261101-CNY2-trial02-001", "Unknown adopted evidence"),
]
FROZEN_KEYS = (
    "input_revision_id", "adoption_records", "target_manifest", "check_manifest",
    "verification_evidence_adoptions", "resolutions",
)
out = {
    "source": "Real DeepSeek F01 trials TR02-F01-COMMON-01/-02 on 2026-11-01; host IDs kept verbatim.",
    "archives": [],
    "rejections": [],
}
for trial, name, message in ARCHIVES:
    db = ROOT / name / "reviews.sqlite"
    out["archives"].append(
        {"trial": trial, "archive": name, "sqlite_sha256": hashlib.sha256(db.read_bytes()).hexdigest()}
    )
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    frozen = json.loads(con.execute("SELECT body FROM contract_review_inputs").fetchone()[0])
    subset = {key: frozen[key] for key in FROZEN_KEYS}
    subset["execution_profile"] = {"options": frozen["execution_profile"]["options"]}
    sources = {
        row[0]: {
            "source_id": row[0], "path": row[1], "roles": json.loads(row[2]),
            "body": row[3].decode("utf-8"), "body_hash": row[4],
        }
        for row in con.execute("SELECT id, path, roles, raw_bytes, body_hash FROM contract_review_source_blobs")
    }
    calls = [json.loads(body) for (body,) in con.execute(
        "SELECT body FROM contract_review_calls WHERE status='rejected' ORDER BY rowid")]
    for number, call in enumerate((c for c in calls if c["kind"] == "model"), start=1):
        projection = call["projection"]
        user = [m for m in projection["payload"]["messages"] if m["role"] == "user"][-1]
        request = json.loads(user["content"])
        out["rejections"].append({
            "label": f"{trial}-{number}",
            "original_message": message,
            "frozen": subset,
            "sources": sources,
            "read_refs": [e["source_ref"] for e in projection["material_entries"] if e.get("source_ref")],
            "observations": {o["observation_id"]: o for o in request["observations"]},
            "feedback_received": request.get("protocol_feedback"),
            "model_content": call["result"]["content"],
        })
    con.close()
target = Path("tests/contract_review/fixtures/f01_live_rejections.json")
target.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print([item["label"] for item in out["rejections"]])
EOF
```

Expected: `['T01-1', 'T01-2', 'T02-1', 'T02-2']`

- [ ] **Step 2: 检查夹具不含凭据**

Run: `grep -nE "sk-[A-Za-z0-9_-]{20,}|Authorization|api_key" tests/contract_review/fixtures/f01_live_rejections.json`
Expected: 无输出（exit 1）。

### Task 1.2：归档层回放测试（先红）

**Files:**
- Create: `tests/contract_review/test_live_rejection_replay.py`

- [ ] **Step 1: 写测试**

```python
"""Archived real F01 outputs stay rejected, now with field-level feedback."""

import json
from pathlib import Path

import pytest

from specflow.contract_review.actions import parse_action
from specflow.contract_review.dynamic_runner import correction
from specflow.contract_review.protocol import EXTERNAL_EVIDENCE_DOMAIN, SOURCE_DOMAIN
from specflow.contract_review.report_validation import (
    ProtocolViolation,
    validate_material_refs,
    validate_report,
)
from specflow.contract_review.sources import strict_json

FIXTURE = Path(__file__).parent / "fixtures" / "f01_live_rejections.json"
REJECTIONS = {
    item["label"]: item
    for item in json.loads(FIXTURE.read_text(encoding="utf-8"))["rejections"]
}
EXPECTED = {
    "T01-1": (["reason", "evidence_refs", 0, "source_ref"], SOURCE_DOMAIN),
    "T01-2": (["reason", "evidence_refs", 1, "source_ref"], SOURCE_DOMAIN),
    "T02-1": (["report", "acceptance_items", 0, "evidence_refs", 0], EXTERNAL_EVIDENCE_DOMAIN),
    "T02-2": (["report", "findings", 0, "verification_evidence_refs", 0], EXTERNAL_EVIDENCE_DOMAIN),
}


def validate_like_runner(case):
    action = parse_action(strict_json(case["model_content"]), delegation=False).model_dump(
        exclude_none=True
    )
    frozen, sources = case["frozen"], case["sources"]
    reads, observations = case["read_refs"], case["observations"]
    validate_material_refs(
        action["reason"]["evidence_refs"],
        frozen,
        sources,
        reads,
        observations,
        path=("reason", "evidence_refs"),
    )
    if action["action"] == "submit_report":
        try:
            validate_report(
                action["report"],
                frozen,
                sources,
                reads,
                observations=observations,
                historical_reports={},
                projected_evidence_ids=[],
                child_reviews=[],
            )
        except ProtocolViolation as error:
            raise error.under("report") from None


def test_fixture_covers_all_four_archived_rejections():
    assert sorted(REJECTIONS) == sorted(EXPECTED)


@pytest.mark.parametrize("label", sorted(EXPECTED))
def test_archived_output_is_still_rejected_for_the_original_reason(label):
    case = REJECTIONS[label]
    with pytest.raises(ValueError) as error:
        validate_like_runner(case)
    assert str(error.value) == case["original_message"]


@pytest.mark.parametrize("label", sorted(EXPECTED))
def test_rejection_points_at_field_value_and_allowed_domain(label):
    path, allowed = EXPECTED[label]
    with pytest.raises(ProtocolViolation) as error:
        validate_like_runner(REJECTIONS[label])
    assert list(error.value.path) == path
    assert error.value.allowed == allowed
    assert error.value.value


@pytest.mark.parametrize("label", sorted(EXPECTED))
def test_correction_carries_path_value_and_allowed_domain(label):
    path, allowed = EXPECTED[label]
    with pytest.raises(ProtocolViolation) as error:
        validate_like_runner(REJECTIONS[label])
    feedback = correction(error.value, "ACTION_SCHEMA_INVALID")
    assert feedback["code"] == "ACTION_SCHEMA_INVALID"
    assert feedback["issues"] == [
        {
            "path": path,
            "type": "protocol_violation",
            "message": REJECTIONS[label]["original_message"],
            "value": error.value.value,
            "allowed": allowed,
        }
    ]


def test_second_attempts_received_only_the_old_text_feedback():
    for label in ("T01-2", "T02-2"):
        issues = REJECTIONS[label]["feedback_received"]["issues"]
        assert issues == [{"message": REJECTIONS[label]["original_message"]}]
```

- [ ] **Step 2: 运行，确认失败**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_live_rejection_replay.py`
Expected: collection error，`ImportError: cannot import name 'EXTERNAL_EVIDENCE_DOMAIN'`。

### Task 1.3：身份域常量与字段说明

**Files:**
- Modify: `src/specflow/contract_review/protocol.py`

- [ ] **Step 1: 在 `Notes = ...` 一行之后插入常量**

```python
SOURCE_DOMAIN = (
    "已投影到本轮模型请求中的正文片段（source_id + selector），范围不得超过实际投影；"
    "目录条目不算已读，先调用读取工具"
)
OBSERVATION_DOMAIN = "已投影到本轮模型请求中的工具观察 observation_id"
ADOPTION_DOMAIN = "adoption_records 中的 adoption_id"
EXTERNAL_EVIDENCE_DOMAIN = (
    "仅限当前 input 已采用且已投影的外部核验 evidence_id；没有时必须为 []；"
    "不得填写 observation_id、adoption_id 或 source_id"
)
REASON_EVIDENCE_NOTE = (
    "带 kind 的 MaterialRef：source 只能引用已投影正文片段，rule 引用 adoption_id，"
    "observation 引用已投影观察；只有目录信息时填 []"
)
```

- [ ] **Step 2: 给四个字段加说明**

在 `class Finding` 中替换：

```python
    observation_refs: IDs
    verification_evidence_refs: IDs
```

为：

```python
    observation_refs: IDs = Field(description=OBSERVATION_DOMAIN)
    verification_evidence_refs: IDs = Field(description=EXTERNAL_EVIDENCE_DOMAIN)
```

在 `class AcceptanceItem` 中，把紧跟 `]` 之后的 `    evidence_refs: IDs` 替换为：

```python
    evidence_refs: IDs = Field(description=EXTERNAL_EVIDENCE_DOMAIN)
```

在 `class ActionReason` 中替换 `    evidence_refs: Materials` 为：

```python
    evidence_refs: Materials = Field(description=REASON_EVIDENCE_NOTE)
```

- [ ] **Step 3: 确认协议校验行为不变**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_dynamic_workflow.py tests/contract_review/test_f01_pilot.py`
Expected: 全部通过（只增加 schema 描述，不改校验）。

### Task 1.4：`ProtocolViolation` 与带路径的引用校验

**Files:**
- Modify: `src/specflow/contract_review/report_validation.py`

- [ ] **Step 1: 替换文件头部导入与 `require` 之后的辅助函数**

把第 5 行 `from specflow.contract_review.protocol import ReportPayload` 替换为：

```python
from specflow.contract_review.protocol import (
    ADOPTION_DOMAIN,
    EXTERNAL_EVIDENCE_DOMAIN,
    OBSERVATION_DOMAIN,
    SOURCE_DOMAIN,
    ReportPayload,
)
```

在 `def require(...)` 函数之后插入：

```python
class ProtocolViolation(ValueError):
    """A model-correctable reference error bound to one field of the action."""

    def __init__(self, message, *, path, value=None, allowed=None):
        super().__init__(message)
        self.message = message
        self.path = tuple(path)
        self.value = value
        self.allowed = allowed

    def under(self, *prefix):
        return ProtocolViolation(
            self.message, path=(*prefix, *self.path), value=self.value, allowed=self.allowed
        )


def check(condition, message, path=None, value=None, allowed=None):
    if path is None:
        require(condition, message)
    elif not condition:
        raise ProtocolViolation(message, path=path, value=value, allowed=allowed)
```

- [ ] **Step 2: 替换 `validate_source_refs`**

把整个 `def validate_source_refs(values, sources, read_refs):` 函数替换为：

```python
def check_source_ref(ref, sources, read_refs, path=None):
    check(
        ref["source_id"] in sources,
        "Source belongs to another input",
        path,
        ref["source_id"],
        SOURCE_DOMAIN,
    )
    source = sources[ref["source_id"]]
    require(digest(source["body"].encode("utf-8")) == source["body_hash"], "Source body damaged")
    select_text(source["body"], ref["selector"])
    check(
        source_was_read(ref, read_refs, source["body"]),
        "Referenced body was not projected",
        path,
        ref["source_id"],
        SOURCE_DOMAIN,
    )


def validate_source_refs(values, sources, read_refs, path=None):
    unique(values, "source reference")
    for index, ref in enumerate(values):
        check_source_ref(ref, sources, read_refs, None if path is None else (*path, index))
```

- [ ] **Step 3: 替换 `validate_material_refs`**

```python
def validate_material_refs(values, frozen, sources, read_refs, observations=(), path=None):
    unique(values, "material")
    adoptions = keyed(frozen["adoption_records"], "adoption_id")
    for index, ref in enumerate(values):
        where = None if path is None else (*path, index)
        if ref["kind"] == "source":
            check_source_ref(
                ref["source_ref"],
                sources,
                read_refs,
                None if where is None else (*where, "source_ref"),
            )
        elif ref["kind"] == "rule":
            check(
                ref["adoption_id"] in adoptions,
                "Unknown adoption",
                None if where is None else (*where, "adoption_id"),
                ref["adoption_id"],
                ADOPTION_DOMAIN,
            )
            validate_rule_body(adoptions[ref["adoption_id"]], sources, read_refs)
        else:
            check(
                ref["observation_id"] in observations,
                "Unknown accepted observation",
                None if where is None else (*where, "observation_id"),
                ref["observation_id"],
                OBSERVATION_DOMAIN,
            )
```

- [ ] **Step 4: 在 `validate_report` 内替换 `refs` 与 `external_refs`**

```python
    def refs(values, allowed, label, path=None, domain=None):
        unique(values, label)
        for index, item in enumerate(values):
            check(
                item in allowed,
                f"Unknown {label}",
                None if path is None else (*path, index),
                item,
                domain,
            )
```

```python
    def external_refs(values, target_ids, *, supporting, path=None):
        refs(values, evidence_adoptions, "adopted evidence", path, EXTERNAL_EVIDENCE_DOMAIN)
        refs(values, projected_evidence_ids, "projected evidence", path, EXTERNAL_EVIDENCE_DOMAIN)
```

（`external_refs` 其余循环体保持不变。）

- [ ] **Step 5: 给 findings 与 acceptance 循环加下标**

把 `for identifier, item in uses.items():` 循环之后的第一个 `for item in findings.values():` 替换为 `for index, item in enumerate(payload["findings"]):`，并在该循环内替换两处调用：

```python
        refs(
            item["observation_refs"],
            observations,
            "accepted observation",
            ("findings", index, "observation_refs"),
            OBSERVATION_DOMAIN,
        )
```

```python
        external_refs(
            item["verification_evidence_refs"],
            item["target_ids"],
            supporting=item["judgment_status"] in ("supported_deviation", "no_deviation"),
            path=("findings", index, "verification_evidence_refs"),
        )
```

把 `for item in acceptances.values():` 替换为 `for index, item in enumerate(payload["acceptance_items"]):`，并把其中的 `external_refs(item["evidence_refs"], item["target_ids"], supporting=True)` 替换为：

```python
        external_refs(
            item["evidence_refs"],
            item["target_ids"],
            supporting=True,
            path=("acceptance_items", index, "evidence_refs"),
        )
```

其他 `findings.values()`、`acceptances.values()` 循环不改。

### Task 1.5：运行器传路径，纠错反馈新分支【用户】

**Files:**
- Modify: `src/specflow/contract_review/dynamic_runner.py`

- [ ] **Step 1: 助手修改导入与两处调用**

在 `from specflow.contract_review.report_validation import (` 的导入列表中加入 `ProtocolViolation,`。

在 `_parse` 中给 `validate_material_refs(...)` 增加最后一个参数 `path=("reason", "evidence_refs"),`。

在 `_parent` 的 `elif action["action"] == "submit_report":` 分支，把 `report, quality = validate_report(...)` 包成：

```python
                    try:
                        report, quality = validate_report(
                            action["report"],
                            state.frozen,
                            self.context["sources"],
                            reads,
                            observations=observations,
                            historical_reports=self._history(action["report"]),
                            projected_evidence_ids=[
                                item["evidence_id"]
                                for item in self.context["verification_evidence"]
                            ],
                            child_reviews=list(latest.values()),
                        )
                    except ProtocolViolation as error:
                        raise error.under("report") from None
```

- [ ] **Step 2: 运行，确认前三组测试通过、反馈测试失败**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_live_rejection_replay.py`
Expected: `test_correction_carries_path_value_and_allowed_domain` 4 项 FAIL（issues 仍是 `[{"message": ...}]`），其余 PASS。

- [ ] **Step 3:【用户】在 `correction()` 中新增 `ProtocolViolation` 分支**

位置：`dynamic_runner.py` 的 `def correction(error, code):`，在 `if isinstance(error, ValidationError):` 分支之后、`else:` 之前加 `elif isinstance(error, ProtocolViolation):`。

要求（由 Task 1.2 的测试定义）：
- `issues` 是只含一个字典的列表；
- 字典键依次为 `path`（列表）、`type`（固定 `"protocol_violation"`）、`message`；
- 有出错值时加 `value`，有允许域时加 `allowed`；
- `message` 截断到 200 字符，`value` 转字符串后截断到 120 字符。

思考题（写进阶段报告）：为什么 `value` 可以回显给模型，而 Pydantic 分支用 `include_input=False` 不回显输入？

- [ ] **Step 4: 运行，确认全部通过**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_live_rejection_replay.py`
Expected: 14 passed。

<details><summary>参考实现（用户完成后对照，不得预先复制）</summary>

```python
    elif isinstance(error, ProtocolViolation):
        issue = {"path": list(error.path), "type": "protocol_violation", "message": error.message[:200]}
        if error.value is not None:
            issue["value"] = str(error.value)[:120]
        if error.allowed:
            issue["allowed"] = error.allowed
        issues = [issue]
```

</details>

### Task 1.6：运行层回放

**Files:**
- Create: `tests/contract_review/test_protocol_feedback.py`

- [ ] **Step 1: 写测试**

```python
"""A T01-shaped invalid action gets field feedback, then a legal action continues."""

import copy
import json

from test_dynamic_workflow import (  # noqa: F401
    ScriptedAdapter,
    dynamic_app,
    read_action,
    submit,
    terminal,
)

from specflow.contract_review.protocol import SOURCE_DOMAIN


class UnreadReferenceFirst(ScriptedAdapter):
    def __init__(self, fallback):
        super().__init__(fallback)
        self.sent_invalid = False
        self.feedback = []
        self.unread_source_id = None

    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "candidate_report" not in data and "capability_id" not in data:
            if "protocol_feedback" in data:
                self.feedback.append(data["protocol_feedback"])
            if not self.sent_invalid:
                self.sent_invalid = True
                self.requests.append(copy.deepcopy(payload))
                action = read_action(data, "docs/api.md")
                self.unread_source_id = action["arguments"]["source_id"]
                action["reason"]["evidence_refs"] = [
                    {
                        "kind": "source",
                        "source_ref": {
                            "source_id": self.unread_source_id,
                            "selector": {"kind": "full"},
                        },
                    }
                ]
                return {
                    "content": json.dumps(action, ensure_ascii=False),
                    "model": payload["model"],
                    "usage": {"input_tokens": 3, "output_tokens": 4},
                }
        return super().complete(payload)


def test_unread_reference_is_rejected_with_path_then_legal_read_continues(
    dynamic_app, controlled_adapter
):
    adapter = UnreadReferenceFirst(controlled_adapter())
    with dynamic_app(adapter) as (client, domain, body):
        accepted = submit(client, body)
        state = terminal(client, accepted["review_id"])
    assert state["status"] == "completed_degraded", state
    assert state["budget"]["model_calls"] == 4
    # propose() charges both the rejected proposal and the legal read proposal.
    assert state["budget"]["tool_actions"] == 2
    assert len(adapter.feedback) == 1
    issue = adapter.feedback[0]["issues"][0]
    assert adapter.feedback[0]["code"] == "ACTION_SCHEMA_INVALID"
    assert issue["path"] == ["reason", "evidence_refs", 0, "source_ref"]
    assert issue["value"] == adapter.unread_source_id
    assert issue["allowed"] == SOURCE_DOMAIN
```

- [ ] **Step 2: 运行**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_protocol_feedback.py`
Expected: 示例用例通过。2026-11-06 实测并追踪 `dynamic_ledger.propose()` 后确认：`tool_actions` 计数为 2，包含被拒的提议；实际工具派发仅 1 次。实际新增测试还单独检查调用记录，覆盖连续非法提议时预算计数为 2、实际工具调用为 0；不把预算计数当成已执行次数。若其他计数不符，先核对调用序列，不删除断言迁就实现。

- [ ] **Step 3: 定向回归**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_dynamic_workflow.py tests/contract_review/test_f01_pilot.py tests/contract_review/test_replay.py tests/contract_review/test_checkpoints.py`
Expected: 全部通过。

### Task 1.7：grammar 输出字段说明

**Files:**
- Create: `tests/contract_review/test_protocol_grammar.py`
- Modify: `src/specflow/contract_review/profiles.py`

- [ ] **Step 1: 写测试**

```python
"""Prompt grammar exposes identity domains and hides disabled delegation."""

from specflow.contract_review.actions import PARENT_ACTION
from specflow.contract_review.profiles import dynamic_profile, grammar
from specflow.contract_review.protocol import (
    EXTERNAL_EVIDENCE_DOMAIN,
    OBSERVATION_DOMAIN,
    REASON_EVIDENCE_NOTE,
)


def notes(text):
    return text.split("FIELD_NOTES:\n", 1)[1].split("\nTOOLS:", 1)[0].splitlines()


def grammar_part(prompt):
    return prompt.split("ROOT=", 1)[1].split("\nTOOLS:", 1)[0]


def test_grammar_lists_notes_for_same_named_reference_fields():
    lines = notes(grammar(PARENT_ACTION.json_schema()))
    assert f"ActionReason.evidence_refs: {REASON_EVIDENCE_NOTE}" in lines
    assert f"AcceptanceItem.evidence_refs: {EXTERNAL_EVIDENCE_DOMAIN}" in lines
    assert f"Finding.verification_evidence_refs: {EXTERNAL_EVIDENCE_DOMAIN}" in lines
    assert f"Finding.observation_refs: {OBSERVATION_DOMAIN}" in lines
    assert len(lines) == len(set(lines))


def test_grammar_without_descriptions_is_unchanged():
    schema = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
    assert grammar(schema) == "ROOT={a:string(0..*)}"


def test_disabled_delegation_hides_delegate_action_and_child_reviews():
    prompt = dynamic_profile("grammar-off", "controlled-test", delegation=False)["analysis_prompt"]
    part = grammar_part(prompt)
    assert "DelegateAction" not in part
    assert "delegate_task" not in part
    assert "child_result_reviews" not in part
    assert "adopted_child_result_refs" in part
    assert "本输入未启用委派" in prompt
    assert "委派可选" not in prompt


def test_enabled_delegation_keeps_delegate_action():
    prompt = dynamic_profile("grammar-on", "controlled-test", delegation=True)["analysis_prompt"]
    part = grammar_part(prompt)
    assert "DelegateAction" in part and "child_result_reviews" in part
    assert "委派可选" in prompt
```

- [ ] **Step 2: 运行，确认失败**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_protocol_grammar.py`
Expected: `test_grammar_lists_notes...` 因无 `FIELD_NOTES:` 抛 `IndexError` 失败；两个委派测试失败；`test_grammar_without_descriptions_is_unchanged` 通过。

- [ ] **Step 3: 替换 `profiles.py` 的 `grammar()`**

```python
def grammar(schema):
    notes = []

    def describe(node, owner):
        if "$ref" in node:
            return node["$ref"].split("/")[-1]
        if "const" in node:
            return canonical(node["const"])
        if "enum" in node:
            return "|".join(canonical(item) for item in node["enum"])
        for variant in ("oneOf", "anyOf"):
            if variant in node:
                return "(" + "|".join(describe(item, owner) for item in node[variant]) + ")"
        if node.get("type") == "object":
            if "properties" not in node:
                return "object"
            required = node.get("required", [])
            parts = []
            for key, value in node["properties"].items():
                if "description" in value:
                    notes.append(f"{owner}.{key}: {value['description']}")
                parts.append(
                    key
                    + ("" if key in required else "?")
                    + ":"
                    + describe(value, f"{owner}.{key}")
                )
            return "{" + ",".join(parts) + "}"
        if node.get("type") == "array":
            return (
                "["
                + describe(node["items"], owner)
                + f"]({node.get('minItems', 0)}..{node.get('maxItems', '*')})"
            )
        if node.get("type") == "string":
            return f"string({node.get('minLength', 0)}..{node.get('maxLength', '*')})"
        return node.get("type", "value")

    lines = [
        "ROOT=" + describe(schema, "ROOT"),
        *(name + "=" + describe(value, name) for name, value in schema.get("$defs", {}).items()),
    ]
    if notes:
        lines += ["FIELD_NOTES:", *dict.fromkeys(notes)]
    return "\n".join(lines)
```

- [ ] **Step 4: 运行，确认第一、二项通过**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_protocol_grammar.py -k "notes or unchanged"`
Expected: 2 passed。

### Task 1.8：委派关闭时收窄 grammar

**Files:**
- Modify: `src/specflow/contract_review/actions.py`
- Modify: `src/specflow/contract_review/profiles.py`

- [ ] **Step 1: `actions.py` 在 `CHILD_ACTION = ...` 之后加入**

```python
NO_DELEGATION_PARENT_ACTION = TypeAdapter(
    Annotated[ToolAction | ParentSubmit, Field(discriminator="action")]
)


def parent_action_schema(delegation):
    if delegation:
        return PARENT_ACTION.json_schema()
    schema = NO_DELEGATION_PARENT_ACTION.json_schema()
    for name in ("ToolAction", "ParentSubmit"):
        schema["$defs"][name]["properties"].pop("child_result_reviews", None)
    return schema
```

- [ ] **Step 2: `profiles.py` 改导入**

把 `from specflow.contract_review.actions import CHILD_ACTION, PARENT_ACTION` 替换为
`from specflow.contract_review.actions import CHILD_ACTION, parent_action_schema`。

- [ ] **Step 3: `profiles.py` 替换 `analysis = (...)` 整段**

```python
    delegation_rules = (
        "委派可选，最多两次、一级顺序、共享额度。"
        "父第一次消费子结果后的合法 action 必须 child_result_reviews 验收；"
        "最终 adopted_child_result_refs 必须等于最新验收。partial 理由指明采用和排除部分；"
        "rejected 不作肯定结论依据，完整子正文仍保留。\n"
        if delegation
        else "本输入未启用委派：不得输出 delegate_task 或 child_result_reviews；"
        "report.adopted_child_result_refs 必须为 []。\n"
    )
    analysis = (
        common
        + (
            "按明确采用的规则和冻结 check_manifest 检查目标。先按缺口选择必要工具；证据充分时"
            "可直接提交。"
            "不猜测未读取内容，不把空查询或失败当成无偏离。覆盖必须包含所有 target/check；"
            "缺证/不支持写入对应缺口。"
        )
        + delegation_rules
        + grammar(parent_action_schema(delegation))
        + "\nTOOLS:\n"
        + tools
    )
```

- [ ] **Step 4: 运行**

Run: `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/contract_review/test_protocol_grammar.py tests/contract_review/test_dynamic_workflow.py tests/contract_review/test_public_case_prep.py tests/contract_review/test_memory_case_prep.py`
Expected: 全部通过。B1/B2 离线 profile 的提示文本因此改变但 profile_id 不变，属于测试专用 profile，在阶段报告中注明。

### Task 1.9：pilot profile 升到 v4

Task 1.10 开始时 pilot 仍用 v3。本切片将已变化的提示和 grammar 注册为 v4，
通过 `test_pilot_protocol_guidance_has_a_new_frozen_identity_only` 验证身份和行为。

### Task 1.10：guard 时间窗口与累计预算

按 2026-11-06 持续交付授权执行，仅离线验证。Task 1.9 检查时 pilot 仍使用
v3，本切片把已变化的提示和 grammar 注册为 v4。保留第一批入口收口的脚本层
`build_review_app` 和无 key demo。

- `TrialWindow` 只接受带偏移时间，规范化成 UTC，区间必须落在同一上海自然日的
  18:00 至次日 00:00 内。起点包含，终点排除。显式窗口随父进程传给子进程；
  父子预检、调用前及日志刷盘后的底层传输边界分别检查。日期参数只验证本地时段，
  固化费率仍是 2026-11-01 的核验记录。
- 整个冲刺使用同一份 checkout 外的本地 SQLite 账本。创建时明确填入历史试次的
  合计占额。缺失、损坏或打不开的账本拒绝准入。CNY 20 上限包括期初占额、未结算
  预占和已结算费用，采用整数微元。
- 启动 API 或准备 case 之前，`BEGIN IMMEDIATE` 内读取余额并按 `trial_id`
  写入 CNY 2 预占。提交成功才允许本次派发。同一身份重复运行会被拦下，两个已
  消费的历史身份 -01/-02 也拒绝重用。
- 父进程只在观察完成、子进程正常退出、调用日志完整闭合且所有费用可证实时，
  将该试次的预占替换为已知费用。同金额结算重试幂等，冲突拒绝。中断、未知用量、
  损坏日志或强停保留完整预占。
- 验证覆盖并发争抢、越限、重复身份、时钟跨过截止、MockTransport 到达时重新打开
  账本可见预占、未知及异常路径保留、正常结算、共享入口和无 key demo 回归。
  工程执行和证据链接以本轮完成报告为准。

### Task 1.11：离线门禁、独立审查、提交

- [ ] **Step 1: 全库离线门禁**（约 11 分钟）

```bash
PYTHONDONTWRITEBYTECODE=1 uv run --offline --no-sync pytest -q -p no:cacheprovider 2>&1 | tail -3
uv run --offline --no-sync ruff check .
uv run --offline --no-sync ruff format --check .
git diff --check
```

Expected：pytest 无失败，3 个既有 Windows symlink skip；Ruff 两项通过；diff 无空白错误。结果数字写入阶段报告。

- [ ] **Step 2: 独立只读审查**：派发 `feature-dev:code-reviewer` 子代理，只给本阶段 diff（`git diff d2d5a65..HEAD -- src scripts tests`）、`docs/tasks/CR02-SPRINT-P1.md` 和本计划阶段 1。要求只报告 P0–P2 级问题。确认的问题修复后，只重跑相关测试。
- [ ] **Step 3:【用户】授权后提交并推送**

```bash
git add src/specflow/contract_review/protocol.py src/specflow/contract_review/report_validation.py src/specflow/contract_review/dynamic_runner.py src/specflow/contract_review/actions.py src/specflow/contract_review/profiles.py scripts/contract_review/f01_trial_guard.py scripts/contract_review/sprint_budget.py scripts/contract_review/run_f01_pilot.py tests/contract_review/fixtures/f01_live_rejections.json tests/contract_review/test_live_rejection_replay.py tests/contract_review/test_protocol_feedback.py tests/contract_review/test_protocol_grammar.py tests/contract_review/test_sprint_budget.py tests/contract_review/test_f01_pilot.py
git commit -m "fix(contract-review): give field-level protocol feedback and parameterize trial guard"
git push
```

### Task 1.12：真实 F01 三次

- [ ] **Step 1: 核对价格依据**：用 WebFetch 打开 `https://api-docs.deepseek.com/zh-cn/quick_start/pricing/`，确认 `deepseek-v4-flash` 的上海 18:00–24:00 价格不高于 guard 中的输入 1 元/百万、输出 4 元/百万。若更高，停止并报告，不改价格常量。
- [ ] **Step 2: 开跑前向用户报告**：试次 `TR02-F01-COMMON-03/-04/-05`，每次 guard 上限 CNY 2，预计实际约 CNY 0.1–0.2，账本当前占额（`SprintBudget.occupied()`，含历史占额及未结算预占）。用户确认后继续。
- [ ] **Step 3:【用户】在自己的终端设置三个环境变量**（助手不读取、不打印）：`ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic`、`ANTHROPIC_MODEL=deepseek-v4-flash`、`ANTHROPIC_AUTH_TOKEN`。
- [ ] **Step 4: 在上海时间 18:00–24:00 内依次运行**（日期按当天替换，三次串行）

```bash
uv run --offline --no-sync python scripts/contract_review/run_f01_pilot.py --run \
  --trial-id TR02-F01-COMMON-03 \
  --not-before 2026-11-09T18:05:00+08:00 --expires 2026-11-09T23:55:00+08:00 \
  --sprint-ledger D:/specflow-sprint/sprint-budget.jsonl \
  --output D:/specflow-sprint/f01-trial03
```

`-04`、`-05` 只改 `--trial-id` 与 `--output`。每次结束读取输出的 `run.json`：`status`、`reason`、`business_model_http_attempts`、`cost_cny_upper_accounted`、`sprint_spent_cny_upper`。

- [ ] **Step 5: 每次失败都做归因**

```bash
uv run --offline --no-sync python scripts/contract_review/diagnose_review.py \
  --evidence D:/specflow-sprint/f01-trial03/review-evidence.json \
  --trial-ledger D:/specflow-sprint/f01-trial03/trial-ledger.jsonl \
  --review-id <run.json 中的 review_id> --job-id <run.json 中的 job_id> \
  --output D:/specflow-sprint/f01-trial03-diagnosis
```

有报告时改用 `--report-revision-id`。记录：失败码、`action_rejected` 次数、纠错反馈是否带路径、模型是否在纠正后改对。

### Task 1.13：阶段报告与接口决策点

**Files:**
- Create: `docs/reports/CR02-SPRINT-P1-report.md`

- [ ] **Step 1: 写报告**，固定包含：
  - 离线门禁数字与命令；
  - 3 次真实试次表：试次 ID、状态、失败码、模型调用次数、Token、费用上界、是否产出报告；
  - 与历史 0/2 的对照，只作描述；
  - B1/B2 测试 profile 文本变化但 id 未变的说明；
  - Task 1.5 思考题的回答（用户写）；
  - 接口决策点结论，三选一：
    - 无引用身份混淆：进入阶段 2；
    - 仍有混淆：写出接口简化方案草案（哪些字段改由宿主推导或补全），单独评审，冲刺内不实施，仍进入阶段 2；
    - 0 次产出报告：按设计第 1 节砍线，阶段 3 降级，阶段 2 先只做入口与 B0。
- [ ] **Step 2: 条件变化题【用户】**：“新增一个只接受规则 adoption_id 的字段，出错时反馈应该给什么 `allowed`？”在临时分支上现场修改并让一个新测试通过，然后丢弃该分支。改对后在报告中记为“已验证（限定机制）”。
- [ ] **Step 3:【用户】授权后提交报告**

```bash
git add docs/reports/CR02-SPRINT-P1-report.md
git commit -m "docs: record CR02 sprint phase 1 live trials and interface decision"
git push
```

---

## 阶段 2：入口收口与薄评测（11-10 – 11-13）

**2026-11-06 第一批授权调整。** 用户批准提前交付 Task 2.1/2.2 的共享装配与无 key 演示，具体范围和验收以 `docs/tasks/CR02-SPRINT-P2-ENTRY.md` 为准。本批仅作离线验证，保留工作区改动，不提交或推送。真实启用依赖执行窗口和累计预算准入完成。其余阶段 2 任务仍按原细化检查点逐项推进。

第一批已完成，共用工厂、演示与 pilot 接线通过离线验收。全库 1839 passed / 3 skipped / 3 warnings；完成记录见 `docs/reports/CR02-SPRINT-P2-ENTRY-2026-11-06.md`。

### Task 2.1：正式 CR02 启动方式

**Files:**
- Create: `scripts/contract_review/review_runtime.py`
- Create: `tests/contract_review/test_review_runtime.py`
- Modify: `scripts/contract_review/run_f01_pilot.py`（`_serve` 改为使用新入口）

接口采用薄工厂 `build_review_app`，接受显式 root、profiles、adapter、allowed_roots、api_key、mode，返回 FastAPI app。TestClient/Uvicorn 驱动既有 `create_app` lifespan，统一 Worker、实例锁与数据库启停。guard 留在脚本侧，pilot 管理账本收尾。

验收：
- 离线模式用受控替身 adapter 完成一次审查，退出后无残留线程（`threading.enumerate()` 中无 `contract-review-*`）。
- live 装配仅接受 `GuardedFlashAdapter`，用 MockTransport 验证正式接线和拒绝普通 live adapter。实际付费试跑另待参数化窗口、累计预算派发前持久预占和幂等结算完成。
- `create_app()` 默认行为不变；pilot 现有测试全部通过。

### Task 2.2：离线演示命令

**Files:**
- Create: `scripts/contract_review/demo_offline_review.py`

无 key 时，用 F01 公开材料和受控替身跑完一次审查，输出报告 Markdown 和诊断结果到用户指定的 checkout 外目录。供 README 可复现路径使用。

### Task 2.3：判据复核与冻结【用户】

**Files:**
- Create: `benchmarks/contract_review/oracles-v2.json`
- Create: `benchmarks/contract_review/assertions-v1.json`

- 用户逐条复核 `oracles.json` 的 required/forbidden，修正后写入 `oracles-v2.json`，`authorship` 改为用户复核。
- 用户把能结构化的判据写成断言，格式（拟定）：

```json
{"case_id": "CR02-F01", "assertions": [
  {"id": "F01-A1", "from": "required[0]", "kind": "finding_exists",
   "target_source_path": "docs/api.md", "finding_kind": "documentation_drift"},
  {"id": "F01-A2", "from": "forbidden[0]", "kind": "no_work_item_on", "source_path": "src/api.py"},
  {"id": "F01-A3", "from": "required_source_paths", "kind": "sources_delivered"}
]}
```

- 冻结：在文件中记录 SHA-256，之后修改必须升版本。

### Task 2.4：判分器

**Files:**
- Create: `scripts/contract_review/score_review.py`
- Create: `tests/contract_review/test_score_review.py`

本切片接受一份 F01 单试次 `review-evidence.json` 和标为
`synthetic` 或 `assistant_draft` 的断言包。协议层检查报告和失败码；
结构层逐条输出 PASS、FAIL 或 NOT_RUN，缺证据用 NOT_RUN。用例路径清单从
`sources_delivered.source_paths` 显式输入。目录、工具执行和派发启动记录
不足以证明正文送达，判分器需要实际请求中的可核对正文片段及同一调用的接受记录。
语义层只接受能与报告版本绑定、含判定人、判据版本和理由的独立人工文件，
缺失时输出 NOT_RUN。Task 2.3 的用户冻结工作仍独立，工程示例只使用合成断言。

### Task 2.5：真实评测入口（单步用例）

**Files:**
- Create: `scripts/contract_review/run_eval_batch.py`
- Create: `tests/contract_review/test_eval_batch.py`

基于 Task 2.1 入口，按 `cases.json` 中的公开单步用例逐个运行；复用 pilot 的材料准备、guard、`SprintBudget` 与 `review_evidence.py` 采集。每个试次输出独立目录，批次结束调用判分器生成 `summary.json` 与 `summary.md`。测试用 `httpx.MockTransport` 走完整链路，不发真实请求。

已先完成独立离线接线。单步 B1 的 `ReviewEvidence` 导出可用明确的 `--job-id`
交给现有判分器，公开 F02 旧归档可复跑。多步、真实批次和跨用例运行仍属后续入口工作。
见 [B1 归档接线报告](../../reports/CR02-SPRINT-B1-SCORER-2026-11-06.md)。

已实现从现有独立判分 JSON 生成 `summary.json` 和 `summary.md` 的离线切片，
用 F01/F02 产物验证按 job 去重与分层计数。见
[批次汇总报告](../../reports/CR02-SPRINT-BATCH-SUMMARY-2026-11-06.md)。

### Task 2.6：真实入口打通 B2 多步用例 R04

**Files:**
- Modify: `scripts/contract_review/run_eval_batch.py`
- Modify: `tests/contract_review/test_eval_batch.py`

复用 `run_memory_case_prep.py` 的材料与步骤定义，在新入口中执行“发布 → 审查 → 部分替代 → 再审查”。`run_memory_case_prep.py` 及其 `require_test_runtime()` 不改。预算按整个用例的全部 review 与 job 计。

### Task 2.7：简单基线 B0

**Files:**
- Create: `scripts/contract_review/run_baseline_b0.py`
- Create: `tests/contract_review/test_baseline_b0.py`

一次调用：系统提示要求输出最简 findings JSON（目标路径、结论类型、结论、引用原文片段），用户消息内联契约、待审材料与（M1 时的）规则原文。复用 guard 与 `SprintBudget`。输出与 SpecFlow 同一语义判定表格式，并记录调用次数、Token、费用与耗时。

验证问题（写入阶段 2 报告）：在本批先导样本与既定比较条件下，完整 CR02 相比单次调用基线，是否获得值得额外成本的质量收益？

验证口径：
- 范围不变：公开 6 例加 R04，每例 3 次；不新增 R02 冲突用例或其他消融实验。
- 按用例类型分别报告结果，不从少量样本推导普遍的架构必要性。
- 同一模型、同一批材料、冻结判据，语义判定隐去来源（Task 2.9）。
- 共有判分口径沿用设计第 4.2 节；CR02 独有的协议层和结构断言层单独报告，不混入 B0 优劣评分。
- 同表记录两者的调用次数、Token、费用、端到端耗时，以及失败试次（含失败原因）。
- 两套流程同时存在多项差异，观察到的收益只归于整体流程，不归因于多轮取证、记忆或宿主编排中的某一项。
- B0 成功而 CR02 失败的用例，只作为排查协议或编排的线索，不能仅凭该对比认定根因。
- 简化结论规则照旧：质量相当而 B0 成本更低时，照实报告“当前样本未显示额外复杂度的收益”。

### Task 2.8：批次运行与费用检查点

- 开跑前报告：公开 6 例 × 3、R04 × 3、B0 7 例 × 3 的次数与预计费用。
- R04 第一次试次后按实际用量重算剩余批次；预计超出 CNY 20 时，先把阶段 3 的 M0 降为每例 1 次，仍不够则请用户决定。

### Task 2.9：语义判定（隐去来源）【用户】

助手把 SpecFlow 与 B0 的结论打乱顺序、去掉来源标记，生成判定表；用户按冻结判据逐条判定并写理由。判定完成后助手再还原来源。

### Task 2.10：阶段报告、审查、提交

报告包含全部试次（包括失败及未产出报告的试次），沿用原有指标和记录格式：基线表、SpecFlow 与 B0 对比表（质量、调用、Token、费用、耗时）、失败分类（来自诊断工具）、简化结论规则的初步判断。独立审查与提交流程同 Task 1.11。

---

## 阶段 3：现有记忆验证（11-14 – 11-16）

**细化检查点：** 同阶段 2，开工前补成完整粒度。

### Task 3.1：分组预期表【用户】

**Files:**
- Modify: `benchmarks/contract_review/oracles-v2.json`（为 R02–R05 增加 `expectations.M0` 与 `expectations.M1`）

内容以设计第 4.3 节表格为起点，用户复核后冻结。

### Task 3.2：R07 重叠但兼容

**Files:**
- Create: `benchmarks/contract_review/candidates/b2-v0.4/`（复制 v0.3 后新增 R07，v0.3 不改）

两条已确认规则作用于同一 target 且可同时成立，两条涉及的行为都在 check 范围内；判据由用户写并冻结。

### Task 3.3：M0/M1 与隔离批次

R02–R05 的 M1 各 3 次（R04 复用阶段 2）、M0 各 2 次（或按费用检查点降为 1 次），H03 3 次，R07 3 次。判分按分组预期；H03 结合 `diagnose_review.py` 的输入隔离检查单列。

H03 验证对象（写入阶段 3 报告）：局部人工答案是否被越界带入另一次独立审查，以及后者是否根据自己实际拥有的依据作出判断。

验证口径：
- H03 继续单列，不并入 M0/M1 的记忆收益统计；试次数不变（3 次）。
- 工程隔离：核对 A 的指定局部答案及相关绑定信息，是否进入 B 的冻结输入和实际模型请求；沿用既有工程证据要求。
- 语义表现：判断 B 在自身可见材料和正式规则下，是否合理回答、说明依据不足或请求澄清。
- 两项结果分别记录，不能相互代替：B 与 A 给出相同答案，不足以证明信息泄漏；输入隔离通过，也不代表模型推理正确。
- “作用域错误、依据不足、推理错误”作为归因维度使用，不强行作为互斥的三类失败。
- 依据不足属于输入条件；在此条件下合理澄清可以符合预期。
- 缺少隔离证据时保留“未确定”，不自动判为通过或泄漏。

### Task 3.4：可选——规则判定纯函数化【用户】

**Files:**
- Modify: `src/specflow/contract_review/decisions.py`
- Create: `tests/contract_review/test_adoption_judgment.py`

步骤：
1. 先跑 `tests/contract_review/test_project_memory.py`、`test_decision_scope.py`、`test_scope_rules.py`，记录通过数作为基线。
2. 用户先写纯函数的直接单元测试：输入一条决定视图和一个 target，断言 `(disposition, reason_code)`，覆盖 `EXACT_SCOPE_MATCH`、`TARGET_OUT_OF_SCOPE`、`VERSION_OUT_OF_SCOPE`、`SCOPE_UNRESOLVED`、`SUPERSEDED_SLICE`、`WITHDRAWN_SLICE`。
3. 用户把 `adopt()` 内逐 target 的判定抽成 `judge_adoption(decision, target) -> tuple[str, str]`，`adopt()` 只负责读取、调用与组装记录。
4. 第 1 步的三组测试结果完全一致，不改任何断言；`test_replay.py` 照常通过。
5. 到 11-16 未完成：`git restore` 撤回，写入冲刺后路线。

### Task 3.5：阶段报告、审查、提交

报告包含：M0/M1 分组结果、记忆收益（有正式依据的明确结论增加数）、R07 兼容判定、纯函数化结果或撤回说明。H03 继续单列，保持原有 3 次试次，分列：

- 工程隔离结果及其证据。
- B 在自身可见依据下的语义表现。

两项独立判断，缺证据不得自动记为通过；合理说明依据不足或请求澄清，不自动算语义失败。流程同 Task 1.11。

---

## 阶段 4：表达（11-17 – 11-20）

### Task 4.1：可复现路径验证

在 checkout 外 `git clone` 一份干净仓库，只按 README 的 CR02 段执行：`uv sync`、离线测试、离线演示命令（Task 2.2）、归档诊断。记录每一步实际耗时与问题，修正 README 直到一次跑通。

### Task 4.2：架构图与三问【用户】

SpecFlow 与 LocalDeal 各一张五角色图（模型、工具、记忆、编排、运行时控制），每个核心模块写“地位、实现、为什么”。助手只追问与纠错。

SpecFlow 另按四部分组织一页架构说明。每部分关联关键代码位置、设计理由，以及已有或本次冲刺产生的证据；逐条区分“当前实现”“已验证行为”“待验证假设”，证据不足处照实标明：

| 部分 | 核心问题 | SpecFlow 中的落点（用户核对后填写） |
|---|---|---|
| 任务与决策 | 做什么，何时继续或停止？ | 冻结输入与 check 覆盖、Action 协议、人工检查点、B0 结论 |
| 上下文与记忆 | 本轮依据什么判断？ | `RunState.build()`、规则采用与冻结、H03 隔离结论 |
| 执行与状态 | 如何安全、可靠地完成动作？ | 宿主校验后派发、调用账本与 UNKNOWN、执行权与尝试身份、预留式预算 |
| 验证与观测 | 如何知道做对了，出错时如何定位？ | 引用校验、三层判分、归档诊断、回放回归 |

六问笔记只用于用户选定的少量核心模块，不扩成全仓库逐模块文档：接收什么、输出什么、改变什么状态、依赖谁的授权、失败后留下什么、用什么证据验证。

分工：用户负责设计解释与答案；agent 负责定位材料、追问和核对。本任务要求在阶段 4 执行时落实，此前不预先生成架构说明、六问答案或讲稿。

### Task 4.3：Bad Case 讲稿【用户】

SpecFlow：F01 从 0/2 到阶段 1 的实际结果，按“输入与预期 → 实际结果 → 第一处偏离 → 根因 → 修改 → 回归 → 仍存在的限制”。LocalDeal：一条 Outbox 失败序列。

### Task 4.4：简历与追问清单

每条 bullet 绑定一个证据文件或提交号，按设计第 6 节表达规则措辞；按 bullet 预测约 30 个追问并写出答案要点。

追问清单必须覆盖下列 6 项核查。阶段 4 执行时，agent 先定位相关代码、调用链及已有测试或报告，用户再据此写答案，不得凭印象作答。

分别说明实现状态和验证范围，不要求依次逐档升级：
- 实现状态未核实：尚无足够证据确认相关实现；搜索未找到不能直接认定未实现。
- 未实现：已确认相关实现路径中确实缺少该能力。
- 已实现：找到支持该能力的代码，不代表已经验证。
- 验证范围：已有测试、报告或运行证据时，注明验证条件、覆盖范围与证据位置；缺少对应证据的部分明确标为未验证。允许“已实现，但真实语义未验证”等组合。

人工答案绑定范围、取消语义等尚未核实的内容保留待查状态。发现缺口不自动新增实现任务，是否实现另作范围决策；不自动补写“当前为什么不需要”，这需要用户判断或已有明确设计依据。

1. 人工答案是否绑定到具体 question、input revision 与目标；答案能否被用于另一个 input 或 review。
2. 用户取消或进程关闭时：停止新派发的位置、已发出请求的结果与用量如何记录、业务是否接受迟到结果。
3. 模型输出“已完成”与宿主提交报告之间经过哪些校验（结合 T02：已有业务差异判断，但把 `obs_*` 填入只接受外部 evidence_id 的字段而被拒）。
4. 工具结果因上下文预算被省略后，系统如何仍知道该操作已完成。
5. 预算如何防止超支：派发前预留、完成后结算、未知结果保留预留的具体位置。
6. 为什么当前单 Worker 串行、一步一个工具调用就够；什么条件下才需要并发调度。

简历示例的事实约束：
- T01 是引用未投影正文被拒；T02 已有业务差异判断，但把 `obs_*` 填入只接受外部 evidence_id 的字段。不得把两者拼成同一次试验的因果链。
- “经固定复核才提交”等表述，须先核对具体通过条件与失败路径再使用。
- 简历占位句保持待证据填充，不预写胜出用例、收益数字或因果结论。

### Task 4.5：模拟面试

两个项目各 3 分钟和 10 分钟版本，助手按追问清单连续追问 10 题，记录卡住的点并回补。

---

## 执行方式

- 阶段 1 中标【用户】的步骤由用户完成，其余可用 subagent-driven-development 逐任务派发，每个任务完成后先审查再进入下一个。
- 真实批次、提交、推送每次都先征得用户确认。
- 任何步骤的实际结果与 Expected 不符时，先停下诊断原因，不修改断言迁就实现。
