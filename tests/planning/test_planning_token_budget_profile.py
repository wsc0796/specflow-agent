"""Real fixed generation tokenizer, required-set blocking and legacy identity."""

import os
from copy import deepcopy
from pathlib import Path

import pytest
from test_s1 import fixed_git as fixed_git
from test_s2 import Adapter, wait
from test_s2 import app_client as app_client
from test_s3 import s3_create

from specflow.contract_review.common import ReviewError, digest
from specflow.planning.governance_protocol import GOVERNANCE_VERSION
from specflow.planning.protocol import registered_profile
from specflow.planning.selection import projection_fits, projection_pressure, select_context
from specflow.planning.token_budget import (
    MODEL,
    ChatCounter,
    counter_for,
    projection_tokens,
    require_final_payload,
)


@pytest.fixture
def token_profile():
    directory = os.environ.get("SPECFLOW_TOKENIZER_DIR")
    if not directory:
        pytest.skip("Real tokenizer integration requires an explicitly configured frozen artifact")
    return registered_profile(
        {
            "profile_id": "token-test",
            "engine_version": "planning-engine.s3",
            "governance_version": GOVERNANCE_VERSION,
            "model": MODEL,
            "max_output_tokens": 1024,
            "token_budget": {"artifact_directory": directory},
        }
    )


def test_historical_default_profile_keeps_exact_shape_and_hash():
    # From 2026-11-25's frozen_config.json, independent of this implementation.
    profile = registered_profile(
        {
            "profile_id": "context-experiment",
            "engine_version": "planning-engine.s3",
            "governance_version": GOVERNANCE_VERSION,
        }
    )
    assert "token_budget" not in profile
    assert digest(profile) == "13141efc1b4a0fb10c4d599aaf14b10c62d3343a7c7fae224700f33a97ea9ffb"


def test_wrong_model_cannot_silently_use_qwen_counting():
    with pytest.raises(ValueError, match="matching offline model"):
        registered_profile(
            {"profile_id": "wrong", "token_budget": {"artifact_directory": "absent"}}
        )


def test_official_template_matches_manual_chatml_once(token_profile):
    counter = counter_for(token_profile)
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "你好"}]
    rendered = (
        "<|im_start|>system\nS<|im_end|>\n<|im_start|>user\n你好<|im_end|>\n<|im_start|>assistant\n"
    )
    assert counter.render(messages) == rendered
    assert counter.messages(messages) == len(
        counter.tokenizer.encode(rendered, add_special_tokens=False).ids
    )
    assert counter.messages(messages) > sum(counter.content(item["content"]) for item in messages)
    assert counter.tokenizer.truncation is None and counter.tokenizer.padding is None
    assert counter.tokenizer.token_to_id("<|im_start|>") == 151644
    assert counter.tokenizer.token_to_id("<|im_end|>") == 151645


def test_selection_and_trigger_share_counter_keep_required_originals(token_profile):
    token_profile["token_budget"]["context_window_tokens"] = 12288
    frozen = {"execution_profile": token_profile}
    data = {
        "input_id": "input",
        "request": "保留必要原文与义务。",
        "rules_version": "rules:0",
        "conclusions": [{"evidence_refs": ["needed"]}],
        "observations": [
            {
                "call_id": "required",
                "result": {"evidence": [{"evidence_id": "needed", "excerpt": "事实"}]},
            },
            {"call_id": "optional", "result": {"data": " xyz" * 18000}},
        ],
    }
    selected = select_context(data, "analysis", frozen)
    assert [item["call_id"] for item in selected["observations"]] == ["required"]
    assert selected["request"] == data["request"] and selected["conclusions"] == data["conclusions"]
    assert projection_fits(selected, "analysis", frozen)
    measured = projection_tokens(data, "analysis", frozen)
    assert projection_pressure(data, "analysis", frozen) == measured / (12288 - 1024)
    bad = deepcopy(data)
    bad["observations"][0]["result"]["evidence"][0]["excerpt"] = " 原文" * 20000
    with pytest.raises(ReviewError) as caught:
        select_context(bad, "analysis", frozen)
    assert caught.value.code == "CONTEXT_REQUIRED_SET_TOO_LARGE"


def test_final_payload_counts_late_content_and_output_reserve(token_profile):
    profile = deepcopy(token_profile)
    profile["token_budget"]["context_window_tokens"] = 1024
    payload = {
        "model": MODEL,
        "max_tokens": 1000,
        "messages": [{"role": "system", "content": "S"}, {"role": "user", "content": "x"}],
    }
    count = require_final_payload(payload, profile)
    assert count == counter_for(profile).payload(payload)
    payload["messages"][1]["content"] += " 晚加原文" * 1000
    with pytest.raises(ReviewError) as caught:
        require_final_payload(payload, profile)
    assert caught.value.code == "CONTEXT_FINAL_REQUEST_TOO_LARGE"


def test_changed_artifact_is_not_a_character_fallback(token_profile, tmp_path):
    original = Path(token_profile["token_budget"]["artifact_directory"])
    (tmp_path / "tokenizer.json").write_bytes((original / "tokenizer.json").read_bytes() + b" ")
    with pytest.raises(ReviewError) as caught:
        ChatCounter(tmp_path)
    assert caught.value.code == "TOKENIZER_IDENTITY_INVALID"


def test_actual_worker_final_check_precedes_reserve_and_model_io(
    app_client, fixed_git, token_profile
):
    # A plain S3 profile has no governance selector. Its final payload still must
    # be checked, without monkeypatching shared lazy-imported selection helpers.
    adapter = Adapter()
    profile = {
        "engine_version": "planning-engine.s3",
        "model": MODEL,
        "max_output_tokens": 64,
        "token_budget": {**token_profile["token_budget"], "context_window_tokens": 1024},
    }
    with app_client(adapter, **profile) as (client, app):
        accepted, _ = s3_create(client, fixed_git)
        final = wait(client, accepted["planning_id"], ("blocked_runtime",))
        assert final["error_code"] == "CONTEXT_FINAL_REQUEST_TOO_LARGE"
        assert not adapter.requests
        with app.state.contract_reviews.store.read() as conn:
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM contract_review_calls").scalar_one() == 0
            )


def test_unknown_legacy_model_stays_on_old_behavior():
    profile = {"model": "unknown-existing-model", "context_characters": 120000}
    original = deepcopy(profile)
    assert require_final_payload({"messages": []}, profile) is None
    assert profile == original
