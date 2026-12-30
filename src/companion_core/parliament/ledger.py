from pathlib import Path
import threading

from companion_core.contracts.schemas import (
    ChangeProposal, Grounding, MemoryAtom, Modality, Namespace, RealityType,
)
from companion_core.contracts.parliament_schemas import (
    BrainOpinion, DecisionRecord, DecisionStatus, DivergenceSummary, GateVerdict,
    MemoryRating, PriorSnapshot, ProjectionTier,
)
from companion_core.core.store import MemoryStore, new_id, now
from .decision_projection import append_decision, refresh_decisions


class DecisionLedger:
    def __init__(self, data_dir: Path, store: MemoryStore | None = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = store
        self._index = MemoryStore(self.data_dir)
        self._lock = threading.RLock()
        self.init_or_load()

    def init_or_load(self) -> None:
        with self._index._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refresh_decisions(conn, self.data_dir)

    @staticmethod
    def _get(conn, decision_id):
        row = conn.execute("SELECT body FROM decisions WHERE decision_id=?", (decision_id,)).fetchone()
        return DecisionRecord.model_validate_json(row[0]) if row else None

    def _write(self, conn, record):
        record.updated_at = now()
        append_decision(self.data_dir, record)
        conn.execute("INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?)",
                     (record.decision_id, record.model_dump_json(), record.status.value, record.created_at))
        return record

    def lock_prior(self, topic: str, question: str, prior_leaning: str, core_reason: str,
                   project_scope: str = "life_companion", time_budget_min: int | None = None) -> DecisionRecord:
        if not prior_leaning.strip() or not core_reason.strip():
            raise ValueError("事前倾向与理由不能为空")
        stamp = now()
        prior = PriorSnapshot(prior_leaning=prior_leaning, core_reason=core_reason,
                              time_budget_min=time_budget_min, locked_at=stamp)
        record = DecisionRecord(decision_id=new_id(), created_at=stamp, updated_at=stamp,
                                status=DecisionStatus.PRIOR_LOCKED, topic=topic, question=question,
                                project_scope=project_scope, prior=prior)
        with self._index._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refresh_decisions(conn, self.data_dir)
            return self._write(conn, record)

    def get_decision(self, decision_id: str) -> DecisionRecord | None:
        with self._index._connection() as conn:
            return self._get(conn, decision_id)

    def list_decisions(self, status: DecisionStatus | None = None) -> list[DecisionRecord]:
        with self._index._connection() as conn:
            if status is None:
                rows = conn.execute("SELECT body FROM decisions ORDER BY created_at DESC, rowid DESC")
            else:
                rows = conn.execute("SELECT body FROM decisions WHERE status=? ORDER BY created_at DESC, rowid DESC",
                                    (DecisionStatus(status).value,))
            return [DecisionRecord.model_validate_json(r[0]) for r in rows]

    def save_deliberation(self, decision_id: str, tier: ProjectionTier, skeptic: BrainOpinion | None,
                          explorer: BrainOpinion | None, divergence: DivergenceSummary | None,
                          gate_verdict: GateVerdict | None,
                          manual_prompt_bundle: dict[str, str] | None = None) -> DecisionRecord:
        if tier not in ("P-Full", "P-Flat"):
            raise ValueError("Invalid projection tier")
        with self._index._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refresh_decisions(conn, self.data_dir)
            r = self._get(conn, decision_id)
            if not r or not r.prior.locked_at or r.status == DecisionStatus.CLOSED:
                raise ValueError("Decision must have an open locked prior")
            r.status = DecisionStatus.DELIBERATED
            r.projection_tier_used, r.skeptic_opinion, r.explorer_opinion = tier, skeptic, explorer
            r.divergence, r.gate_verdict, r.manual_prompt_bundle = divergence, gate_verdict, manual_prompt_bundle
            return self._write(conn, r)

    def close_decision(self, decision_id: str, final_decision: str, final_reason: str,
                       conclusion_changed: bool, factors_changed: bool, memory_rating: MemoryRating,
                       new_factors_noted: list[str] | None = None,
                       promote_to_proposal: bool = False) -> tuple[DecisionRecord, ChangeProposal | None]:
        with self._lock:
            r = self.get_decision(decision_id)
            if not r or not r.prior.locked_at or r.status == DecisionStatus.CLOSED:
                raise ValueError("Decision must have an open locked prior")
            rating = MemoryRating(memory_rating)
            proposal = None
            if promote_to_proposal and self.store is not None:
                stamp = now()
                atom = MemoryAtom(atom_id="D_" + decision_id, title=r.topic, namespace=Namespace.cognition,
                                  modality=Modality.DECISION, statement=final_decision + "；理由：" + final_reason,
                                  grounding=Grounding(reality=RealityType.REAL_EVENT, source="decision:" + decision_id,
                                                      recorded_date=stamp[:10], scope=r.project_scope),
                                  updated_at=stamp)
                proposal = self.store.submit_proposal(atom, "CREATE", "用户归档决策，申请记忆审批", proposer="parliament")
            with self._index._connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                refresh_decisions(conn, self.data_dir)
                r = self._get(conn, decision_id)
                if r.status == DecisionStatus.CLOSED:
                    raise ValueError("Decision already closed")
                r.status, r.final_decision, r.final_reason = DecisionStatus.CLOSED, final_decision, final_reason
                r.conclusion_changed, r.factors_changed, r.memory_rating = conclusion_changed, factors_changed, rating
                r.new_factors_noted = new_factors_noted or []
                r.promoted_proposal_id = proposal.proposal_id if proposal else None
                r.closed_at = now()
                return self._write(conn, r), proposal

    def get_impact_metrics(self) -> dict:
        records = self.list_decisions()
        closed = [r for r in records if r.status == DecisionStatus.CLOSED]
        factors = sum(r.factors_changed is True for r in closed)
        helpful = sum(r.memory_rating == MemoryRating.HELPFUL for r in closed)
        noise = sum(r.memory_rating == MemoryRating.NOISE for r in closed)
        return {"total_decisions": len(records), "closed_decisions": len(closed),
                "factors_changed_count": factors, "factors_changed_rate": factors / len(closed) if closed else 0.0,
                "conclusion_changed_count": sum(r.conclusion_changed is True for r in closed),
                "memory_helpful_count": helpful, "memory_noise_count": noise,
                "memory_disturbance_rate": noise / (helpful + noise) if helpful + noise else 0.0,
                "gate_blocked_count": sum(r.gate_verdict is not None and r.gate_verdict.status == "BLOCKED" for r in records)}

    def rebuild_decisions_from_jsonl(self) -> dict:
        with self._index._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            count = refresh_decisions(conn, self.data_dir)
            decisions = conn.execute("SELECT count(*) FROM decisions").fetchone()[0]
        return {"replayed_events": count, "decisions_total": decisions}
