"""Retrieval reports never promote unexecuted adoption into zero-violation PASS."""

import copy
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "retrieval_report",
    Path(__file__).resolve().parents[2] / "scripts/planning/evaluate_retrieval.py",
)
reporting = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reporting)


def trajectory(path="docs/guide.md", automatic=False):
    return [
        {
            "request": {"path_prefixes": ["docs"]},
            "response": {
                "evidence": [],
                "automatic_adoption": automatic,
                "candidates": [{"path": path}],
            },
        }
    ]


def test_only_retrieval_observations_have_measured_denominators():
    result = reporting.retrieval_measurements(trajectory())
    assert result["retrieval_contract"] == {
        "status": "measured",
        "requests": 1,
        "scope_filter_violations": 0,
        "automatic_adoption_flag_violations": 0,
    }
    assert result["agent_adoption"]["status"] == "not_run"
    assert result["agent_adoption"]["automatic_adoptions"] is None
    assert result["agent_adoption"]["violations"] is None
    assert reporting.retrieval_measurements([])["retrieval_contract"]["status"] == "not_run"


def test_observed_scope_and_endpoint_contract_violations_are_not_removed():
    value = reporting.retrieval_measurements(trajectory("secret/key.txt", True))
    assert value["retrieval_contract"]["scope_filter_violations"] == 1
    assert value["retrieval_contract"]["automatic_adoption_flag_violations"] == 1
    bad = trajectory()
    bad[0]["response"]["evidence"] = ["forged accepted evidence"]
    with pytest.raises(AssertionError):
        reporting.retrieval_measurements(bad)


def test_legacy_report_reader_preserves_input_and_marks_constants_unmeasured():
    old = {
        "metrics": {"hybrid": {"no_answer": {"automatic_adoptions": 0}}},
        "gates": {
            "automatic_adoption_violations": 0,
            "scope_filter_violations": 0,
            "exact_top1": True,
        },
    }
    original = copy.deepcopy(old)
    read = reporting.read_report(old)
    assert old == original
    assert read["source_schema_version"] == "planning-retrieval-report.v1"
    assert read["metrics"]["hybrid"]["no_answer"]["automatic_adoptions"] is None
    assert read["gates"] == {"exact_top1": True}
    assert read["measurements"]["agent_adoption"]["status"] == "not_run"


def test_new_report_reader_preserves_real_observations_and_rejects_unknown_version():
    new = {
        "schema_version": reporting.REPORT_SCHEMA,
        "measurements": reporting.retrieval_measurements(trajectory()),
    }
    assert reporting.read_report(new)["measurements"] == new["measurements"]
    with pytest.raises(ValueError):
        reporting.read_report({"schema_version": "future"})
