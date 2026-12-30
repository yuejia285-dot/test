import asyncio
import json

import pytest

from companion_core.contracts.garden_schemas import (
    EdgeKind, GardenProviderConfig, GraphMode, GraphStatus, NodeKind, ProviderType,
)
from companion_core.core.seed import seed_initial_memories
from companion_core.core.store import MemoryStore
from companion_core.garden.engine import GardenEngine
from companion_core.garden.store import GardenStore


@pytest.fixture
def garden(tmp_path):
    data = tmp_path / "data"
    memory = MemoryStore(data)
    seed_initial_memories(memory)
    store = GardenStore(data)
    return memory, store, GardenEngine(memory, store)


def test_sync_seed_and_memory_link(garden):
    _, store, engine = garden
    graph = engine.plant_seed("副业暂停期间，能不能在 Upwork 花钱试水？")
    assert graph.status == GraphStatus.READY
    assert graph.nodes[0].kind == NodeKind.SEED
    assert 3 <= len(graph.nodes) - 1 <= 4
    assert {n.kind for n in graph.nodes} >= {NodeKind.BRANCH_C, NodeKind.FRICTION, NodeKind.MEMORY_LINK}
    link = next(n for n in graph.nodes if n.kind == NodeKind.MEMORY_LINK)
    assert link.memory_atom_id == "M05_SIDE_HUSTLE_OCCLUSION"
    assert any(e.kind == EdgeKind.MEMORY_REF and e.target_id == link.node_id for e in graph.edges)
    assert all(len(n.title) <= 20 and len(n.summary) <= 60 for n in graph.nodes)
    assert store.get_graph(graph.graph_id) == graph


def test_async_growth_dismiss_and_recovery(garden):
    memory, store, engine = garden
    graph = engine.plant_seed("用摄影练习观察力", GraphMode.ASYNC)
    assert graph.status == GraphStatus.FERMENTING and len(graph.nodes) == 1
    ready = asyncio.run(engine.ferment_graph(graph.graph_id))
    assert ready.status == GraphStatus.READY and len(ready.nodes) >= 4
    assert asyncio.run(engine.ferment_graph(graph.graph_id)) == ready
    node = ready.nodes[1]
    grown = asyncio.run(engine.grow_from_node(graph.graph_id, node.node_id, "先看最小样本"))
    assert 2 <= len(grown.nodes) - len(ready.nodes) <= 3
    assert all(n.parent_id == node.node_id for n in grown.nodes[len(ready.nodes):])
    dismissed = store.toggle_dismiss(graph.graph_id, node.node_id, True)
    assert next(n for n in dismissed.nodes if n.node_id == node.node_id).dismissed
    with pytest.raises(ValueError):
        asyncio.run(engine.grow_from_node(graph.graph_id, node.node_id))
    with pytest.raises(ValueError):
        asyncio.run(engine.grow_from_node(graph.graph_id, grown.nodes[-1].node_id))
    restored = store.toggle_dismiss(graph.graph_id, node.node_id, False)
    store.toggle_dismiss(graph.graph_id, grown.nodes[-1].node_id, True)
    expected = store.get_graph(graph.graph_id)
    ledger = store.jsonl_path.read_text(encoding="utf-8")
    types = [json.loads(line)["event_type"] for line in ledger.splitlines()]
    assert {"GRAPH_CREATED", "NODES_GROWN", "STATUS_CHANGED", "NODE_DISMISSED", "NODE_RESTORED"} <= set(types)
    memory.db_path.unlink()
    report = memory.rebuild_index_from_jsonl()
    assert report["replayed_events"] == 10
    assert store.get_graph(graph.graph_id) == expected
    assert store.list_graphs(GraphStatus.READY) == [expected]
    assert store.rebuild_from_jsonl()["graphs_total"] == 1
    assert store.jsonl_path.read_text(encoding="utf-8") == ledger


def test_config_and_provider_fallback(garden, monkeypatch):
    _, store, engine = garden
    cfg = GardenProviderConfig(provider=ProviderType.OPENAI_COMPAT, api_key_env="GARDEN_TEST_MISSING",
                               base_url="http://127.0.0.1:1/v1", timeout_sec=0.1)
    engine.save_config(cfg)
    assert engine.load_config() == cfg
    with pytest.raises(ValueError):
        GardenProviderConfig(api_key_env="sk-test-secret")
    cfg.api_key_env = "sk-test-secret"
    with pytest.raises(ValueError):
        engine.save_config(cfg)
    assert "sk-test-secret" not in (store.data_dir / "garden_config.json").read_text(encoding="utf-8")
    monkeypatch.delenv("GARDEN_TEST_MISSING", raising=False)
    graph = engine.plant_seed("怎样练习摄影？")
    assert graph.status == GraphStatus.READY
    assert graph.degraded_warning
    assert {n.kind for n in graph.nodes} >= {NodeKind.BRANCH_C, NodeKind.FRICTION}


def test_growth_does_not_repeat_dismissed_directions(garden):
    _, store, engine = garden
    graph = engine.plant_seed("尝试新的学习方法")
    old = graph.nodes[1]
    store.toggle_dismiss(graph.graph_id, old.node_id, True)
    grown = asyncio.run(engine.grow_from_node(graph.graph_id, graph.nodes[0].node_id))
    titles = [n.title for n in grown.nodes]
    assert len(titles) == len(set(titles))
    assert next(n for n in grown.nodes if n.node_id == old.node_id).dismissed
