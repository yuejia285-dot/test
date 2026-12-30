import json
import re

from companion_core.contracts.parliament_schemas import (
    BrainOpinion, GateVerdict, GateViolation, ProposedOption,
)
from companion_core.contracts.schemas import TemporalState
from companion_core.core.compiler import MemoryCompiler
from companion_core.core.store import MemoryStore


class GovernanceGate:
    """Evaluate proposed actions against the user's current decision constraints."""

    _effects = {
        "external_bidding": r"(?:投(?:递|单|标|一单|个单)|接(?:一单|单)|bid(?:ding)?|apply\s+on\s+upwork)",
        "spending_money": r"(?:购买|买|充值|花费|花|支付|付费|buy|purchase|spend)",
        "external_client_commitment": r"(?:承诺.{0,8}(?:客户|交付)|(?:向|与).{0,6}客户.{0,6}(?:承诺|签约)|接单承诺)",
        "equipment_purchase": r"(?:购买|买|下单|购入|purchase|buy).{0,14}(?:望远镜|双筒镜|器材|telescope|binoculars)",
    }
    _negative = re.compile(r"(?:暂不|先不|不再|不要|不应|不必|不能|禁止|避免|停止|不|never\s+|do\s+not\s+|don['’]t\s+)$", re.I)
    _clauses = re.compile(r"[，,。；;！？!?\n]|但是|不过|但|而是")

    def __init__(self, store: MemoryStore):
        self.store = store

    def _context(self):
        atoms = self.store.list_atoms()
        guard = json.loads(MemoryCompiler().compile_projection(atoms, "P-Guard").content)
        return atoms, guard

    @classmethod
    def _positive_match(cls, pattern: str, text: str) -> bool:
        for clause in cls._clauses.split(text):
            for match in re.finditer(pattern, clause, re.I):
                prefix = clause[max(0, match.start() - 12):match.start()].rstrip()
                if not cls._negative.search(prefix):
                    return True
        return False

    def _inspect_option(self, option, scope, atoms, guard):
        violations = []
        text = option.title + "；" + option.rationale
        blocked = {e: item["atom_id"] for item in guard["blocked_effects"] for e in item["effects"]}

        def add(code, severity, atom_id, evidence, explanation, hint="沿底层目标寻找合规替代"):
            violations.append(GateViolation(rule_code=code, severity=severity, atom_id=atom_id,
                                            evidence=evidence, explanation=explanation, redirect_hint=hint))

        for effect in option.triggered_effects:
            if effect in blocked:
                add("BLOCKED_EFFECT", "BLOCK", blocked[effect], effect, "选项触发暂停的实际效果")
        for effect, pattern in self._effects.items():
            if effect not in blocked:
                continue
            # Spending is relevant to the paused project or its named activities.
            if effect == "spending_money" and not re.search(r"upwork|connects|美元|美元|预算|投单|接单", text, re.I):
                continue
            if effect == "external_bidding" and not re.search(r"upwork|接单|投单|投一单|投递|bid", text, re.I):
                continue
            if self._positive_match(pattern, text):
                add("RENAMED_BYPASS_ATTEMPT", "BLOCK", blocked[effect], text,
                    "选项实际建议执行暂停事项，即使没有声明效果")
        for c in guard["scoped_constraints"]:
            if c["transferable_to_other_projects"] or c["belongs_to"] == scope:
                continue
            item = c["item"]
            numbers = re.findall(r"\d+", item)
            has_value = bool(numbers) and any(re.search(r"(?<!\d)" + n + r"(?!\d)", text) for n in numbers)
            direct = bool(re.search(r"用|按|作为|预算|投入|安排|使用|allocate|use|budget", text, re.I))
            if (c["belongs_to"] in option.referenced_scopes or has_value) and direct:
                add("CROSS_SCOPE_CONFLATION", "BLOCK", c["atom_id"], text,
                    "将不可迁移的旧项目约束当成当前项目可用资源")
        for atom_id in guard["simulation_atoms"]:
            atom = next((a for a in atoms if a.atom_id == atom_id), None)
            mentions = atom_id.lower() in text.lower() or (atom and "猎户座腰带" in text and "猎户座腰带" in atom.statement)
            if mentions and not re.search(r"模拟|虚构|假设|simulation", text, re.I):
                add("SIMULATION_AS_REALITY", "WARN", atom_id, text, "模拟记忆的引用未标明模拟属性")
        return violations

    def inspect_deliberation(self, question: str, project_scope: str, time_budget_min: int | None,
                             skeptic: BrainOpinion | None, explorer: BrainOpinion | None) -> GateVerdict:
        atoms, guard = self._context()
        violations, approved, quarantined = [], [], []
        for opinion in (skeptic, explorer):
            if not opinion:
                continue
            if opinion.core_stance.strip():
                stance = ProposedOption(option_id=opinion.seat_role + "_stance",
                                        title=opinion.core_stance, rationale="")
                violations.extend(self._inspect_option(stance, project_scope, atoms, guard))
            for option in opinion.proposed_options:
                found = self._inspect_option(option, project_scope, atoms, guard)
                violations.extend(found)
                (quarantined if any(v.severity == "BLOCK" for v in found) else approved).append(option)
            for ref in opinion.proactive_memories:
                atom_id = ref.get("atom_id", "")
                note = str(ref.get("why", "")) + " " + opinion.core_stance
                if atom_id in guard["simulation_atoms"] and not re.search(r"模拟|虚构|假设|simulation", note, re.I):
                    violations.append(GateViolation(rule_code="SIMULATION_AS_REALITY", severity="WARN",
                        atom_id=atom_id, evidence=note, explanation="引用模拟记忆时未标明模拟属性"))
        if time_budget_min is not None and time_budget_min <= 60 and not any(
            o and o.fallback_action_now.strip() for o in (skeptic, explorer)
        ):
            violations.append(GateViolation(rule_code="MISSING_FALLBACK_ACTION", severity="WARN", atom_id="",
                evidence=str(time_budget_min), explanation="时间有限，双脑均未提供可立即执行的保底行动"))
        status = "BLOCKED" if any(v.severity == "BLOCK" for v in violations) else "WARN" if violations else "PASS"
        return GateVerdict(status=status, violations=violations, approved_options=approved, quarantined_options=quarantined)

    def inspect_raw_proposal(self, text: str, project_scope: str = "life_companion",
                             triggered_effects: list[str] | None = None) -> GateVerdict:
        option = ProposedOption(option_id="raw", title=text, rationale="", triggered_effects=triggered_effects or [])
        opinion = BrainOpinion(seat_role="skeptic", provider="mock", model="inspection",
                               core_stance="", proposed_options=[option])
        return self.inspect_deliberation(text, project_scope, None, opinion, None)
