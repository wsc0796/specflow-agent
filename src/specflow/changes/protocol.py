"""Host registration and strict HTTP contracts; no executable strings from models."""

import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, field_validator, model_validator

from specflow.contract_review.schemas import ID, StrictModel, repo_path

Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Version = Annotated[int, Field(ge=1, le=2**63 - 1)]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
Origin = Literal["contract_report", "planning_plan"]


class ReplaceEdit(StrictModel):
    op: Literal["replace"]
    source_id: Annotated[str, Field(min_length=1, max_length=128)]
    new_text: Annotated[str, Field(min_length=1, max_length=131072)]

    @property
    def action(self):
        return self.op


class CreateEdit(StrictModel):
    op: Literal["create"]
    path: Annotated[str, Field(min_length=1, max_length=512)]
    role: Literal["documentation", "example"]
    new_text: Annotated[str, Field(min_length=1, max_length=131072)]
    _path = field_validator("path")(repo_path)

    @property
    def action(self):
        return self.op


class Candidate(StrictModel):
    candidate_ref: ID
    work_item_refs: Annotated[list[ID], Field(min_length=1, max_length=30)]
    rationale: Text
    edits: Annotated[
        list[Annotated[ReplaceEdit | CreateEdit, Field(discriminator="op")]],
        Field(min_length=1, max_length=10),
    ]
    validation_profile_id: ID

    @model_validator(mode="before")
    @classmethod
    def canonical_edit_operations(cls, value):
        if not isinstance(value, dict) or not isinstance(value.get("edits"), list):
            return value
        edits = []
        for edit in value["edits"]:
            if isinstance(edit, dict):
                if "op" in edit and "action" in edit:
                    raise ValueError("Use op or the legacy action field, never both")
                if "action" in edit:
                    edit = {**edit, "op": edit["action"]}
                    edit.pop("action")
            edits.append(edit)
        return {**value, "edits": edits}


class ReportProposalRequest(StrictModel):
    expected_version: Version
    input_revision_id: ID
    report_revision_id: ID
    candidate: Candidate


class PlanProposalRequest(StrictModel):
    expected_version: Version
    input_revision_id: ID
    plan_id: ID
    candidate: Candidate


class ApprovalRequest(StrictModel):
    expected_version: Version
    decision: Literal["approve", "revoke"] = Field(
        validation_alias=AliasChoices("operation", "decision"), serialization_alias="operation"
    )
    proposal_hash: Hash
    reason: Text
    actor_label: Annotated[str, Field(min_length=1, max_length=128)]
    execute_validation: bool = False
    expires_at: Annotated[str, Field(min_length=20, max_length=32)] | None = None
    valid_for_seconds: Annotated[int, Field(ge=1, le=7 * 86400)] | None = None

    @model_validator(mode="before")
    @classmethod
    def one_operation_field(cls, value):
        if isinstance(value, dict) and "operation" in value and "decision" in value:
            raise ValueError("Use operation or the legacy decision field, never both")
        return value

    @model_validator(mode="after")
    def require_validation(self):
        if self.decision == "approve" and self.execute_validation is not True:
            raise ValueError("Approval requires explicit validation authorization")
        if self.decision == "revoke" and self.model_fields_set.intersection(
            {"execute_validation", "expires_at", "valid_for_seconds"}
        ):
            raise ValueError("Revocation must not grant validation or include an expiry")
        if self.expires_at is not None and self.valid_for_seconds is not None:
            raise ValueError("Use the canonical expires_at or the legacy duration, never both")
        return self

    @field_validator("expires_at")
    @classmethod
    def utc_expiry(cls, value):
        # Only shape/calendar validation belongs here: an expired accepted
        # request must still reach its persisted idempotency receipt.
        if value is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value):
                raise ValueError("expires_at requires UTC RFC3339 ending in Z")
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value


class ExecutionRequest(StrictModel):
    expected_version: Version
    proposal_id: ID
    approval_id: ID


class ReconcileRequest(StrictModel):
    expected_version: Version
    reason: Text


class WritePolicy(StrictModel):
    policy_version: Literal["documentation-write.v1"] = "documentation-write.v1"
    documentation_prefixes: tuple[str, ...] = Field(default=("docs/",), strict=False)
    example_prefixes: tuple[str, ...] = Field(default=("examples/",), strict=False)
    documentation_names: tuple[str, ...] = Field(default=("README.md",), strict=False)
    documentation_extensions: tuple[str, ...] = Field(
        default=(".md", ".markdown", ".txt"), strict=False
    )
    example_extensions: tuple[str, ...] = Field(
        default=(".md", ".markdown", ".txt", ".json"), strict=False
    )
    max_files: Annotated[int, Field(ge=1, le=10)] = 10
    max_file_bytes: Annotated[int, Field(ge=1, le=131072)] = 131072
    max_total_bytes: Annotated[int, Field(ge=1, le=524288)] = 524288
    execution_seconds: Annotated[int, Field(ge=1, le=300)] = 60


class ValidationProfile(StrictModel):
    profile_id: ID
    profile_version: Literal["document-validation.v1"] = "document-validation.v1"
    kind: Literal["trusted_document_reader", "external"] = "trusted_document_reader"
    argv: tuple[str, ...] = Field(default=(), strict=False)
    working_directory: Literal["delivery"] = "delivery"
    dependency_fingerprint: str = "stdlib-only"
    environment_allowlist: tuple[str, ...] = Field(default=("SystemRoot", "WINDIR"), strict=False)
    network_policy: Literal["no_network_code", "os_denied"] = "no_network_code"
    filesystem_policy: Literal["trusted_read_only_code", "os_read_only"] = "trusted_read_only_code"
    process_policy: Literal["trusted_no_spawn_code", "os_process_tree"] = "trusted_no_spawn_code"
    timeout_seconds: Annotated[float, Field(gt=0, le=60)] = 15.0
    output_bytes: Annotated[int, Field(ge=1024, le=65536)] = 16384
    success_exit_codes: tuple[int, ...] = Field(default=(0,), strict=False)


class ChangeConfiguration(StrictModel):
    enabled: bool = False
    execution_root: str
    allowed_profile_ids: tuple[str, ...] = Field(default=(), strict=False)
    policy: WritePolicy = Field(default_factory=WritePolicy)
    validation_profiles: dict[str, ValidationProfile] = Field(default_factory=dict)
    storage_capacity_bytes: Annotated[int, Field(ge=1, le=1024**4)] = 256 * 1024**2

    @field_validator("execution_root")
    @classmethod
    def absolute_root(cls, value):
        if not Path(value).is_absolute():
            raise ValueError("Execution root must be absolute")
        return value

    @model_validator(mode="after")
    def profile_identity(self):
        if any(key != item.profile_id for key, item in self.validation_profiles.items()):
            raise ValueError("Validation profile registration identity mismatch")
        return self
