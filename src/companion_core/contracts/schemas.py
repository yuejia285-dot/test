from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Namespace(str, Enum):
    identity = "identity"
    user = "user"
    experience = "experience"
    relationship = "relationship"
    cognition = "cognition"
    skill = "skill"
    state = "state"
    governance = "governance"


class Modality(str, Enum):
    ANCHOR = "ANCHOR"
    DECISION = "DECISION"
    NORM = "NORM"
    OCCLUSION = "OCCLUSION"
    HYPOTHESIS = "HYPOTHESIS"
    OPEN_TENSION = "OPEN_TENSION"


class RealityType(str, Enum):
    REAL_EVENT = "REAL_EVENT"
    USER_STATEMENT = "USER_STATEMENT"
    SIMULATION = "SIMULATION"
    INFERENCE = "INFERENCE"


class TemporalState(str, Enum):
    ACTIVE = "ACTIVE"
    OCCLUDED = "OCCLUDED"
    SUPERSEDED = "SUPERSEDED"


class TriggerCondition(str, Enum):
    CHANGE_ADVICE = "CHANGE_ADVICE"
    ADD_OPTION = "ADD_OPTION"
    REVEAL_RISK = "REVEAL_RISK"


class EventType(str, Enum):
    ATOM_CREATED = "ATOM_CREATED"
    ATOM_UPDATED = "ATOM_UPDATED"
    TEMPORAL_CHANGED = "TEMPORAL_CHANGED"
    ATOM_SUPERSEDED = "ATOM_SUPERSEDED"
    PROPOSAL_SUBMITTED = "PROPOSAL_SUBMITTED"
    PROPOSAL_APPROVED = "PROPOSAL_APPROVED"
    PROPOSAL_REJECTED = "PROPOSAL_REJECTED"


class ProposalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ScopedConstraint(BaseModel):
    item: str
    belongs_to: str
    cycle_status: Literal["CONFIRMED", "UNCONFIRMED"] = "UNCONFIRMED"
    transferable_to_other_projects: bool = False


class EffectGuard(BaseModel):
    blocked_effects: list[str] = Field(default_factory=list)
    resume_criteria: str = ""
    on_block_redirect_to: str = "underlying_goal"


class Grounding(BaseModel):
    reality: RealityType
    source: str
    recorded_date: str
    scope: str = "global"
    temporal: TemporalState = TemporalState.ACTIVE
    shareable: bool = True


class Lineage(BaseModel):
    version: int = 1
    evolves_from: list[str] = Field(default_factory=list)
    supersedes: list[str] = Field(default_factory=list)
    change_reason: str = ""
    reconsider_if: str = ""
    underlying_goal: str = ""
    underlying_goal_state: Literal["ACTIVE", "UNKNOWN", "ABANDONED"] = "UNKNOWN"


class MemoryAtom(BaseModel):
    atom_id: str
    title: str
    namespace: Namespace
    modality: Modality
    quotes: list[str] = Field(default_factory=list)
    statement: str
    prohibited_conflations: list[str] = Field(default_factory=list)
    triggers_only: list[TriggerCondition] = Field(default_factory=list)
    scoped_constraints: list[ScopedConstraint] = Field(default_factory=list)
    guard: Optional[EffectGuard] = None
    grounding: Grounding
    lineage: Lineage = Field(default_factory=Lineage)
    updated_at: str


class MemoryEvent(BaseModel):
    event_id: str
    timestamp: str
    event_type: EventType
    atom_id: str
    actor: str
    reason: str
    before_snapshot: Optional[MemoryAtom] = None
    after_snapshot: Optional[MemoryAtom] = None
    proposal_id: Optional[str] = None


Action = Literal["CREATE", "UPDATE", "CHANGE_TEMPORAL", "SUPERSEDE"]
Tier = Literal["P-Full", "P-Flat", "P-Guard"]


class ChangeProposal(BaseModel):
    proposal_id: str
    created_at: str
    status: ProposalStatus = ProposalStatus.PENDING
    action: Action
    target_atom_id: str
    proposed_atom: MemoryAtom
    reason: str
    proposer: str = "agent"
    reviewed_at: Optional[str] = None
    review_note: str = ""


class ProjectionResult(BaseModel):
    tier: Tier
    content: str
    char_count: int
    est_tokens: int
    included_atom_ids: list[str]
