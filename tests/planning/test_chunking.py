"""Isolated pre-handoff checks; fake budgets prove contracts, not tokenization."""

import pytest

import specflow.planning.chunking as module
from specflow.planning.chunking import ChunkingError, iter_chunks


class CharacterBudget:
    max_tokens = 128

    def count_tokens(self, text):
        return len(text) + 2


def verify(text, path="sample.txt", budget=None):
    budget = budget or CharacterBudget()
    chunks = list(iter_chunks(text, path, budget))
    covered = [False] * len(text)
    previous = 0
    for chunk in chunks:
        assert previous <= chunk.start_offset < chunk.end_offset <= len(text)
        assert chunk.text == text[chunk.start_offset : chunk.end_offset]
        assert chunk.token_count == budget.count_tokens(chunk.text) <= budget.max_tokens
        previous = chunk.end_offset
        for offset in range(chunk.start_offset, chunk.end_offset):
            assert not covered[offset]
            covered[offset] = True
        starts, cursor = [0], 0
        for line in text.splitlines(keepends=True):
            cursor += len(line)
            starts.append(cursor)
        assert chunk.start_line == sum(value <= chunk.start_offset for value in starts)
        assert chunk.end_line == sum(value < chunk.end_offset for value in starts)
    assert all(seen or character.isspace() for seen, character in zip(covered, text, strict=True))
    assert chunks == list(iter_chunks(text, path, budget))
    return chunks


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("sample.txt", "x" * 10001),
        ("sample.txt", ("hello 中文条件。\r\n" * 100) + "没有尾换行"),
        ("bad.py", "def broken(:\n" + "    # 中文\n" * 80),
        ("program.ts", "if (allowed) {\n" + "applyPolicy();\n" * 100 + "}"),
        ("guide.md", "# 标题\n\n规则。\n\n```python\n" + "a=1\n" * 100 + "```\n"),
        ("cr.txt", "one\rtwo\rthree"),
        ("lines.txt", "a\u2028b\u2029c\n" * 40),
        ("no-final-newline.py", "def fn():\n    return '中文条件'"),
    ],
)
def test_original_coverage_offsets_budget_and_determinism(path, text):
    verify(text, path)


def test_adjacent_functions_and_decorators_have_separate_outer_regions():
    text = "@decorate\ndef first():\n    return '中文'\n\ndef second():\n    return 2\n"
    chunks = verify(text, "module.py")
    assert len(chunks) == 2
    assert chunks[0].text.startswith("@decorate")
    assert chunks[1].text.startswith("def second")


def test_large_function_prefers_statement_boundaries_before_splitting_lines():
    text = "def evaluate(value):\n" + "    value += 1\n" * 40 + "    return value\n"
    chunks = verify(text, "module.py")
    assert len(chunks) > 1
    assert all(chunk.start_offset == 0 or text[chunk.start_offset - 1] == "\n" for chunk in chunks)


def test_markdown_headers_in_fences_are_not_outer_sections():
    text = "# Intro\n\n```python\n# not a header\n```\n\n# Actual\nLast paragraph."
    chunks = verify(text, "guide.md")
    assert len(chunks) == 2
    assert "# not a header" in chunks[0].text
    assert chunks[1].text.startswith("# Actual")


@pytest.mark.parametrize("text", ["", " \t\n\r\n", "\u3000"])
def test_pure_whitespace_is_explicitly_ignored(text):
    assert list(iter_chunks(text, "empty.txt", CharacterBudget())) == []


def test_unit_limit_stops_during_generation():
    budget = CharacterBudget()
    budget.max_tokens = 4
    stream = iter_chunks("abcdef" * 100, "line.txt", budget, max_units=2)
    next(stream)
    next(stream)
    with pytest.raises(ChunkingError, match="chunk_unit_limit_exceeded"):
        next(stream)


def test_deadline_is_checked_during_tokenization():
    ticks = [0]

    class SlowBudget(CharacterBudget):
        def count_tokens(self, text):
            ticks[0] += 1
            return super().count_tokens(text)

    with pytest.raises(ChunkingError, match="chunk_deadline_exceeded"):
        list(iter_chunks("text", "a.txt", SlowBudget(), deadline=1, clock=lambda: ticks[0]))


def test_unrepresentable_character_and_invalid_counts_fail_explicitly():
    budget = CharacterBudget()
    budget.max_tokens = 2
    with pytest.raises(ChunkingError, match="chunk_character_exceeds_budget"):
        list(iter_chunks("a", "a.txt", budget))

    class InvalidBudget(CharacterBudget):
        def count_tokens(self, text):
            return -1

    with pytest.raises(ChunkingError, match="chunk_token_count_invalid"):
        list(iter_chunks("a", "a.txt", InvalidBudget()))


def test_large_single_line_never_probes_unbounded_text():
    sizes = []

    class RecordingBudget(CharacterBudget):
        def count_tokens(self, text):
            sizes.append(len(text))
            return super().count_tokens(text)

    verify("x" * 20000, budget=RecordingBudget())
    assert max(sizes) <= module.MAX_PROBE_CHARACTERS
