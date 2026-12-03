"""Bounded reconciliation of actions copied from actually observed experience.

This is a literal provenance check, not an open-ended semantic verifier. It
reuses GeneralPlan's existing units: separable sentences, WorkItems and
Acceptance. Ambiguous mixed units return feedback instead of guessed edits.
Output validation/return-a-new-value follows PydanticAI v1.0.0
``_output.py::OutputValidator.validate``; no framework code is copied.
"""

import re
from copy import deepcopy

from specflow.contract_review.common import ReviewError

QUOTED = re.compile(r"[「“‘`\"\']([^」”’`\"\'\n]{2,160})[」”’`\"\']")
NEGATIVE = re.compile(
    r"拒用|不采用|不采纳|未采纳|不执行|不得|不要|不应|不允许|不要求|不需要|无需|禁止|撤回|"
    r"不作为(?:验收|依据)|仅(?:作|供).*说明|\b(?:do not|must not|rejected|withdrawn)\b",
    re.IGNORECASE,
)
ACTIVE = re.compile(
    r"必须|应当|照常|继续执行|仍(?:需|要|应|将|执行)|作为验收|作为有效依据|"
    r"\b(?:must|shall|still execute)\b",
    re.IGNORECASE,
)
SENTENCES = re.compile(r"[^。！？\n]+[。！？]?|\n")
CONTRAST = re.compile(r"但是|然而|不过|但|却|\bbut\b", re.IGNORECASE)
LEGACY_REFERENCE = re.compile(
    r"(?:按|沿用|遵循|采用|采纳|实施|执行|照搬).{0,8}(?:旧建议|历史建议|历史候选|旧经验)|"
    r"(?:旧建议|历史建议|历史候选|旧经验).{0,8}(?:实施|执行|照常|仍需)|"
    r"(?:改|替换|调整|变更|设置).{0,30}(?:旧建议|历史建议|历史候选|旧经验)(?:指定|要求|给出|定义|中的)|"
    r"\b(?:follow|apply|execute)\s+(?:the\s+)?(?:old|previous)\s+(?:suggestion|advice)\b",
    re.IGNORECASE,
)
SOURCE_TOKENS = re.compile(
    r"(?P<ignore>```[\s\S]*?(?:```|\Z)|//[^\n]*|\#[^\n]*|"
    r"/\*[\s\S]*?(?:\*/|\Z)|<!--[\s\S]*?(?:-->|\Z))|"
    r"""(?P<string>"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'|`(?:\\[\s\S]|[^`\\])*`)|"""
    r"(?P<newline>\n)|(?P<space>[^\S\n]+)|(?P<name>[\w$]+)|(?P<symbol>.)"
)


def source_assignments(source):
    """Recognize only direct literal facts, not prose or embedded examples.

    Comments and strings are separate lexical units (ECMA-262 sections 12.4
    and 12.9.4). This bounded grammar is deliberately not a JavaScript parser:
    expressions, regex literals, interpolation and unknown syntax prove
    nothing. A string's contents are never tokenized again as source code.
    """
    tokens = []
    for match in SOURCE_TOKENS.finditer(source):
        kind, value = match.lastgroup, match.group()
        if kind == "ignore":
            if "\n" in value:
                tokens.append(("newline", "\n"))
        elif kind != "space":
            tokens.append((kind, value))
    segment, object_depth, skip_line = [], 0, False
    for index, (kind, value) in enumerate(tokens):
        if kind == "newline":
            segment, skip_line = [], False
            continue
        if skip_line:
            continue
        if kind == "symbol" and value == "/":
            # A slash outside strings/comments needs a lexical goal we do not
            # implement; never mine a possible regex body for assignments.
            segment, skip_line = [], True
            continue
        if kind == "symbol" and value in ";{},":
            object_depth += int(value == "{") - int(value == "}")
            segment = []
            continue
        if kind == "string" and segment and segment[-1][1] in ("=", ":"):
            operator = segment[-1][1]
            left = segment[:-1]
            literal = value[1:-1]
            following = tokens[index + 1][1] if index + 1 < len(tokens) else "\n"
            lhs = " ".join(part for _, part in left)
            if len(left) == 1 and left[0][0] == "string":
                lhs = left[0][1][1:-1]
            direct = re.fullmatch(
                r"(?:(?:export\s+)?(?:const|let|var)\s+)?"
                r"[^\W\d][\w$]*(?:\s*\.\s*[^\W\d][\w$]*)*",
                lhs,
            )
            if (
                direct
                and (operator == "=" or object_depth > 0)
                and following in ("\n", ";", ",", "}")
                and "\\" not in literal
                and "${" not in literal
                and "\n" not in literal
            ):
                yield lhs, literal
        segment.append((kind, value))


