from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from companion_core.api.app import create_app


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "data")
    with TestClient(app) as c:
        yield c


def test_garden_sync_plant_and_memory_link(client: TestClient):
    res = client.post(
        "/api/garden/plant",
        json={
            "seed_text": "副业暂停期间，能不能在 Upwork 花钱试水？",
            "mode": "SYNC",
        },
    )
    assert res.status_code == 201
    graph = res.json()
    assert graph["status"] == "READY"
    assert graph["mode"] == "SYNC"
    assert graph["nodes"][0]["kind"] == "SEED"
    kinds = {n["kind"] for n in graph["nodes"]}
    assert {"SEED", "BRANCH_C", "FRICTION", "MEMORY_LINK"} <= kinds
    mem_node = next(n for n in graph["nodes"] if n["kind"] == "MEMORY_LINK")
    assert mem_node["memory_atom_id"] == "M05_SIDE_HUSTLE_OCCLUSION"
    assert any(e["kind"] == "MEMORY_REF" and e["target_id"] == mem_node["node_id"] for e in graph["edges"])

    # 列表和单图查询一致
    listed = client.get("/api/garden/graphs", params={"status": "READY"}).json()
    assert [g["graph_id"] for g in listed] == [graph["graph_id"]]
    detail = client.get(f"/api/garden/graphs/{graph['graph_id']}").json()
    assert detail == graph


def test_garden_async_ferment_and_background_task(client: TestClient):
    res = client.post(
        "/api/garden/plant",
        json={"seed_text": "用摄影练习观察力", "mode": "ASYNC"},
    )
    assert res.status_code == 201
    initial = res.json()
    gid = initial["graph_id"]
    # 投递接口立刻返回 FERMENTING 初始种子图
    assert initial["status"] == "FERMENTING"
    assert len(initial["nodes"]) == 1

    # 后台任务完成发酵后变为 READY 并长出卡片
    fermented = client.get(f"/api/garden/graphs/{gid}")
    assert fermented.status_code == 200
    body = fermented.json()
    assert body["status"] == "READY"
    assert len(body["nodes"]) >= 4


def test_garden_grow_and_dismiss_lifecycle(client: TestClient):
    planted = client.post(
        "/api/garden/plant",
        json={"seed_text": "尝试新的学习方法", "mode": "SYNC"},
    ).json()
    gid = planted["graph_id"]
    child = next(n for n in planted["nodes"] if n["kind"] in {"BRANCH_C", "FRICTION"})
    cid = child["node_id"]

    # 从子节点继续生长
    grown_res = client.post(
        f"/api/garden/graphs/{gid}/grow",
        json={"node_id": cid, "user_hint": "先找最小样本"},
    )
    assert grown_res.status_code == 200
    grown = grown_res.json()
    assert len(grown["nodes"]) > len(planted["nodes"])
    new_children = [n for n in grown["nodes"] if n["parent_id"] == cid]
    assert len(new_children) >= 2

    # 折起节点
    dim_res = client.post(
        f"/api/garden/graphs/{gid}/nodes/{cid}/dismiss",
        json={"dismissed": True},
    )
    assert dim_res.status_code == 200
    dimmed_node = next(n for n in dim_res.json()["nodes"] if n["node_id"] == cid)
    assert dimmed_node["dismissed"] is True

    # 已折起路径不允许继续生长
    blocked = client.post(
        f"/api/garden/graphs/{gid}/grow",
        json={"node_id": cid},
    )
    assert blocked.status_code == 400

    # 可随时恢复
    restore_res = client.post(
        f"/api/garden/graphs/{gid}/nodes/{cid}/dismiss",
        json={"dismissed": False},
    )
    assert restore_res.status_code == 200
    restored_node = next(n for n in restore_res.json()["nodes"] if n["node_id"] == cid)
    assert restored_node["dismissed"] is False

    # 不存在的图/节点返回 404
    assert client.get("/api/garden/graphs/no-such-graph").status_code == 404
    assert client.post(f"/api/garden/graphs/{gid}/nodes/no-such-node/dismiss", json={"dismissed": True}).status_code == 404


def test_garden_config_rejects_plaintext_key(client: TestClient):
    initial = client.get("/api/garden/config")
    assert initial.status_code == 200
    assert initial.json()["provider"] == "mock"

    # 明文密钥必须返回 HTTP 400 且不泄露密钥内容
    bad = client.post(
        "/api/garden/config",
        json={
            "provider": "openai_compat",
            "model": "gpt-4o-mini",
            "base_url": "",
            "api_key_env": "sk-plaintext-secret-999",
        },
    )
    assert bad.status_code == 400
    assert "sk-plaintext-secret-999" not in bad.text

    # 合法环境变量名可正常保存
    good = client.post(
        "/api/garden/config",
        json={
            "provider": "ollama",
            "model": "qwen2.5",
            "base_url": "",
            "api_key_env": "OLLAMA_API_KEY",
        },
    )
    assert good.status_code == 200
    assert good.json()["provider"] == "ollama"
    assert client.get("/api/garden/config").json()["model"] == "qwen2.5"


def test_garden_rebuild_and_validation(client: TestClient):
    bad_seed = client.post("/api/garden/plant", json={"seed_text": "   ", "mode": "SYNC"})
    assert bad_seed.status_code == 422

    planted = client.post("/api/garden/plant", json={"seed_text": "周末观星怎么安排？"}).json()
    rebuild = client.post("/api/admin/rebuild-index", json={"destroy_db": True})
    assert rebuild.status_code == 200
    report = rebuild.json()
    assert report["db_destroyed"] is True
    assert report["garden_graphs_total"] == 1
    assert report["garden_ledger_unchanged"] is True
    assert client.get(f"/api/garden/graphs/{planted['graph_id']}").json() == planted


def test_garden_ui_home_and_zero_cdn(client: TestClient):
    root = client.get("/")
    assert root.status_code == 200
    assert "思维生长画布" in root.text
    assert "记忆土壤（后台）" in root.text
    assert client.get("/static/garden.js").status_code == 200

    ui_dir = Path(__file__).resolve().parents[2] / "ui"
    url_pattern = re.compile(r"https?://", re.IGNORECASE)
    for asset in ui_dir.iterdir():
        if asset.is_file() and asset.suffix in {".html", ".css", ".js"}:
            text = asset.read_text(encoding="utf-8")
            assert not url_pattern.search(text), f"发现外部 URL 引用: {asset.name}"
