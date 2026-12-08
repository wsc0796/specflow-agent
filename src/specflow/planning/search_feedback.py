"""Bounded factual feedback from accepted observations; no relevance oracle or forced reads."""

import re

from specflow.planning.protocol import Search


def search_progress(observations, arguments_by_call, *, todos=(), unanswered_blockers=()):
    searches, paths, seen, bodies = [], [], set(), {}
    for observation in observations:
        result = observation["result"]
        if result.get("tool") == "search":
            raw = arguments_by_call.get(observation["call_id"])
            if raw is not None:
                arguments = Search.model_validate(raw).model_dump()
                complete = (
                    result.get("coverage_start") == arguments["cursor"]
                    and type(result.get("coverage_end")) is int
                    and type(result.get("total_files")) is int
                    and result["coverage_end"]
                    >= min(arguments["cursor"] + arguments["limit"], result["total_files"])
                    and not result.get("stop_reason")
                    and not result.get("unsearched_file_remainders")
                )
                searches.append(
                    {
                        "arguments": arguments,
                        **{
                            k: result.get(k)
                            for k in (
                                "coverage_start",
                                "coverage_end",
                                "total_files",
                                "next_cursor",
                                "truncated",
                            )
                        },
                        "requested_page_fully_covered": complete,
                    }
                )
        if result.get("tool") in ("read_file", "read_document"):
            for evidence in result.get("evidence", []):
                bodies[evidence["evidence_id"]] = {
                    key: evidence[key]
                    for key in ("evidence_id", "path", "start_line", "end_line")
                    if key in evidence
                }
        candidates = result.get("entries", result.get("items", []))
        if not isinstance(candidates, list):
            candidates = []
        for entry in candidates:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                continue
            path = entry["path"]
            if path in seen or entry.get("status") in ("oversized", "binary", "unreadable"):
                continue
            seen.add(path)
            paths.append({"path": path, "read_tools": entry.get("read_tools", ["read_file"])})
        for path in result.get("path_matches", []):
            if isinstance(path, str) and path not in seen:
                seen.add(path)
                paths.append({"path": path, "read_tools": ["read_file"]})
    todos, unanswered_blockers = list(todos), list(unanswered_blockers)
    todo_fields = ("id", "objective", "finish_condition", "status", "depends_on", "question_ids")
    blocker_fields = ("id", "prompt", "consequences", "options", "blocking", "revision")

    def bounded_items(items, fields):
        projected, clipped = [], len(items) > 12
        for item in items[:12]:
            value = {}
            for key in fields:
                if key not in item:
                    continue
                raw = item[key]
                if isinstance(raw, str):
                    value[key] = raw[:240]
                    clipped |= len(raw) > 240
                elif isinstance(raw, list):
                    value[key] = [
                        entry[:120] if isinstance(entry, str) else entry for entry in raw[:12]
                    ]
                    clipped |= len(raw) > 12 or any(
                        isinstance(entry, str) and len(entry) > 120 for entry in raw
                    )
                else:
                    value[key] = raw
            projected.append(value)
        return projected, clipped

    todo_projection, todos_clipped = bounded_items(todos, todo_fields)
    blocker_projection, blockers_clipped = bounded_items(unanswered_blockers, blocker_fields)
    return {
        "completed_searches": searches[-20:],
        "readable_paths": paths[-20:],
        "body_evidence_count": len(bodies),
        "body_evidence": list(bodies.values())[-12:],
        "current_todos": todo_projection,
        "unanswered_blockers": blocker_projection,
        "gaps": {
            "accepted_body_missing": not bodies,
            "candidates_without_body": bool(paths) and not bodies,
            "pending_todo_ids": [todo["id"] for todo in todos if todo["status"] == "pending"][:12],
            "unanswered_blocking_question_ids": [q["id"] for q in unanswered_blockers][:12],
            "body_relevance_and_goal_coverage": "not_determined",
            "business_completion": "not_determined",
        },
        "truncation": {
            "completed_searches": len(searches) > 20,
            "readable_paths": len(paths) > 20,
            "body_evidence": len(bodies) > 12,
            "current_todos": todos_clipped,
            "unanswered_blockers": blockers_clipped,
        },
        "candidate_relevance": "not_determined",
    }


def repeat_search_feedback(arguments, progress):
    normalized = Search.model_validate(arguments).model_dump()
    for previous in reversed(progress["completed_searches"]):
        if previous["arguments"] == normalized and previous["requested_page_fully_covered"]:
            return {
                "field": "arguments",
                "duplicate_request": normalized,
                "next_cursor": previous["next_cursor"],
                "readable_paths": progress["readable_paths"],
                "guidance": (
                    "该精确搜索页已覆盖；按真实next_cursor翻页、改变查询范围，或读取已列出的相关精确路径。"
                    "候选相关性未判定，不要求读取无关文件。"
                ),
            }
    return None


def schema_feedback(error):
    issues = []
    if hasattr(error, "errors"):
        for issue in error.errors(include_input=False, include_context=False, include_url=False)[
            :8
        ]:
            loc = [
                part
                if type(part) is int
                or isinstance(part, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", part)
                else "[field]"
                for part in issue.get("loc", ())[:8]
            ]
            kind = issue.get("type", "schema_invalid")
            if not isinstance(kind, str) or not re.fullmatch(r"[a-z_]{1,64}", kind):
                kind = "schema_invalid"
            issues.append({"loc": loc, "type": kind})
    return {
        "code": "ACTION_SCHEMA_INVALID",
        "issues": issues or [{"loc": [], "type": "json_invalid"}],
        "guidance": (
            "按issues中的字段位置和类型修正结构，保留其余合法内容并遵守response_schema；"
            "直接返回单个行动或复核JSON对象，不添加type、格式包装或系统/环境标签。"
        ),
    }