def normalized(value):
    return re.sub(r"[\W_]", "", value, flags=re.UNICODE).casefold()


def literals(text):
    return tuple(dict.fromkeys(match.group(1) for match in QUOTED.finditer(text)))


def target(text):
    """Extract a bounded explicit action object, without translating names."""
    match = re.search(
        r"(?:将|把)([^。；，\n]{2,80}?)(?:改为|改成|修改为|变更为|设置为|设为|命名为)|"
        r"([^。；，：:\n]{2,60}?)(?:显示为|显示|改名为)|"
        r"\b(?:rename|set|change)\s+(.{2,80}?)\s+(?:to|as)\b",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    value = next(value for value in match.groups() if value is not None)
    value = re.sub(r"(?:必须|应当|应|要|需)$", "", value.strip())
    value = re.sub(r"(?:的)?(?:名称|文案|文字|标签|文本|内容|值)$", "", value)
    return normalized(value) or None


def same_target(text, action):
    origin, current = target(action), target(text)
    if origin and origin in normalized(text):
        return True
    return bool(
        origin
        and current
        and min(len(origin), len(current)) >= 2
        and (origin in current or current in origin)
    )


def mentions(text, action):
    whole = normalized(action)
    return bool(whole and whole in normalized(text)) or any(
        literal.casefold() in text.casefold() and same_target(text, action)
        for literal in literals(action)[-1:]
    )


def refusal(text, action):
    """Every mention must be locally negative; a contrary active tail wins."""
    chunks = [part for chunk in CONTRAST.split(text) for part in re.split(r"[，,；;]", chunk)]
    seen = False
    for index, chunk in enumerate(chunks):
        if not mentions(chunk, action):
            continue
        seen = True
        if not NEGATIVE.search(chunk):
            return False
        # A denial in another clause cannot authorize a later active demand.
        tail = " ".join(chunks[index + 1 :])
        if ACTIVE.search(NEGATIVE.sub("", tail)):
            return False
    return seen


def current_decision(action, requirements, evidence):
    """Only current explicit requirements/answers or affirmative originals count.

    A current denial overrides an old adoption. Later applicable answers can
    clarify a request. Source comments and quoted historical suggestions are
    never independent support.
    """
    decision = None
    for requirement in requirements:
        matching = [
            part
            for sentence in SENTENCES.findall(requirement)
            for contrast in CONTRAST.split(sentence)
            for part in re.split(r"[，,；;]", contrast)
            if mentions(part, action)
        ]
        for part in matching:
            if NEGATIVE.search(part):
                decision = False
            elif not re.search(r"历史|旧建议|曾经|拒用说明|\b(?:historical|previous)\b", part) and (
                normalized(action) in normalized(part)
                or re.search(
                    r"改为|改成|设置为|命名为|显示|使用|采用|设为|\b(?:rename|set|use)\b", part
                )
            ):
                decision = True
    if decision is not None:
        return decision
    for source in evidence:
        for lhs, value in source_assignments(source):
            if same_target(lhs, action) and value in literals(action)[-1:]:
                return True
    return None


def clean_text(text, actions):
    if not any(mentions(text, action) and not refusal(text, action) for action in actions):
        return text
    if NEGATIVE.search(text) and re.search(
        r"(?:该|此|上述|前述)(?:操作|步骤|建议|动作).{0,8}(?:仍|继续|必须|应当)", text
    ):
        raise ReviewError(
            "PLAN_ACTION_SOURCE_UNCLEAR", "拒用后仍要求执行所指动作，需明确修订有效工作。", 422
        )
    kept = []
    for sentence in SENTENCES.findall(text):
        if not any(
            mentions(sentence, action) and not refusal(sentence, action) for action in actions
        ):
            kept.append(sentence)
            continue
        if LEGACY_REFERENCE.search(re.split(r"[，,；;]", sentence)[0]):
            # A leading explicit old-operation reference owns its dependent
            # trailing checks; retain no orphan "verify it" instruction.
            continue
        for action in actions:
            if mentions(sentence, action) and not refusal(sentence, action):
                chunks = CONTRAST.split(sentence)
                if any(
                    mentions(chunk, action)
                    and NEGATIVE.search(chunk)
                    and any(
                        ACTIVE.search(tail) and not mentions(tail, action)
                        for tail in chunks[n + 1 :]
                    )
                    for n, chunk in enumerate(chunks)
                ):
                    raise ReviewError(
                        "PLAN_ACTION_SOURCE_UNCLEAR",
                        "拒用后仍要求执行同一动作，需明确修订有效工作。",
                        422,
                    )
        # Commas/semicolons separate explicit action units. For a clause that
        # mixes actions without a delimiter, ask for revision rather than
        # silently dropping an independent obligation.
        for clause in re.split(r"(?<=[，,；;])|(?=但是|然而|不过|但|却)", sentence):
            active = [action for action in actions if mentions(clause, action)]
            if not active or all(refusal(clause, action) for action in active):
                kept.append(clause)
                continue
            if re.search(r"并且|同时|以及|并(?:保留|实现|添加|修复)|\band\b", clause):
                raise ReviewError(
                    "PLAN_ACTION_SOURCE_UNCLEAR",
                    "历史动作与当前工作不可准确拆分，请按当前依据修订。",
                    422,
                )
    return "".join(kept).strip(" ，,；;")


def reconcile_plan(plan, entries, requirements, evidence):
    """Return a new pre-acceptance candidate; never rewrite accepted history."""
    actions = []
    for entry in entries:
        decision = current_decision(entry["text"], requirements, evidence)
        if decision is False or decision is None and not entry["supported"]:
            actions.append(entry["text"])
    if not actions:
        return plan
    # An explicit reference to a rejected historical operation remains a
    # dependency on it even if its original label/value was omitted. With
    # several possible referents, do not guess which experience was meant.
    referenced = [
        sentence
        for text in strings(plan)
        for sentence in SENTENCES.findall(text)
        if LEGACY_REFERENCE.search(sentence) and not NEGATIVE.search(sentence)
    ]
    if referenced and len(entries) > 1:
        raise ReviewError(
            "PLAN_ACTION_SOURCE_UNCLEAR", "旧建议指代不唯一，需明确当前动作与独立依据。", 422
        )
    actions.extend(referenced)
    for text in strings(plan):
        for sentence in SENTENCES.findall(text):
            if not NEGATIVE.search(sentence) and any(
                value.casefold() in sentence.casefold()
                and not mentions(sentence, action)
                and target(sentence) is None
                for action in actions
                for value in literals(action)[-1:]
            ):
                raise ReviewError(
                    "PLAN_ACTION_SOURCE_UNCLEAR",
                    "同一值的动作目标不明，需明确修改对象与当前依据。",
                    422,
                )
    result = deepcopy(plan)
    touched = False

    def clean(text):
        nonlocal touched
        changed = clean_text(text, actions)
        touched |= changed != text
        return changed

    if any(
        mentions(plan["goal"], action) and not refusal(plan["goal"], action) for action in actions
    ):
        raise ReviewError(
            "PLAN_ACTION_SOURCE_UNCLEAR",
            "候选目标混入无当前依据的历史动作，需按本期需求重建。",
            422,
        )

    def clean_acceptance(values):
        accepted = []
        for value in values:
            criterion, method = clean(value["criterion"]), clean(value["method"])
            if criterion and method:
                accepted.append({**value, "criterion": criterion, "method": method})
        return accepted

    # WorkItems and Acceptance are units. An unsupported title/criterion
    # removes that unit, including its unrelated-looking method/locations.
    work = []
    removed = set()
    for item in result["work_items"]:
        title, purpose = clean(item["title"]), clean(item["purpose"])
        acceptance = clean_acceptance(item["acceptance"])
        if not title or not purpose or not acceptance:
            removed.add(item["id"])
            touched = True
            continue
        item.update(title=title, purpose=purpose, acceptance=acceptance)
        work.append(item)
    if any(removed.intersection(item["depends_on"]) for item in work):
        raise ReviewError(
            "PLAN_ACTION_SOURCE_UNCLEAR", "移除无依据历史任务将破坏依赖，请重建当前任务边界。", 422
        )
    result["work_items"] = work
    result["acceptance"] = clean_acceptance(result["acceptance"])

    def walk(value):
        if isinstance(value, str):
            return clean(value)
        if isinstance(value, list):
            return [changed for child in value if (changed := walk(child)) not in ("", None)]
        if isinstance(value, dict):
            return {key: walk(child) for key, child in value.items()}
        return value

    for key in result:
        if key != "goal":
            result[key] = walk(result[key])
    if not touched:
        return plan
    if not result["recommendation"] or not work or not result["steps"] or not result["acceptance"]:
        raise ReviewError(
            "PLAN_ACTION_SOURCE_UNCLEAR",
            "移除历史建议后无可交付工作，需依据当前需求补充候选。",
            422,
        )
    # Keep the original model response in its existing call record and make
    # the refusal visible without allowing it to remain effective work.
    for action in actions:
        result["limitations"].append(
            "拒用历史建议：" + action + "本期没有有效采用或独立支持，不执行、不作为验收或依据。"
        )
    result["changes"].append("保存前依当前需求、有效答复和原文重建候选，移除无有效依据的历史动作。")
    return result


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from strings(child)
