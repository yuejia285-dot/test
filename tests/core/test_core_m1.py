import json
from pathlib import Path

import pytest

from companion_core.contracts.schemas import (
    EventType, ProposalStatus, RealityType, TemporalState,
)
from companion_core.core.compiler import MemoryCompiler
from companion_core.core.seed import seed_initial_memories
from companion_core.core.store import MemoryStore


@pytest.fixture
def store(tmp_path: Path):
    return MemoryStore(tmp_path / "data")


def test_seed_filters_and_temporal_history(store):
    assert seed_initial_memories(store) == 10
    assert seed_initial_memories(store) == 0
    assert len(store.list_atoms()) == 10
    simulated = store.list_atoms(reality=RealityType.SIMULATION)
    real = store.list_atoms(reality=RealityType.REAL_EVENT)
    assert [a.atom_id for a in simulated] == ["M06B_EXP08_STARGAZING_SIM"]
    assert simulated[0].atom_id not in {a.atom_id for a in real}
    atom = simulated[0]
    store.direct_user_mutation(atom, EventType.ATOM_SUPERSEDED, "归档旧推断")
    assert atom.atom_id not in {a.atom_id for a in store.list_atoms()}
    assert len(store.list_atoms(include_superseded=True)) == 10
    assert len(store.list_atoms(temporal=TemporalState.SUPERSEDED)) == 1
    history = store.get_atom_history(atom.atom_id)
    assert [e.event_type for e in history] == [EventType.ATOM_CREATED, EventType.ATOM_SUPERSEDED]
    assert history[-1].before_snapshot.lineage.version == 1
    assert history[-1].after_snapshot.lineage.version == 2


def test_proposal_gate_and_rejection(store):
    seed_initial_memories(store)
    original = store.get_atom("M02_COLLAB_CONSTITUTION")
    edited = original.model_copy(deep=True)
    edited.statement = "新的协作原则"
    proposal = store.submit_proposal(edited, "UPDATE", "建议调整")
    assert proposal.status == ProposalStatus.PENDING
    assert store.get_atom(original.atom_id) == original
    approved = store.approve_proposal(proposal.proposal_id, "本人确认")
    assert approved.lineage.version == original.lineage.version + 1
    assert store.get_atom(original.atom_id) == approved
    history = store.get_atom_history(original.atom_id)
    assert history[-1].event_type == EventType.PROPOSAL_APPROVED
    assert history[-1].before_snapshot == original
    assert history[-1].after_snapshot == approved
    rejected_edit = approved.model_copy(deep=True)
    rejected_edit.statement = "不采用的修改"
    rejected = store.submit_proposal(rejected_edit, "UPDATE", "另一个建议")
    assert store.reject_proposal(rejected.proposal_id, "不采用").status == ProposalStatus.REJECTED
    assert store.get_atom(original.atom_id) == approved
    assert store.get_atom_history(original.atom_id)[-1].event_type == EventType.PROPOSAL_REJECTED
    with pytest.raises(ValueError):
        store.approve_proposal(rejected.proposal_id)


def test_disaster_recovery_from_ledger_only(store):
    seed_initial_memories(store)
    atom = store.get_atom("M01_FREEDOM_AND_VISION")
    atom.statement += "；本人补充"
    atom = store.direct_user_mutation(atom, EventType.ATOM_UPDATED, "用户补充")
    for outcome in ("approve", "reject", "pending"):
        edit = atom.model_copy(deep=True)
        edit.statement += f"；{outcome} 建议"
        p = store.submit_proposal(edit, "UPDATE", outcome)
        if outcome == "approve":
            atom = store.approve_proposal(p.proposal_id)
        elif outcome == "reject":
            store.reject_proposal(p.proposal_id)
    queries = ["观星", "自由", "协作原则", "记忆选择权", '引号" OR *', "AI", "暂停"]
    atoms = store.list_atoms(include_superseded=True)
    proposals = store.list_proposals()
    histories = {a.atom_id: store.get_atom_history(a.atom_id) for a in atoms}
    matches = {q: store.list_atoms(q=q) for q in queries}
    ledger = store.jsonl_path.read_text(encoding="utf-8")
    store.db_path.unlink()  # All connections must already be closed on Windows.
    assert not store.db_path.exists()
    report = store.rebuild_index_from_jsonl()
    assert report["replayed_events"] == store.get_stats()["events_count"]
    assert report["pending_proposals"] == 1
    assert store.list_atoms(include_superseded=True) == atoms
    assert store.list_proposals() == proposals
    assert {a.atom_id: store.get_atom_history(a.atom_id) for a in atoms} == histories
    assert {q: store.list_atoms(q=q) for q in queries} == matches
    assert matches["观星"] and matches["记忆选择权"]
    assert store.jsonl_path.read_text(encoding="utf-8") == ledger


def test_projections(store, tmp_path):
    seed_initial_memories(store)
    compiler = MemoryCompiler()
    atoms = store.list_atoms()
    full = compiler.compile_projection(atoms, "P-Full")
    flat = compiler.compile_projection(atoms, "P-Flat")
    guard = compiler.compile_projection(atoms, "P-Guard")
    assert "Memory IR v0.3" in full.content and "SIMULATION" in full.content
    assert flat.char_count == len(flat.content) <= 1800
    data = json.loads(guard.content)
    assert data["blocked_effects"] and data["scoped_constraints"]
    assert data["simulation_atoms"] == ["M06B_EXP08_STARGAZING_SIM"]
    paths = compiler.export_projections(atoms, tmp_path / "exports")
    assert [p.name for p in paths] == ["P_Full.md", "P_Flat.md", "P_Guard.json"]
    assert paths[2].read_text(encoding="utf-8") == guard.content


def test_torn_tail_is_preserved(store):
    seed_initial_memories(store)
    with store.jsonl_path.open("a", encoding="utf-8") as f:
        f.write('{"event_id":')
    with pytest.warns(RuntimeWarning):
        store.rebuild_index_from_jsonl()
    assert store.get_stats()["atoms_total"] == 10
    atom = store.get_atom("M01_FREEDOM_AND_VISION")
    with pytest.warns(RuntimeWarning):
        store.direct_user_mutation(atom, EventType.ATOM_UPDATED, "续写")
    with pytest.warns(RuntimeWarning):
        store.rebuild_index_from_jsonl()
    assert store.get_atom(atom.atom_id).lineage.version == 2
