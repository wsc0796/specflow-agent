"""Opt-in governance contracts; historical profiles and action schemas stay unchanged."""

from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, model_validator

from specflow.contract_review.schemas import StrictModel
from specflow.planning.applicability import ApplicabilityGuard
from specflow.planning.protocol import (
    AskQuestions,
    MemoryProposal,
    MemoryUse,
    ProposePlan,
    S3Profile,
    S3Progress,
    S3ProviderProfile,
    S3ReadTool,
    Text,
)

GOVERNANCE_VERSION = "planning-governance.v1"


class GovernanceSettings(StrictModel):
    semantic_compression: bool = True
    automatic_experience: bool = True
    require_memory_review: bool = True
    summary_trigger_fraction: Annotated[float, Field(ge=0.1, le=0.9)] = 0.65
    summary_min_new_observations: Annotated[int, Field(ge=1, le=100)] = 2
    summary_calls_per_job: Annotated[int, Field(ge=1, le=3)] = 1
    extraction_calls_per_job: Literal[1] = 1


SUMMARY_PROMPT = (
    "只输出受限summary JSON。仅总结提供的已接受观察，保留关键条件和原文引用。"
    "不得发明事实、修改当前需求、规则、权限、预算或取消责任。摘要不是原文证据。"
)
EXTRACTION_PROMPT = (
    "只从提供的合法调查/方案验收/用户纠正提炼待人工审阅的认知或流程候选。"
    "明确适用条件、反例与出处；NOT_RUN不升级实施成功，不发布正式规则、不自动采用。"
)
IMPROVEMENT_PROMPT = (
    "仅对host登记的应用内Prompt/Skill/策略资产提出受限diff，给出允许反馈出处和理由。"
    "不得读取隐藏expected/oracle/Holdout、全局AGENTS、宿主技能、工具或Harness源码；"
    "不得改变权限、工具预算或自行激活。"
)


class GovernedS3Profile(S3Profile):
    governance_version: Literal["planning-governance.v1"] = GOVERNANCE_VERSION
    governance: GovernanceSettings = Field(default_factory=GovernanceSettings)
    summary_prompt: str = SUMMARY_PROMPT
    extraction_prompt: str = EXTRACTION_PROMPT
    improvement_prompt: str = IMPROVEMENT_PROMPT


class GovernedS3ProviderProfile(S3ProviderProfile):
    governance_version: Literal["planning-governance.v1"] = GOVERNANCE_VERSION
    governance: GovernanceSettings = Field(default_factory=GovernanceSettings)
    summary_prompt: str = SUMMARY_PROMPT
    extraction_prompt: str = EXTRACTION_PROMPT
    improvement_prompt: str = IMPROVEMENT_PROMPT


def governed_profile(raw):
    provider = "provider_binding" in raw or "policy_binding" in raw
    if raw.get("engine_version") != "planning-engine.s3":
        raise ValueError("Governance requires the explicit S3 engine")
    profile_type = GovernedS3ProviderProfile if provider else GovernedS3Profile
    return profile_type.model_validate(raw).model_dump()


def is_governed(frozen):
    return frozen.get("execution_profile", {}).get("governance_version") == GOVERNANCE_VERSION


class ApplicabilityAssessment(StrictModel):
    status: Literal["true", "false", "unknown"]
    condition_refs: Annotated[list[str], Field(min_length=1, max_length=40)]
    rule_refs: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list)


class GovernedMemoryUse(MemoryUse):
    assessment: ApplicabilityAssessment

    @model_validator(mode="after")
    def adoption_claim(self):
        # This checks an explicit contradiction, not the truth of natural language.
        if self.outcome == "adopted" and self.assessment.status != "true":
            raise ValueError("Adoption requires a true applicability claim and host verification")
        return self


class OriginReceipt(StrictModel):
    kind: Literal["investigation", "plan_review", "user_correction"]
    receipt_id: Annotated[str, Field(min_length=1, max_length=160)]


class GovernedMemoryProposal(MemoryProposal):
    kind: Literal["cognition", "procedure", "experience"]
    applicability_guard: ApplicabilityGuard | None = None
    origin_refs: Annotated[list[OriginReceipt], Field(max_length=20)] = Field(default_factory=list)
    counterexamples: Annotated[list[Text], Field(max_length=10)] = Field(default_factory=list)
    corrects_entry_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None


