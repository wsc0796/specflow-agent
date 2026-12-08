"""Actual fixed tokenizer checks, isolated from the product/test snapshot."""

import os
from pathlib import Path

import pytest

import specflow.planning.embeddings as module
from specflow.planning import chunking


@pytest.fixture
def model_dir():
    pytest.importorskip("tokenizers")
    path = Path(
        os.environ.get(
            "SPECFLOW_TEST_EMBEDDING_DIRECTORY",
            "C:/Users/50469/Documents/Codex/2026-11-08/"
            "specflow-s3-implementation/models/minilm-e8f8c211",
        )
    )
    if not path.is_dir():
        pytest.skip(
            "Fixed local tokenizer unavailable; fake counters do not prove real token budgets"
        )
    return path


def test_counter_includes_specials_without_padding_or_truncation(model_dir):
    counter = module.LocalTokenBudget(model_dir)
    assert counter.count_tokens("") == 2
    assert counter.count_tokens("中文条件" * 200) > 128
    short, long = counter.encodings(["text", "permission policy " * 200])
    assert len(short.ids) < 128 < len(long.ids)
    assert sum(short.special_tokens_mask) == 2
    assert not any(value == 0 for value in short.attention_mask)


def test_preview_and_oversized_documents_do_not_load_backend(model_dir, monkeypatch):
    encoder = module.LocalEncoder(model_dir)

    def forbidden():
        raise AssertionError("Preview/rejected documents must not load ONNX")

    monkeypatch.setattr(encoder, "_load_backend", forbidden)
    assert encoder.token_budget.count_tokens("中文条件" * 200) > 128
    assert not encoder._loaded
    with pytest.raises(module.ReviewError) as error:
        encoder.encode_documents(["中文条件" * 200])
    assert error.value.code == "EMBEDDING_DOCUMENT_TOO_LONG"


def test_counter_is_independent_from_truncating_query_view(model_dir):
    from tokenizers import Tokenizer

    encoder = module.LocalEncoder(model_dir)
    query_view = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    query_view.enable_truncation(max_length=128)
    text = "permission policy " * 200
    before = encoder.token_budget.count_tokens(text)
    assert len(query_view.encode(text).ids) == 128 < before
    assert encoder.token_budget.count_tokens(text) == before


def test_fixed_tokenizer_chunks_retain_text_and_full_budget(model_dir):
    counter = module.LocalTokenBudget(model_dir)
    text = "def policy(value):\r\n" + "    # permission 中文条件\r\n" * 100 + "    return value"
    chunks = list(chunking.iter_chunks(text, "policy.py", counter))
    assert "".join(chunk.text for chunk in chunks) == text
    assert all(counter.count_tokens(chunk.text) <= 128 for chunk in chunks)


def test_real_local_encoder_keeps_query_truncation_and_encodes_full_documents(model_dir):
    pytest.importorskip("onnxruntime")
    encoder = module.LocalEncoder(model_dir)
    text = "permission policy " * 200
    vectors = encoder.encode([text])
    assert len(encoder.tokenizer.encode(text).ids) == 128
    assert encoder.token_budget.count_tokens(text) > 128
    assert len(vectors) == 1 and len(vectors[0]) == 384
    documents = ["权限条件。", "Permission policy."]
    encoded = encoder.np.asarray(encoder.encode_documents(documents))
    query = encoder.np.asarray(encoder.encode(documents))
    assert encoded.shape == (2, 384)
    assert encoder.np.isfinite(encoded).all()
    assert encoder.np.allclose(encoded, query, atol=1e-6)
    assert encoder.token_budget.count_tokens(text) > 128
