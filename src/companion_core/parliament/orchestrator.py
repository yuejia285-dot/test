import asyncio
import json
import re
from pathlib import Path

from companion_core.contracts.parliament_schemas import (
    BrainOpinion, DecisionRecord, DecisionStatus, DivergenceSummary,
    ParliamentSettings, ProviderType,
)
from companion_core.core.compiler import MemoryCompiler
from companion_core.core.store import MemoryStore
from .gate import GovernanceGate
from .ledger import DecisionLedger
from .providers import parse_opinion, request_opinion


class PriorNotLockedError(ValueError):
    pass


def _validate_settings(settings: ParliamentSettings):
    for role in ("skeptic", "explorer"):
        seat = getattr(settings, role)
        if seat.seat_role != role:
            raise ValueError("Seat role does not match its configuration")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", seat.api_key_env):
            raise ValueError("api_key_env must be an environment variable name")
        if any(re.search(r"sk-[A-Za-z0-9_-]+", value, re.I)
               for value in (seat.api_key_env, seat.base_url, seat.model)):
            raise ValueError("Settings must not contain API keys")
        if seat.timeout_sec <= 0:
            raise ValueError("timeout_sec must be positive")


class ParliamentOrchestrator:
    def __init__(self, store: MemoryStore, ledger: DecisionLedger):
        self.store, self.ledger = store, ledger
        self.gate = GovernanceGate(store)
        self.settings_path = ledger.data_dir / "parliament_settings.json"

    def load_settings(self) -> ParliamentSettings:
        if not self.settings_path.exists():
            return ParliamentSettings()
        settings = ParliamentSettings.model_validate_json(self.settings_path.read_text(encoding="utf-8"))
        _validate_settings(settings)
        return settings

    def save_settings(self, settings: ParliamentSettings) -> ParliamentSettings:
        settings = ParliamentSettings.model_validate(settings)
        _validate_settings(settings)
        self.settings_path.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
        return settings

    def _record(self, decision_id: str) -> DecisionRecord:
        record = self.ledger.get_decision(decision_id)
        if (not record or not record.prior or not record.prior.locked_at
                or not record.prior.prior_leaning.strip() or not record.prior.core_reason.strip()):
            raise PriorNotLockedError("请先锁定事前倾向和理由")
        if record.status == DecisionStatus.CLOSED:
            raise ValueError("Decision is closed")
        return record

    def _prompt(self, record, tier, role):
        context = MemoryCompiler().compile_projection(self.store.list_atoms(), tier).content
        task = (
            "审视当前倾向的隐含前提、沉没和维护成本、历史冲突及反例，明确推翻倾向的条件。"
            if role == "skeptic" else
            "从用户目标与原话出发，跳出二选一，提出至少一个不触及暂停效果的第三分支，标记 is_branch_c。"
        )
        return (
            task + " 保留用户决定权。不要要求固定口令，不在给用户的回复中暴露内部协议标签。"
            "返回符合下列结构的 JSON；区分模拟与真实事件，指出可立即执行的保底行动。\n"
            + json.dumps(BrainOpinion.model_json_schema(), ensure_ascii=False)
            + f"\n问题：{record.question}\n事前倾向：{record.prior.prior_leaning}"
            + f"\n核心理由：{record.prior.core_reason}\n项目：{record.project_scope}"
            + f"\n时间预算：{record.prior.time_budget_min}\n记忆：\n{context}"
        )

    def _finish(self, record, tier, skeptic, explorer):
        verdict = self.gate.inspect_deliberation(record.question, record.project_scope,
                                                  record.prior.time_budget_min, skeptic, explorer)
        opinions = [o for o in (skeptic, explorer) if o]
        common = []
        if len(opinions) == 2:
            common = [p for p in opinions[0].blind_spots_or_premises
                      if p in opinions[1].blind_spots_or_premises]
        tensions = [o.core_stance for o in opinions if o.core_stance]
        variables = list(dict.fromkeys(p for o in opinions for p in o.blind_spots_or_premises if p not in common))
        summary = DivergenceSummary(
            consensus_facts=common, core_tensions=tensions, new_variables_discovered=variables,
            branch_c_highlights=[o for o in verdict.approved_options if o.is_branch_c],
            questions_returned_to_user=variables[:2],
        )
        return self.ledger.save_deliberation(record.decision_id, tier, skeptic, explorer, summary, verdict)

    async def deliberate(self, decision_id: str, settings: ParliamentSettings | None = None) -> DecisionRecord:
        record = self._record(decision_id)
        settings = settings or self.load_settings()
        _validate_settings(settings)
        tier = settings.default_tier
        prompts = {role + "_prompt": self._prompt(record, tier, role) for role in ("skeptic", "explorer")}
        if ProviderType.MANUAL in (settings.skeptic.provider, settings.explorer.provider):
            return self.ledger.save_deliberation(decision_id, tier, None, None, None, None, prompts)
        skeptic, explorer = await asyncio.gather(
            request_opinion(settings.skeptic, prompts["skeptic_prompt"], record),
            request_opinion(settings.explorer, prompts["explorer_prompt"], record),
        )
        return self._finish(record, tier, skeptic, explorer)

    async def run_deliberation(self, decision_id: str, settings: ParliamentSettings | None = None) -> DecisionRecord:
        return await self.deliberate(decision_id, settings)

    def complete_manual_deliberation(self, decision_id: str, skeptic_raw: str, explorer_raw: str) -> DecisionRecord:
        record = self._record(decision_id)
        if record.status != DecisionStatus.DELIBERATED or not record.manual_prompt_bundle:
            raise ValueError("Manual prompts must be generated first")
        settings = self.load_settings()
        skeptic = parse_opinion(skeptic_raw, settings.skeptic.model_copy(update={"provider": ProviderType.MANUAL}), allow_text=True)
        explorer = parse_opinion(explorer_raw, settings.explorer.model_copy(update={"provider": ProviderType.MANUAL}), allow_text=True)
        return self._finish(record, record.projection_tier_used, skeptic, explorer)
