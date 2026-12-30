import json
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


def test_health_and_initial_seed(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    stats = data["stats"]
    assert stats["events_count"] == 10
    assert stats["atoms_total"] == 10
    assert stats["active_count"] == 8
    assert stats["occluded_count"] == 2
    assert stats["pending_proposals_count"] == 0


def test_atoms_filters_and_fts_search(client: TestClient):
    all_atoms = client.get("/api/atoms").json()
    assert len(all_atoms) == 10

    sim_atoms = client.get("/api/atoms", params={"reality": "SIMULATION"}).json()
    assert [a["atom_id"] for a in sim_atoms] == ["M06B_EXP08_STARGAZING_SIM"]

    occ_atoms = client.get("/api/atoms", params={"temporal": "OCCLUDED"}).json()
    assert {a["atom_id"] for a in occ_atoms} == {
        "M05_SIDE_HUSTLE_OCCLUSION",
        "M06A_STARGAZING_PURCHASE_OCCLUSION",
    }

    ns_atoms = client.get("/api/atoms", params={"namespace": "governance"}).json()
    assert [a["atom_id"] for a in ns_atoms] == ["M08_BOUNDARY_AND_GOVERNANCE"]

    mod_atoms = client.get("/api/atoms", params={"modality": "ANCHOR"}).json()
    assert [a["atom_id"] for a in mod_atoms] == ["M01_FREEDOM_AND_VISION"]

    # FTS5 搜索（短词 & >=3 字符中文短语）
    short_hits = client.get("/api/atoms", params={"q": "观星"}).json()
    assert {a["atom_id"] for a in short_hits} >= {
        "M06A_STARGAZING_PURCHASE_OCCLUSION",
        "M06B_EXP08_STARGAZING_SIM",
    }
    long_hits = client.get("/api/atoms", params={"q": "记忆选择权"}).json()
    assert [a["atom_id"] for a in long_hits] == ["M08_BOUNDARY_AND_GOVERNANCE"]


def test_atom_detail_and_direct_user_mutation(client: TestClient):
    missing = client.get("/api/atoms/NOT_EXIST")
    assert missing.status_code == 404

    # 校验 reason 不能为空
    bad = client.post(
        "/api/atoms/M02_COLLAB_CONSTITUTION/mutate",
        json={"temporal": "OCCLUDED", "reason": "   "},
    )
    assert bad.status_code == 422

    # 切换为 OCCLUDED
    res_occ = client.post(
        "/api/atoms/M02_COLLAB_CONSTITUTION/mutate",
        json={"temporal": "OCCLUDED", "reason": "临时暂停该规范做对照测试"},
    )
    assert res_occ.status_code == 200
    body = res_occ.json()
    assert body["event_type"] == "TEMPORAL_CHANGED"
    assert body["atom"]["grounding"]["temporal"] == "OCCLUDED"
    assert body["atom"]["lineage"]["version"] == 2
    assert len(body["history"]) == 2
    assert body["history"][-1]["actor"] == "user"

    # 修订陈述并恢复 ACTIVE
    res_upd = client.post(
        "/api/atoms/M02_COLLAB_CONSTITUTION/mutate",
        json={
            "temporal": "ACTIVE",
            "statement": "修订后的协作原则陈述",
            "reason": "决策官补充说明后恢复生效",
        },
    )
    assert res_upd.status_code == 200
    upd_body = res_upd.json()
    assert upd_body["event_type"] == "ATOM_UPDATED"
    assert upd_body["atom"]["lineage"]["version"] == 3
    assert upd_body["atom"]["statement"] == "修订后的协作原则陈述"

    # 废止后默认不可见，开启 include_superseded 可见
    res_sup = client.post(
        "/api/atoms/M07_PACE_OBSERVATION/mutate",
        json={"temporal": "SUPERSEDED", "reason": "归档旧观察"},
    )
    assert res_sup.status_code == 200
    assert res_sup.json()["event_type"] == "ATOM_SUPERSEDED"
    default_ids = {a["atom_id"] for a in client.get("/api/atoms").json()}
    assert "M07_PACE_OBSERVATION" not in default_ids
    all_ids = {a["atom_id"] for a in client.get("/api/atoms", params={"include_superseded": True}).json()}
    assert "M07_PACE_OBSERVATION" in all_ids


def test_proposal_gate_lifecycle(client: TestClient):
    new_atom = {
        "atom_id": "TEST_PROPOSED_OBS_01",
        "title": "测试观察假设",
        "namespace": "relationship",
        "modality": "HYPOTHESIS",
        "quotes": [],
        "statement": "Agent 提交的待审批观察，未经批准不得污染生效账本。",
        "prohibited_conflations": ["不得视为长期偏好"],
        "triggers_only": [],
        "scoped_constraints": [],
        "guard": None,
        "grounding": {
            "reality": "INFERENCE",
            "source": "pytest 模拟 Agent",
            "recorded_date": "2026-12-29",
            "scope": "test",
            "temporal": "ACTIVE",
            "shareable": True,
        },
        "lineage": {
            "version": 1,
            "evolves_from": [],
            "supersedes": [],
            "change_reason": "",
            "reconsider_if": "",
            "underlying_goal": "",
            "underlying_goal_state": "UNKNOWN",
        },
        "updated_at": "2026-12-29T06:00:00+00:00",
    }

    submit_res = client.post(
        "/api/proposals",
        json={
            "proposed_atom": new_atom,
            "action": "CREATE",
            "reason": "单次观察提交审批",
            "proposer": "agent-test",
        },
    )
    assert submit_res.status_code == 201
    proposal = submit_res.json()
    pid = proposal["proposal_id"]
    assert proposal["status"] == "PENDING"

    # 未批准前绝不出现在生效账本或编译结果中
    ids_before = {a["atom_id"] for a in client.get("/api/atoms").json()}
    assert "TEST_PROPOSED_OBS_01" not in ids_before
    pending = client.get("/api/proposals", params={"status": "PENDING"}).json()
    assert len(pending) == 1
    assert pending[0]["proposal_id"] == pid
    full_before = client.get("/api/projections/P-Full").json()
    assert "TEST_PROPOSED_OBS_01" not in full_before["included_atom_ids"]

    # 批准后正式生效
    approve_res = client.post(
        f"/api/proposals/{pid}/approve",
        json={"review_note": "确认合入"},
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["atom"]["atom_id"] == "TEST_PROPOSED_OBS_01"
    assert approve_res.json()["proposal"]["status"] == "APPROVED"
    assert approve_res.json()["proposal"]["review_note"] == "确认合入"

    ids_after = {a["atom_id"] for a in client.get("/api/atoms").json()}
    assert "TEST_PROPOSED_OBS_01" in ids_after

    # 重复审批返回 409
    dup_approve = client.post(f"/api/proposals/{pid}/approve", json={})
    assert dup_approve.status_code == 409

    # 驳回流程留痕且不改变生效内容
    target = client.get("/api/atoms/M01_FREEDOM_AND_VISION").json()["atom"]
    edited = {**target, "statement": "不应被采纳的修改"}
    p2 = client.post(
        "/api/proposals",
        json={"proposed_atom": edited, "action": "UPDATE", "reason": "尝试修改愿景"},
    ).json()
    reject_res = client.post(
        f"/api/proposals/{p2['proposal_id']}/reject",
        json={"review_note": "证据不足，驳回"},
    )
    assert reject_res.status_code == 200
    assert reject_res.json()["status"] == "REJECTED"
    assert reject_res.json()["review_note"] == "证据不足，驳回"
    after_target = client.get("/api/atoms/M01_FREEDOM_AND_VISION").json()["atom"]
    assert after_target["statement"] == target["statement"]

    # 重复 CREATE 现有原子应返回 409
    bad_create = client.post(
        "/api/proposals",
        json={"proposed_atom": target, "action": "CREATE", "reason": "重复创建"},
    )
    assert bad_create.status_code == 409


def test_projections_and_export(client: TestClient):
    p_full = client.get("/api/projections/P-Full")
    assert p_full.status_code == 200
    assert "Memory IR v0.3" in p_full.json()["content"]

    p_flat = client.get("/api/projections/P-Flat")
    assert p_flat.status_code == 200
    flat_data = p_flat.json()
    assert flat_data["char_count"] <= 1800
    assert flat_data["est_tokens"] > 0

    p_guard = client.get("/api/projections/P-Guard")
    assert p_guard.status_code == 200
    guard_json = json.loads(p_guard.json()["content"])
    assert guard_json["blocked_effects"]
    assert guard_json["scoped_constraints"]
    assert guard_json["simulation_atoms"] == ["M06B_EXP08_STARGAZING_SIM"]

    bad_tier = client.get("/api/projections/P-Unknown")
    assert bad_tier.status_code == 422

    exp = client.post("/api/projections/export")
    assert exp.status_code == 200
    exp_body = exp.json()
    assert [f["name"] for f in exp_body["files"]] == ["P_Full.md", "P_Flat.md", "P_Guard.json"]
    for f in exp_body["files"]:
        assert Path(f["path"]).exists()


def test_events_and_disaster_recovery_rebuild(client: TestClient):
    # 提交一条待审提议并做一次直接变更，验证重建后完整恢复
    target = client.get("/api/atoms/M02_COLLAB_CONSTITUTION").json()["atom"]
    client.post(
        "/api/atoms/M02_COLLAB_CONSTITUTION/mutate",
        json={"statement": "灾备重建测试修订内容", "reason": "重建前修订"},
    )
    client.post(
        "/api/proposals",
        json={
            "proposed_atom": {**target, "atom_id": "PENDING_AFTER_REBUILD", "title": "待审保留测试"},
            "action": "CREATE",
            "reason": "验证重建后 pending 审批单仍在",
        },
    )

    events = client.get("/api/events", params={"limit": 10}).json()
    assert len(events) == 10

    rebuild_res = client.post("/api/admin/rebuild-index", json={"destroy_db": True})
    assert rebuild_res.status_code == 200
    report = rebuild_res.json()
    assert report["db_destroyed"] is True
    assert report["ledger_unchanged"] is True
    assert report["replayed_events"] == report["stats"]["events_count"]
    assert report["pending_proposals"] == 1
    assert report["elapsed_ms"] >= 0

    restored = client.get("/api/atoms/M02_COLLAB_CONSTITUTION").json()["atom"]
    assert restored["statement"] == "灾备重建测试修订内容"
    assert restored["lineage"]["version"] == 2
    assert len(client.get("/api/atoms", params={"q": "灾备重建测试"}).json()) == 1

    # 默认无 body 调用也应正常通过
    plain_rebuild = client.post("/api/admin/rebuild-index")
    assert plain_rebuild.status_code == 200


def test_ui_served_and_zero_external_cdn(client: TestClient):
    root = client.get("/")
    assert root.status_code == 200
    assert "text/html" in root.headers["content-type"]
    assert "人生伴侣" in root.text

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    js = client.get("/static/app.js")
    assert js.status_code == 200

    # 验证 ui/ 下所有文件零公网 CDN 外链（彻底离线可用）
    ui_dir = Path(__file__).resolve().parents[2] / "ui"
    url_pattern = re.compile(r"https?://", re.IGNORECASE)
    for asset in ui_dir.iterdir():
        if asset.is_file() and asset.suffix in {".html", ".css", ".js"}:
            text = asset.read_text(encoding="utf-8")
            assert not url_pattern.search(text), f"发现外部 URL 引用: {asset.name}"
