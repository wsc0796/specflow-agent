"""Lazy fixed-artifact encoder with independent query/document token budgets."""

import hashlib
import json
from pathlib import Path

from specflow.contract_review.common import ReviewError

MODEL_REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
MODEL_HASH = "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f"
TOKENIZER_HASH = "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8"


def _verified(path, expected):
    try:
        with path.open("rb") as source:
            actual = hashlib.file_digest(source, "sha256").hexdigest()
    except OSError as error:
        raise ReviewError(
            "LOCAL_MODEL_UNAVAILABLE", "固定本地模型尚未准备；不会自动下载。", 503
        ) from error
    if actual != expected:
        raise ReviewError(
            "LOCAL_MODEL_INTEGRITY_INVALID", "本地模型/分词器hash与冻结版本不符。", 503
        )
    return path


class LocalTokenBudget:
    """Tokenizer-only, non-truncating view; no ONNX import or inference."""

    max_tokens = 128

    def __init__(self, directory):
        try:
            from tokenizers import Tokenizer
        except ImportError as error:
            raise ReviewError(
                "RETRIEVAL_EXTRA_UNAVAILABLE", "缺少固定分词器依赖；未使用估算预算。", 503
            ) from error
        self.directory = Path(directory).resolve()
        path = _verified(self.directory / "tokenizer.json", TOKENIZER_HASH)
        self._tokenizer = Tokenizer.from_file(str(path))
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()

    def count_tokens(self, text):
        return len(self._tokenizer.encode(text, add_special_tokens=True).ids)

    def encodings(self, texts):
        return self._tokenizer.encode_batch(texts, add_special_tokens=True)


class LocalEncoder:
    dimension = 384
    max_tokens = 128
    max_batch = 8

    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.token_budget = LocalTokenBudget(directory)
        self._loaded = False
        self.identity = {
            "repository": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
            "revision": MODEL_REVISION,
            "sha256": MODEL_HASH,
            "tokenizer_hash": TOKENIZER_HASH,
            "pooling": "attention_mask_mean",
            "normalization": "L2",
            "dimension": 384,
            "max_tokens": 128,
            "document_overflow": "reject",
            "query_overflow": "truncate",
            "provider": "CPUExecutionProvider",
        }

    @property
    def np(self):
        self._load_backend()
        return self._np

    def _load_backend(self):
        if self._loaded:
            return
        try:
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as error:
            raise ReviewError(
                "RETRIEVAL_EXTRA_UNAVAILABLE", "需显式安装retrieval extra；未使用假向量。", 503
            ) from error
        model = _verified(self.directory / "onnx/model_quint8_avx2.onnx", MODEL_HASH)
        pooling = json.loads((self.directory / "1_Pooling/config.json").read_text())
        if pooling["word_embedding_dimension"] != 384 or not pooling["pooling_mode_mean_tokens"]:
            raise ReviewError("LOCAL_MODEL_INTEGRITY_INVALID", "池化配置不符。", 503)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.inputs = {item.name: item.type for item in self.session.get_inputs()}
        self.outputs = [
            {"name": item.name, "type": item.type, "shape": item.shape}
            for item in self.session.get_outputs()
        ]
        if not set(self.inputs) <= {"input_ids", "attention_mask", "token_type_ids"} or not {
            "input_ids",
            "attention_mask",
        } <= set(self.inputs):
            raise ReviewError("LOCAL_MODEL_SIGNATURE_INVALID", "模型输入端口不受支持。", 503)
        if any(value != "tensor(int64)" for value in self.inputs.values()):
            raise ReviewError("LOCAL_MODEL_SIGNATURE_INVALID", "模型输入类型不是int64。", 503)
        # This is a separate view; query truncation never mutates the counter.
        self.tokenizer = Tokenizer.from_file(str(self.directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=self.max_tokens)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        self._np, self._loaded = np, True

    def encode(self, texts):
        """Preserve the existing public query truncation behavior."""
        return self._encode(texts, documents=False)

    def encode_documents(self, texts):
        """Fail before inference if any document exceeds the full token budget."""
        return self._encode(texts, documents=True)

    def _encode(self, texts, *, documents):
        if len(texts) > 10000 or any(
            not isinstance(text, str) or not text.strip() for text in texts
        ):
            raise ReviewError("EMBEDDING_INPUT_INVALID", "编码输入为空或数量超限。", 422)
        if documents and any(
            self.token_budget.count_tokens(text) > self.max_tokens for text in texts
        ):
            raise ReviewError(
                "EMBEDDING_DOCUMENT_TOO_LONG",
                "文档块超过128 token（含特殊标记）；未截断编码。",
                422,
            )
        if not texts:
            return []
        self._load_backend()
        np, result = self._np, []
        for offset in range(0, len(texts), self.max_batch):
            batch = texts[offset : offset + self.max_batch]
            if documents:
                encoded = self.token_budget.encodings(batch)
                width = max(len(item.ids) for item in encoded)
                arrays = {
                    "input_ids": np.asarray(
                        [
                            item.ids
                            + [self.tokenizer.token_to_id("<pad>")] * (width - len(item.ids))
                            for item in encoded
                        ],
                        dtype=np.int64,
                    ),
                    "attention_mask": np.asarray(
                        [item.attention_mask + [0] * (width - len(item.ids)) for item in encoded],
                        dtype=np.int64,
                    ),
                    "token_type_ids": np.asarray(
                        [item.type_ids + [0] * (width - len(item.ids)) for item in encoded],
                        dtype=np.int64,
                    ),
                }
            else:
                encoded = self.tokenizer.encode_batch(batch)
                arrays = {
                    "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
                    "attention_mask": np.asarray(
                        [item.attention_mask for item in encoded], dtype=np.int64
                    ),
                    "token_type_ids": np.asarray(
                        [item.type_ids for item in encoded], dtype=np.int64
                    ),
                }
            outputs = self.session.run(None, {key: arrays[key] for key in self.inputs})
            tokens = next(
                (item for item in outputs if item.ndim == 3 and item.shape[-1] == 384), None
            )
            if tokens is None:
                raise ReviewError("LOCAL_MODEL_SIGNATURE_INVALID", "缺少384维token输出。", 503)
            mask = arrays["attention_mask"][:, :, None].astype(np.float32)
            pooled = (tokens.astype(np.float32) * mask).sum(1) / np.maximum(mask.sum(1), 1e-9)
            pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            if not np.isfinite(pooled).all():
                raise ReviewError("EMBEDDING_OUTPUT_INVALID", "模型输出包含非有限值。", 503)
            result.extend(pooled.astype(np.float32).tolist())
        return result
