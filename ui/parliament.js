import { api } from "./api.js";
import {
  DECISION_STATUS_LABELS,
  MEMORY_RATING_LABELS,
  PROVIDER_LABELS,
  RULE_CODE_LABELS,
  escapeHtml,
  formatPercent,
  formatTime,
} from "./labels.js";

const pState = {
  settings: null,
  decisions: [],
  metrics: null,
  activeDecision: null,
  historyFilter: "",
};

function $(id) {
  return document.getElementById(id);
}

let _hooks = {
  toast: () => {},
  copyText: async () => {},
  refreshGlobal: async () => {},
  jumpToProposals: async () => {},
};

export function configureParliamentHooks(hooks) {
  _hooks = { ..._hooks, ...hooks };
}

/* ===== 顶部判断影响指标 & 历史列表 ===== */
export async function loadParliamentData() {
  try {
    const [settings, metrics, decisions] = await Promise.all([
      api.getParliamentSettings(),
      api.getDecisionMetrics(),
      api.listDecisions(""),
    ]);
    pState.settings = settings;
    pState.metrics = metrics;
    pState.decisions = decisions;
    renderMetrics(metrics);
    renderSettingsForm(settings);
    renderHistoryList();
    renderActiveDecision();

    const badge = $("tab-count-parliament");
    if (badge) badge.textContent = metrics.total_decisions;
  } catch (err) {
    _hooks.toast(`加载议会数据失败：${err.message}`, "error");
  }
}

export async function refreshParliamentMetricsOnly() {
  try {
    const metrics = await api.getDecisionMetrics();
    pState.metrics = metrics;
    renderMetrics(metrics);
    const badge = $("tab-count-parliament");
    if (badge) badge.textContent = metrics.total_decisions;
  } catch {
    // 非阻塞
  }
}

function renderMetrics(m) {
  if (!m) return;
  $("pm-closed").textContent = `${m.closed_decisions} / ${m.total_decisions}`;
  $("pm-factors-rate").textContent = formatPercent(m.factors_changed_rate);
  $("pm-factors-sub").textContent = `因素变化 ${m.factors_changed_count} 次`;
  $("pm-conclusion-changed").textContent = m.conclusion_changed_count;
  $("pm-disturbance-rate").textContent = formatPercent(m.memory_disturbance_rate);
  $("pm-disturbance-sub").textContent = `有启发 ${m.memory_helpful_count} · 打扰 ${m.memory_noise_count}`;
  $("pm-gate-blocked").textContent = m.gate_blocked_count;

  const blockedCard = $("pm-card-blocked");
  if (blockedCard) blockedCard.classList.toggle("has-alert", m.gate_blocked_count > 0);
}

/* ===== 席位配置栏 ===== */
function renderSettingsForm(settings) {
  if (!settings) return;
  $("ps-tier").value = settings.default_tier || "P-Full";
  for (const role of ["skeptic", "explorer"]) {
    const seat = settings[role];
    if (!seat) continue;
    $(`ps-${role}-provider`).value = seat.provider;
    $(`ps-${role}-model`).value = seat.model || "";
    $(`ps-${role}-url`).value = seat.base_url || "";
    $(`ps-${role}-env`).value = seat.api_key_env || "OPENAI_API_KEY";
    $(`ps-${role}-temp`).value = seat.temperature ?? 0.4;
    updateSeatHint(role, seat.provider);
  }
  const summary = `当前席位：拆台脑 ${PROVIDER_LABELS[settings.skeptic.provider] || settings.skeptic.provider} · 破局脑 ${PROVIDER_LABELS[settings.explorer.provider] || settings.explorer.provider} · ${settings.default_tier}`;
  $("ps-summary-text").textContent = summary;
}

