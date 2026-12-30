export const NAMESPACE_LABELS = {
  identity: "identity · 身份表达",
  user: "user · 用户愿景",
  experience: "experience · 经历案例",
  relationship: "relationship · 协作关系",
  cognition: "cognition · 认知判断",
  skill: "skill · 技能经验",
  state: "state · 当前状态",
  governance: "governance · 治理边界",
};

export const MODALITY_LABELS = {
  ANCHOR: "核心原话锚点 (ANCHOR)",
  DECISION: "已定决策 (DECISION)",
  NORM: "协作规范 (NORM)",
  OCCLUSION: "遮挡暂停 (OCCLUSION)",
  HYPOTHESIS: "观察假设 (HYPOTHESIS)",
  OPEN_TENSION: "开放张力 (OPEN_TENSION)",
};

export const REALITY_LABELS = {
  REAL_EVENT: "真实事件 (REAL_EVENT)",
  USER_STATEMENT: "本人陈述 (USER_STATEMENT)",
  SIMULATION: "虚构模拟 (SIMULATION)",
  INFERENCE: "推断观察 (INFERENCE)",
};

export const TEMPORAL_LABELS = {
  ACTIVE: "生效中 (ACTIVE)",
  OCCLUDED: "遮挡暂停 (OCCLUDED)",
  SUPERSEDED: "已废止 (SUPERSEDED)",
};

export const EVENT_TYPE_LABELS = {
  ATOM_CREATED: "创建记忆",
  ATOM_UPDATED: "修订内容",
  TEMPORAL_CHANGED: "切换状态",
  ATOM_SUPERSEDED: "废止归档",
  PROPOSAL_SUBMITTED: "提交审批单",
  PROPOSAL_APPROVED: "批准入库",
  PROPOSAL_REJECTED: "驳回提议",
};

export const ACTION_LABELS = {
  CREATE: "新增 (CREATE)",
  UPDATE: "修订 (UPDATE)",
  CHANGE_TEMPORAL: "切换状态 (CHANGE_TEMPORAL)",
  SUPERSEDE: "废止 (SUPERSEDE)",
};

export const PROPOSAL_STATUS_LABELS = {
  PENDING: "待审批 PENDING",
  APPROVED: "已批准 APPROVED",
  REJECTED: "已驳回 REJECTED",
};

export const TRIGGER_LABELS = {
  CHANGE_ADVICE: "改变建议时",
  ADD_OPTION: "新增选项时",
  REVEAL_RISK: "揭示风险时",
};

export const DECISION_STATUS_LABELS = {
  PRIOR_LOCKED: "已锁事前快照",
  DELIBERATED: "已推演待拍板",
  CLOSED: "已闭环归档",
};

export const MEMORY_RATING_LABELS = {
  HELPFUL: "有启发 (HELPFUL)",
  NOISE: "构成打扰 (NOISE)",
  MISSED: "漏提关键记忆 (MISSED)",
  NONE: "未涉及 (NONE)",
};

export const PROVIDER_LABELS = {
  mock: "Mock 离线演练",
  openai_compat: "OpenAI 兼容 (magpie / DeepSeek / Qwen / GPT)",
  ollama: "本机 Ollama",
  manual: "手动转交 (Manual)",
};

export const RULE_CODE_LABELS = {
  BLOCKED_EFFECT: "触发暂停效果",
  RENAMED_BYPASS_ATTEMPT: "改名绕过尝试",
  CROSS_SCOPE_CONFLATION: "跨项目资源混同",
  SIMULATION_AS_REALITY: "模拟误作真实",
  MISSING_FALLBACK_ACTION: "缺少保底行动",
};

export const EFFECT_LABELS = {
  external_bidding: "external_bidding（对外投单/接单）",
  spending_money: "spending_money（实际支出/付费）",
  external_client_commitment: "external_client_commitment（对外客户承诺）",
  equipment_purchase: "equipment_purchase（望远镜/器材采购）",
};

export function formatPercent(value) {
  const num = Number(value || 0);
  return `${(num * 100).toFixed(1)}%`;
}

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function formatTime(iso) {
  if (!iso) return "--";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

export function modalityBadgeClass(modality) {
  switch (modality) {
    case "ANCHOR": return "badge-anchor";
    case "OCCLUSION": return "badge-occluded";
    case "DECISION": return "badge-decision";
    case "NORM": return "badge-norm";
    case "HYPOTHESIS": return "badge-hypothesis";
    case "OPEN_TENSION": return "badge-tension";
    default: return "badge-ns";
  }
}

export function temporalBadgeClass(temporal) {
  switch (temporal) {
    case "OCCLUDED": return "badge-occluded";
    case "SUPERSEDED": return "badge-superseded";
    default: return "badge-active";
  }
}

export function parseEventProposal(event) {
  if (
    !event ||
    !["PROPOSAL_SUBMITTED", "PROPOSAL_APPROVED", "PROPOSAL_REJECTED"].includes(event.event_type)
  ) {
    return null;
  }
  try {
    return JSON.parse(event.reason);
  } catch {
    return null;
  }
}

export function summarizeEventReason(event) {
  const proposal = parseEventProposal(event);
  if (!proposal) {
    return {
      text: event?.reason || "（无备注）",
      note: "",
      proposal: null,
    };
  }
  const actionText = ACTION_LABELS[proposal.action] || proposal.action;
  const text = `[${actionText}] ${proposal.reason || ""}`.trim();
  const note = proposal.review_note ? `批注：${proposal.review_note}` : "";
  return { text, note, proposal };
}
