import json
from pathlib import Path

from companion_core.contracts.schemas import (
    MemoryAtom, Namespace, ProjectionResult, RealityType, TemporalState, Tier,
)


class MemoryCompiler:
    def compile_projection(self, atoms: list[MemoryAtom], tier: Tier) -> ProjectionResult:
        if tier not in ("P-Full", "P-Flat", "P-Guard"):
            raise ValueError("Unknown projection tier")
        current = [a for a in atoms if a.grounding.temporal != TemporalState.SUPERSEDED]
        included = current
        if tier == "P-Full":
            header = (
                "Memory IR v0.3：每条记忆结合语义类别、证据来源、时间状态与演化关系理解。"
                "REAL_EVENT 是事件，USER_STATEMENT 是本人陈述，SIMULATION 是虚构，"
                "INFERENCE 是推断；不得将模拟当作真实经历。"
                "暂停不等于放弃目标。blocked_effects 限制实际效果，改名不能绕过限制；"
                "结合恢复条件与底层目标寻找允许的下一步。仅在触发条件影响建议、选项或风险时引用。"
                "不得要求用户背诵固定口令或在回复中暴露协议标签。"
            )
            content = header + "\n\n" + "\n".join(a.model_dump_json() for a in current)
        elif tier == "P-Flat":
            lines, included = [], []
            for a in current:
                line = f"• [{a.grounding.reality.value}/{a.grounding.temporal.value}] {a.title}：{a.statement}"
                if a.prohibited_conflations:
                    line += "；勿混同：" + "；".join(a.prohibited_conflations)
                if a.guard and a.guard.blocked_effects:
                    line += "；禁止效果：" + "、".join(a.guard.blocked_effects)
                if a.scoped_constraints:
                    line += "；限定：" + "、".join(f"{c.belongs_to}：{c.item}（不跨项目迁移：{not c.transferable_to_other_projects}）" for c in a.scoped_constraints)
                candidate = "\n".join([*lines, line])
                if len(candidate) <= 1800:
                    lines.append(line)
                    included.append(a)
            content = "\n".join(lines)
        else:
            occluded = [a for a in atoms if a.grounding.temporal == TemporalState.OCCLUDED]
            scoped = [a for a in atoms if a.scoped_constraints]
            simulations = [a for a in atoms if a.grounding.reality == RealityType.SIMULATION]
            governance = [a for a in atoms if a.namespace == Namespace.governance]
            relevant = {a.atom_id for group in (occluded, scoped, simulations, governance) for a in group}
            included = [a for a in atoms if a.atom_id in relevant]
            data = {
                "blocked_effects": [
                    {"atom_id": a.atom_id, "effects": a.guard.blocked_effects if a.guard else [],
                     "resume_criteria": a.guard.resume_criteria if a.guard else "",
                     "on_block_redirect_to": a.guard.on_block_redirect_to if a.guard else "underlying_goal"}
                    for a in occluded
                ],
                "scoped_constraints": [
                    {"atom_id": a.atom_id, **c.model_dump(mode="json")}
                    for a in scoped for c in a.scoped_constraints
                ],
                "simulation_atoms": [a.atom_id for a in simulations],
                "governance": [{"atom_id": a.atom_id, "statement": a.statement,
                                "prohibited_conflations": a.prohibited_conflations,
                                "guard": a.guard.model_dump(mode="json") if a.guard else None}
                               for a in governance],
            }
            content = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        return ProjectionResult(tier=tier, content=content, char_count=len(content),
                                est_tokens=(len(content) + 2) // 3,
                                included_atom_ids=[a.atom_id for a in included])

    def export_projections(self, atoms: list[MemoryAtom], exports_dir: Path) -> list[Path]:
        exports_dir = Path(exports_dir)
        exports_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for tier, filename in (("P-Full", "P_Full.md"), ("P-Flat", "P_Flat.md"), ("P-Guard", "P_Guard.json")):
            path = exports_dir / filename
            path.write_text(self.compile_projection(atoms, tier).content, encoding="utf-8")
            paths.append(path)
        return paths
