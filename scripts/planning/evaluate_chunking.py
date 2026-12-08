"""Frozen boundary cases: real token coverage and isolated dense ranking.

This is not the product API Dev evaluation and must not be reported as such.
The legacy chunker exists only here to compare the actual former policy.
"""

import argparse
import bisect
import hashlib
import inspect
import json
import time
from pathlib import Path

from specflow.contract_review.common import canonical
from specflow.planning import chunking, embeddings
from specflow.planning.retrieval import rank

FROZEN_HASH = "9c9235bcdd59c5753baf77ccdbb774e6b03547f03ec89972ea3fc74cb9400493"
CANDIDATE_TEXT_TOKEN_BUDGET = 512


def legacy_chunks(path, text):
    lines, body, start = text.splitlines(keepends=True), [], 0
    for line in lines:
        if body and (sum(map(len, body)) + len(line) > 900 or len(body) >= 24):
            value = "".join(body)
            if value.strip():
                yield {
                    "path": path,
                    "text": value,
                    "start_offset": start,
                    "end_offset": start + len(value),
                }
            start += len(value)
            body = []
        body.append(line)
    value = "".join(body)
    if value.strip():
        yield {
            "path": path,
            "text": value,
            "start_offset": start,
            "end_offset": start + len(value),
        }


def coverage_stats(files, units, counter):
    counts = [counter.count_tokens(unit["text"]) for unit in units]
    total, kept, omitted, overlap = 0, 0, 0, 0
    for item in files:
        marks = [0] * len(item["text"])
        for unit in units:
            if unit["path"] != item["path"]:
                continue
            assert item["text"][unit["start_offset"] : unit["end_offset"]] == unit["text"]
            for position in range(unit["start_offset"], unit["end_offset"]):
                marks[position] += 1
        omitted += sum(
            not count and not char.isspace()
            for count, char in zip(marks, item["text"], strict=True)
        )
        overlap += sum(max(0, count - 1) for count in marks)
    for size in counts:
        total += size - 2
        kept += min(size - 2, counter.max_tokens - 2)
    return {
        "units": len(units),
        "over_budget": sum(size > counter.max_tokens for size in counts),
        "over_budget_ratio": sum(size > counter.max_tokens for size in counts)
        / max(1, len(counts)),
        "max_tokens_including_specials": max(counts, default=0),
        "payload_tokens": total,
        "payload_tokens_retained_by_128_limit": kept,
        "payload_token_coverage": kept / max(1, total),
        "uncovered_nonwhitespace_characters": omitted,
        "overlap_characters": overlap,
    }


def contains(units, required):
    for span in required:
        intervals = sorted(
            (unit["start_offset"], unit["end_offset"])
            for unit in units
            if unit["path"] == span["path"]
        )
        cursor = span["start_offset"]
        for start, end in intervals:
            if start <= cursor:
                cursor = max(cursor, end)
        if cursor < span["end_offset"]:
            return False
    return True


