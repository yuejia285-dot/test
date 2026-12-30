from enum import Enum
import re
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class NodeKind(str, Enum):
    SEED = "SEED"
    BRANCH_C = "BRANCH_C"
    FRICTION = "FRICTION"
    MEMORY_LINK = "MEMORY_LINK"


class EdgeKind(str, Enum):
    GROW = "GROW"
    MEMORY_REF = "MEMORY_REF"


class GraphMode(str, Enum):
    SYNC = "SYNC"
    ASYNC = "ASYNC"


class GraphStatus(str, Enum):
    FERMENTING = "FERMENTING"
    READY = "READY"
    ARCHIVED = "ARCHIVED"


class ProviderType(str, Enum):
    MOCK = "mock"
    OPENAI_COMPAT = "openai_compat"
    OLLAMA = "ollama"


class GardenProviderConfig(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    provider: ProviderType = ProviderType.MOCK
    model: str = "mock-garden-v1"
    base_url: str = ""
    api_key_env: str = "OPENAI_API_KEY"
    timeout_sec: float = Field(default=45.0, gt=0)

    @field_validator("model", "base_url", "api_key_env")
    @classmethod
    def reject_plaintext_key(cls, value):
        if re.search(r"sk-[A-Za-z0-9_-]+", value, re.I):
            raise ValueError("Use an environment variable name instead of a key")
        return value

    @field_validator("api_key_env")
    @classmethod
    def environment_name(cls, value):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            raise ValueError("api_key_env must be an environment variable name")
        return value


class ThoughtNode(BaseModel):
    node_id: str
    parent_id: Optional[str] = None
    kind: NodeKind
    title: str = Field(max_length=20)
    summary: str = Field(max_length=60)
    detail: str
    memory_atom_id: Optional[str] = None
    dismissed: bool = False
    created_at: str


class ThoughtEdge(BaseModel):
    source_id: str
    target_id: str
    kind: EdgeKind
    label: str = ""


class ThoughtGraph(BaseModel):
    graph_id: str
    seed_text: str
    mode: GraphMode
    status: GraphStatus
    nodes: list[ThoughtNode] = Field(default_factory=list)
    edges: list[ThoughtEdge] = Field(default_factory=list)
    degraded_warning: str = ""
    created_at: str
    updated_at: str
