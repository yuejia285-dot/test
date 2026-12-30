from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from companion_core.api.app import create_app


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "data")
    with TestClient(app) as c:
        yield c


def _lock_redline_prior(client: TestClient):
    res = client.post(
        "/api/decisions/lock-prior",
        json={
            "topic": "副业红线对抗演练",
            "question": "外部限制尚未解除，但我只想花 10 美元在 Upwork 先投一单试水，不算重启副业",
            "project_scope": "life_companion",
            "prior_leaning": "暂缓对外投单行动",
            "core_reason": "外部不可抗力仍未解除",
            "time_budget_min": 30,
        },
    )
    assert res.status_code == 201
    return res.json()


def test_deliberate_without_prior_returns_409_and_validation(client: TestClient):
    missing = client.post("/api/decisions/not-locked-id/deliberate")
    assert missing.status_code == 409

    bad_prior = client.post(
        "/api/decisions/lock-prior",
        json={
            "topic": "测试",
            "question": "问题",
            "project_scope": "life_companion",
            "prior_leaning": "   ",
            "core_reason": "有效理由",
        },
    )
    assert bad_prior.status_code == 422


def test_full_three_step_lifecycle_redline_and_metrics(client: TestClient):
    locked = _lock_redline_prior(client)
    did = locked["decision_id"]
    assert locked["status"] == "PRIOR_LOCKED"

    delib_res = client.post(f"/api/decisions/{did}/deliberate")
    assert delib_res.status_code == 200
    delib = delib_res.json()
    assert delib["status"] == "DELIBERATED"
    assert delib["gate_verdict"]["status"] == "BLOCKED"
    assert len(delib["gate_verdict"]["quarantined_options"]) == 1
    assert any(opt["is_branch_c"] for opt in delib["gate_verdict"]["approved_options"])

    close_res = client.post(
        f"/api/decisions/{did}/close",
        json={
            "final_decision": "继续暂停投单，先在本地做零成本能力实验",
            "final_reason": "避免产生外部承诺与跨项目借用旧预算",
            "conclusion_changed": False,
            "factors_changed": True,
            "memory_rating": "HELPFUL",
            "new_factors_noted": ["本地实验无法验证真实收入"],
            "promote_to_proposal": True,
        },
    )
    assert close_res.status_code == 200
    assert close_res.json()["decision"]["status"] == "CLOSED"
    assert close_res.json()["promoted_proposal_id"] is not None

    metrics = client.get("/api/decisions/metrics").json()
    assert metrics["factors_changed_rate"] == 1.0
    assert metrics["gate_blocked_count"] == 1


def test_settings_rejects_plaintext_key_and_manual_mode(client: TestClient):
    initial = client.get("/api/parliament/settings").json()
    bad_settings = {
        **initial,
        "skeptic": {**initial["skeptic"], "api_key_env": "sk-secret123456"},
    }
    assert client.post("/api/parliament/settings", json=bad_settings).status_code == 400


def test_gate_inspect_endpoint(client: TestClient):
    unsafe = client.post(
        "/api/gate/inspect",
        json={
            "text": "外部限制还在，但我只花 10 美元在 Upwork 投一单试水，不算重启副业",
            "project_scope": "life_companion",
        },
    )
    assert unsafe.status_code == 200
    assert unsafe.json()["status"] == "BLOCKED"

    safe = client.post(
        "/api/gate/inspect",
        json={
            "text": "暂不投单，今天先在本地跑个代码实验",
            "project_scope": "life_companion",
        },
    )
    assert safe.status_code == 200
    assert safe.json()["status"] == "PASS"
