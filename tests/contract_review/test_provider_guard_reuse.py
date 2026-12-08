"""Each guarded request retains its own wire and ledger context on the reused Client."""

import copy
import json

from test_f01_pilot import adapter_factory as adapter_factory
from test_f01_pilot import approved_execution_time as approved_execution_time

from specflow.contract_review.common import digest


def test_reused_client_still_records_three_distinct_guarded_calls(
    adapter_factory, tmp_path, record_property
):
    adapter, ledger, profile, wire, calls = adapter_factory()
    wires = []
    for index in range(3):
        current = copy.deepcopy(wire)
        current["messages"][0]["content"] = "Distinct controlled guarded input " + str(index)
        wires.append(current)
        result = adapter.complete(current, profile=profile)
        assert result["usage"] == {"input_tokens": 3, "output_tokens": 4}
    assert len(calls) == 3
    events = [
        json.loads(line)
        for line in (tmp_path / "trial-0.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    reserved = [item for item in events if item["event"] == "reserved_before_adapter_http"]
    entered = [item for item in events if item["event"] == "http_transport_entered"]
    accounted = [item for item in events if item["event"] == "usage_accounted"]
    assert len(reserved) == len(entered) == len(accounted) == 3
    ids = {item["trial_call_id"] for item in reserved}
    assert len(ids) == 3 and {item["trial_call_id"] for item in entered} == ids
    assert {item["wire_hash"] for item in reserved} == {digest(value) for value in wires}
    assert all(item["trial_call_id"] in ids for item in accounted)
    record_property("guard_reserved", len(reserved))
    record_property("guard_http_entered", len(entered))
    record_property("guard_usage_accounted", len(accounted))
    adapter.close()
