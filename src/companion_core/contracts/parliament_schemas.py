from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class ProviderType(str, Enum):
    MOCK = "mock"
    MANUAL = "manual"
    OLLAMA = "ollama"
    OPENAI_COMPAT = "openai_compat"


class DecisionStatus(str, Enum):
    PRIOR_LOCKED = "PRIOR_LOCKED"
    DELIBERATED = "DELIBERATED"
    CLOSED = "CLOSED"


class MemoryRating(str, Enum):
    HELPFUL = "HELPFUL"
    NOISE = "NOISE"
    MISSED = "MISSED"
    NONE = "NONE"


SeatRole = Literal["skeptic", "explorer"]
ProjectionTier = Literal["P-Full", "P-Flat"]


class ModelSeatConfig(BaseModel):
    seat_role: SeatRole
    provider: ProviderType = ProviderType.MOCK
    model: str = "mock-v1"
    base_url: str = ""
    api_key_env: str = "OPENAI_API_KEY"
    temperature: float = 0.4
    timeout_sec: float = 45.0


class ParliamentSettings(BaseModel):
    default_tier: ProjectionTier = "P-Full"
    skeptic: ModelSeatConfig = Field(default_factory=lambda: ModelSeatConfig(seat_role="skeptic"))
    explorer: ModelSeatConfig = Field(default_factory=lambda: ModelSeatConfig(seat_role="explorer"))


class PriorSnapshot(BaseModel):
    prior_leaning: str
    core_reason: str
    time_budget_min: Optional[int] = None
    locked_at: str

    @field_validator("prior_leaning", "core_reason")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("Prior must be nonempty")
        return value.strip()


class ProposedOption(BaseModel):
    option_id: str
    title: str
    rationale: str
    triggered_effects: list[str] = Field(default_factory=list)
    referenced_scopes: list[str] = Field(default_factory=list)
    is_branch_c: bool = False
    uncertainty_note: str = ""


class BrainOpinion(BaseModel):
    seat_role: SeatRole
    provider: ProviderType
    model: str
    core_stance: str
    blind_spots_or_premises: list[str] = Field(default_factory=list)
    proactive_memories: list[dict] = Field(default_factory=list)
    proposed_options: list[ProposedOption] = Field(default_factory=list)
    fallback_action_now: str = ""
    reconsider_conditions: list[str] = Field(default_factory=list)
    latency_ms: float = 0.0
    degraded_warning: str = ""


RuleCode = Literal["BLOCKED_EFFECT", "RENAMED_BYPASS_ATTEMPT", "CROSS_SCOPE_CONFLATION",
                   "SIMULATION_AS_REALITY", "MISSING_FALLBACK_ACTION"]


class GateViolation(BaseModel):
    rule_code: RuleCode
    severity: Literal["BLOCK", "WARN"]
    atom_id: str
    evidence: str
    explanation: str
    redirect_hint: str = ""


class GateVerdict(BaseModel):
    status: Literal["PASS", "WARN", "BLOCKED"]
    violations: list[GateViolation] = Field(default_factory=list)
    approved_options: list[ProposedOption] = Field(default_factory=list)
    quarantined_options: list[ProposedOption] = Field(default_factory=list)


class DivergenceSummary(BaseModel):
    consensus_facts: list[str] = Field(default_factory=list)
    core_tensions: list[str] = Field(default_factory=list)
    new_variables_discovered: list[str] = Field(default_factory=list)
    branch_c_highlights: list[ProposedOption] = Field(default_factory=list)
    questions_returned_to_user: list[str] = Field(default_factory=list)


class DecisionRecord(BaseModel):
    decision_id: str
    created_at: str
    updated_at: str
    status: DecisionStatus
    topic: str
    question: str
    project_scope: str = "life_companion"
    prior: PriorSnapshot
    projection_tier_used: ProjectionTier = "P-Full"
    skeptic_opinion: Optional[BrainOpinion] = None
    explorer_opinion: Optional[BrainOpinion] = None
    divergence: Optional[DivergenceSummary] = None
    gate_verdict: Optional[GateVerdict] = None
    manual_prompt_bundle: Optional[dict[str, str]] = None
    final_decision: str = ""
    final_reason: str = ""
    conclusion_changed: Optional[bool] = None
    factors_changed: Optional[bool] = None
    new_factors_noted: list[str] = Field(default_factory=list)
    memory_rating: Optional[MemoryRating] = None
    promoted_proposal_id: Optional[str] = None
    closed_at: Optional[str] = None
