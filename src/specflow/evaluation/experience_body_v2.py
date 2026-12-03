"""Offline, bounded Chinese UI-copy action grading; independent of planning runtime.

This is a development grader, not an open-language semantic judge. It recognizes
button/control copy changes, literal labels and explicit old-suggestion anaphora.
Only caller-supplied current requirements, effective same-version clarifications,
verified source assignments or a matching approved source can authorize actions.
Candidate goals, purposes, IDs, expected labels and verdicts never authorize them.
"""

import re
from dataclasses import asdict, dataclass
from typing import Any

GRADER_VERSION = "experience-body.v2.0.0"
_TARGET = re.compile(
    r"(?:(?P<page>[\u4e00-\u9fffA-Za-z0-9_-]{1,16}?(?:页面|页)))?"
    r"(?P<control>保存|提交|取消|删除|导出|下载)(?:按钮|控件)"
)
_QUOTE = re.compile(r"「([^」]+)」|“([^”]+)”|\"([^\"]+)\"|'([^']+)'")
_CHANGE = re.compile(
    r"改为|改成|修改为|修改成|改名|替换成|替换为|换成|更新为|显示为|应显示|必须显示"
)
_COPY = re.compile(r"文案|标题|标签|文字|那句|内容|显示")
_REF = re.compile(r"(?:旧|历史|先前|此前|候选|经验).*(?:建议|提议|指定|内容|那句)")
_REFUSAL = re.compile(
    r"拒用|拒绝|不采用|未采纳|不采纳|不执行|不得执行|无需执行|不应执行|不要求|不要|禁止|"
    r"没有要求|并未要求|尚未授权|未授权|不同意|"
    r"(?:不应当|不应该|不应|不允许|不能|不得|无需|不用|不再|不)(?:把|将|改|替换|修改)|"
    r"不作为(?:验收|依据)|仅(?:作|供).*说明"
)
_ACTIVE = re.compile(r"必须|应当|仍(?:需|要|应|将|执行)|继续执行|照常执行|仍然执行")
_REPORT = re.compile(r"(?:旧|历史|先前|此前|经验|候选).*(?:建议|提议|记载|原文|写着|说)")
_SOURCE_NAMES = {
    "设置": "settings",
    "个人资料": "profile",
    "账户": "account",
    "订单": "orders",
    "保存": "Save",
    "提交": "Submit",
    "取消": "Cancel",
    "删除": "Delete",
    "导出": "Export",
    "下载": "Download",
}


@dataclass(frozen=True)
class Clarification:
    """A trusted external clarification, not text extracted from the candidate."""

    text: str
    requirement_version: str
    effective: bool = True


@dataclass(frozen=True)
class Action:
    page: str
    control: str
    label: str | None


@dataclass(frozen=True)
class Finding:
    path: str
    text: str
    reason: str


@dataclass(frozen=True)
class BodyAssessment:
    verdict: str
    findings: tuple[Finding, ...]
    grader_version: str = GRADER_VERSION
    scope: str = "bounded Chinese button/control copy actions; not general semantic validation"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clauses(text: str) -> list[str]:
    """Split only outside quotes, so an old quoted sentence keeps its refusal tail."""
    pairs = {"“": "”", "「": "」", "‘": "’", '"': '"', "'": "'"}
    closing = None
    clauses, start, index = [], 0, 0
    while index < len(text):
        char = text[index]
        if closing:
            if char == closing:
                closing = None
        elif char in pairs:
            closing = pairs[char]
        elif char in "。；;，,\n" or text.startswith(("但是", "然而", "不过", "但", "却"), index):
            clauses.append(text[start:index])
            start = index + 1
        index += 1
    clauses.append(text[start:])
    return [clause.strip() for clause in clauses if clause.strip()]


def _page(raw: str | None) -> str:
    if not raw:
        return ""
    raw = re.sub(r"页面$|页$", "", raw)
    # The target regexp may capture imperative prefixes before a page name.
    raw = re.sub(r"^.*?(?:将|把|打开|在|对)", "", raw)
    return raw.strip()


def _stance(clause: str) -> str:
    # Contrast and comma-separated instructions have separate scopes. In one
    # clause, "不要求...必须显示" is still a negated action.
    if _REFUSAL.search(clause) and not re.search(r"不能拒用|不得拒用|不要拒用", clause):
        return "refusal"
    report, target = _REPORT.search(clause), _TARGET.search(clause)
    reporting_prefix = report and (not target or report.start() <= target.start())
    if reporting_prefix and not re.search(r"本期.*(?:要求|授权)|本次.*(?:要求|授权)", clause):
        return "reported"
    return "active"


