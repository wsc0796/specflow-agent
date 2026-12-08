"""Probe the actual product LocalEncoder only after the independent Dev is frozen."""

import argparse
import ctypes
import json
import time
from pathlib import Path

from specflow.planning.embeddings import LocalEncoder


def peak_memory():
    if not hasattr(ctypes, "windll"):
        return None

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("faults", ctypes.c_ulong),
            *[
                (key, ctypes.c_size_t)
                for key in ("peak", "working", "p1", "p2", "q1", "q2", "page", "peak_page")
            ],
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    process = ctypes.windll.kernel32.GetCurrentProcess()
    if ctypes.windll.psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
        return counters.peak
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    began = time.perf_counter()
    encoder = LocalEncoder(args.model_dir)
    loaded = time.perf_counter()
    texts = [
        "Durable checkpoints allow interrupted workflows to continue.",
        "持久检查点使中断的工作流程能够继续。",
        "Exact identifiers remain searchable.",
    ]
    batch = encoder.np.asarray(encoder.encode(texts))
    single = encoder.np.asarray([encoder.encode([text])[0] for text in texts])
    consistency = (batch * single).sum(axis=1).tolist()
    assert batch.shape == (3, 384) and encoder.np.isfinite(batch).all()
    assert min(consistency) >= 0.99, consistency
    result = {
        "identity": encoder.identity,
        "inputs": encoder.inputs,
        "outputs": encoder.outputs,
        "shape": list(batch.shape),
        "finite": True,
        "norms": encoder.np.linalg.norm(batch, axis=1).tolist(),
        "batch_single_cosines": consistency,
        "load_seconds": loaded - began,
        "total_seconds": time.perf_counter() - began,
        "peak_working_set_bytes": peak_memory(),
        "remote_provider_calls": 0,
        "semantic_dev_run": False,
    }
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
