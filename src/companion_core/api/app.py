"""FastAPI service layer for Personal Agent Core (companion-core) v0.1 (M1 + M2)."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator

from companion_core.contracts.garden_schemas import (
    GardenProviderConfig,
    GraphMode,
    GraphStatus,
    ThoughtGraph,
)
from companion_core.contracts.parliament_schemas import (
    DecisionRecord,
    DecisionStatus,
    GateVerdict,
    MemoryRating,
    ParliamentSettings,
)
from companion_core.contracts.schemas import (
    Action,
    ChangeProposal,
    EventType,
    MemoryAtom,
    MemoryEvent,
    Modality,
    Namespace,
    ProjectionResult,
    ProposalStatus,
    RealityType,
    TemporalState,
    Tier,
)
from companion_core.core.compiler import MemoryCompiler
from companion_core.core.seed import seed_initial_memories
from companion_core.core.store import MemoryStore
from companion_core.garden.engine import GardenEngine
from companion_core.garden.store import GardenStore
from companion_core.parliament import (
    DecisionLedger,
    GovernanceGate,
    ParliamentOrchestrator,
    PriorNotLockedError,
)

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = ROOT_DIR / "data"
DEFAULT_EXPORTS_DIR = ROOT_DIR / "exports"
DEFAULT_UI_DIR = ROOT_DIR / "ui"

ALLOWED_DIRECT_EVENTS = {
    EventType.ATOM_UPDATED,
    EventType.TEMPORAL_CHANGED,
    EventType.ATOM_SUPERSEDED,
}


class MutateAtomRequest(BaseModel):
    reason: str = Field(..., description="必填变更原因，用于不可变审计留痕")
    temporal: Optional[TemporalState] = None
    statement: Optional[str] = None
    title: Optional[str] = None
    quotes: Optional[list[str]] = None
    prohibited_conflations: Optional[list[str]] = None
    reconsider_if: Optional[str] = None
    resume_criteria: Optional[str] = None
    event_type: Optional[EventType] = None

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("变更原因 reason 不能为空")
        return stripped

    @field_validator("statement")
    @classmethod
    def validate_statement(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("陈述内容 statement 不能为空")
        return stripped

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("标题 title 不能为空")
        return stripped


class CreateProposalRequest(BaseModel):
    proposed_atom: MemoryAtom
    action: Action
    reason: str = Field(..., description="提交变更提议的理由")
    proposer: str = "agent"

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("提议理由 reason 不能为空")
        return stripped

    @field_validator("proposer")
    @classmethod
    def validate_proposer(cls, value: str) -> str:
        stripped = value.strip()
        return stripped or "agent"


class ReviewProposalRequest(BaseModel):
    review_note: str = ""


class RebuildRequest(BaseModel):
    destroy_db: bool = False


class AtomDetailResponse(BaseModel):
    atom: MemoryAtom
    history: list[MemoryEvent]


class MutateAtomResponse(BaseModel):
    atom: MemoryAtom
    event_type: EventType
    history: list[MemoryEvent]


class ApproveProposalResponse(BaseModel):
    atom: MemoryAtom
    proposal: Optional[ChangeProposal] = None


# ===== M2: 议会与权限闸门请求/响应模型 =====
class LockPriorRequest(BaseModel):
    topic: str
    question: str
    project_scope: str = "life_companion"
    prior_leaning: str
    core_reason: str
    time_budget_min: Optional[int] = Field(default=None, gt=0)

    @field_validator("topic", "question", "prior_leaning", "core_reason")
    @classmethod
    def validate_nonempty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("必填项不能为空")
        return stripped

    @field_validator("project_scope")
    @classmethod
    def validate_scope(cls, value: str) -> str:
        stripped = value.strip()
        return stripped or "life_companion"


class ManualCompleteRequest(BaseModel):
    skeptic_raw: str
    explorer_raw: str

    @field_validator("skeptic_raw", "explorer_raw")
    @classmethod
    def validate_nonempty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("双脑外部回复内容均不能为空")
        return stripped


class CloseDecisionRequest(BaseModel):
    final_decision: str
    final_reason: str
    conclusion_changed: bool
    factors_changed: bool
    memory_rating: MemoryRating
    new_factors_noted: list[str] = Field(default_factory=list)
    promote_to_proposal: bool = False

    @field_validator("final_decision", "final_reason")
    @classmethod
    def validate_nonempty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("最终决定与拍板理由不能为空")
        return stripped


class CloseDecisionResponse(BaseModel):
    decision: DecisionRecord
    promoted_proposal_id: Optional[str] = None
    promoted_proposal: Optional[ChangeProposal] = None


class GateInspectRequest(BaseModel):
    text: str
    project_scope: str = "life_companion"
    triggered_effects: list[str] = Field(default_factory=list)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("待检测方案文本不能为空")
        return stripped


# ===== M2: Thought Garden 请求模型 =====
class PlantSeedRequest(BaseModel):
    seed_text: str
    mode: GraphMode = GraphMode.SYNC

    @field_validator("seed_text")
    @classmethod
    def validate_seed(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("念头内容 seed_text 不能为空")
        return stripped


class GrowNodeRequest(BaseModel):
    node_id: str
    user_hint: str = ""

    @field_validator("node_id")
    @classmethod
    def validate_node_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("node_id 不能为空")
        return stripped


class DismissNodeRequest(BaseModel):
    dismissed: bool


def _file_fingerprint(path: Path) -> tuple[int, str]:
    if not path.exists():
        return 0, ""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def _resolve_mutation_event_type(
    before: MemoryAtom,
    after: MemoryAtom,
    requested: Optional[EventType],
) -> EventType:
    if requested is not None:
        if requested not in ALLOWED_DIRECT_EVENTS:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的直接变更事件类型: {requested.value}",
            )
        return requested

    content_changed = (
        before.statement != after.statement
        or before.title != after.title
        or before.quotes != after.quotes
        or before.prohibited_conflations != after.prohibited_conflations
        or before.lineage.reconsider_if != after.lineage.reconsider_if
        or (before.guard != after.guard)
    )
    temporal_changed = before.grounding.temporal != after.grounding.temporal

    if after.grounding.temporal == TemporalState.SUPERSEDED and temporal_changed and not content_changed:
        return EventType.ATOM_SUPERSEDED
    if temporal_changed and not content_changed:
        return EventType.TEMPORAL_CHANGED
    return EventType.ATOM_UPDATED


def create_app(data_dir: Optional[Path] = None) -> FastAPI:
    resolved_data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    resolved_exports_dir = (
        DEFAULT_EXPORTS_DIR if data_dir is None else resolved_data_dir.parent / "exports"
    )
    ui_dir = DEFAULT_UI_DIR

    store = MemoryStore(resolved_data_dir)
    store.init_or_load()
    seed_initial_memories(store)
    compiler = MemoryCompiler()

    ledger = DecisionLedger(resolved_data_dir, store=store)
    gate = GovernanceGate(store)
    orchestrator = ParliamentOrchestrator(store, ledger)

    garden_store = GardenStore(resolved_data_dir)
    garden_engine = GardenEngine(store, garden_store)

    app = FastAPI(
        title="人生伴侣 · Personal Agent Core v0.1",
        version="0.3.0",
        description="本地离线思维生长画布（Thought Garden）、记忆账本、审批闸门与灾备重建服务",
    )
    app.state.store = store
    app.state.compiler = compiler
    app.state.ledger = ledger
    app.state.gate = gate
    app.state.orchestrator = orchestrator
    app.state.garden_store = garden_store
    app.state.garden_engine = garden_engine
    app.state.exports_dir = resolved_exports_dir

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:8765",
            "http://localhost:8765",
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ===== M1: 基础记忆与治理接口 =====
    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "service": "companion-core",
            "version": "0.1.0",
            "stats": store.get_stats(),
            "decision_metrics": ledger.get_impact_metrics(),
        }

    @app.get("/api/atoms", response_model=list[MemoryAtom])
    def list_atoms(
        namespace: Optional[Namespace] = None,
        modality: Optional[Modality] = None,
        reality: Optional[RealityType] = None,
        temporal: Optional[TemporalState] = None,
        include_superseded: bool = False,
        q: Optional[str] = None,
    ) -> list[MemoryAtom]:
        return store.list_atoms(
            namespace=namespace,
            modality=modality,
            reality=reality,
            temporal=temporal,
            include_superseded=include_superseded,
            q=q,
        )

    @app.get("/api/atoms/{atom_id}", response_model=AtomDetailResponse)
    def get_atom_detail(atom_id: str) -> AtomDetailResponse:
        atom = store.get_atom(atom_id)
        if atom is None:
            raise HTTPException(status_code=404, detail=f"未找到记忆原子: {atom_id}")
        return AtomDetailResponse(atom=atom, history=store.get_atom_history(atom_id))

    @app.post("/api/atoms/{atom_id}/mutate", response_model=MutateAtomResponse)
    def mutate_atom(atom_id: str, payload: MutateAtomRequest) -> MutateAtomResponse:
        before = store.get_atom(atom_id)
        if before is None:
            raise HTTPException(status_code=404, detail=f"未找到记忆原子: {atom_id}")

        updated = before.model_copy(deep=True)
        if payload.temporal is not None:
            updated.grounding.temporal = payload.temporal
        if payload.statement is not None:
            updated.statement = payload.statement
        if payload.title is not None:
            updated.title = payload.title
        if payload.quotes is not None:
            updated.quotes = payload.quotes
        if payload.prohibited_conflations is not None:
            updated.prohibited_conflations = payload.prohibited_conflations
        if payload.reconsider_if is not None:
            updated.lineage.reconsider_if = payload.reconsider_if.strip()
        if payload.resume_criteria is not None and updated.guard is not None:
            updated.guard.resume_criteria = payload.resume_criteria.strip()

        event_type = _resolve_mutation_event_type(before, updated, payload.event_type)
        try:
            saved = store.direct_user_mutation(updated, event_type, payload.reason)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return MutateAtomResponse(
            atom=saved,
            event_type=event_type,
            history=store.get_atom_history(atom_id),
        )

    @app.get("/api/events", response_model=list[MemoryEvent])
    def list_events(limit: int = Query(default=50, ge=1, le=500)) -> list[MemoryEvent]:
        return store.list_recent_events(limit=limit)

    @app.get("/api/proposals", response_model=list[ChangeProposal])
    def list_proposals(status: Optional[ProposalStatus] = None) -> list[ChangeProposal]:
        return store.list_proposals(status=status)

    @app.post("/api/proposals", response_model=ChangeProposal, status_code=201)
    def create_proposal(payload: CreateProposalRequest) -> ChangeProposal:
        try:
            return store.submit_proposal(
                proposed_atom=payload.proposed_atom,
                action=payload.action,
                reason=payload.reason,
                proposer=payload.proposer,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/proposals/{proposal_id}/approve", response_model=ApproveProposalResponse)
    def approve_proposal(
        proposal_id: str,
        payload: Optional[ReviewProposalRequest] = Body(default=None),
    ) -> ApproveProposalResponse:
        note = payload.review_note.strip() if payload else ""
        try:
            atom = store.approve_proposal(proposal_id, review_note=note)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"未找到审批单: {proposal_id}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        reviewed = next(
            (p for p in store.list_proposals() if p.proposal_id == proposal_id),
            None,
        )
        return ApproveProposalResponse(atom=atom, proposal=reviewed)

    @app.post("/api/proposals/{proposal_id}/reject", response_model=ChangeProposal)
    def reject_proposal(
        proposal_id: str,
        payload: Optional[ReviewProposalRequest] = Body(default=None),
    ) -> ChangeProposal:
        note = payload.review_note.strip() if payload else ""
        try:
            return store.reject_proposal(proposal_id, review_note=note)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"未找到审批单: {proposal_id}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/projections/export")
    def export_projections() -> dict:
        atoms = store.list_atoms()
        paths = compiler.export_projections(atoms, resolved_exports_dir)
        files = [
            {
                "name": path.name,
                "path": str(path),
                "size_bytes": path.stat().st_size,
            }
            for path in paths
        ]
        return {
            "exports_dir": str(resolved_exports_dir),
            "files": files,
            "atom_count": len(atoms),
        }

    @app.get("/api/projections/{tier}", response_model=ProjectionResult)
    def get_projection(tier: Tier) -> ProjectionResult:
        atoms = store.list_atoms()
        try:
            return compiler.compile_projection(atoms, tier)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ===== M2: 三脑分歧议会与权限闸门接口 =====
    @app.get("/api/parliament/settings", response_model=ParliamentSettings)
    def get_parliament_settings() -> ParliamentSettings:
        try:
            return orchestrator.load_settings()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/parliament/settings", response_model=ParliamentSettings)
    def update_parliament_settings(settings: ParliamentSettings) -> ParliamentSettings:
        try:
            return orchestrator.save_settings(settings)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/decisions", response_model=list[DecisionRecord])
    def list_decisions(status: Optional[DecisionStatus] = None) -> list[DecisionRecord]:
        return ledger.list_decisions(status=status)

    @app.get("/api/decisions/metrics")
    def get_decision_metrics() -> dict:
        return ledger.get_impact_metrics()

    @app.get("/api/decisions/{decision_id}", response_model=DecisionRecord)
    def get_decision(decision_id: str) -> DecisionRecord:
        record = ledger.get_decision(decision_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到决策记录: {decision_id}")
        return record

    @app.post("/api/decisions/lock-prior", response_model=DecisionRecord, status_code=201)
    def lock_prior(payload: LockPriorRequest) -> DecisionRecord:
        try:
            return ledger.lock_prior(
                topic=payload.topic,
                question=payload.question,
                prior_leaning=payload.prior_leaning,
                core_reason=payload.core_reason,
                project_scope=payload.project_scope,
                time_budget_min=payload.time_budget_min,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/decisions/{decision_id}/deliberate", response_model=DecisionRecord)
    async def deliberate_decision(
        decision_id: str,
        settings: Optional[ParliamentSettings] = Body(default=None),
    ) -> DecisionRecord:
        try:
            return await orchestrator.deliberate(decision_id, settings=settings)
        except PriorNotLockedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            msg = str(exc)
            code = 409 if "closed" in msg.lower() else 400
            raise HTTPException(status_code=code, detail=msg) from exc

    @app.post("/api/decisions/{decision_id}/manual-complete", response_model=DecisionRecord)
    def manual_complete_decision(
        decision_id: str,
        payload: ManualCompleteRequest,
    ) -> DecisionRecord:
        try:
            return orchestrator.complete_manual_deliberation(
                decision_id,
                skeptic_raw=payload.skeptic_raw,
                explorer_raw=payload.explorer_raw,
            )
        except PriorNotLockedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/decisions/{decision_id}/close", response_model=CloseDecisionResponse)
    def close_decision(
        decision_id: str,
        payload: CloseDecisionRequest,
    ) -> CloseDecisionResponse:
        existing = ledger.get_decision(decision_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"未找到决策记录: {decision_id}")
        try:
            cleaned_factors = [f.strip() for f in payload.new_factors_noted if f.strip()]
            record, proposal = ledger.close_decision(
                decision_id=decision_id,
                final_decision=payload.final_decision,
                final_reason=payload.final_reason,
                conclusion_changed=payload.conclusion_changed,
                factors_changed=payload.factors_changed,
                memory_rating=payload.memory_rating,
                new_factors_noted=cleaned_factors,
                promote_to_proposal=payload.promote_to_proposal,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return CloseDecisionResponse(
            decision=record,
            promoted_proposal_id=proposal.proposal_id if proposal else None,
            promoted_proposal=proposal,
        )

    @app.post("/api/gate/inspect", response_model=GateVerdict)
    def inspect_gate(payload: GateInspectRequest) -> GateVerdict:
        return gate.inspect_raw_proposal(
            text=payload.text,
            project_scope=payload.project_scope.strip() or "life_companion",
            triggered_effects=payload.triggered_effects,
        )

    # ===== M2: 思维生长画布（Thought Garden）接口 =====
    @app.get("/api/garden/graphs", response_model=list[ThoughtGraph])
    def list_garden_graphs(status: Optional[GraphStatus] = None) -> list[ThoughtGraph]:
        return garden_store.list_graphs(status=status)

    @app.get("/api/garden/graphs/{graph_id}", response_model=ThoughtGraph)
    def get_garden_graph(graph_id: str) -> ThoughtGraph:
        graph = garden_store.get_graph(graph_id)
        if graph is None:
            raise HTTPException(status_code=404, detail=f"未找到思维图: {graph_id}")
        return graph

    @app.post("/api/garden/plant", response_model=ThoughtGraph, status_code=201)
    def plant_garden_seed(
        payload: PlantSeedRequest,
        background_tasks: BackgroundTasks,
    ) -> ThoughtGraph:
        try:
            graph = garden_engine.plant_seed(payload.seed_text, mode=payload.mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if payload.mode == GraphMode.ASYNC:
            background_tasks.add_task(garden_engine.ferment_graph, graph.graph_id)
        return graph

    @app.post("/api/garden/graphs/{graph_id}/grow", response_model=ThoughtGraph)
    async def grow_garden_node(graph_id: str, payload: GrowNodeRequest) -> ThoughtGraph:
        try:
            return await garden_engine.grow_from_node(
                graph_id,
                payload.node_id,
                user_hint=payload.user_hint.strip(),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"未找到思维图或节点: {graph_id}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/garden/graphs/{graph_id}/nodes/{node_id}/dismiss", response_model=ThoughtGraph)
    def dismiss_garden_node(
        graph_id: str,
        node_id: str,
        payload: DismissNodeRequest,
    ) -> ThoughtGraph:
        try:
            return garden_store.toggle_dismiss(graph_id, node_id, payload.dismissed)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"未找到思维图或节点: {exc}") from exc

    @app.get("/api/garden/config", response_model=GardenProviderConfig)
    def get_garden_config() -> GardenProviderConfig:
        try:
            return garden_engine.load_config()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/garden/config", response_model=GardenProviderConfig)
    def update_garden_config(payload: dict = Body(...)) -> GardenProviderConfig:
        try:
            cfg = GardenProviderConfig.model_validate(payload)
            return garden_engine.save_config(cfg)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail="配置校验失败：仅允许填写环境变量名（如 OPENAI_API_KEY），禁止明文密钥。",
            ) from exc

    # ===== 灾难重建（同步恢复 events.jsonl + decisions.jsonl + garden.jsonl） =====
    @app.post("/api/admin/rebuild-index")
    def rebuild_index(
        payload: Optional[RebuildRequest] = Body(default=None),
    ) -> dict:
        destroy_db = bool(payload.destroy_db) if payload else False
        size_before, hash_before = _file_fingerprint(store.jsonl_path)
        decisions_path = resolved_data_dir / "decisions.jsonl"
        dsize_before, dhash_before = _file_fingerprint(decisions_path)
        garden_path = garden_store.jsonl_path
        gsize_before, ghash_before = _file_fingerprint(garden_path)

        destroyed = False
        if destroy_db:
            for suffix in ("", "-wal", "-shm"):
                candidate = Path(f"{store.db_path}{suffix}")
                if candidate.exists():
                    try:
                        candidate.unlink()
                        if suffix == "":
                            destroyed = True
                    except OSError as exc:
                        raise HTTPException(
                            status_code=500,
                            detail=f"无法移除 SQLite 文件 {candidate.name}: {exc}",
                        ) from exc

        report = store.rebuild_index_from_jsonl()
        decision_report = ledger.rebuild_decisions_from_jsonl()
        garden_report = garden_store.rebuild_from_jsonl()

        size_after, hash_after = _file_fingerprint(store.jsonl_path)
        dsize_after, dhash_after = _file_fingerprint(decisions_path)
        gsize_after, ghash_after = _file_fingerprint(garden_path)
        stats = store.get_stats()

        return {
            **report,
            "elapsed_ms": round(report["elapsed_ms"], 3),
            "db_destroyed": destroyed,
            "ledger_unchanged": size_before == size_after and hash_before == hash_after,
            "ledger_size_bytes": size_after,
            "ledger_sha256_prefix": hash_after[:16] if hash_after else "",
            "decisions_replayed": decision_report["replayed_events"],
            "decisions_total": decision_report["decisions_total"],
            "decisions_ledger_unchanged": dsize_before == dsize_after and dhash_before == dhash_after,
            "garden_replayed": garden_report["replayed_events"],
            "garden_graphs_total": garden_report["graphs_total"],
            "garden_ledger_unchanged": gsize_before == gsize_after and ghash_before == ghash_after,
            "decision_metrics": ledger.get_impact_metrics(),
            "stats": stats,
        }

    if ui_dir.exists():
        app.mount("/static", StaticFiles(directory=str(ui_dir)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_ui():
        index_path = ui_dir / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="UI 资源未就绪: ui/index.html 不存在")
        return FileResponse(str(index_path), media_type="text/html; charset=utf-8")

    return app


app = create_app()
