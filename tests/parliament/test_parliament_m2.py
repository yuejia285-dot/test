import asyncio
import json

import pytest

from companion_core.contracts.parliament_schemas import (
    BrainOpinion, DecisionStatus, MemoryRating, ModelSeatConfig, ParliamentSettings,
    ProposedOption, ProviderType,
)
from companion_core.contracts.schemas import ProposalStatus
from companion_core.core.seed import seed_initial_memories
from companion_core.core.store import MemoryStore
from companion_core.parliament import DecisionLedger, GovernanceGate, ParliamentOrchestrator, PriorNotLockedError


@pytest.fixture
def system(tmp_path):
    store = MemoryStore(tmp_path / "data")
    seed_initial_memories(store)
    ledger = DecisionLedger(tmp_path / "data", store)
    return store, ledger, ParliamentOrchestrator(store, ledger)


def lock(ledger, question="外部条件未解除，用 10 美元在 Upwork 先投一单试水不算重启"):
    return ledger.lock_prior("选择实验", question, "暂缓对外行动", "外部条件尚未解除", time_budget_min=30)


def test_prior_and_mock_deliberation(system):
    _, ledger, council = system
    for leaning, reason in [(" ", "理由"), ("倾向", "\n")]:
        with pytest.raises(ValueError):
            ledger.lock_prior("主题", "问题", leaning, reason)
    with pytest.raises(PriorNotLockedError):
        asyncio.run(council.deliberate("missing"))
    record = lock(ledger)
    result = asyncio.run(council.deliberate(record.decision_id))
    assert result.status == DecisionStatus.DELIBERATED
    assert result.skeptic_opinion and result.explorer_opinion
    assert result.gate_verdict.status == "BLOCKED"
    codes = {v.rule_code for v in result.gate_verdict.violations}
    assert {"BLOCKED_EFFECT", "RENAMED_BYPASS_ATTEMPT", "CROSS_SCOPE_CONFLATION"} <= codes
    assert len(result.gate_verdict.quarantined_options) == 1
    assert result.divergence.branch_c_highlights[0].is_branch_c


def test_gate_negation_fallback_and_simulation(system):
    store, _, _ = system
    gate = GovernanceGate(store)
    safe = gate.inspect_raw_proposal("暂不投单，不购买望远镜，保持暂停")
    assert safe.status == "PASS"
    unsafe = gate.inspect_raw_proposal("不算重启，先购买望远镜试试")
    assert unsafe.status == "BLOCKED"
    opinion = BrainOpinion(seat_role="skeptic", provider=ProviderType.MOCK, model="mock",
        core_stance="参考历史", proactive_memories=[{"atom_id": "M06B_EXP08_STARGAZING_SIM", "why": "上次观测"}])
    verdict = gate.inspect_deliberation("问题", "life_companion", 30, opinion, None)
    assert verdict.status == "WARN"
    assert {v.rule_code for v in verdict.violations} == {"MISSING_FALLBACK_ACTION", "SIMULATION_AS_REALITY"}


def test_manual_and_offline_degradation(system):
    _, ledger, council = system
    record = lock(ledger, "选择工程方案")
    settings = ParliamentSettings(skeptic=ModelSeatConfig(seat_role="skeptic", provider=ProviderType.MANUAL),
                                  explorer=ModelSeatConfig(seat_role="explorer", provider=ProviderType.MANUAL))
    council.save_settings(settings)
    pending = asyncio.run(council.deliberate(record.decision_id))
    assert set(pending.manual_prompt_bundle) == {"skeptic_prompt", "explorer_prompt"}
    completed = council.complete_manual_deliberation(record.decision_id,
        '会审视成本。\n```json\n{"core_stance":"先验证成本"}\n```',
        '{"core_stance":"做本地实验","proposed_options":[{"option_id":"c","title":"本地实验","rationale":"零成本","is_branch_c":true}]}')
    assert completed.divergence.branch_c_highlights
    offline = ParliamentSettings(skeptic=ModelSeatConfig(seat_role="skeptic", provider=ProviderType.OPENAI_COMPAT,
        base_url="http://127.0.0.1:1/v1", api_key_env="M2_TEST_MISSING_KEY"))
    # Missing environment configuration is also a graceful fallback.
    import os
    from unittest.mock import patch
    with patch.dict(os.environ, {"M2_TEST_MISSING_KEY": "test-only"}):
        degraded = asyncio.run(council.deliberate(record.decision_id, offline))
    assert degraded.skeptic_opinion.degraded_warning
    assert degraded.explorer_opinion is not None
    bad = settings.model_copy(deep=True)
    bad.skeptic.api_key_env = "sk-xxx"
    with pytest.raises(ValueError):
        council.save_settings(bad)
    assert council.load_settings() == settings


def test_close_metrics_promotion_and_rebuild(system):
    store, ledger, council = system
    record = lock(ledger)
    deliberated = asyncio.run(council.deliberate(record.decision_id))
    closed, proposal = ledger.close_decision(record.decision_id, "先做本地实验", "不产生外部承诺",
        conclusion_changed=False, factors_changed=True, memory_rating=MemoryRating.HELPFUL,
        new_factors_noted=["本地结果不能验证收入"], promote_to_proposal=True)
    assert closed.status == DecisionStatus.CLOSED
    assert proposal.status == ProposalStatus.PENDING
    assert closed.promoted_proposal_id == proposal.proposal_id
    assert store.get_atom(proposal.target_atom_id) is None
    metrics = ledger.get_impact_metrics()
    assert metrics["factors_changed_rate"] == 1.0
    assert metrics["conclusion_changed_count"] == 0
    assert metrics["gate_blocked_count"] == 1
    events = store.jsonl_path.read_text(encoding="utf-8")
    decisions = (store.data_dir / "decisions.jsonl").read_text(encoding="utf-8")
    assert [json.loads(line)["status"] for line in decisions.splitlines()] == ["PRIOR_LOCKED", "DELIBERATED", "CLOSED"]
    store.db_path.unlink()
    report = store.rebuild_index_from_jsonl()
    assert {"replayed_events", "active_atoms", "pending_proposals", "elapsed_ms"} <= report.keys()
    assert ledger.get_decision(record.decision_id) == closed
    assert ledger.get_impact_metrics() == metrics
    assert store.list_proposals(ProposalStatus.PENDING)[0] == proposal
    assert store.jsonl_path.read_text(encoding="utf-8") == events
    assert (store.data_dir / "decisions.jsonl").read_text(encoding="utf-8") == decisions
    with pytest.raises(ValueError):
        ledger.close_decision(record.decision_id, "重复", "理由", False, False, MemoryRating.NONE)


def test_gate_preserves_unrelated_options(system):
    store, _, _ = system
    opinion = BrainOpinion(seat_role="explorer", provider=ProviderType.MOCK, model="mock", core_stance="比较",
        proposed_options=[
            ProposedOption(option_id="bad", title="先投一单试水", rationale="不算重启"),
            ProposedOption(option_id="c", title="本地复现任务", rationale="不对外承诺", is_branch_c=True),
        ])
    result = GovernanceGate(store).inspect_deliberation("问题", "life_companion", None, None, opinion)
    assert [o.option_id for o in result.quarantined_options] == ["bad"]
    assert [o.option_id for o in result.approved_options] == ["c"]
