"""Host-registered input assets; HTTP/model bodies cannot set runtime bindings."""

import re
from copy import deepcopy

from specflow.contract_review.common import ReviewError, canonical, digest

ASSET_FIELDS = {"asset_id", "kind", "version_id", "text", "config", "content_hash"}
BINDING_FIELDS = {
    "run_id",
    "reset_identity",
    "case_id",
    "arm",
    "dataset_fingerprint",
    "asset_fingerprint",
    "source_version",
}
CONFIG_FIELDS = {"language", "tone", "format", "focus", "style", "rules"}


class RuntimeAssets:
    def __init__(self, assets=None, regression_binding=None):
        self.assets = deepcopy([] if assets is None else assets)
        self.binding = deepcopy(regression_binding)
        if not isinstance(self.assets, list) or len(self.assets) > 20:
            raise ValueError("Host assets must be a bounded list")
        seen = set()
        for asset in self.assets:
            if not isinstance(asset, dict) or set(asset) != ASSET_FIELDS:
                raise ValueError("Host asset requires the exact six-field contract")
            if asset["kind"] not in ("prompt", "skill", "strategy") or not all(
                type(asset[key]) is str and 0 < len(asset[key]) <= 128
                for key in ("asset_id", "version_id")
            ):
                raise ValueError("Host asset identity or kind is invalid")
            if (
                type(asset["text"]) is not str
                or not asset["text"].strip()
                or len(asset["text"]) > 32000
            ):
                raise ValueError("Host asset text is empty or oversized")
            if not isinstance(asset["config"], dict) or not set(asset["config"]) <= CONFIG_FIELDS:
                raise ValueError(
                    "Host asset config cannot change tools, permissions, guard, or budget"
                )
            if (
                any(
                    not isinstance(value, (str, list))
                    or isinstance(value, list)
                    and any(type(item) is not str for item in value)
                    for value in asset["config"].values()
                )
                or len(canonical(asset["config"])) > 8000
            ):
                raise ValueError("Host config is bounded application guidance only")
            if (
                asset["content_hash"] != digest({"text": asset["text"], "config": asset["config"]})
                or asset["asset_id"] in seen
            ):
                raise ValueError("Host asset hash or uniqueness is invalid")
            seen.add(asset["asset_id"])
        if self.binding is not None:
            if (
                not isinstance(self.binding, dict)
                or set(self.binding) != BINDING_FIELDS
                or not all(
                    type(value) is str and 0 < len(value) <= 256 for value in self.binding.values()
                )
            ):
                raise ValueError("Host regression binding is incomplete")
            if self.binding["asset_fingerprint"] not in {
                digest(asset) for asset in self.assets
            } or not re.fullmatch(r"[0-9a-f]{40}", self.binding["source_version"]):
                raise ValueError("Host regression asset/source binding is invalid")

    def profile(self, profile):
        if not self.assets:
            return profile
        value = deepcopy(profile)
        suffix = "\n\n" + "\n\n".join(
            "Registered application asset "
            + asset["asset_id"]
            + "@"
            + asset["version_id"]
            + ":\n"
            + asset["text"]
            + "\nApplication guidance config: "
            + canonical(asset["config"])
            for asset in self.assets
        )
        value["analysis_prompt"] += suffix
        return value

    def freeze(self, frozen):
        if self.binding and frozen["commit_sha"] != self.binding["source_version"]:
            raise ReviewError("REGRESSION_SOURCE_MISMATCH", "登记回归来源与实际固定快照不同。", 409)
        if self.assets:
            frozen["applied_assets"] = deepcopy(self.assets)
        if self.binding:
            frozen["regression_binding"] = deepcopy(self.binding)
        return frozen

    @staticmethod
    def wire(frozen, data):
        if not frozen.get("applied_assets") and not frozen.get("regression_binding"):
            return data
        return {
            **data,
            **{
                key: deepcopy(frozen[key])
                for key in ("applied_assets", "regression_binding")
                if key in frozen
            },
        }
