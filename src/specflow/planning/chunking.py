"""Deterministic original-text chunks bounded by an explicit token counter.

Offsets are half-open Python string indexes (Unicode code points), not bytes or
token offsets. Line ranges use str.splitlines(keepends=True), including CRLF.
Semantic boundaries are preferences, never a promise of complete syntax units.
"""

import ast
import bisect
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Protocol

CHUNKING_VERSION = "planning-chunks.v2"
MAX_TOKENS = 128
MAX_PROBE_CHARACTERS = 4096


class TokenBudget(Protocol):
    max_tokens: int

    def count_tokens(self, text: str) -> int:
        """Count without truncation/padding, including all special tokens."""
        ...


class ChunkingError(ValueError):
    """A limit failure must not be reported as complete source coverage."""


@dataclass(frozen=True)
class Chunk:
    text: str
    start_line: int
    end_line: int
    start_offset: int
    end_offset: int
    token_count: int


def _boundaries(text, path, starts, check):
    """Return outer semantic regions and progressively weaker split points."""
    outer, statements, paragraphs = {0, len(text)}, set(), set()
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in {".py", ".pyi"}:
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            tree = None
        check()
        if tree is not None:
            # Python's parser recognizes CR/LF, while source line metadata also
            # recognizes the other separators supported by str.splitlines.
            syntax_starts = [0, *[match.end() for match in re.finditer(r"\r\n|\r|\n", text)]]
            for node in tree.body:
                check()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    line = min([node.lineno, *[item.lineno for item in node.decorator_list]])
                    outer.add(syntax_starts[line - 1])
            for node in ast.walk(tree):
                check()
                if isinstance(node, ast.stmt):
                    # ast columns are UTF-8 byte offsets; use line starts only.
                    statements.add(syntax_starts[node.lineno - 1])
                    if node.end_lineno < len(syntax_starts):
                        statements.add(syntax_starts[node.end_lineno])
    elif suffix in {".md", ".markdown", ".mdown"}:
        fence = None
        for number, line in enumerate(text.splitlines(keepends=True)):
            check()
            marker = re.match(r" {0,3}(`{3,}|~{3,})", line)
            if fence:
                if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                    paragraphs.add(starts[number + 1])
                    fence = None
            elif marker:
                paragraphs.add(starts[number])
                fence = marker[1]
            elif re.match(r" {0,3}#{1,6}(?:\s|$)", line):
                outer.add(starts[number])
            elif not line.strip():
                paragraphs.add(starts[number + 1])
    return sorted(outer), [sorted(statements), sorted(paragraphs), starts]


def iter_chunks(
    text: str,
    path: str,
    budget: TokenBudget,
    *,
    max_units: int = 10000,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Chunk]:
    """Yield non-overlapping chunks; raise explicitly when a bound is reached.

    Callers that persist a complete index must commit only after this iterator
    finishes. A prefix yielded before a limit error is incomplete. No ONNX or
    database dependency is used. A single tokenizer call probes <=4096 chars.
    """
    if not isinstance(text, str) or not isinstance(path, str):
        raise ChunkingError("chunk_input_invalid")
    if not 0 < budget.max_tokens <= MAX_TOKENS or max_units < 0:
        raise ChunkingError("chunk_budget_invalid")
    emitted = 0

    def check():
        if deadline is not None and clock() >= deadline:
            raise ChunkingError("chunk_deadline_exceeded")

    check()
    if not text.strip():
        return
    starts, cursor = [0], 0
    for line in text.splitlines(keepends=True):
        check()
        cursor += len(line)
        starts.append(cursor)
    outer, tiers = _boundaries(text, path, starts, check)

    def count(start, end):
        check()
        if end - start > MAX_PROBE_CHARACTERS:
            return None
        result = budget.count_tokens(text[start:end])
        check()
        if not isinstance(result, int) or result < 0:
            raise ChunkingError("chunk_token_count_invalid")
        return result

    def split(start, end, tier=0):
        check()
        size = count(start, end)
        if size is not None and size <= budget.max_tokens:
            yield start, end, size
            return
        for level in range(tier, len(tiers)):
            boundaries = tiers[level]
            left, right = (
                bisect.bisect_right(boundaries, start),
                bisect.bisect_left(boundaries, end),
            )
            if left == right:
                continue
            pending, last, last_size = start, start, None
            for boundary in [*boundaries[left:right], end]:
                check()
                candidate_size = count(pending, boundary)
                if candidate_size is not None and candidate_size <= budget.max_tokens:
                    last, last_size = boundary, candidate_size
                    continue
                if pending < last:
                    yield pending, last, last_size
                yield from split(last, boundary, level + 1)
                pending, last, last_size = boundary, boundary, None
            if pending < last:
                yield pending, last, last_size
            return
        # Halving needs no assumption that token count is monotonic in prefix
        # length. Every resulting original slice is checked independently.
        if end - start <= 1:
            raise ChunkingError("chunk_character_exceeds_budget")
        middle = (start + end) // 2
        # Keep CRLF intact unless one indivisible pair cannot fit the budget.
        if text[middle - 1 : middle + 1] == "\r\n" and middle + 1 < end:
            middle += 1
        yield from split(start, middle, len(tiers))
        yield from split(middle, end, len(tiers))

    for left, right in zip(outer, outer[1:]):
        for start, end, size in split(left, right):
            check()
            if not text[start:end].strip():
                continue
            if emitted >= max_units:
                raise ChunkingError("chunk_unit_limit_exceeded")
            emitted += 1
            yield Chunk(
                text=text[start:end],
                start_line=bisect.bisect_right(starts, start),
                end_line=bisect.bisect_right(starts, end - 1),
                start_offset=start,
                end_offset=end,
                token_count=size,
            )
