import { escapeHtml, TEMPORAL_LABELS } from "./labels.js";

/**
 * 对比 before_snapshot 与 after_snapshot，返回人类可读的变更 HTML 片段
 */
export function renderAtomDiff(before, after) {
  if (!before && !after) return "";
  if (!before && after) {
    return `
      <div class="diff-box">
        <div class="diff-line-new"><span class="diff-label">新建 v${after.lineage?.version ?? 1}</span>${escapeHtml(after.title)}：${escapeHtml(after.statement)}</div>
      </div>
    `;
  }
  if (before && !after) {
    return `
      <div class="diff-box">
        <div class="diff-line-old"><span class="diff-label">原有</span>${escapeHtml(before.title)}：${escapeHtml(before.statement)}</div>
      </div>
    `;
  }

  const parts = [];
  if (before.grounding?.temporal !== after.grounding?.temporal) {
    const oldT = TEMPORAL_LABELS[before.grounding?.temporal] || before.grounding?.temporal;
    const newT = TEMPORAL_LABELS[after.grounding?.temporal] || after.grounding?.temporal;
    parts.push(`<div class="diff-line-old"><span class="diff-label">状态变更前</span>${escapeHtml(oldT)}</div>`);
    parts.push(`<div class="diff-line-new"><span class="diff-label">状态变更后</span>${escapeHtml(newT)}</div>`);
  }
  if (before.title !== after.title) {
    parts.push(`<div class="diff-line-old"><span class="diff-label">标题变更前</span>${escapeHtml(before.title)}</div>`);
    parts.push(`<div class="diff-line-new"><span class="diff-label">标题变更后</span>${escapeHtml(after.title)}</div>`);
  }
  if (before.statement !== after.statement) {
    parts.push(`<div class="diff-line-old"><span class="diff-label">陈述变更前</span>${escapeHtml(before.statement)}</div>`);
    parts.push(`<div class="diff-line-new"><span class="diff-label">陈述变更后</span>${escapeHtml(after.statement)}</div>`);
  }

  const oldResume = before.guard?.resume_criteria || "";
  const newResume = after.guard?.resume_criteria || "";
  if (oldResume !== newResume) {
    parts.push(`<div class="diff-line-old"><span class="diff-label">恢复条件前</span>${escapeHtml(oldResume || "（空）")}</div>`);
    parts.push(`<div class="diff-line-new"><span class="diff-label">恢复条件后</span>${escapeHtml(newResume || "（空）")}</div>`);
  }

  if (!parts.length) {
    return `<div class="diff-box"><span class="muted-text">元数据/版本留痕更新（v${before.lineage?.version ?? 1} → v${after.lineage?.version ?? 1}）</span></div>`;
  }
  return `<div class="diff-box">${parts.join("")}</div>`;
}
