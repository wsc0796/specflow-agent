"""Pure local Qwen ChatML counting; no service/worker objects or model inference.

Artifacts and template are the official ea3f2471 snapshot. Tokenizers encodes the
rendered template once with add_special_tokens=False, avoiding double wrapping.
Only the current offline text-message wire contract is supported.
"""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from jinja2.sandbox import ImmutableSandboxedEnvironment

from specflow.contract_review.common import ReviewError, canonical

MODEL = "Qwen/Qwen2.5-Coder-0.5B-Instruct"
REVISION = "ea3f2471cf1b1f0db85067f1ef93848e38e88c25"
TOKENIZER_SHA = "c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539"
CONFIG_SHA = "959e7f1d9a1b7641a6d6ce05ca97b75c7894fcb66cbe5a040406458fb1128ee4"
MODEL_CONFIG_SHA = "b1e58593cd31852f7da5c2fc31ddf6135b9c066c0fd9177a4bbe95717083adff"
TEMPLATE_SHA = "cd8e9439f0570856fd70470bf8889ebd8b5d1107207f67a5efb46e342330527f"
WINDOW = 32768


class ChatCounter:
    def __init__(self, directory):
        try:
            import tokenizers
        except ImportError as error:
            raise ReviewError(
                "TOKENIZER_UNAVAILABLE", "本地固定分词器不可用；未回退字符估算。"
            ) from error
        if tokenizers.__version__ != "0.22.2":
            raise ReviewError("TOKENIZER_VERSION_INVALID", "分词器版本与冻结声明不符。")
        directory = Path(directory)
        artifacts = {}
        for name, expected in (
            ("tokenizer.json", TOKENIZER_SHA),
            ("tokenizer_config.json", CONFIG_SHA),
            ("config.json", MODEL_CONFIG_SHA),
        ):
            try:
                raw = (directory / name).read_bytes()
            except OSError as error:
                raise ReviewError(
                    "TOKENIZER_UNAVAILABLE", "本地固定工件缺失；不会自动下载。"
                ) from error
            if hashlib.sha256(raw).hexdigest() != expected:
                raise ReviewError("TOKENIZER_IDENTITY_INVALID", "固定模型分词器工件hash不符。")
            artifacts[name] = raw
        config = json.loads(artifacts["tokenizer_config.json"])
        template = config["chat_template"]
        if hashlib.sha256(template.encode()).hexdigest() != TEMPLATE_SHA:
            raise ReviewError("TOKENIZER_IDENTITY_INVALID", "chat template与冻结模型不符。")
        self.tokenizer = tokenizers.Tokenizer.from_str(artifacts["tokenizer.json"].decode())
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.template = ImmutableSandboxedEnvironment(
            trim_blocks=True, lstrip_blocks=True
        ).from_string(template)

    def content(self, value):
        return len(self.tokenizer.encode(value, add_special_tokens=False).ids)

    def render(self, messages):
        if (
            not messages
            or messages[0].get("role") != "system"
            or any(
                set(item) != {"role", "content"}
                or item["role"] not in {"system", "user", "assistant"}
                or not isinstance(item["content"], str)
                for item in messages
            )
        ):
            raise ReviewError("TOKEN_WIRE_UNSUPPORTED", "仅支持显式system开头的纯文本消息。")
        return self.template.render(messages=messages, tools=None, add_generation_prompt=True)

    def messages(self, messages):
        return self.content(self.render(messages))

    def payload(self, payload):
        if payload.get("model") != MODEL or set(payload) - {
            "model",
            "temperature",
            "max_tokens",
            "response_format",
            "messages",
        }:
            raise ReviewError("TOKEN_WIRE_UNSUPPORTED", "最终请求与显式本地模型封装不符。")
        return self.messages(payload["messages"])


@lru_cache(maxsize=8)
def local_counter(directory):
    # Cached objects contain verified immutable artifact bytes, never a model/service.
    return ChatCounter(directory)


def counter_for(profile):
    settings = profile["token_budget"]
    if profile["model"] != settings["model_id"] or settings["model_id"] != MODEL:
        raise ReviewError("TOKEN_MODEL_MISMATCH", "声明模型与固定分词器不一致。")
    if settings["revision"] != REVISION or profile["execution_mode"] != "test":
        raise ReviewError("TOKEN_MODEL_MISMATCH", "本地计数版本仅适用于显式离线profile。")
    return local_counter(settings["artifact_directory"])


def input_capacity(profile):
    return profile["token_budget"]["context_window_tokens"] - profile["max_output_tokens"]


def projection_tokens(data, role, frozen):
    # Lazy grammar import keeps this module independent of protocol construction.
    from specflow.planning.model_protocol import model_protocol

    profile = frozen["execution_profile"]
    data = {**data, "model_protocol": model_protocol(data, role, frozen=frozen)}
    return counter_for(profile).messages(
        [
            {"role": "system", "content": profile[role + "_prompt"]},
            {"role": "user", "content": canonical(data)},
        ]
    )


def require_final_payload(payload, profile):
    """Run after runtime assets, model grammar and adapter preparation; before reserve/I/O."""
    if not profile.get("token_budget"):
        return None
    count = counter_for(profile).payload(payload)
    messages = payload["messages"]
    characters = sum(len(item["content"]) for item in messages)
    wire_bytes = len(canonical(payload).encode("utf-8"))
    if (
        count + payload["max_tokens"] > profile["token_budget"]["context_window_tokens"]
        or characters > profile["context_characters"]
        or wire_bytes > 4 * profile["context_characters"] + 4096
    ):
        raise ReviewError(
            "CONTEXT_FINAL_REQUEST_TOO_LARGE", "最终完整请求及输出预留超出冻结预算。", 503
        )
    return count