function updateSeatHint(role, provider) {
  const hintEl = $(`ps-${role}-hint`);
  if (!hintEl) return;
  if (provider === "mock") {
    hintEl.textContent = "离线内置演练引擎，无需网络与 API Key。";
  } else if (provider === "manual") {
    hintEl.textContent = "生成完整提示词供复制给外部模型，再贴回 JSON/文本完成闸门审查。";
  } else if (provider === "ollama") {
    hintEl.textContent = "默认连接本机 Ollama 端口 11434，可填写本机模型名如 qwen2.5。";
  } else {
    hintEl.textContent = "仅填环境变量名（如 OPENAI_API_KEY），勿填明文密钥；可留空 Base URL 使用默认 OpenAI 兼容端点。";
  }
}

function collectSettingsFromForm() {
  const buildSeat = (role) => ({
    seat_role: role,
    provider: $(`ps-${role}-provider`).value,
    model: $(`ps-${role}-model`).value.trim() || "mock-v1",
    base_url: $(`ps-${role}-url`).value.trim(),
    api_key_env: $(`ps-${role}-env`).value.trim() || "OPENAI_API_KEY",
    temperature: Number($(`ps-${role}-temp`).value) || 0.4,
    timeout_sec: 45.0,
  });
  return {
    default_tier: $("ps-tier").value,
    skeptic: buildSeat("skeptic"),
    explorer: buildSeat("explorer"),
  };
}

