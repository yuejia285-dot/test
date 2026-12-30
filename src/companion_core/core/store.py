"""Append-only JSONL ledger with a disposable SQLite projection.

Proposal events encode the complete ChangeProposal in reason, preserving the
frozen event schema. Other events use reason as ordinary human text.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import time
import uuid
import warnings

from companion_core.contracts.schemas import (
    Action, ChangeProposal, EventType, MemoryAtom, MemoryEvent, Modality,
    Namespace, ProposalStatus, RealityType, TemporalState,
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


class MemoryStore:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.data_dir / "events.jsonl"
        self.db_path = self.data_dir / "index.db"
        self.init_or_load()

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _schema(conn):
        conn.execute("CREATE TABLE IF NOT EXISTS atoms (atom_id TEXT PRIMARY KEY, body TEXT NOT NULL, namespace TEXT, modality TEXT, reality TEXT, temporal TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS proposals (proposal_id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS events (event_id TEXT PRIMARY KEY, body TEXT NOT NULL, atom_id TEXT, timestamp TEXT)")
        conn.execute("CREATE INDEX IF NOT EXISTS events_atom ON events(atom_id, timestamp)")
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS atoms_fts USING fts5(atom_id, title, statement, quotes, tokenize='trigram')")

    def _ledger(self) -> list[MemoryEvent]:
        if not self.jsonl_path.exists():
            return []
        events = []
        with self.jsonl_path.open("rb") as f:
            for number, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    events.append(MemoryEvent.model_validate_json(line.decode("utf-8")))
                except ValueError as exc:
                    warnings.warn(f"Skipping invalid ledger line {number}: {exc}", RuntimeWarning)
        return events

    def _append(self, event: MemoryEvent):
        # Preserve even a torn final record; start the next record on a new line.
        needs_newline = False
        if self.jsonl_path.exists() and self.jsonl_path.stat().st_size:
            with self.jsonl_path.open("rb") as f:
                f.seek(-1, os.SEEK_END)
                needs_newline = f.read(1) != b"\n"
        with self.jsonl_path.open("a", encoding="utf-8", newline="\n") as f:
            if needs_newline:
                f.write("\n")
            f.write(event.model_dump_json() + "\n")
            f.flush()
            os.fsync(f.fileno())

    @staticmethod
    def _put_atom(conn, atom):
        g = atom.grounding
        conn.execute("INSERT OR REPLACE INTO atoms VALUES (?, ?, ?, ?, ?, ?)",
                     (atom.atom_id, atom.model_dump_json(), atom.namespace.value,
                      atom.modality.value, g.reality.value, g.temporal.value))
        conn.execute("DELETE FROM atoms_fts WHERE atom_id = ?", (atom.atom_id,))
        conn.execute("INSERT INTO atoms_fts VALUES (?, ?, ?, ?)",
                     (atom.atom_id, atom.title, atom.statement, "\n".join(atom.quotes)))

    @classmethod
    def _apply(cls, conn, event):
        if event.event_type in (EventType.PROPOSAL_SUBMITTED, EventType.PROPOSAL_APPROVED, EventType.PROPOSAL_REJECTED):
            proposal = ChangeProposal.model_validate_json(event.reason)
            conn.execute("INSERT OR REPLACE INTO proposals VALUES (?, ?, ?)",
                         (proposal.proposal_id, proposal.model_dump_json(), proposal.status.value))
        if event.event_type not in (EventType.PROPOSAL_SUBMITTED, EventType.PROPOSAL_REJECTED) and event.after_snapshot:
            cls._put_atom(conn, event.after_snapshot)
        conn.execute("INSERT INTO events VALUES (?, ?, ?, ?)",
                     (event.event_id, event.model_dump_json(), event.atom_id, event.timestamp))

    def _sync(self, conn):
        # Replay missing records after a crash between append and SQLite commit.
        known = {row[0] for row in conn.execute("SELECT event_id FROM events")}
        for event in self._ledger():
            if event.event_id not in known:
                self._apply(conn, event)
                known.add(event.event_id)

    def init_or_load(self) -> None:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._schema(conn)
            self._sync(conn)
            if (self.data_dir / "decisions.jsonl").exists():
                from companion_core.parliament.decision_projection import refresh_decisions
                refresh_decisions(conn, self.data_dir)
            if (self.data_dir / "garden.jsonl").exists():
                from companion_core.garden.projection import refresh_garden
                refresh_garden(conn, self.data_dir)

    @staticmethod
    def _get(conn, atom_id):
        row = conn.execute("SELECT body FROM atoms WHERE atom_id = ?", (atom_id,)).fetchone()
        return MemoryAtom.model_validate_json(row[0]) if row else None

    def get_atom(self, atom_id: str) -> MemoryAtom | None:
        with self._connection() as conn:
            return self._get(conn, atom_id)

    def list_atoms(self, namespace: Namespace | None = None, modality: Modality | None = None,
                   reality: RealityType | None = None, temporal: TemporalState | None = None,
                   include_superseded: bool = False, q: str | None = None) -> list[MemoryAtom]:
        clauses, args = [], []
        for field, value in (("namespace", namespace), ("modality", modality), ("reality", reality), ("temporal", temporal)):
            if value is not None:
                clauses.append(f"a.{field} = ?")
                args.append(value.value if hasattr(value, "value") else value)
        if not include_superseded and temporal != TemporalState.SUPERSEDED:
            clauses.append("a.temporal != ?")
            args.append(TemporalState.SUPERSEDED.value)
        if q and q.strip():
            term = q.strip()
            if len(term) >= 3 and "\x00" not in term:
                clauses.append("a.atom_id IN (SELECT atom_id FROM atoms_fts WHERE atoms_fts MATCH ?)")
                args.append('"' + term.replace('"', '""') + '"')
            else:
                clauses.append("EXISTS (SELECT 1 FROM atoms_fts f WHERE f.atom_id=a.atom_id AND (instr(f.atom_id, ?) OR instr(f.title, ?) OR instr(f.statement, ?) OR instr(f.quotes, ?)))")
                args.extend([term] * 4)
        sql = "SELECT a.body FROM atoms a" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY a.atom_id"
        with self._connection() as conn:
            return [MemoryAtom.model_validate_json(row[0]) for row in conn.execute(sql, args)]

    def get_atom_history(self, atom_id: str) -> list[MemoryEvent]:
        with self._connection() as conn:
            rows = conn.execute("SELECT body FROM events WHERE atom_id=? ORDER BY timestamp, rowid", (atom_id,))
            return [MemoryEvent.model_validate_json(row[0]) for row in rows]

    def list_recent_events(self, limit: int = 50) -> list[MemoryEvent]:
        with self._connection() as conn:
            rows = conn.execute("SELECT body FROM events ORDER BY timestamp DESC, rowid DESC LIMIT ?", (max(0, limit),))
            return [MemoryEvent.model_validate_json(row[0]) for row in rows]

    def _record(self, conn, event):
        self._append(event)
        self._apply(conn, event)

    @staticmethod
    def _prepare(atom, before, reason):
        atom = atom.model_copy(deep=True)
        atom.lineage.version = before.lineage.version + 1 if before else 1
        atom.lineage.change_reason = reason
        atom.updated_at = now()
        return atom

    def direct_user_mutation(self, atom: MemoryAtom, event_type: EventType, reason: str) -> MemoryAtom:
        event_type = EventType(event_type)
        if event_type not in (EventType.ATOM_CREATED, EventType.ATOM_UPDATED, EventType.TEMPORAL_CHANGED, EventType.ATOM_SUPERSEDED):
            raise ValueError("Expected an atom mutation event")
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._sync(conn)
            before = self._get(conn, atom.atom_id)
            if (event_type == EventType.ATOM_CREATED) != (before is None):
                raise ValueError("Creation requires a new atom; mutations require an existing atom")
            after = self._prepare(atom, before, reason)
            if event_type == EventType.ATOM_SUPERSEDED:
                after.grounding.temporal = TemporalState.SUPERSEDED
            event = MemoryEvent(event_id=new_id(), timestamp=now(), event_type=event_type,
                                atom_id=atom.atom_id, actor="user", reason=reason,
                                before_snapshot=before, after_snapshot=after)
            self._record(conn, event)
            return after

    def submit_proposal(self, proposed_atom: MemoryAtom, action: Action, reason: str,
                        proposer: str = "agent") -> ChangeProposal:
        proposal = ChangeProposal(proposal_id=new_id(), created_at=now(), action=action,
                                  target_atom_id=proposed_atom.atom_id, proposed_atom=proposed_atom,
                                  reason=reason, proposer=proposer)
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._sync(conn)
            self._check_action(proposal, self._get(conn, proposal.target_atom_id))
            self._record(conn, MemoryEvent(event_id=new_id(), timestamp=now(), event_type=EventType.PROPOSAL_SUBMITTED,
                         atom_id=proposal.target_atom_id, actor=proposer, reason=proposal.model_dump_json(),
                         proposal_id=proposal.proposal_id))
        return proposal

    @staticmethod
    def _check_action(proposal, before):
        if (proposal.action == "CREATE") != (before is None):
            raise ValueError("CREATE requires a new atom; other actions require an existing atom")

    def list_proposals(self, status: ProposalStatus | None = None) -> list[ChangeProposal]:
        with self._connection() as conn:
            if status is None:
                rows = conn.execute("SELECT body FROM proposals ORDER BY rowid")
            else:
                rows = conn.execute("SELECT body FROM proposals WHERE status=? ORDER BY rowid", (ProposalStatus(status).value,))
            return [ChangeProposal.model_validate_json(row[0]) for row in rows]

    @staticmethod
    def _pending(conn, proposal_id):
        row = conn.execute("SELECT body FROM proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if not row:
            raise KeyError(proposal_id)
        proposal = ChangeProposal.model_validate_json(row[0])
        if proposal.status != ProposalStatus.PENDING:
            raise ValueError("Proposal already reviewed")
        return proposal

    def approve_proposal(self, proposal_id: str, review_note: str = "") -> MemoryAtom:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._sync(conn)
            p = self._pending(conn, proposal_id)
            before = self._get(conn, p.target_atom_id)
            self._check_action(p, before)
            after = self._prepare(p.proposed_atom, before, p.reason)
            if p.action == "SUPERSEDE":
                after.grounding.temporal = TemporalState.SUPERSEDED
            p.status, p.reviewed_at, p.review_note = ProposalStatus.APPROVED, now(), review_note
            self._record(conn, MemoryEvent(event_id=new_id(), timestamp=now(), event_type=EventType.PROPOSAL_APPROVED,
                         atom_id=p.target_atom_id, actor="user", reason=p.model_dump_json(),
                         before_snapshot=before, after_snapshot=after, proposal_id=p.proposal_id))
            return after

    def reject_proposal(self, proposal_id: str, review_note: str = "") -> ChangeProposal:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._sync(conn)
            p = self._pending(conn, proposal_id)
            p.status, p.reviewed_at, p.review_note = ProposalStatus.REJECTED, now(), review_note
            self._record(conn, MemoryEvent(event_id=new_id(), timestamp=now(), event_type=EventType.PROPOSAL_REJECTED,
                         atom_id=p.target_atom_id, actor="user", reason=p.model_dump_json(), proposal_id=p.proposal_id))
            return p

    def rebuild_index_from_jsonl(self) -> dict:
        start = time.perf_counter()
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DROP TABLE IF EXISTS atoms_fts")
            self._schema(conn)
            for table in ("atoms_fts", "atoms", "proposals", "events"):
                conn.execute(f"DELETE FROM {table}")
            events = self._ledger()
            for event in events:
                self._apply(conn, event)
            if (self.data_dir / "decisions.jsonl").exists():
                from companion_core.parliament.decision_projection import refresh_decisions
                refresh_decisions(conn, self.data_dir)
            if (self.data_dir / "garden.jsonl").exists():
                from companion_core.garden.projection import refresh_garden
                refresh_garden(conn, self.data_dir)
            active = conn.execute("SELECT count(*) FROM atoms WHERE temporal='ACTIVE'").fetchone()[0]
            pending = conn.execute("SELECT count(*) FROM proposals WHERE status='PENDING'").fetchone()[0]
        return {"replayed_events": len(events), "active_atoms": active, "pending_proposals": pending,
                "elapsed_ms": (time.perf_counter() - start) * 1000}

    def get_stats(self) -> dict:
        with self._connection() as conn:
            count = lambda table, where="": conn.execute(f"SELECT count(*) FROM {table} {where}").fetchone()[0]
            return {"events_count": count("events"), "atoms_total": count("atoms"),
                    "active_count": count("atoms", "WHERE temporal='ACTIVE'"),
                    "occluded_count": count("atoms", "WHERE temporal='OCCLUDED'"),
                    "superseded_count": count("atoms", "WHERE temporal='SUPERSEDED'"),
                    "pending_proposals_count": count("proposals", "WHERE status='PENDING'"),
                    "db_path": str(self.db_path), "jsonl_path": str(self.jsonl_path)}