def ranked_metrics(ordered, required, counter):
    selected, spent = [], 0
    for unit, _ in ordered:
        size = counter.count_tokens(unit["text"])
        if spent + size > CANDIDATE_TEXT_TOKEN_BUDGET:
            break
        spent += size
        selected.append(unit)
    relevant = []
    for position, (unit, score) in enumerate(ordered, 1):
        if any(
            span["path"] == unit["path"]
            and max(span["start_offset"], unit["start_offset"])
            < min(span["end_offset"], unit["end_offset"])
            for span in required
        ):
            relevant.append(
                {
                    "rank": position,
                    "score": score,
                    **{
                        key: unit[key]
                        for key in (
                            "path",
                            "start_offset",
                            "end_offset",
                            "start_line",
                            "end_line",
                        )
                    },
                    "tokens_including_specials": counter.count_tokens(unit["text"]),
                    "original_text": unit["text"],
                }
            )
    return {
        "top3_source_span_coverage": contains([unit for unit, _ in ordered[:3]], required),
        "top5_source_span_coverage": contains([unit for unit, _ in ordered[:5]], required),
        "fixed_candidate_text_budget": {
            "candidate_text_total_token_budget_including_specials": CANDIDATE_TEXT_TOKEN_BUDGET,
            "policy": (
                "ranked whole-unit prefix; stop before next unit exceeds total 512; no truncation"
            ),
            "formal_original_read_cost": "not_measured; candidate text is not citable evidence",
            "tokens_spent": spent,
            "units_selected": len(selected),
            "unique_sources_selected": len({unit["path"] for unit in selected}),
            "required_source_span_coverage": contains(selected, required),
        },
        "relevant_units": relevant,
        "top3": [
            {key: unit[key] for key in ("path", "start_offset", "end_offset")}
            for unit, _ in ordered[:3]
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = args.fixtures.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == FROZEN_HASH, "Frozen boundary fixtures changed"
    fixture = json.loads(raw)
    encoder = embeddings.LocalEncoder(args.model_dir)
    counter = encoder.token_budget
    units, durations = {}, {}
    for mode in ("legacy", "new"):
        start = time.perf_counter()
        current = []
        for item in fixture["files"]:
            if mode == "legacy":
                current.extend(legacy_chunks(item["path"], item["text"]))
            else:
                current.extend(
                    {"path": item["path"], **vars(chunk)}
                    for chunk in chunking.iter_chunks(item["text"], item["path"], counter)
                )
        units[mode], durations[mode] = current, time.perf_counter() - start
    stats = {
        mode: coverage_stats(fixture["files"], value, counter) for mode, value in units.items()
    }
    stats["new"]["unit_growth_ratio"] = len(units["new"]) / max(1, len(units["legacy"]))
    assert stats["new"]["over_budget"] == 0
    assert stats["new"]["uncovered_nonwhitespace_characters"] == 0
    assert stats["new"]["overlap_characters"] == 0
    file_text = {item["path"]: item["text"] for item in fixture["files"]}
    began = time.perf_counter()
    encoder._load_backend()
    model_load_seconds = time.perf_counter() - began
    vectors, encode_seconds = {}, {}
    for mode, rows in units.items():
        began = time.perf_counter()
        encoded = (encoder.encode if mode == "legacy" else encoder.encode_documents)(
            [unit["text"] for unit in rows]
        )
        encode_seconds[mode] = time.perf_counter() - began
        vectors[mode] = encoder.np.asarray(encoded)
        for unit, vector in zip(rows, encoded, strict=True):
            text = file_text[unit["path"]]
            starts, cursor = [0], 0
            for line in text.splitlines(keepends=True):
                cursor += len(line)
                starts.append(cursor)
            unit.update(
                id=hashlib.sha256(
                    canonical([unit["path"], unit["start_offset"], unit["end_offset"]]).encode()
                ).hexdigest(),
                start_line=bisect.bisect_right(starts, unit["start_offset"]),
                end_line=bisect.bisect_right(starts, unit["end_offset"] - 1),
                vector=vector,
            )
        stats[mode]["synthetic_unit_and_vector_json_bytes"] = sum(
            len(canonical(unit).encode()) for unit in rows
        )
    results = []
    for query in fixture["queries"]:
        required = []
        for item in query["required"]:
            start = file_text[item["path"]].index(item["anchor"])
            required.append(
                {
                    "path": item["path"],
                    "start_offset": start,
                    "end_offset": start + len(item["anchor"]),
                }
            )
        vector = encoder.np.asarray(encoder.encode([query["query"]])[0])
        result = {"id": query["id"], "required_original_spans": required}
        product_results = {}
        for mode in units:
            ranked = sorted(
                range(len(units[mode])),
                key=lambda i: (
                    -float(vectors[mode][i] @ vector),
                    units[mode][i]["path"],
                    units[mode][i]["start_offset"],
                ),
            )
            ordered = [(units[mode][i], float(vectors[mode][i] @ vector)) for i in ranked]
            result[mode] = ranked_metrics(ordered, required, counter)
            mapping = {unit["id"]: unit for unit in units[mode]}
            product_results[mode] = {}
            for ranking in ("keyword", "hybrid"):
                product_order = rank(units[mode], query["query"], ranking, vector.tolist())
                product_results[mode][ranking] = ranked_metrics(
                    [(mapping[key], score) for key, score in product_order],
                    required,
                    counter,
                )
        result["product_rank"] = product_results
        results.append(result)
    report = {
        "schema_version": "planning-chunk-comparison.v2",
        "strategy": chunking.CHUNKING_VERSION,
        "fixture_sha256": FROZEN_HASH,
        "scope": fixture["scope"],
        "tokenizer_hash": embeddings.TOKENIZER_HASH,
        "metrics": stats,
        "chunking_seconds": durations,
        "model_load_seconds": model_load_seconds,
        "encode_seconds": encode_seconds,
        "timing_limit": "one sequential observed pass, legacy first; not a performance benchmark",
        "product_rank_source_sha256": hashlib.sha256(inspect.getsource(rank).encode()).hexdigest(),
        "product_rank_scope": "actual rank() only; fixed BM25/RRF constants; no API/DB execution",
        "boundary_query_results": results,
        "semantic_dev": "not_run",
        "product_integration": "product modules installed; API Dev reported separately",
        "remote_provider_calls": 0,
        "missing_reasons": [],
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "metrics": stats,
                "chunking_seconds": durations,
                "queries": [
                    {
                        "id": row["id"],
                        **{
                            mode: {
                                k: v
                                for k, v in row[mode].items()
                                if k not in ("top3", "relevant_units")
                            }
                            for mode in ("legacy", "new")
                        },
                    }
                    for row in results
                ],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
