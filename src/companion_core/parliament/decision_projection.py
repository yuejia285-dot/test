"""SQLite projection of the append-only decision snapshots."""
import json
import os
from pathlib import Path
import uuid
import warnings

from companion_core.contracts.parliament_schemas import DecisionRecord


def refresh_decisions(conn, data_dir: Path):
    conn.execute("CREATE TABLE IF NOT EXISTS decisions (decision_id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT, created_at TEXT)")
    conn.execute("DELETE FROM decisions")
    path = data_dir / "decisions.jsonl"
    if not path.exists():
        return 0
    count = 0
    with path.open("rb") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                event = json.loads(line.decode("utf-8"))
                record = DecisionRecord.model_validate(event["record"])
                if event["status"] != record.status.value:
                    raise ValueError("Decision status mismatch")
            except (ValueError, KeyError, TypeError) as exc:
                warnings.warn(f"Skipping invalid decision line {number}: {exc}", RuntimeWarning)
                continue
            conn.execute("INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?)",
                         (record.decision_id, record.model_dump_json(), record.status.value, record.created_at))
            count += 1
    return count


def append_decision(data_dir: Path, record: DecisionRecord):
    path = data_dir / "decisions.jsonl"
    prefix = ""
    if path.exists() and path.stat().st_size:
        with path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                prefix = "\n"
    event = {"event_id": str(uuid.uuid4()), "status": record.status.value,
             "timestamp": record.updated_at, "record": record.model_dump(mode="json")}
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(prefix + json.dumps(event, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