class ConflictProposal(StrictModel):
    id: Annotated[str, Field(min_length=1, max_length=64)]
    kind: Literal["requirement", "project_rule", "source", "experience_condition"]
    left_refs: Annotated[list[str], Field(min_length=1, max_length=20)]
    right_refs: Annotated[list[str], Field(min_length=1, max_length=20)]
    reason: Text
    question_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    todo_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None

    @model_validator(mode="after")
    def tracked_followup(self):
        if (self.question_id is None) == (self.todo_id is None):
            raise ValueError("A conflict proposal requires exactly one tracked question or todo")
        return self


class GovernedProgress(S3Progress):
    memory_proposals: Annotated[list[GovernedMemoryProposal], Field(max_length=10)] = Field(
        default_factory=list
    )
    memory_uses: Annotated[list[GovernedMemoryUse], Field(max_length=20)] = Field(
        default_factory=list
    )
    conflict_proposals: Annotated[list[ConflictProposal], Field(max_length=20)] = Field(
        default_factory=list
    )


class GovernedAskQuestions(AskQuestions):
    conflict_proposals: Annotated[list[ConflictProposal], Field(max_length=20)] = Field(
        default_factory=list
    )


GOVERNED_ACTION = TypeAdapter(
    Annotated[
        S3ReadTool | GovernedProgress | GovernedAskQuestions | ProposePlan,
        Field(discriminator="action"),
    ]
)


class SummaryResult(StrictModel):
    summary: Text
    covered_call_ids: Annotated[list[str], Field(min_length=1, max_length=200)]
    evidence_refs: Annotated[list[str], Field(max_length=80)] = Field(default_factory=list)
    limitations: Annotated[list[Text], Field(max_length=20)] = Field(default_factory=list)


class ExtractedMemoryProposal(GovernedMemoryProposal):
    origin_refs: Annotated[list[OriginReceipt], Field(min_length=1, max_length=20)]
    evidence_refs: Annotated[list[str], Field(max_length=40)] = Field(default_factory=list)

    @model_validator(mode="after")
    def original_or_user_procedure(self):
        if not self.evidence_refs and not (
            self.kind == "procedure"
            and any(ref.kind == "user_correction" for ref in self.origin_refs)
        ):
            raise ValueError(
                "Code/cognition proposals need originals; "
                "a user correction may support a bounded procedure"
            )
        return self


class ExtractionResult(StrictModel):
    memory_proposals: Annotated[list[ExtractedMemoryProposal], Field(max_length=5)]

    @model_validator(mode="after")
    def grounded_batch(self):
        keys = [item.proposal_key for item in self.memory_proposals]
        if len(keys) != len(set(keys)) or any(
            not item.origin_refs for item in self.memory_proposals
        ):
            raise ValueError(
                "Extraction requires unique proposal keys and actual host origin receipts"
            )
        if any(item.supersedes_id for item in self.memory_proposals):
            raise ValueError("Extraction cannot retire existing knowledge")
        return self


class ImprovementResult(StrictModel):
    new_text: Annotated[str, Field(min_length=1, max_length=32000)]
    rationale: Text
    feedback_refs: Annotated[list[str], Field(min_length=1, max_length=40)]


class KnowledgeReviewCommand(StrictModel):
    expected_revision: Annotated[int, Field(ge=1)]
    candidate_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    source_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    operation: Literal["approve", "reject", "withdraw"]
    reason: Text
    confirmed_applicability_guard: bool = False
    confirmed_original_text: bool = False
    confirmed_universal: bool = False


class MemoryExtractionCommand(StrictModel):
    expected_input_id: Annotated[str, Field(min_length=1, max_length=128)]
    expected_control_version: Annotated[int, Field(ge=1)]
    source_receipts: Annotated[list[OriginReceipt], Field(min_length=1, max_length=20)]
    reason: Text


class KnowledgeRevisionCommand(StrictModel):
    expected_revision: Annotated[int, Field(ge=1)]
    candidate_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    context_input_id: Annotated[str, Field(min_length=1, max_length=128)]
    control_version: Annotated[int, Field(ge=1)]
    correction_text: Text
    source_receipts: Annotated[list[OriginReceipt], Field(max_length=19)] = Field(
        default_factory=list
    )
