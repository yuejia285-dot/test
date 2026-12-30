from contextlib import contextmanager
from pathlib import Path
import sqlite3

from companion_core.contracts.garden_schemas import GraphStatus, ThoughtGraph
from companion_core.core.store import now
from .projection import append_graph, put_graph, refresh_garden


class GardenStore:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "index.db"
        self.jsonl_path = self.data_dir / "garden.jsonl"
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

    def init_or_load(self) -> None:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refresh_garden(conn, self.data_dir)

    @staticmethod
    def _get(conn, graph_id):
        row = conn.execute("SELECT body FROM thought_graphs WHERE graph_id=?", (graph_id,)).fetchone()
        return ThoughtGraph.model_validate_json(row[0]) if row else None

    @staticmethod
    def _validate(graph):
        ids = {n.node_id for n in graph.nodes}
        if len(ids) != len(graph.nodes):
            raise ValueError("Duplicate node ID")
        parents = {n.node_id: n.parent_id for n in graph.nodes}
        for node in graph.nodes:
            seen = {node.node_id}
            parent = node.parent_id
            while parent is not None:
                if parent not in parents or parent in seen:
                    raise ValueError("Invalid parent path")
                seen.add(parent)
                parent = parents[parent]
        if any(e.source_id not in ids or e.target_id not in ids for e in graph.edges):
            raise ValueError("Edge references an unknown node")

    def _write(self, conn, graph, event_type, reason):
        graph = ThoughtGraph.model_validate(graph.model_dump())
        self._validate(graph)
        graph.updated_at = now()
        append_graph(self.data_dir, graph, event_type, reason)
        put_graph(conn, graph)
        return graph

    def save_graph(self, graph: ThoughtGraph, event_reason: str = "") -> ThoughtGraph:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refresh_garden(conn, self.data_dir)
            before = self._get(conn, graph.graph_id)
            if before is None:
                kind = "GRAPH_CREATED"
            elif before.status != graph.status:
                kind = "STATUS_CHANGED"
            elif len(before.nodes) != len(graph.nodes):
                kind = "NODES_GROWN"
            else:
                kind = "GRAPH_UPDATED"
            return self._write(conn, graph, kind, event_reason)

    def get_graph(self, graph_id: str) -> ThoughtGraph | None:
        with self._connection() as conn:
            return self._get(conn, graph_id)

    def list_graphs(self, status: GraphStatus | None = None) -> list[ThoughtGraph]:
        with self._connection() as conn:
            if status is None:
                rows = conn.execute("SELECT body FROM thought_graphs ORDER BY updated_at DESC, rowid DESC")
            else:
                rows = conn.execute("SELECT body FROM thought_graphs WHERE status=? ORDER BY updated_at DESC, rowid DESC",
                                    (GraphStatus(status).value,))
            return [ThoughtGraph.model_validate_json(row[0]) for row in rows]

    def update_graph(self, graph_id: str, update, reason: str, event_type: str) -> ThoughtGraph:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refresh_garden(conn, self.data_dir)
            graph = self._get(conn, graph_id)
            if graph is None:
                raise KeyError(graph_id)
            before = graph.model_copy(deep=True)
            changed = update(graph)
            if changed is False:
                return graph
            if before.status != graph.status and len(before.nodes) < len(graph.nodes):
                intermediate = graph.model_copy(deep=True)
                intermediate.status = before.status
                self._write(conn, intermediate, "NODES_GROWN", reason)
                event_type = "STATUS_CHANGED"
            return self._write(conn, graph, event_type, reason)

    def toggle_dismiss(self, graph_id: str, node_id: str, dismissed: bool) -> ThoughtGraph:
        def change(graph):
            node = next((n for n in graph.nodes if n.node_id == node_id), None)
            if node is None:
                raise KeyError(node_id)
            if node.dismissed == dismissed:
                return False
            node.dismissed = dismissed
        return self.update_graph(graph_id, change, "折起节点" if dismissed else "恢复节点", "NODE_DISMISSED" if dismissed else "NODE_RESTORED")

    def rebuild_from_jsonl(self) -> dict:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            events = refresh_garden(conn, self.data_dir)
            graphs = conn.execute("SELECT count(*) FROM thought_graphs").fetchone()[0]
        return {"replayed_events": events, "graphs_total": graphs}
