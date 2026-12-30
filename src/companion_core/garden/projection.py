"""Rebuild the disposable garden view from append-only graph snapshots."""
import json
import os
from pathlib import Path
import uuid
import warnings

from companion_core.contracts.garden_schemas import ThoughtGraph


def refresh_garden(conn, data_dir: Path) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS thought_graphs (graph_id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT, updated_at TEXT)")
    conn.execute("DELETE FROM thought_graphs")
    path = data_dir / "garden.jsonl"
    if not path.exists():
        return 0
    count = 0
    with path.open("rb") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                event = json.loads(line.decode("utf-8"))
                graph = ThoughtGraph.model_validate(event["graph"])
            except (ValueError, KeyError, TypeError) as exc:
                warnings.warn(f"Skipping invalid garden line {number}: {exc}", RuntimeWarning)
                continue
            put_graph(conn, graph)
            count += 1
    return count


def put_graph(conn, graph: ThoughtGraph):
    conn.execute("INSERT OR REPLACE INTO thought_graphs VALUES (?, ?, ?, ?)",
                 (graph.graph_id, graph.model_dump_json(), graph.status.value, graph.updated_at))


def append_graph(data_dir: Path, graph: ThoughtGraph, event_type: str, reason: str):
    path = data_dir / "garden.jsonl"
    prefix = ""
    if path.exists() and path.stat().st_size:
        with path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                prefix = "\n"
    event = {"event_id": str(uuid.uuid4()), "event_type": event_type, "reason": reason,
             "timestamp": graph.updated_at, "graph": graph.model_dump(mode="json")}
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(prefix + json.dumps(event, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
