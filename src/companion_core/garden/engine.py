import asyncio
from difflib import SequenceMatcher
import json
import re

import httpx

from companion_core.contracts.garden_schemas import (
    EdgeKind, GardenProviderConfig, GraphMode, GraphStatus, NodeKind, ProviderType,
    ThoughtEdge, ThoughtGraph, ThoughtNode,
)
from companion_core.core.compiler import MemoryCompiler
from companion_core.core.store import MemoryStore, new_id, now
from .providers import continuation_cards, mock_cards, request_cards
from .store import GardenStore


class GardenEngine:
    def __init__(self, memory_store: MemoryStore, garden_store: GardenStore):
        self.memory_store = memory_store
        self.garden_store = garden_store
        self.config_path = garden_store.data_dir / "garden_config.json"

    def load_config(self) -> GardenProviderConfig:
        if not self.config_path.exists():
            return GardenProviderConfig()
        return GardenProviderConfig.model_validate_json(self.config_path.read_text(encoding="utf-8"))

    def save_config(self, cfg: GardenProviderConfig) -> GardenProviderConfig:
        cfg = GardenProviderConfig.model_validate(cfg.model_dump())
        self.config_path.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
        return cfg

    @staticmethod
    def _path(graph: ThoughtGraph, node_id: str) -> list[ThoughtNode]:
        by_id = {n.node_id: n for n in graph.nodes}
        path, seen = [], set()
        while node_id is not None:
            if node_id in seen or node_id not in by_id:
                raise ValueError("Invalid thought path")
            seen.add(node_id)
            node = by_id[node_id]
            if node.dismissed:
                raise ValueError("Cannot grow from a dismissed path")
            path.append(node)
            node_id = node.parent_id
        return list(reversed(path))

    def _memory_matches(self, text, atoms):
        special = []
        if re.search(r"副业|upwork|接单|投单|花钱.{0,5}试水|connects", text, re.I):
            special.append("M05_SIDE_HUSTLE_OCCLUSION")
        if re.search(r"望远镜|双筒镜|观星采购", text):
            special.append("M06A_STARGAZING_PURCHASE_OCCLUSION")
        matches = [a for key in special for a in atoms if a.atom_id == key]
        if matches:
            return matches[:1]
        def grams(value):
            words = re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+", value.lower())
            return {w[i:i+2] for w in words for i in range(len(w)-1)} | {w for w in words if len(w) >= 3}
        query = grams(text)
        scored = []
        for a in atoms:
            if not a.grounding.shareable:
                continue
            score = len(query & grams(a.title)) * 3 + len(query & grams(a.statement + " " + " ".join(a.quotes)))
            if score >= 5:
                scored.append((score, a))
        scored.sort(key=lambda pair: (-pair[0], pair[1].atom_id))
        return [a for _, a in scored[:1]]

    @staticmethod
    def _mock_cards(text, matches):
        cards = mock_cards(text)
        if any(a.atom_id == "M05_SIDE_HUSTLE_OCCLUSION" for a in matches):
            cards[:0] = [
                {"kind": "BRANCH_C", "title": "零成本本地能力验证", "summary": "用已有资源复现小任务，保留增收目标。",
                 "detail": "选择一个不涉及真实客户的本地样例，记录完成时间和返工。结果只能说明本地能力，不能证明收入。"},
                {"kind": "FRICTION", "title": "试水也有隐性成本", "summary": "投递、付费和承诺都可能触及暂停边界。",
                 "detail": "即使只投一单，也会消耗预算或产生对外承诺。副业的时间和预算尚未确认可迁移到当前项目。"},
            ]
        return cards

    def _prepare_cards(self, graph, parent_id, hint, first):
        path = self._path(graph, parent_id)
        query = " ".join([graph.seed_text, hint, *(n.title for n in path[1:])])
        atoms = [a for a in self.memory_store.list_atoms() if a.grounding.shareable]
        soil = MemoryCompiler().compile_projection(atoms, tier="P-Flat").content
        matches = self._memory_matches(query, atoms)
        config = self.load_config()
        fallback = self._mock_cards(query if not first else graph.seed_text, matches)
        if not first:
            fallback = continuation_cards(hint or path[-1].title) + fallback
        warning = ""
        if config.provider == ProviderType.MOCK:
            cards = fallback
        else:
            dismissed = [n.title for n in graph.nodes if n.dismissed]
            prompt = (
                "为用户的念头生成微型思维图子节点。返回 JSON 对象 {\"nodes\":["
                "{\"kind\":\"BRANCH_C 或 FRICTION\",\"title\":\"最多20字\","
                "\"summary\":\"最多60字\",\"detail\":\"完整解释\"}]}。"
                "给出跨界新视角和反直觉盲区，不替用户决定。只沿有效路径生长，避免折起方向。\n"
                + json.dumps({"seed": graph.seed_text, "hint": hint, "path": [n.detail for n in path],
                              "dismissed_directions_to_avoid": dismissed}, ensure_ascii=False)
                + "\n记忆土壤：\n" + soil
            )
            try:
                cards = request_cards(config, prompt)
            except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, IndexError, TypeError, OSError) as exc:
                cards = fallback
                warning = "模型暂不可用，已使用本地模拟：" + type(exc).__name__
        return cards, fallback, matches, warning

    @staticmethod
    def _similar(title, graph):
        def normalized(value):
            # A shared topic suffix does not make two different lenses duplicates.
            prefix = re.split(r"[:：]", value, maxsplit=1)[0]
            return re.sub(r"\W", "", prefix).lower()
        key = normalized(title)
        return any(SequenceMatcher(None, key, normalized(n.title)).ratio() >= 0.78
                   for n in graph.nodes if n.kind != NodeKind.SEED)

    def _append_cards(self, graph, parent_id, prepared, first):
        cards, fallback, matches, warning = prepared
        limit = 4 if first else 3
        added = []

        def add(card):
            if not isinstance(card, dict):
                return
            try:
                kind = NodeKind(card.get("kind"))
            except (ValueError, TypeError):
                return
            if kind not in (NodeKind.BRANCH_C, NodeKind.FRICTION):
                return
            title = str(card.get("title", "")).strip()[:20]
            summary = str(card.get("summary", "")).strip()[:60]
            detail = str(card.get("detail", "")).strip()
            if not title or not summary or not detail or self._similar(title, graph):
                return
            node = ThoughtNode(node_id=new_id(), parent_id=parent_id, kind=kind, title=title,
                               summary=summary, detail=detail, created_at=now())
            graph.nodes.append(node)
            graph.edges.append(ThoughtEdge(source_id=parent_id, target_id=node.node_id, kind=EdgeKind.GROW))
            added.append(node)

        # Reserve space for a relevant memory and ensure both perspectives exist.
        max_cards = limit - (1 if first and matches else 0)
        for kind in (NodeKind.BRANCH_C, NodeKind.FRICTION):
            for card in [*cards, *fallback]:
                if isinstance(card, dict) and card.get("kind") == kind.value:
                    before = len(added)
                    add(card)
                    if len(added) > before:
                        break
        for card in [*cards, *fallback]:
            if len(added) >= max_cards:
                break
            add(card)
        if first and matches:
            atom = matches[0]
            if not any(n.node_id == atom.atom_id for n in graph.nodes):
                detail = atom.statement
                if atom.guard:
                    detail += "；暂停效果：" + "、".join(atom.guard.blocked_effects)
                for constraint in atom.scoped_constraints:
                    detail += f"；{constraint.belongs_to}限定：{constraint.item}，不可自动迁移"
                node = ThoughtNode(node_id=atom.atom_id, parent_id=parent_id, kind=NodeKind.MEMORY_LINK,
                    title=atom.title[:20], summary=atom.statement[:60], detail=detail,
                    memory_atom_id=atom.atom_id, created_at=now())
                graph.nodes.append(node)
                graph.edges.append(ThoughtEdge(source_id=parent_id, target_id=node.node_id,
                                               kind=EdgeKind.MEMORY_REF, label="关联记忆"))
        if warning:
            graph.degraded_warning = warning

    def plant_seed(self, seed_text: str, mode: GraphMode = GraphMode.SYNC) -> ThoughtGraph:
        if not seed_text.strip():
            raise ValueError("Seed text must not be empty")
        mode = GraphMode(mode)
        stamp = now()
        root = ThoughtNode(node_id=new_id(), kind=NodeKind.SEED, title=seed_text.strip()[:20],
                           summary=seed_text.strip()[:60], detail=seed_text, created_at=stamp)
        graph = ThoughtGraph(graph_id=new_id(), seed_text=seed_text, mode=mode, status=GraphStatus.FERMENTING,
                             nodes=[root], created_at=stamp, updated_at=stamp)
        if mode == GraphMode.SYNC:
            self._append_cards(graph, root.node_id, self._prepare_cards(graph, root.node_id, "", True), True)
            graph.status = GraphStatus.READY
        return self.garden_store.save_graph(graph, "种植念头")

    async def ferment_graph(self, graph_id: str) -> ThoughtGraph:
        graph = self.garden_store.get_graph(graph_id)
        if graph is None:
            raise KeyError(graph_id)
        if graph.status != GraphStatus.FERMENTING:
            return graph
        root = next(n for n in graph.nodes if n.kind == NodeKind.SEED)
        prepared = await asyncio.to_thread(self._prepare_cards, graph, root.node_id, "", True)

        def grow(current):
            if current.status != GraphStatus.FERMENTING:
                return False
            self._path(current, root.node_id)
            self._append_cards(current, root.node_id, prepared, True)
            current.status = GraphStatus.READY
        return self.garden_store.update_graph(graph_id, grow, "慢思考完成", "STATUS_CHANGED")

    async def grow_from_node(self, graph_id: str, node_id: str, user_hint: str = "") -> ThoughtGraph:
        graph = self.garden_store.get_graph(graph_id)
        if graph is None:
            raise KeyError(graph_id)
        if graph.status != GraphStatus.READY:
            raise ValueError("Only ready graphs can grow")
        self._path(graph, node_id)
        prepared = await asyncio.to_thread(self._prepare_cards, graph, node_id, user_hint, False)

        def grow(current):
            if current.status != GraphStatus.READY:
                raise ValueError("Only ready graphs can grow")
            self._path(current, node_id)
            self._append_cards(current, node_id, prepared, False)
        return self.garden_store.update_graph(graph_id, grow, "沿节点继续生长", "NODES_GROWN")
