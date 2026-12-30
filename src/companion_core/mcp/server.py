"""Local MCP interface for the memory store. Standard output belongs to stdio."""
import json
import os
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP

from companion_core.contracts.schemas import (
    EventType, Grounding, MemoryAtom, Modality, Namespace, ProposalStatus,
    RealityType, TemporalState, Tier,
)
from companion_core.core.compiler import MemoryCompiler
from companion_core.core.seed import seed_initial_memories
from companion_core.core.store import MemoryStore, now


def default_data_dir() -> Path:
    configured = os.environ.get("COMPANION_DATA_DIR")
    return Path(configured).expanduser() if configured else Path(__file__).resolve().parents[3] / "data"


def create_mcp_server(data_dir: Path | None = None) -> FastMCP:
    store = MemoryStore(Path(data_dir) if data_dir is not None else default_data_dir())
    seed_initial_memories(store)
    compiler = MemoryCompiler()
    server = FastMCP("companion-memory")

    def shared_atoms():
        return [a for a in store.list_atoms() if a.grounding.shareable]

    def context(tier):
        return compiler.compile_projection(shared_atoms(), tier).content

    @server.tool()
    def get_memory_context(tier: Tier = "P-Flat") -> str:
        """获取当前可分享的记忆、价值锚点、暂停边界与模拟隔离规则。深度讨论可选 P-Full。"""
        return context(tier)

    @server.tool()
    def search_memories(query: str, include_superseded: bool = False) -> str:
        """按关键词检索记忆，返回原子编号、类别、来源类型、时间状态、标题和陈述。"""
        atoms = store.list_atoms(q=query, include_superseded=include_superseded)
        rows = [{"atom_id": a.atom_id, "modality": a.modality.value, "reality": a.grounding.reality.value,
                 "temporal": a.grounding.temporal.value, "title": a.title, "statement": a.statement}
                for a in atoms if a.grounding.shareable]
        return json.dumps(rows, ensure_ascii=False, indent=2)

    @server.tool()
    def get_memory_history(atom_id: str) -> str:
        """查看记忆完整演化时间轴，包括提案、审批和前后快照。"""
        atom = store.get_atom(atom_id)
        history = store.get_atom_history(atom_id)
        if (atom and not atom.grounding.shareable) or any(
            snapshot and not snapshot.grounding.shareable
            for event in history for snapshot in (event.before_snapshot, event.after_snapshot)
        ):
            return "该记忆的历史不可分享。"
        # Submitted/rejected proposals carry their atom inside the event reason.
        visible = []
        for event in history:
            if event.event_type in (EventType.PROPOSAL_SUBMITTED, EventType.PROPOSAL_APPROVED, EventType.PROPOSAL_REJECTED):
                from companion_core.contracts.schemas import ChangeProposal
                if not ChangeProposal.model_validate_json(event.reason).proposed_atom.grounding.shareable:
                    continue
            visible.append(event.model_dump(mode="json"))
        return json.dumps(visible, ensure_ascii=False, indent=2)

    @server.tool()
    def propose_memory_update(
        atom_id: str, title: str, namespace: str, modality: str, statement: str, reason: str,
        action: Literal["CREATE", "UPDATE", "CHANGE_TEMPORAL", "SUPERSEDE"] = "UPDATE",
        reality: str = "REAL_EVENT", temporal: str = "ACTIVE",
    ) -> str:
        """提出记忆变更，进入待审队列；不会修改生效记忆。向用户展示提案并等待明确决定。"""
        if not reason.strip():
            raise ValueError("reason 不能为空")
        existing = store.get_atom(atom_id)
        if action != "CREATE" and existing is None:
            raise ValueError("更新目标不存在")
        if existing and not existing.grounding.shareable:
            raise ValueError("该记忆不可分享")
        stamp = now()
        if existing and action != "CREATE":
            atom = existing.model_copy(deep=True)
            atom.title, atom.namespace, atom.modality, atom.statement = title, Namespace(namespace), Modality(modality), statement
            # Defaults must not silently turn a simulation into an event or resume a pause.
            requested_reality, requested_temporal = RealityType(reality), TemporalState(temporal)
            if requested_reality != RealityType.REAL_EVENT:
                atom.grounding.reality = requested_reality
            if action == "CHANGE_TEMPORAL" or requested_temporal != TemporalState.ACTIVE:
                atom.grounding.temporal = requested_temporal
            if action == "SUPERSEDE":
                atom.grounding.temporal = TemporalState.SUPERSEDED
            atom.updated_at = stamp
        else:
            atom = MemoryAtom(atom_id=atom_id, title=title, namespace=Namespace(namespace), modality=Modality(modality),
                              statement=statement, grounding=Grounding(reality=RealityType(reality),
                              temporal=TemporalState(temporal), source="MCP conversation proposal", recorded_date=stamp[:10]),
                              updated_at=stamp)
        proposal = store.submit_proposal(atom, action, reason, proposer="mcp")
        return json.dumps({"proposal_id": proposal.proposal_id, "status": proposal.status.value,
                           "action": proposal.action, "target_atom_id": proposal.target_atom_id,
                           "statement": atom.statement, "reason": proposal.reason}, ensure_ascii=False, indent=2)

    @server.tool()
    def list_pending_proposals() -> str:
        """列出可分享的待审记忆提案，供用户在对话中审阅。"""
        rows = [{"proposal_id": p.proposal_id, "action": p.action, "target_atom_id": p.target_atom_id,
                 "title": p.proposed_atom.title, "statement": p.proposed_atom.statement, "reason": p.reason}
                for p in store.list_proposals(ProposalStatus.PENDING) if p.proposed_atom.grounding.shareable]
        return json.dumps(rows, ensure_ascii=False, indent=2)

    @server.tool()
    def review_proposal(proposal_id: str, decision: Literal["APPROVE", "REJECT"], review_note: str = "") -> str:
        """仅在用户明确同意或拒绝该提案后调用。批准会使记忆生效，拒绝仅保留审阅记录。"""
        proposal = next((p for p in store.list_proposals() if p.proposal_id == proposal_id), None)
        if proposal is None:
            raise ValueError("提案不存在")
        if not proposal.proposed_atom.grounding.shareable:
            raise ValueError("该提案不可分享")
        if decision == "APPROVE":
            atom = store.approve_proposal(proposal_id, review_note)
            result = {"proposal_id": proposal_id, "status": "APPROVED", "atom": atom.model_dump(mode="json")}
        elif decision == "REJECT":
            rejected = store.reject_proposal(proposal_id, review_note)
            result = {"proposal_id": proposal_id, "status": rejected.status.value}
        else:
            raise ValueError("无效的审阅决定")
        return json.dumps(result, ensure_ascii=False, indent=2)

    @server.resource("companion://memory/p-flat", mime_type="text/plain")
    def memory_flat() -> str:
        return context("P-Flat")

    @server.resource("companion://memory/stats", mime_type="application/json")
    def memory_stats() -> str:
        return json.dumps(store.get_stats(), ensure_ascii=False)

    return server
