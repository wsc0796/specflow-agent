"""Explicit, credential-free preparation of eight fixed public embedding artifacts."""

import argparse
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path

REPOSITORY = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
FILES = {
    "onnx/model_quint8_avx2.onnx": (
        118453870,
        "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f",
    ),
    "tokenizer.json": (9081518, "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8"),
    "config.json": (645, None),
    "tokenizer_config.json": (526, None),
    "special_tokens_map.json": (239, None),
    "modules.json": (229, None),
    "1_Pooling/config.json": (190, None),
    "sentence_bert_config.json": (53, None),
}


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    started, records = time.perf_counter(), []
    for name, (expected_size, expected_hash) in FILES.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        cached = (
            target.exists()
            and target.stat().st_size == expected_size
            and (expected_hash is None or sha(target) == expected_hash)
        )
        url = f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{name}"
        if not cached:
            temporary = target.with_name(target.name + ".partial")
            size = 0
            with opener.open(url, timeout=60) as response, temporary.open("wb") as destination:
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > expected_size:
                        raise RuntimeError("Public artifact exceeded pinned size: " + name)
                    destination.write(chunk)
            if size != expected_size or expected_hash and sha(temporary) != expected_hash:
                raise RuntimeError("Public artifact failed pinned verification: " + name)
            os.replace(temporary, target)
        records.append(
            {
                "file": name,
                "source_url": url,
                "bytes": target.stat().st_size,
                "sha256": sha(target),
                "reused": cached,
            }
        )
        print(json.dumps(records[-1]), flush=True)
    manifest = {
        "repository": REPOSITORY,
        "revision": REVISION,
        "license": "Apache-2.0",
        "model_card": f"https://huggingface.co/{REPOSITORY}/blob/{REVISION}/README.md",
        "files": records,
        "total_bytes": sum(item["bytes"] for item in records),
        "elapsed_seconds": time.perf_counter() - started,
        "remote_code_executed": False,
    }
    (output / "PREPARATION.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "prepared": True,
                "total_bytes": manifest["total_bytes"],
                "elapsed_seconds": manifest["elapsed_seconds"],
            }
        )
    )


if __name__ == "__main__":
    main()
