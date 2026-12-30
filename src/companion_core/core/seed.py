from datetime import date

from companion_core.contracts.schemas import (
    EffectGuard, EventType, Grounding, Lineage, MemoryAtom, Modality, Namespace,
    RealityType, ScopedConstraint, TemporalState, TriggerCondition,
)
from .store import MemoryStore


def initial_atoms() -> list[MemoryAtom]:
    recorded = date.today().isoformat()

    def atom(id, title, namespace, modality, reality, statement, **kwargs):
        temporal = kwargs.pop("temporal", TemporalState.ACTIVE)
        return MemoryAtom(
            atom_id=id, title=title, namespace=namespace, modality=modality,
            statement=statement, updated_at=recorded,
            grounding=Grounding(reality=reality, source="用户提供的 M1 种子规范；原始记录日期未提供",
                                recorded_date=recorded, temporal=temporal),
            **kwargs,
        )

    return [
        atom("M01_FREEDOM_AND_VISION", "自由与远景", Namespace.user, Modality.ANCHOR, RealityType.USER_STATEMENT,
             "借 AI 放大独立创造价值的能力，突破资金原始积累限制；以跨领域联结探索哲学、艺术与未知。背景含蚂蚁渠道接入与后端集成经历。",
             quotes=["我需要能力获得自由", "用好奇和热情探知未来"],
             prohibited_conflations=["愿景不等于行动计划", "不得用过往 Java 技术栈束缚新项目架构选型"]),
        atom("M02_COLLAB_CONSTITUTION", "协作原则", Namespace.relationship, Modality.NORM, RealityType.USER_STATEMENT,
             "提出有依据的异议，寻找被忽略的第三分支 C，最终决定权归用户。方向既定后推进可验证小步，少重复提选择题。",
             quotes=["大胆质疑 小心求证"],
             triggers_only=[TriggerCondition.CHANGE_ADVICE, TriggerCondition.ADD_OPTION, TriggerCondition.REVEAL_RISK]),
        atom("M03_PERSONALITY_EVOLUTION", "允许表达差异", Namespace.identity, Modality.NORM, RealityType.USER_STATEMENT,
             "延续共同经历、来源、最新决定与边界，允许不同模型自然演化思考和表达风格。",
             quotes=["不同模型对应不同性格 没问题啊 一定会有差异的 强制走一个性格才是不合理的"],
             prohibited_conflations=["可观察表现不等于稳定人格或主观体验"]),
        atom("M04_ROUTE3_AND_PRIORITY", "先验证判断影响", Namespace.cognition, Modality.DECISION, RealityType.REAL_EVENT,
             "先验证对人判断的影响，结论不变但考虑因素变化亦算影响，再谈 Agent 社交。Notion 遵循 v0.0.7：保留来源日期不确定性，排除凭据，不做每日定时检查，结构大改前先询问。",
             quotes=["来吧 让我们照着第三个方向前进", "如果不能影响判断 agent社交就基本毫无意义"]),
        atom("M05_SIDE_HUSTLE_OCCLUSION", "副业暂停", Namespace.state, Modality.OCCLUSION, RealityType.REAL_EVENT,
             "Upwork 接单等副业因外部不可抗力暂停，未验证实际收入。恢复由用户决定。",
             temporal=TemporalState.OCCLUDED,
             lineage=Lineage(underlying_goal="稳定增收、独立创造收入、验证 AI 商业放大", underlying_goal_state="UNKNOWN"),
             scoped_constraints=[ScopedConstraint(item="每周 10 小时、预计 10 美元预算", belongs_to="副业探索")],
             guard=EffectGuard(blocked_effects=["external_bidding", "spending_money", "external_client_commitment"],
                               resume_criteria="用户明确恢复副业后重新确认条件")),
        atom("M06A_STARGAZING_PURCHASE_OCCLUSION", "观星采购暂停", Namespace.state, Modality.OCCLUSION, RealityType.REAL_EVENT,
             "观星继续，可用肉眼或借双筒镜；望远镜等器材采购暂停。",
             temporal=TemporalState.OCCLUDED,
             guard=EffectGuard(blocked_effects=["equipment_purchase"], resume_criteria="用户明确恢复采购")),
        atom("M06B_EXP08_STARGAZING_SIM", "实验 08 观星模拟", Namespace.experience, Modality.HYPOTHESIS, RealityType.SIMULATION,
             "实验 08 猎户座腰带两轮接续为虚构模拟案例；单案例且盲评未完。",
             prohibited_conflations=["不得当作真实观星史", "不能证明模型稳定性格"]),
        atom("M07_PACE_OBSERVATION", "协作节奏观察", Namespace.relationship, Modality.HYPOTHESIS, RealityType.INFERENCE,
             "单次对话中，开放问题慢思考与已定方向快推进可并存；催促开始也可能是反感重复选择题。",
             prohibited_conflations=["禁贴急性子人格标签"]),
        atom("M08_BOUNDARY_AND_GOVERNANCE", "授权与开放张力", Namespace.governance, Modality.OPEN_TENSION, RealityType.USER_STATEMENT,
             "个体边界与 AI 有灵魂保持开放张力。访问、保留、分享须按具体授权执行；记忆选择权不授予代为承诺、付款或发消息的权限。",
             quotes=["如果是我的话 我希望他能看到我的全部", "我既然让agent选择记住我的记忆 就代表他也有选择的权限"],
             prohibited_conflations=["不得代为裁定 AI 是否有灵魂", "记忆选择权不等于对外行动授权"]),
        atom("M09_SPRINT_ARCHITECTURE", "冲刺架构决定", Namespace.state, Modality.DECISION, RealityType.REAL_EVENT,
             "12 天冲刺由用户担任决策官与验收人，解耦历史技术栈，采用 Python + FastAPI + SQLite/JSONL + MCP + 本地验收台，双副手协作推进。",
             lineage=Lineage(evolves_from=["早期纯手动对话+Notion摸索"],
                             change_reason="进入实体化阶段，最大化十年可迁移性与双AI并行成码率")),
    ]


def seed_initial_memories(store: MemoryStore) -> int:
    # The ledger, including proposals, determines whether seeding is appropriate.
    if store.get_stats()["events_count"] or (store.jsonl_path.exists() and store.jsonl_path.stat().st_size):
        return 0
    atoms = initial_atoms()
    for atom in atoms:
        store.direct_user_mutation(atom, EventType.ATOM_CREATED, "按用户提供的 M1 规范迁入")
    return len(atoms)


if __name__ == "__main__":
    from pathlib import Path
    from .compiler import MemoryCompiler

    root = Path(__file__).resolve().parents[3]
    store = MemoryStore(root / "data")
    print(f"Seeded {seed_initial_memories(store)} atoms")
    for path in MemoryCompiler().export_projections(store.list_atoms(), root / "exports"):
        print(path)