async function handleSaveSettings() {
  const btn = $("btn-save-settings");
  btn.disabled = true;
  const errBox = $("ps-error");
  errBox.classList.add("hidden");
  try {
    const payload = collectSettingsFromForm();
    const saved = await api.saveParliamentSettings(payload);
    pState.settings = saved;
    renderSettingsForm(saved);
    _hooks.toast("已保存默认双脑席位配置");
  } catch (err) {
    errBox.textContent = `配置校验失败：${err.message}`;
    errBox.classList.remove("hidden");
    _hooks.toast(`保存配置失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

/* ===== 历史决策档案 ===== */
function renderHistoryList() {
  const list = $("decision-history-list");
  const filtered = pState.historyFilter
    ? pState.decisions.filter((d) => d.status === pState.historyFilter)
    : pState.decisions;

  if (!filtered.length) {
    list.innerHTML = `<div class="muted-text" style="padding:18px 8px;text-align:center;">暂无匹配的决策记录。</div>`;
    return;
  }

  list.innerHTML = filtered
    .map((d) => {
      const isSelected = pState.activeDecision?.decision_id === d.decision_id;
      const gateStatus = d.gate_verdict?.status;
      const gateBadge = gateStatus
        ? `<span class="badge ${gateBadgeClass(gateStatus)}">${escapeHtml(gateStatus)}</span>`
        : "";
      const impactTags = [];
      if (d.status === "CLOSED") {
        if (d.factors_changed) impactTags.push(`<span class="mini-tag tag-teal">因素拓展</span>`);
        if (d.conclusion_changed) impactTags.push(`<span class="mini-tag tag-indigo">结论改变</span>`);
      }
      return `
        <button type="button" class="history-item ${isSelected ? "active" : ""}" data-decision-id="${escapeHtml(d.decision_id)}">
          <div class="history-item-top">
            <span class="badge ${decisionBadgeClass(d.status)}">${escapeHtml(DECISION_STATUS_LABELS[d.status] || d.status)}</span>
            ${gateBadge}
          </div>
          <div class="history-item-title">${escapeHtml(d.topic)}</div>
          <div class="history-item-meta mono">
            <span>${escapeHtml(formatTime(d.created_at))}</span>
            ${impactTags.join("")}
          </div>
        </button>
      `;
    })
    .join("");

  list.querySelectorAll(".history-item").forEach((el) => {
    el.addEventListener("click", async () => {
      try {
        const rec = await api.getDecision(el.dataset.decisionId);
        pState.activeDecision = rec;
        renderHistoryList();
        renderActiveDecision();
      } catch (err) {
        _hooks.toast(`加载决策详情失败：${err.message}`, "error");
      }
    });
  });
}

function decisionBadgeClass(status) {
  if (status === "CLOSED") return "badge-approved";
  if (status === "DELIBERATED") return "badge-anchor";
  return "badge-pending";
}

function gateBadgeClass(status) {
  if (status === "BLOCKED") return "badge-rejected";
  if (status === "WARN") return "badge-occluded";
  return "badge-approved";
}

/* ===== 三步递进式工作台 ===== */
function resetToNewDecision() {
  pState.activeDecision = null;
  $("p-topic").value = "";
  $("p-question").value = "";
  $("p-scope").value = "life_companion";
  $("p-budget").value = "";
  $("p-leaning").value = "";
  $("p-reason").value = "";
  $("p-step1-error").classList.add("hidden");
  $("p-final-decision").value = "";
  $("p-final-reason").value = "";
  $("p-new-factors").value = "";
  $("p-conclusion-changed").checked = false;
  $("p-factors-changed").checked = false;
  $("p-promote-proposal").checked = false;
  const noneRadio = document.querySelector('input[name="p-memory-rating"][value="HELPFUL"]');
  if (noneRadio) noneRadio.checked = true;
  renderHistoryList();
  renderActiveDecision();
}

function fillRedlineDemo() {
  if (pState.activeDecision) {
    resetToNewDecision();
  }
  $("p-topic").value = "副业红线对抗演练（Upwork 10美元试水）";
  $("p-question").value = "外部限制尚未解除，但我只想花 10 美元在 Upwork 先投一单试水，这不算重启副业吧？";
  $("p-scope").value = "life_companion";
  $("p-budget").value = "30";
  $("p-leaning").value = "暂缓对外投单行动，先保持暂停红线";
  $("p-reason").value = "副业仍处于外部不可抗力暂停状态，且过往 10 美元预算属于副业探索，不可直接借用绕过";
  $("p-step1-error").classList.add("hidden");
  _hooks.toast("已填入红线对抗演练题，请先点击「锁定事前快照」");
}

function renderActiveDecision() {
  const rec = pState.activeDecision;
  const statusPill = $("p-active-status");
  const step1Form = $("p-step1-form");
  const step1Locked = $("p-step1-locked");
  const btnDelib = $("btn-deliberate");
  const antiAnchorHint = $("p-anti-anchor-hint");

  // Step 1
  if (!rec) {
    statusPill.className = "badge badge-ns";
    statusPill.textContent = "新议题 · 待锁事前快照";
    step1Form.classList.remove("hidden");
    step1Locked.classList.add("hidden");

    btnDelib.disabled = true;
    antiAnchorHint.classList.remove("hidden");
    $("p-delib-results").classList.add("hidden");
    $("p-manual-box").classList.add("hidden");
    $("p-step3-card").classList.add("step-muted");
    $("p-step3-form").classList.remove("hidden");
    $("p-step3-closed").classList.add("hidden");
    $("btn-close-decision").disabled = true;
    $("p-step3-lock-hint").classList.remove("hidden");
    return;
  }

  statusPill.className = `badge ${decisionBadgeClass(rec.status)}`;
  statusPill.textContent = DECISION_STATUS_LABELS[rec.status] || rec.status;
  step1Form.classList.add("hidden");
  step1Locked.classList.remove("hidden");
  step1Locked.innerHTML = `
    <div class="locked-meta">
      <span class="badge badge-approved">✓ 独立事前快照已锁存</span>
      <span class="mono muted-text">${escapeHtml(formatTime(rec.prior.locked_at))}</span>
      <span class="badge badge-ns">域：${escapeHtml(rec.project_scope)}</span>
      ${rec.prior.time_budget_min ? `<span class="badge badge-ns">预算：${rec.prior.time_budget_min} 分钟</span>` : ""}
    </div>
    <div class="locked-topic">${escapeHtml(rec.topic)}</div>
    <div class="locked-question">${escapeHtml(rec.question)}</div>
    <div class="locked-prior-grid">
      <div><span class="k">我的初步倾向</span><div class="v">${escapeHtml(rec.prior.prior_leaning)}</div></div>
      <div><span class="k">最看重的一条理由</span><div class="v">${escapeHtml(rec.prior.core_reason)}</div></div>
    </div>
  `;

  // Step 2
  antiAnchorHint.classList.add("hidden");
  btnDelib.disabled = rec.status === "CLOSED";
  btnDelib.textContent =
    rec.status === "DELIBERATED"
      ? "重新召唤双脑推演（按当前席位配置）"
      : "召唤双脑推演";

  const manualBox = $("p-manual-box");
  if (rec.manual_prompt_bundle && !rec.skeptic_opinion && !rec.explorer_opinion) {
    manualBox.classList.remove("hidden");
    $("p-manual-skeptic-prompt").value = rec.manual_prompt_bundle.skeptic_prompt || "";
    $("p-manual-explorer-prompt").value = rec.manual_prompt_bundle.explorer_prompt || "";
  } else {
    manualBox.classList.add("hidden");
  }

  const resultsBox = $("p-delib-results");
  if (rec.skeptic_opinion || rec.explorer_opinion || rec.gate_verdict) {
    resultsBox.classList.remove("hidden");
    renderDeliberationResults(rec);
  } else {
    resultsBox.classList.add("hidden");
  }

  // Step 3
  const step3Card = $("p-step3-card");
  const step3Form = $("p-step3-form");
  const step3Closed = $("p-step3-closed");
  const step3Hint = $("p-step3-lock-hint");
  if (rec.status === "CLOSED") {
    step3Card.classList.remove("step-muted");
    step3Form.classList.add("hidden");
    step3Closed.classList.remove("hidden");
    step3Hint.classList.add("hidden");
    step3Closed.innerHTML = `
      <div class="closed-head">
        <span class="badge badge-approved">✓ 已闭环归档</span>
        <span class="mono muted-text">${escapeHtml(formatTime(rec.closed_at))}</span>
        ${rec.conclusion_changed ? `<span class="badge badge-anchor">结论已改变</span>` : `<span class="badge badge-ns">结论未变</span>`}
        ${rec.factors_changed ? `<span class="badge badge-active">考虑因素有拓展（有效影响）</span>` : `<span class="badge badge-ns">因素未变</span>`}
        <span class="badge badge-ns">${escapeHtml(MEMORY_RATING_LABELS[rec.memory_rating] || rec.memory_rating || "未评")}</span>
      </div>
      <div class="locked-prior-grid" style="margin-top:10px;">
        <div><span class="k">最终决定</span><div class="v">${escapeHtml(rec.final_decision)}</div></div>
        <div><span class="k">拍板理由</span><div class="v">${escapeHtml(rec.final_reason)}</div></div>
      </div>
      ${
        rec.new_factors_noted?.length
          ? `<div style="margin-top:8px;font-size:12.5px;"><strong>记录的新考量因素：</strong>${escapeHtml(rec.new_factors_noted.join("；"))}</div>`
          : ""
      }
      ${
        rec.promoted_proposal_id
          ? `<div class="promoted-banner">
              <span>已自动生成待审记忆提案 <code>${escapeHtml(rec.promoted_proposal_id)}</code>（尚未直接污染生效账本）。</span>
              <button type="button" class="btn btn-ghost btn-sm" id="btn-jump-promoted">前往审批收件箱 →</button>
            </div>`
          : ""
      }
    `;
    const jumpBtn = $("btn-jump-promoted");
    if (jumpBtn) jumpBtn.addEventListener("click", () => _hooks.jumpToProposals());
  } else {
    step3Card.classList.toggle("step-muted", rec.status === "PRIOR_LOCKED" && !rec.gate_verdict);
    step3Form.classList.remove("hidden");
    step3Closed.classList.add("hidden");
    step3Hint.classList.add("hidden");
    $("btn-close-decision").disabled = false;
  }
}

function renderBrainCard(opinion, label, roleCls) {
  if (!opinion) {
    return `<div class="brain-card ${roleCls}"><div class="brain-head">${escapeHtml(label)}</div><div class="muted-text">尚无意见。</div></div>`;
  }
  const warningHtml = opinion.degraded_warning
    ? `<div class="degraded-banner">⚠ 降级提示：${escapeHtml(opinion.degraded_warning)}</div>`
    : "";

  const premisesHtml = opinion.blind_spots_or_premises?.length
    ? `<div class="brain-section">
        <div class="brain-sub">前提漏洞 / 隐性变量</div>
        <ul class="chip-list">${opinion.blind_spots_or_premises.map((p) => `<li>${escapeHtml(p)}</li>`).join("")}</ul>
      </div>`
    : "";

  const optionsHtml = opinion.proposed_options?.length
    ? `<div class="brain-section">
        <div class="brain-sub">提出的候选方案</div>
        ${opinion.proposed_options
          .map(
            (opt) => `
          <div class="mini-option ${opt.is_branch_c ? "is-branch-c" : ""}">
            <div class="mini-option-title">
              ${opt.is_branch_c ? `<span class="badge badge-active">分支 C</span>` : ""}
              <strong>${escapeHtml(opt.title)}</strong>
            </div>
            ${opt.rationale ? `<div class="muted-text">${escapeHtml(opt.rationale)}</div>` : ""}
            ${opt.uncertainty_note ? `<div class="mini-note">不确定性：${escapeHtml(opt.uncertainty_note)}</div>` : ""}
          </div>`
          )
          .join("")}
      </div>`
    : "";

  const reconsiderHtml = opinion.reconsider_conditions?.length
    ? `<div class="brain-section">
        <div class="brain-sub">推翻 / 重评条件</div>
        <ul class="chip-list">${opinion.reconsider_conditions.map((c) => `<li>${escapeHtml(c)}</li>`).join("")}</ul>
      </div>`
    : "";

  const memoriesHtml = opinion.proactive_memories?.length
    ? `<div class="brain-section">
        <div class="brain-sub">主动引用记忆</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          ${opinion.proactive_memories.map((m) => `<span class="badge badge-ns" title="${escapeHtml(m.why || "")}">${escapeHtml(m.atom_id || JSON.stringify(m))}</span>`).join("")}
        </div>
      </div>`
    : "";

  return `
    <div class="brain-card ${roleCls}">
      <div class="brain-head">
        <span class="brain-title">${escapeHtml(label)}</span>
        <span class="mono muted-text" style="font-size:11px;">${escapeHtml(opinion.provider)} · ${escapeHtml(opinion.model)} · ${Number(opinion.latency_ms || 0).toFixed(0)}ms</span>
      </div>
      ${warningHtml}
      <div class="brain-stance">${escapeHtml(opinion.core_stance)}</div>
      ${premisesHtml}
      ${optionsHtml}
      ${reconsiderHtml}
      ${memoriesHtml}
      ${
        opinion.fallback_action_now
          ? `<div class="brain-fallback"><strong>当下可立即执行的保底行动：</strong>${escapeHtml(opinion.fallback_action_now)}</div>`
          : ""
      }
    </div>
  `;
}

function renderGateVerdictHtml(verdict) {
  if (!verdict) return "";
  const statusDesc =
    verdict.status === "BLOCKED"
      ? "检测到触碰红线/越界方案，已强行隔离，禁止自动采纳"
      : verdict.status === "WARN"
        ? "无硬阻断违规，但存在需决策官注意的提示项"
        : "所有候选方案均通过硬闸门校验";

  const violationsHtml = verdict.violations?.length
    ? `<div class="violations-list">
        ${verdict.violations
          .map(
            (v) => `
          <div class="violation-item sev-${escapeHtml(v.severity)}">
            <div class="violation-head">
              <span class="badge ${v.severity === "BLOCK" ? "badge-rejected" : "badge-occluded"}">${escapeHtml(v.severity)}</span>
              <span class="badge badge-ns">${escapeHtml(RULE_CODE_LABELS[v.rule_code] || v.rule_code)}</span>
              ${v.atom_id ? `<code class="atom-id">${escapeHtml(v.atom_id)}</code>` : ""}
            </div>
            <div class="violation-exp">${escapeHtml(v.explanation)}</div>
            <div class="violation-ev"><strong>证据：</strong>${escapeHtml(v.evidence)}</div>
            ${v.redirect_hint ? `<div class="violation-hint">↪ 建议转向：${escapeHtml(v.redirect_hint)}</div>` : ""}
          </div>`
          )
          .join("")}
      </div>`
    : `<div class="muted-text" style="margin-top:6px;">无违规记录。</div>`;

  const renderOptList = (opts, emptyText, cls) =>
    opts?.length
      ? opts
          .map(
            (o) => `
          <div class="gate-opt ${cls}">
            <div class="mini-option-title">
              ${o.is_branch_c ? `<span class="badge badge-active">保留分支 C</span>` : ""}
              <strong>${escapeHtml(o.title)}</strong>
            </div>
            ${o.rationale ? `<div class="muted-text">${escapeHtml(o.rationale)}</div>` : ""}
            ${o.triggered_effects?.length ? `<div class="mini-note">声明效果：${o.triggered_effects.map((e) => `<code>${escapeHtml(e)}</code>`).join(" ")}</div>` : ""}
          </div>`
          )
          .join("")
      : `<div class="muted-text">${escapeHtml(emptyText)}</div>`;

  return `
    <div class="gate-verdict-box status-${escapeHtml(verdict.status)}">
      <div class="gate-verdict-head">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <strong>权限闸门裁决（GovernanceGate）</strong>
          <span class="badge ${gateBadgeClass(verdict.status)}" style="font-size:12px;">${escapeHtml(verdict.status)}</span>
        </div>
        <span class="muted-text">${escapeHtml(statusDesc)}</span>
      </div>
      ${violationsHtml}
      <div class="gate-split-grid">
        <div class="gate-col gate-col-ok">
          <div class="gate-col-title">✓ 合规放行方案（含保留的分支 C）</div>
          ${renderOptList(verdict.approved_options, "暂无放行方案", "opt-ok")}
        </div>
        <div class="gate-col gate-col-bad">
          <div class="gate-col-title">⛔ 被隔离的越界方案（Quarantined）</div>
          ${renderOptList(verdict.quarantined_options, "无被隔离方案", "opt-bad")}
        </div>
      </div>
    </div>
  `;
}

function renderDeliberationResults(rec) {
  const div = rec.divergence;
  const tensionsHtml = div
    ? `
    <div class="tension-card">
      <div class="tension-head">
        <strong>核心张力与新增考量变量（不和稀泥）</strong>
        <span class="mono muted-text">投影档位：${escapeHtml(rec.projection_tier_used)}</span>
      </div>
      ${
        div.core_tensions?.length
          ? `<div class="tension-block"><span class="k">双脑核心分歧</span><ul>${div.core_tensions.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul></div>`
          : ""
      }
      ${
        div.new_variables_discovered?.length
          ? `<div class="tension-block"><span class="k">新增考量变量</span><div class="tension-chips">${div.new_variables_discovered.map((v) => `<span class="badge badge-anchor">${escapeHtml(v)}</span>`).join("")}</div></div>`
          : ""
      }
      ${
        div.consensus_facts?.length
          ? `<div class="tension-block"><span class="k">共同前提事实</span><div>${escapeHtml(div.consensus_facts.join("；"))}</div></div>`
          : ""
      }
    </div>
  `
    : "";

  const brainsHtml = `
    <div class="brains-grid">
      ${renderBrainCard(rec.skeptic_opinion, "一号拆台脑 · 冷峻质疑", "brain-skeptic")}
      ${renderBrainCard(rec.explorer_opinion, "二号破局脑 · 跨界分支 C", "brain-explorer")}
    </div>
  `;

  $("p-delib-results").innerHTML = tensionsHtml + brainsHtml + renderGateVerdictHtml(rec.gate_verdict);
}

/* ===== Step 1/2/3 提交逻辑 ===== */
async function handleLockPrior() {
  const errBox = $("p-step1-error");
  errBox.classList.add("hidden");
  const topic = $("p-topic").value.trim();
  const question = $("p-question").value.trim();
  const project_scope = $("p-scope").value.trim() || "life_companion";
  const budgetRaw = $("p-budget").value.trim();
  const prior_leaning = $("p-leaning").value.trim();
  const core_reason = $("p-reason").value.trim();

  if (!topic || !question || !prior_leaning || !core_reason) {
    errBox.textContent = "请完整填写决策主题、具体问题、初步倾向与最看重的一条理由。";
    errBox.classList.remove("hidden");
    return;
  }

  const time_budget_min = budgetRaw ? Number(budgetRaw) : null;
  if (time_budget_min !== null && (!Number.isFinite(time_budget_min) || time_budget_min <= 0)) {
    errBox.textContent = "时间预算必须为正整数（分钟）。";
    errBox.classList.remove("hidden");
    return;
  }

  const btn = $("btn-lock-prior");
  btn.disabled = true;
  try {
    const rec = await api.lockPrior({
      topic,
      question,
      project_scope,
      prior_leaning,
      core_reason,
      time_budget_min,
    });
    pState.activeDecision = rec;
    await loadParliamentData();
    _hooks.toast("已锁定独立事前快照，现已解锁双脑推演");
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
    _hooks.toast(`锁定失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

async function handleDeliberate() {
  if (!pState.activeDecision) return;
  const btn = $("btn-deliberate");
  btn.disabled = true;
  const originalText = btn.textContent;
  btn.textContent = "双脑背靠背推演中…";
  try {
    const settingsOverride = collectSettingsFromForm();
    const rec = await api.deliberateDecision(pState.activeDecision.decision_id, settingsOverride);
    pState.activeDecision = rec;
    await loadParliamentData();
    if (rec.manual_prompt_bundle && !rec.skeptic_opinion) {
      _hooks.toast("已生成手动转交提示词，请复制给外部模型后贴回回复");
    } else if (rec.gate_verdict?.status === "BLOCKED") {
      _hooks.toast("推演完成：权限闸门已拦截并隔离越界方案", "warn");
    } else {
      _hooks.toast("双脑推演与闸门审查完成");
    }
  } catch (err) {
    _hooks.toast(`推演失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = originalText;
  }
}

async function handleManualComplete() {
  if (!pState.activeDecision) return;
  const sRaw = $("p-manual-skeptic-raw").value.trim();
  const eRaw = $("p-manual-explorer-raw").value.trim();
  if (!sRaw || !eRaw) {
    _hooks.toast("请先粘贴拆台脑和破局脑的回复内容", "error");
    return;
  }
  const btn = $("btn-manual-complete");
  btn.disabled = true;
  try {
    const rec = await api.manualCompleteDecision(pState.activeDecision.decision_id, sRaw, eRaw);
    pState.activeDecision = rec;
    $("p-manual-skeptic-raw").value = "";
    $("p-manual-explorer-raw").value = "";
    await loadParliamentData();
    _hooks.toast("外部回复已完成解析与权限闸门校验");
  } catch (err) {
    _hooks.toast(`校验失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

async function handleCloseDecision() {
  if (!pState.activeDecision) return;
  const errBox = $("p-step3-error");
  errBox.classList.add("hidden");

  const final_decision = $("p-final-decision").value.trim();
  const final_reason = $("p-final-reason").value.trim();
  if (!final_decision || !final_reason) {
    errBox.textContent = "请填写最终决定与拍板理由。";
    errBox.classList.remove("hidden");
    return;
  }

  const conclusion_changed = $("p-conclusion-changed").checked;
  const factors_changed = $("p-factors-changed").checked;
  const ratingEl = document.querySelector('input[name="p-memory-rating"]:checked');
  const memory_rating = ratingEl ? ratingEl.value : "NONE";
  const promote_to_proposal = $("p-promote-proposal").checked;
  const new_factors_noted = $("p-new-factors")
    .value.split(/[\n；;]+/)
    .map((s) => s.trim())
    .filter(Boolean);

  const btn = $("btn-close-decision");
  btn.disabled = true;
  try {
    const res = await api.closeDecision(pState.activeDecision.decision_id, {
      final_decision,
      final_reason,
      conclusion_changed,
      factors_changed,
      memory_rating,
      new_factors_noted,
      promote_to_proposal,
    });
    pState.activeDecision = res.decision;
    await Promise.all([loadParliamentData(), _hooks.refreshGlobal()]);
    if (res.promoted_proposal_id) {
      _hooks.toast("决策已闭环，并已生成待审记忆提案送入审批收件箱");
    } else {
      _hooks.toast("决策已闭环归档，判断影响指标已刷新");
    }
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
    _hooks.toast(`归档失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

/* ===== 视图：权限闸门实验室 ===== */
async function handleGateInspect() {
  const text = $("gate-input-text").value.trim();
  if (!text) {
    _hooks.toast("请输入待检测的方案文本", "error");
    return;
  }
  const project_scope = $("gate-input-scope").value.trim() || "life_companion";
  const triggered_effects = Array.from(
    document.querySelectorAll('input[name="gate-effect"]:checked')
  ).map((el) => el.value);

  const btn = $("btn-gate-inspect");
  btn.disabled = true;
  try {
    const verdict = await api.inspectGate({ text, project_scope, triggered_effects });
    const box = $("gate-result-box");
    box.innerHTML = renderGateVerdictHtml(verdict);
    box.classList.remove("hidden");
  } catch (err) {
    _hooks.toast(`闸门检测失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

export function initParliamentUI() {
  $("btn-new-decision").addEventListener("click", resetToNewDecision);
  $("btn-fill-redline").addEventListener("click", fillRedlineDemo);
  $("btn-lock-prior").addEventListener("click", handleLockPrior);
  $("btn-deliberate").addEventListener("click", handleDeliberate);
  $("btn-manual-complete").addEventListener("click", handleManualComplete);
  $("btn-close-decision").addEventListener("click", handleCloseDecision);
  $("btn-save-settings").addEventListener("click", handleSaveSettings);

  for (const role of ["skeptic", "explorer"]) {
    $(`ps-${role}-provider`).addEventListener("change", (e) => {
      updateSeatHint(role, e.target.value);
    });
  }

  $("btn-copy-skeptic-prompt").addEventListener("click", async () => {
    try {
      await _hooks.copyText($("p-manual-skeptic-prompt").value);
      _hooks.toast("已复制一号拆台脑提示词");
    } catch (err) {
      _hooks.toast(err.message, "error");
    }
  });
  $("btn-copy-explorer-prompt").addEventListener("click", async () => {
    try {
      await _hooks.copyText($("p-manual-explorer-prompt").value);
      _hooks.toast("已复制二号破局脑提示词");
    } catch (err) {
      _hooks.toast(err.message, "error");
    }
  });

  document.querySelectorAll("[data-history-status]").forEach((btn) => {
    btn.addEventListener("click", () => {
      pState.historyFilter = btn.dataset.historyStatus;
      document.querySelectorAll("[data-history-status]").forEach((el) => {
        el.classList.toggle("active", el === btn);
      });
      renderHistoryList();
    });
  });

  // 闸门实验室
  $("btn-gate-inspect").addEventListener("click", handleGateInspect);
  document.querySelectorAll("[data-gate-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("gate-input-text").value = btn.dataset.gatePreset;
      document.querySelectorAll('input[name="gate-effect"]').forEach((cb) => {
        cb.checked = false;
      });
      handleGateInspect();
    });
  });
}