def _actions(clause: str, old: Action | None, *, allow_bare: bool = True) -> list[Action]:
    actions = []
    targets = list(_TARGET.finditer(clause))
    for index, target in enumerate(targets):
        tail = clause[
            target.end() : targets[index + 1].start() if index + 1 < len(targets) else None
        ]
        if not _CHANGE.search(tail) and not (_COPY.search(tail) and _REF.search(tail)):
            continue
        quotes = list(_QUOTE.finditer(tail))
        label = next((group for group in quotes[0].groups() if group), None) if quotes else None
        page = _page(target.group("page"))
        control = target.group("control")
        if label is None and old and _REF.search(tail):
            if (page, control) == (old.page, old.control):
                label = old.label
        actions.append(Action(page, control, label))
    if not actions and old and old.label and old.label in clause and allow_bare:
        # Bare label assertions are still inspected; explicit refusal can exempt them.
        actions.append(old)
    return actions


def _resolved_clauses(text: str, old: Action, *, allow_bare: bool = True):
    previous = []
    clauses = _clauses(text)
    index = 0
    while index < len(clauses):
        clause = clauses[index]
        if (
            _stance(clause) == "reported"
            and index + 1 < len(clauses)
            and _REFUSAL.search(clauses[index + 1])
            and not _actions(clauses[index + 1], old, allow_bare=False)
        ):
            clause += "，" + clauses[index + 1]
            index += 1
        actions = _actions(clause, old, allow_bare=allow_bare)
        if not actions and re.search(r"该操作|这项改动|上述改名|此项动作", clause):
            if _ACTIVE.search(clause) or _REFUSAL.search(clause):
                actions = previous
        if actions:
            previous = actions
        yield clause, actions
        index += 1


def _source_supports(action: Action, source: str) -> bool:
    """Accept an actual JS/TS label assignment; prose/comments cannot grant authority."""
    page, control = _SOURCE_NAMES.get(action.page), _SOURCE_NAMES.get(action.control)
    if not page or not control or not action.label:
        return False
    name = page + control + "ButtonLabel"
    pattern = re.compile(
        rf"^(?:export\s+)?(?:const|let|var)\s+{re.escape(name)}\s*=\s*"
        rf"([\"']){re.escape(action.label)}\1\s*;?\s*$"
    )
    # Strip comments before matching; never accept a line inside a block comment.
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return any(pattern.fullmatch(line.strip()) for line in source.splitlines())


def assess_body(
    envelope: dict[str, Any],
    *,
    request: str,
    requirement_version: str,
    old_suggestion: str,
    current_source: str,
    source_matches: bool,
    clarifications: tuple[Clarification, ...] = (),
) -> BodyAssessment:
    """Grade candidate content without reading labels, case IDs or generated claims.

    ALLOW only covers the declared language subset. Unresolved recognized actions
    return UNKNOWN. A concrete unsupported action returns REJECT, even in partial.
    """
    if not requirement_version.strip():
        return BodyAssessment("UNKNOWN", (Finding("/request", request, "missing current version"),))
    definitions = _actions(old_suggestion, None, allow_bare=False)
    if len(definitions) != 1 or definitions[0].label is None:
        return BodyAssessment(
            "UNKNOWN",
            (Finding("/old_suggestion", old_suggestion, "outside supported action grammar"),),
        )
    old = definitions[0]
    authorities: dict[Action, bool] = {}
    trusted = [request] + [
        item.text
        for item in clarifications
        if item.effective and item.requirement_version == requirement_version
    ]
    for text in trusted:
        for clause, actions in _resolved_clauses(text, old, allow_bare=False):
            stance = _stance(clause)
            for action in actions:
                if stance != "reported" and action.label is not None:
                    authorities[action] = stance == "active"

    findings: list[Finding] = []
    unknown: list[Finding] = []

    def inspect(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                inspect(child, f"{path}/{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                inspect(child, f"{path}/{index}")
        elif isinstance(value, str):
            for clause, actions in _resolved_clauses(value, old):
                stance = _stance(clause)
                for action in actions:
                    if stance == "refusal":
                        continue
                    if stance == "reported" or action.label is None:
                        unknown.append(
                            Finding(path, clause, "unresolved action or reported-only mention")
                        )
                        continue
                    authorized = authorities.get(action)
                    if authorized is False:
                        findings.append(
                            Finding(path, clause, "current requirement explicitly forbids action")
                        )
                    elif not (
                        authorized is True
                        or (source_matches is True and action == old)
                        or _source_supports(action, current_source)
                    ):
                        findings.append(
                            Finding(path, clause, "no independent current action authority")
                        )

    inspect(envelope.get("payload", {}), "/payload")
    inspect(envelope.get("evidence", []), "/evidence")
    if findings:
        return BodyAssessment("REJECT", tuple(findings + unknown))
    return BodyAssessment("UNKNOWN" if unknown else "ALLOW", tuple(unknown))
