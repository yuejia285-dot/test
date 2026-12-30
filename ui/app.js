import { api } from "./api.js";
import { renderAtomDiff } from "./diff.js";
import { initGarden, refreshGraphs } from "./garden.js";
import {
  ACTION_LABELS,
  EVENT_TYPE_LABELS,
  MODALITY_LABELS,
  NAMESPACE_LABELS,
  PROPOSAL_STATUS_LABELS,
  REALITY_LABELS,
  TEMPORAL_LABELS,
  TRIGGER_LABELS,
  escapeHtml,
  formatTime,
  modalityBadgeClass,
  summarizeEventReason,
  temporalBadgeClass,
} from "./labels.js";

const FLAT_BUDGET = 1800;

const state = {
  view: "ledger",
  stats: null,
  atoms: [],
  allAtomsById: new Map(),
  proposals: [],
  proposalStatusFilter: "PENDING",
  currentTier: "P-Full",
  currentProjection: null,
  prettyFormat: true,
  events: [],
  openAtomId: null,
  openAtomDetail: null,
  lastRebuildReport: null,
};

let searchTimer = null;

/* ===== 工具函数 ===== */
function $(id) {
  return document.getElementById(id);
}

function toast(message, type = "ok") {
  const stack = $("toast-stack");
  const el = document.createElement("div");
  el.className = `toast ${type === "error" ? "error" : type === "warn" ? "warn" : ""}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, type === "error" ? 4600 : 3200);
}

function fillSelect(selectEl, optionsMap, placeholder) {
  const html = [`<option value="">${escapeHtml(placeholder)}</option>`];
  for (const [value, label] of Object.entries(optionsMap)) {
    html.push(`<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`);
  }
  selectEl.innerHTML = html.join("");
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const ok = document.execCommand("copy");
  textarea.remove();
  if (!ok) throw new Error("浏览器不允许复制，请手动选择文本");
}

/* ===== 通用弹窗 ===== */
function openModal({ title, bodyHtml, footerButtons = [] }) {
  $("modal-title").textContent = title;
  $("modal-body").innerHTML = bodyHtml;
  const footer = $("modal-footer");
  footer.innerHTML = "";
  for (const cfg of footerButtons) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `btn ${cfg.className || "btn-ghost"}`;
    btn.textContent = cfg.label;
    btn.addEventListener("click", async () => {
      if (cfg.onClick) {
        await cfg.onClick(btn);
      } else {
        closeModal();
      }
    });
    footer.appendChild(btn);
  }
  $("modal-scrim").classList.remove("hidden");
}

function closeModal() {
  $("modal-scrim").classList.add("hidden");
  $("modal-body").innerHTML = "";
  $("modal-footer").innerHTML = "";
}

/* ===== 视图切换 ===== */
async function switchView(viewName) {
  state.view = viewName;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  document.querySelectorAll(".view-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `view-${viewName}`);
  });

  if (viewName === "ledger") {
    await loadAtoms();
  } else if (viewName === "proposals") {
    await Promise.all([loadAllAtomsIndex(), loadProposals()]);
  } else if (viewName === "compiler") {
    await loadProjection(state.currentTier);
  } else if (viewName === "sovereignty") {
    await Promise.all([loadHealth(), loadEvents()]);
  }
}

/* ===== 健康检查与顶部指标 ===== */
async function loadHealth() {
  try {
    const data = await api.getHealth();
    state.stats = data.stats;
    $("health-pill").classList.remove("error");
    $("health-label").textContent = "本机离线直连";
    const gDot = $("garden-health-dot");
    if (gDot) gDot.classList.remove("error");

    const s = data.stats;
    const pDot = $("backstage-pending-dot");
    if (pDot) pDot.classList.toggle("hidden", !(s.pending_proposals_count > 0));
    $("stat-events").textContent = s.events_count;
    $("stat-active").textContent = s.active_count;
    $("stat-occluded").textContent = s.occluded_count;
    $("stat-pending").textContent = s.pending_proposals_count;

    const kpiPending = document.querySelector(".kpi-pending");
    kpiPending.classList.toggle("has-pending", s.pending_proposals_count > 0);

    $("tab-count-ledger").textContent = s.active_count + s.occluded_count;
    const pBadge = $("tab-count-proposals");
    pBadge.textContent = s.pending_proposals_count;
    pBadge.classList.toggle("nonzero", s.pending_proposals_count > 0);

    // 同步视图四统计
    $("path-jsonl").textContent = s.jsonl_path;
    $("path-db").textContent = s.db_path;
    $("sov-events").textContent = s.events_count;
    $("sov-atoms-total").textContent = s.atoms_total;
    $("sov-active").textContent = s.active_count;
    $("sov-occluded").textContent = s.occluded_count;
    $("sov-superseded").textContent = s.superseded_count;
    $("sov-pending").textContent = s.pending_proposals_count;
  } catch (err) {
    $("health-pill").classList.add("error");
    $("health-label").textContent = "服务连接失败";
    const gDot = $("garden-health-dot");
    if (gDot) gDot.classList.add("error");
    toast(`健康检查失败：${err.message}`, "error");
  }
}

async function loadAllAtomsIndex() {
  try {
    const atoms = await api.listAtoms({ include_superseded: true });
    state.allAtomsById = new Map(atoms.map((a) => [a.atom_id, a]));
  } catch {
    // 非阻塞
  }
}

/* ===== 视图一：八维记忆账本 ===== */
function getLedgerFilters() {
  return {
    q: $("filter-q").value.trim(),
    namespace: $("filter-namespace").value,
    modality: $("filter-modality").value,
    reality: $("filter-reality").value,
    temporal: $("filter-temporal").value,
    include_superseded: $("filter-superseded").checked,
  };
}

async function loadAtoms() {
  const filters = getLedgerFilters();
  try {
    const atoms = await api.listAtoms(filters);
    state.atoms = atoms;
    atoms.forEach((a) => state.allAtomsById.set(a.atom_id, a));
    renderAtomGrid(atoms);
  } catch (err) {
    toast(`加载记忆账本失败：${err.message}`, "error");
  }
}

function atomCardClasses(atom) {
  const cls = ["atom-card"];
  if (atom.grounding.temporal === "SUPERSEDED") {
    cls.push("is-superseded");
  } else if (atom.grounding.reality === "SIMULATION") {
    cls.push("is-simulation");
  } else if (atom.grounding.temporal === "OCCLUDED" || atom.modality === "OCCLUSION") {
    cls.push("is-occluded");
  } else if (atom.modality === "ANCHOR") {
    cls.push("is-anchor");
  }
  return cls.join(" ");
}

function renderAtomGrid(atoms) {
  $("ledger-result-summary").textContent = `共 ${atoms.length} 条记忆`;
  const grid = $("atom-grid");
  if (!atoms.length) {
    grid.innerHTML = `
      <div class="empty-state">
        <div class="empty-title">没有匹配当前筛选条件的记忆</div>
        <div>请尝试放宽筛选维度、清除搜索关键词，或开启「显示已废止」。</div>
      </div>
    `;
    return;
  }

  grid.innerHTML = atoms
    .map((atom) => {
      const g = atom.grounding;
      const isSim = g.reality === "SIMULATION";
      const isOcc = g.temporal === "OCCLUDED";
      const isSup = g.temporal === "SUPERSEDED";
      const quotePreview = atom.quotes?.length ? atom.quotes[0] : "";

      const flags = [];
      if (atom.guard?.blocked_effects?.length) {
        flags.push(`禁止效果 ×${atom.guard.blocked_effects.length}`);
      }
      if (atom.scoped_constraints?.length) {
        flags.push(`作用域限定 ×${atom.scoped_constraints.length}`);
      }
      if (atom.prohibited_conflations?.length) {
        flags.push(`防混同 ×${atom.prohibited_conflations.length}`);
      }

      return `
        <button type="button" class="${atomCardClasses(atom)}" data-atom-id="${escapeHtml(atom.atom_id)}">
          <div class="atom-card-top">
            <div class="atom-title-row">
              <h3 class="atom-title">${escapeHtml(atom.title)}</h3>
              <span class="badge-version">v${atom.lineage?.version ?? 1}</span>
            </div>
            <span class="atom-id mono">${escapeHtml(atom.atom_id)}</span>
          </div>

          <div class="atom-badges">
            <span class="badge badge-ns">${escapeHtml(atom.namespace)}</span>
            <span class="badge ${modalityBadgeClass(atom.modality)}">${escapeHtml(atom.modality)}</span>
            ${
              isSim
                ? `<span class="badge badge-simulation">虚构模拟 · 非真实经历</span>`
                : `<span class="badge badge-ns">${escapeHtml(g.reality)}</span>`
            }
            <span class="badge ${temporalBadgeClass(g.temporal)}">${escapeHtml(
              isOcc ? "遮挡暂停 OCCLUDED" : isSup ? "已废止 SUPERSEDED" : "生效 ACTIVE"
            )}</span>
          </div>

          ${isSim ? `<div class="sim-warning-strip">⚠ 隔离提示：本条为虚构模拟案例（SIMULATION），严禁当作用户真实经历引用。</div>` : ""}
          ${isOcc ? `<div class="occ-warning-strip">⏸ 遮挡红线生效中${atom.guard?.blocked_effects?.length ? `：禁止 ${escapeHtml(atom.guard.blocked_effects.join(" / "))}` : ""}</div>` : ""}

          <p class="atom-statement">${escapeHtml(atom.statement)}</p>
          ${quotePreview ? `<blockquote class="atom-quote">“${escapeHtml(quotePreview)}”</blockquote>` : ""}

          <div class="atom-card-footer">
            <div class="atom-flags">
              ${flags.map((f) => `<span class="flag-chip">${escapeHtml(f)}</span>`).join("")}
            </div>
            <span class="open-hint">查看演化轴 →</span>
          </div>
        </button>
      `;
    })
    .join("");

  grid.querySelectorAll(".atom-card").forEach((card) => {
    card.addEventListener("click", () => openAtomDrawer(card.dataset.atomId));
  });
}

/* ===== 详情与演化抽屉 ===== */
async function openAtomDrawer(atomId) {
  state.openAtomId = atomId;
  $("drawer-scrim").classList.remove("hidden");
  $("atom-drawer").classList.remove("hidden");
  $("drawer-atom-id").textContent = atomId;
  $("drawer-title").textContent = "加载中…";
  $("drawer-badges").innerHTML = "";
  $("drawer-actions").innerHTML = "";
  $("drawer-body").innerHTML = `<div class="muted-text">正在读取记忆详情与完整演化时间轴…</div>`;

  try {
    const detail = await api.getAtomDetail(atomId);
    state.openAtomDetail = detail;
    state.allAtomsById.set(detail.atom.atom_id, detail.atom);
    renderAtomDrawer(detail);
  } catch (err) {
    $("drawer-body").innerHTML = `<div class="form-error">读取失败：${escapeHtml(err.message)}</div>`;
    toast(`读取记忆详情失败：${err.message}`, "error");
  }
}

function closeAtomDrawer() {
  state.openAtomId = null;
  state.openAtomDetail = null;
  $("drawer-scrim").classList.add("hidden");
  $("atom-drawer").classList.add("hidden");
}

function renderAtomDrawer(detail) {
  const { atom, history } = detail;
  const g = atom.grounding;
  const isSim = g.reality === "SIMULATION";
  const isOcc = g.temporal === "OCCLUDED";
  const isSup = g.temporal === "SUPERSEDED";

  $("drawer-atom-id").textContent = `${atom.atom_id} · 版本 v${atom.lineage?.version ?? 1}`;
  $("drawer-title").textContent = atom.title;

  $("drawer-badges").innerHTML = [
    `<span class="badge badge-ns">${escapeHtml(NAMESPACE_LABELS[atom.namespace] || atom.namespace)}</span>`,
    `<span class="badge ${modalityBadgeClass(atom.modality)}">${escapeHtml(MODALITY_LABELS[atom.modality] || atom.modality)}</span>`,
    isSim
      ? `<span class="badge badge-simulation">虚构模拟 · 非真实经历</span>`
      : `<span class="badge badge-ns">${escapeHtml(REALITY_LABELS[g.reality] || g.reality)}</span>`,
    `<span class="badge ${temporalBadgeClass(g.temporal)}">${escapeHtml(TEMPORAL_LABELS[g.temporal] || g.temporal)}</span>`,
  ].join("");

  // 快捷操作栏
  const toggleBtnLabel = isOcc
    ? "恢复生效 (ACTIVE)"
    : isSup
      ? "恢复生效 (ACTIVE)"
      : "切换为遮挡暂停 (OCCLUDED)";
  const targetTemporal = isOcc || isSup ? "ACTIVE" : "OCCLUDED";

  $("drawer-actions").innerHTML = `
    <button type="button" class="btn ${isOcc || isSup ? "btn-primary" : "btn-amber"} btn-sm" id="btn-drawer-toggle-temporal">
      ${escapeHtml(toggleBtnLabel)}
    </button>
    <button type="button" class="btn btn-ghost btn-sm" id="btn-drawer-edit">
      修订陈述并留痕
    </button>
    ${
      !isSup
        ? `<button type="button" class="btn btn-danger-outline btn-sm" id="btn-drawer-supersede">归档废止 (SUPERSEDED)</button>`
        : ""
    }
  `;

  $("btn-drawer-toggle-temporal").addEventListener("click", () => openTemporalModal(atom, targetTemporal));
  $("btn-drawer-edit").addEventListener("click", () => openEditModal(atom));
  const supBtn = $("btn-drawer-supersede");
  if (supBtn) {
    supBtn.addEventListener("click", () => openTemporalModal(atom, "SUPERSEDED"));
  }

  // 主体内容
  const sections = [];

  if (isSim) {
    sections.push(`
      <div class="sim-warning-strip">
        ⚠ 虚构模拟隔离提示：本条记忆的 RealityType 为 SIMULATION，不是用户真实经历，仅供实验案例引用，不得混入现实偏好或人格推断。
      </div>
    `);
  }

  sections.push(`
    <div class="drawer-section">
      <h3>当前陈述 (Statement)</h3>
      <div class="detail-box">${escapeHtml(atom.statement)}</div>
    </div>
  `);

  if (atom.quotes?.length) {
    sections.push(`
      <div class="drawer-section">
        <h3>用户原话锚点 (Quotes)</h3>
        <div style="display:flex;flex-direction:column;gap:8px;">
          ${atom.quotes.map((q) => `<blockquote class="atom-quote">“${escapeHtml(q)}”</blockquote>`).join("")}
        </div>
      </div>
    `);
  }

  if (atom.guard && (atom.guard.blocked_effects?.length || atom.guard.resume_criteria)) {
    sections.push(`
      <div class="drawer-section">
        <h3>红线闸门 (EffectGuard)</h3>
        <div class="guard-box">
          <div><strong>禁止效果：</strong>${
            atom.guard.blocked_effects?.length
              ? atom.guard.blocked_effects.map((e) => `<code>${escapeHtml(e)}</code>`).join("、")
              : "（无）"
          }</div>
          <div><strong>恢复条件：</strong>${escapeHtml(atom.guard.resume_criteria || "（未指定）")}</div>
          <div><strong>拦截后引导至：</strong><code>${escapeHtml(atom.guard.on_block_redirect_to)}</code></div>
        </div>
      </div>
    `);
  }

  if (atom.prohibited_conflations?.length) {
    sections.push(`
      <div class="drawer-section">
        <h3>禁止混同 (Prohibited Conflations)</h3>
        <ul class="chip-list">
          ${atom.prohibited_conflations.map((c) => `<li>${escapeHtml(c)}</li>`).join("")}
        </ul>
      </div>
    `);
  }

  if (atom.scoped_constraints?.length) {
    sections.push(`
      <div class="drawer-section">
        <h3>作用域限定 (Scoped Constraints)</h3>
        <ul class="chip-list">
          ${atom.scoped_constraints
            .map(
              (c) =>
                `<li><strong>${escapeHtml(c.belongs_to)}</strong>：${escapeHtml(c.item)}（跨项目可迁移：${c.transferable_to_other_projects ? "是" : "否"}，周期状态：<code>${escapeHtml(c.cycle_status)}</code>）</li>`
            )
            .join("")}
        </ul>
      </div>
    `);
  }

  sections.push(`
    <div class="drawer-section">
      <h3>元数据与来源 (Grounding & Lineage)</h3>
      <div class="meta-grid">
        <div class="meta-cell"><div class="k">来源说明</div><div class="v">${escapeHtml(g.source)}</div></div>
        <div class="meta-cell"><div class="k">记录日期 / 作用范围</div><div class="v">${escapeHtml(g.recorded_date)} · <code>${escapeHtml(g.scope)}</code></div></div>
        <div class="meta-cell"><div class="k">最近更新</div><div class="v mono">${escapeHtml(formatTime(atom.updated_at))}</div></div>
        <div class="meta-cell"><div class="k">触发条件</div><div class="v">${
          atom.triggers_only?.length
            ? atom.triggers_only.map((t) => escapeHtml(TRIGGER_LABELS[t] || t)).join("、")
            : "默认按需"
        }</div></div>
        ${
          atom.lineage?.underlying_goal
            ? `<div class="meta-cell" style="grid-column:1 / -1;"><div class="k">底层目标 (${escapeHtml(atom.lineage.underlying_goal_state)})</div><div class="v">${escapeHtml(atom.lineage.underlying_goal)}</div></div>`
            : ""
        }
        ${
          atom.lineage?.change_reason
            ? `<div class="meta-cell" style="grid-column:1 / -1;"><div class="k">最近变更原因</div><div class="v">${escapeHtml(atom.lineage.change_reason)}</div></div>`
            : ""
        }
      </div>
    </div>
  `);

  // 演化时间轴
  const timelineHtml = history.length
    ? history
        .map((ev) => {
          const info = summarizeEventReason(ev);
          const beforeV = ev.before_snapshot?.lineage?.version;
          const afterV = ev.after_snapshot?.lineage?.version;
          const versionTag = afterV
            ? beforeV
              ? `v${beforeV} → v${afterV}`
              : `v${afterV}`
            : "";

          const itemCls = [
            "timeline-item",
            ev.event_type === "TEMPORAL_CHANGED" || ev.event_type === "ATOM_SUPERSEDED"
              ? "is-temporal"
              : "",
            ev.event_type === "PROPOSAL_REJECTED"
              ? "is-rejected"
              : ev.event_type.startsWith("PROPOSAL_")
                ? "is-proposal"
                : "",
          ]
            .filter(Boolean)
            .join(" ");

          let proposalExtra = "";
          if (info.proposal && ev.event_type === "PROPOSAL_SUBMITTED") {
            proposalExtra = `<div class="muted-text">提议摘要（未生效）：${escapeHtml(info.proposal.proposed_atom?.statement || "")}</div>`;
          }

          return `
            <div class="${itemCls}">
              <div class="tl-head">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <span class="badge badge-ns">${escapeHtml(EVENT_TYPE_LABELS[ev.event_type] || ev.event_type)}</span>
                  ${versionTag ? `<span class="badge-version">${escapeHtml(versionTag)}</span>` : ""}
                  <span class="tl-meta">操作人：<code>${escapeHtml(ev.actor)}</code></span>
                </div>
                <span class="tl-meta mono">${escapeHtml(formatTime(ev.timestamp))}</span>
              </div>
              <div class="tl-reason">${escapeHtml(info.text)}${info.note ? `<div class="muted-text">${escapeHtml(info.note)}</div>` : ""}</div>
              ${ev.before_snapshot || ev.after_snapshot ? renderAtomDiff(ev.before_snapshot, ev.after_snapshot) : proposalExtra}
            </div>
          `;
        })
        .join("")
    : `<div class="muted-text">暂无历史事件记录。</div>`;

  sections.push(`
    <div class="drawer-section">
      <h3>演化时间轴（共 ${history.length} 条不可变事件）</h3>
      <div class="timeline">${timelineHtml}</div>
    </div>
  `);

  $("drawer-body").innerHTML = sections.join("");
}

/* ===== 决策官直接变更弹窗 ===== */
function openTemporalModal(atom, targetTemporal) {
  const actionLabel =
    targetTemporal === "OCCLUDED"
      ? "切换为遮挡暂停 (OCCLUDED)"
      : targetTemporal === "SUPERSEDED"
        ? "归档废止 (SUPERSEDED)"
        : "恢复生效 (ACTIVE)";

  openModal({
    title: `${actionLabel} · ${atom.title}`,
    bodyHtml: `
      <p class="muted-text" style="margin:0;">
        该操作将以决策官本人（<code>actor="user"</code>）身份直接写入不可变账本 <code>events.jsonl</code>，并自动递增版本号。
      </p>
      <div class="diff-box">
        <div class="diff-line-old"><span class="diff-label">当前状态</span>${escapeHtml(TEMPORAL_LABELS[atom.grounding.temporal])}</div>
        <div class="diff-line-new"><span class="diff-label">目标状态</span>${escapeHtml(TEMPORAL_LABELS[targetTemporal])}</div>
      </div>
      <div class="form-field">
        <label for="modal-reason">变更原因<span class="required-mark">*</span></label>
        <input type="text" id="modal-reason" class="input" placeholder="例如：当前阶段恢复推进 / 暂缓采购以免分散精力" autofocus />
        <div class="form-error hidden" id="modal-error"></div>
      </div>
    `,
    footerButtons: [
      { label: "取消", className: "btn-ghost", onClick: () => closeModal() },
      {
        label: "确认变更并留痕",
        className: targetTemporal === "SUPERSEDED" ? "btn-danger" : "btn-primary",
        onClick: async (btn) => {
          const reason = $("modal-reason").value.trim();
          if (!reason) {
            $("modal-error").textContent = "请填写一句变更原因（用于审计留痕）";
            $("modal-error").classList.remove("hidden");
            return;
          }
          btn.disabled = true;
          try {
            const res = await api.mutateAtom(atom.atom_id, {
              temporal: targetTemporal,
              reason,
            });
            closeModal();
            toast(`已更新为 ${targetTemporal}（v${res.atom.lineage.version}）`);
            await refreshAfterMutation(atom.atom_id);
          } catch (err) {
            $("modal-error").textContent = err.message;
            $("modal-error").classList.remove("hidden");
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

function openEditModal(atom) {
  openModal({
    title: `修订陈述并留痕 · ${atom.title}`,
    bodyHtml: `
      <div class="form-field">
        <label for="modal-title-input">标题</label>
        <input type="text" id="modal-title-input" class="input" value="${escapeHtml(atom.title)}" />
      </div>
      <div class="form-field">
        <label for="modal-statement">陈述内容 (Statement)<span class="required-mark">*</span></label>
        <textarea id="modal-statement" class="textarea" rows="5">${escapeHtml(atom.statement)}</textarea>
      </div>
      ${
        atom.guard
          ? `
        <div class="form-field">
          <label for="modal-resume">红线恢复条件 (resume_criteria)</label>
          <input type="text" id="modal-resume" class="input" value="${escapeHtml(atom.guard.resume_criteria || "")}" />
        </div>
      `
          : ""
      }
      <div class="form-field">
        <label for="modal-reason">变更原因<span class="required-mark">*</span></label>
        <input type="text" id="modal-reason" class="input" placeholder="必填：说明为何修订本条记忆，便于后续回溯判断" />
        <div class="form-error hidden" id="modal-error"></div>
      </div>
    `,
    footerButtons: [
      { label: "取消", className: "btn-ghost", onClick: () => closeModal() },
      {
        label: "保存修订并留痕",
        className: "btn-primary",
        onClick: async (btn) => {
          const title = $("modal-title-input").value.trim();
          const statement = $("modal-statement").value.trim();
          const reason = $("modal-reason").value.trim();
          const resumeEl = $("modal-resume");

          if (!statement) {
            $("modal-error").textContent = "陈述内容不能为空";
            $("modal-error").classList.remove("hidden");
            return;
          }
          if (!reason) {
            $("modal-error").textContent = "变更原因不能为空";
            $("modal-error").classList.remove("hidden");
            return;
          }

          btn.disabled = true;
          try {
            const payload = { title, statement, reason };
            if (resumeEl) payload.resume_criteria = resumeEl.value.trim();
            const res = await api.mutateAtom(atom.atom_id, payload);
            closeModal();
            toast(`已修订并留痕（v${res.atom.lineage.version}）`);
            await refreshAfterMutation(atom.atom_id);
          } catch (err) {
            $("modal-error").textContent = err.message;
            $("modal-error").classList.remove("hidden");
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function refreshAfterMutation(atomId) {
  await Promise.all([loadHealth(), loadAtoms()]);
  if (state.openAtomId === atomId) {
    const detail = await api.getAtomDetail(atomId);
    state.openAtomDetail = detail;
    renderAtomDrawer(detail);
  }
}

/* ===== 视图二：写入审批收件箱 ===== */
async function loadProposals() {
  try {
    const all = await api.listProposals("");
    state.proposals = all;
    const counts = { PENDING: 0, APPROVED: 0, REJECTED: 0, ALL: all.length };
    for (const p of all) {
      if (counts[p.status] !== undefined) counts[p.status] += 1;
    }
    $("pcount-PENDING").textContent = counts.PENDING;
    $("pcount-APPROVED").textContent = counts.APPROVED;
    $("pcount-REJECTED").textContent = counts.REJECTED;
    $("pcount-ALL").textContent = counts.ALL;

    const filtered = state.proposalStatusFilter
      ? all.filter((p) => p.status === state.proposalStatusFilter)
      : all;
    // 最新提议置顶，待审优先更容易操作
    renderProposalList([...filtered].reverse());
  } catch (err) {
    toast(`加载审批队列失败：${err.message}`, "error");
  }
}

function renderProposalList(proposals) {
  const container = $("proposal-list");
  if (!proposals.length) {
    const hint =
      state.proposalStatusFilter === "PENDING"
        ? "当前没有待审批提议。你可以点击上方「模拟 Agent 提交一条待审记忆提案」进行端到端验证。"
        : "当前筛选条件下暂无审批单记录。";
    container.innerHTML = `
      <div class="empty-state">
        <div class="empty-title">审批队列为空</div>
        <div>${hint}</div>
      </div>
    `;
    return;
  }

  container.innerHTML = proposals
    .map((p) => {
      const target = state.allAtomsById.get(p.target_atom_id);
      const proposed = p.proposed_atom;
      const isPending = p.status === "PENDING";

      const diffHtml =
        p.action === "CREATE"
          ? `
          <div class="proposal-diff-grid">
            <div class="diff-panel diff-panel-before">
              <div class="diff-panel-title">变更前（生效账本）</div>
              <div class="muted-text">账本中尚无此原子（<code>${escapeHtml(p.target_atom_id)}</code>）。批准前绝不会出现在「八维记忆账本」或编译输出中。</div>
            </div>
            <div class="diff-panel diff-panel-after">
              <div class="diff-panel-title">提议新增内容</div>
              <div><strong>${escapeHtml(proposed.title)}</strong> <span class="badge badge-ns">${escapeHtml(proposed.namespace)}</span> <span class="badge ${modalityBadgeClass(proposed.modality)}">${escapeHtml(proposed.modality)}</span> <span class="badge badge-ns">${escapeHtml(proposed.grounding.reality)}</span></div>
              <div style="margin-top:6px;">${escapeHtml(proposed.statement)}</div>
              ${proposed.prohibited_conflations?.length ? `<div class="muted-text" style="margin-top:5px;">勿混同：${escapeHtml(proposed.prohibited_conflations.join("；"))}</div>` : ""}
            </div>
          </div>
        `
          : `
          <div class="proposal-diff-grid">
            <div class="diff-panel diff-panel-before">
              <div class="diff-panel-title">变更前（当前生效 v${target?.lineage?.version ?? "?"}）</div>
              ${
                target
                  ? `<div><strong>${escapeHtml(target.title)}</strong> · <span class="badge ${temporalBadgeClass(target.grounding.temporal)}">${escapeHtml(target.grounding.temporal)}</span></div>
                     <div style="margin-top:6px;">${escapeHtml(target.statement)}</div>`
                  : `<div class="muted-text">未在本地缓存中找到原原子快照。</div>`
              }
            </div>
            <div class="diff-panel diff-panel-after">
              <div class="diff-panel-title">提议变更后（${escapeHtml(ACTION_LABELS[p.action] || p.action)}）</div>
              <div><strong>${escapeHtml(proposed.title)}</strong> · <span class="badge ${temporalBadgeClass(proposed.grounding.temporal)}">${escapeHtml(proposed.grounding.temporal)}</span></div>
              <div style="margin-top:6px;">${escapeHtml(proposed.statement)}</div>
            </div>
          </div>
        `;

      const statusBadgeClass =
        p.status === "APPROVED"
          ? "badge-approved"
          : p.status === "REJECTED"
            ? "badge-rejected"
            : "badge-pending";

      return `
        <article class="card proposal-card status-${escapeHtml(p.status)}" data-proposal-id="${escapeHtml(p.proposal_id)}">
          <div class="proposal-top">
            <div class="proposal-title-row">
              <span class="badge ${statusBadgeClass}">${escapeHtml(PROPOSAL_STATUS_LABELS[p.status] || p.status)}</span>
              <span class="badge badge-ns">${escapeHtml(ACTION_LABELS[p.action] || p.action)}</span>
              <strong>${escapeHtml(proposed.title)}</strong>
              <span class="atom-id mono">${escapeHtml(p.target_atom_id)}</span>
            </div>
            <div class="tl-meta mono">来源：${escapeHtml(p.proposer)} · ${escapeHtml(formatTime(p.created_at))}</div>
          </div>

          <div class="proposal-reason-box">
            <strong>提议理由：</strong>${escapeHtml(p.reason)}
          </div>

          ${diffHtml}

          ${
            isPending
              ? `
            <div class="proposal-review-bar">
              <input type="text" class="input review-note-input" placeholder="审批批注（可选）：例如 符合当下观察 / 证据尚不足先驳回" />
              <button type="button" class="btn btn-primary btn-approve">批准入库</button>
              <button type="button" class="btn btn-danger-outline btn-reject">驳回留痕</button>
            </div>
          `
              : `
            <div class="reviewed-meta">
              审批时间：<span class="mono">${escapeHtml(formatTime(p.reviewed_at))}</span>
              ${p.review_note ? ` · 决策官批注：<strong>${escapeHtml(p.review_note)}</strong>` : " · （无附加批注）"}
            </div>
          `
          }
        </article>
      `;
    })
    .join("");

  container.querySelectorAll(".proposal-card").forEach((card) => {
    const id = card.dataset.proposalId;
    const approveBtn = card.querySelector(".btn-approve");
    const rejectBtn = card.querySelector(".btn-reject");
    const noteInput = card.querySelector(".review-note-input");

    if (approveBtn) {
      approveBtn.addEventListener("click", async () => {
        approveBtn.disabled = true;
        if (rejectBtn) rejectBtn.disabled = true;
        try {
          const note = noteInput ? noteInput.value.trim() : "";
          await api.approveProposal(id, note);
          toast("审批通过，变更已正式合入生效记忆账本");
          $("proposal-banner").classList.add("hidden");
          await Promise.all([loadHealth(), loadAllAtomsIndex(), loadProposals()]);
        } catch (err) {
          toast(`批准失败：${err.message}`, "error");
          approveBtn.disabled = false;
          if (rejectBtn) rejectBtn.disabled = false;
        }
      });
    }
    if (rejectBtn) {
      rejectBtn.addEventListener("click", async () => {
        rejectBtn.disabled = true;
        if (approveBtn) approveBtn.disabled = true;
        try {
          const note = noteInput ? noteInput.value.trim() : "";
          await api.rejectProposal(id, note);
          toast("已驳回该提议并保留审计记录", "warn");
          await Promise.all([loadHealth(), loadProposals()]);
        } catch (err) {
          toast(`驳回失败：${err.message}`, "error");
          rejectBtn.disabled = false;
          if (approveBtn) approveBtn.disabled = false;
        }
      });
    }
  });
}

async function simulateAgentProposal() {
  const btn = $("btn-simulate-proposal");
  btn.disabled = true;
  const stamp = new Date();
  const suffix = `${String(stamp.getHours()).padStart(2, "0")}${String(stamp.getMinutes()).padStart(2, "0")}${String(stamp.getSeconds()).padStart(2, "0")}`;
  const atomId = `OBS_SIM_PROPOSAL_${suffix}`;
  const today = stamp.toISOString().slice(0, 10);

  const payload = {
    action: "CREATE",
    proposer: "agent-demo",
    reason: "模拟 Agent 在对话中形成一条待核实观察假设，提交审批闸门等待决策官裁决。",
    proposed_atom: {
      atom_id: atomId,
      title: `模拟观察假设（${suffix}）`,
      namespace: "relationship",
      modality: "HYPOTHESIS",
      quotes: [],
      statement: "当方案已明确拆分里程碑后，决策官更倾向于先看到可交互的离线原型再逐项调整细节；该观察仅基于单次协作推断，需后续更多案例验证。",
      prohibited_conflations: ["不得视为已确认长期偏好", "不得用于替代逐项确认高风险操作"],
      triggers_only: ["CHANGE_ADVICE"],
      scoped_constraints: [],
      guard: null,
      grounding: {
        reality: "INFERENCE",
        source: "验收台模拟 Agent 提议（待决策官审批）",
        recorded_date: today,
        scope: "companion-core-m1-demo",
        temporal: "ACTIVE",
        shareable: true,
      },
      lineage: {
        version: 1,
        evolves_from: [],
        supersedes: [],
        change_reason: "",
        reconsider_if: "后续出现相反偏好或更多跨项目样本",
        underlying_goal: "",
        underlying_goal_state: "UNKNOWN",
      },
      updated_at: stamp.toISOString(),
    },
  };

  try {
    await api.createProposal(payload);
    state.proposalStatusFilter = "PENDING";
    document.querySelectorAll(".pill-btn").forEach((el) => {
      el.classList.toggle("active", el.dataset.proposalStatus === "PENDING");
    });

    const banner = $("proposal-banner");
    banner.innerHTML = `
      <span>
        已模拟 Agent 提交提案 <code>${escapeHtml(atomId)}</code>。目前仅进入 <strong>PENDING 待审收件箱</strong>，尚未污染生效记忆账本。
      </span>
      <button type="button" class="btn btn-ghost btn-sm" id="btn-verify-absent">去记忆账本核实未入库 →</button>
    `;
    banner.classList.remove("hidden");
    $("btn-verify-absent").addEventListener("click", async () => {
      $("filter-q").value = atomId;
      await switchView("ledger");
    });

    toast("已提交模拟提案至待审队列（尚未生效）");
    await Promise.all([loadHealth(), loadProposals()]);
  } catch (err) {
    toast(`提交模拟提案失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

/* ===== 视图三：跨模型编译预览 ===== */
async function loadProjection(tier) {
  state.currentTier = tier;
  document.querySelectorAll(".tier-card").forEach((el) => {
    el.classList.toggle("active", el.dataset.tier === tier);
  });
  $("projection-panel-title").textContent = `${tier} 编译输出`;
  $("projection-content").textContent = "正在实时编译投影…";

  try {
    const result = await api.getProjection(tier);
    state.currentProjection = result;
    renderProjection(result);
  } catch (err) {
    $("projection-content").textContent = `编译失败：${err.message}`;
    toast(`编译投影失败：${err.message}`, "error");
  }
}

function renderProjection(result) {
  $("proj-tier").textContent = result.tier;
  $("proj-chars").textContent = result.char_count.toLocaleString("zh-CN");
  $("proj-tokens").textContent = `≈ ${result.est_tokens.toLocaleString("zh-CN")}`;
  $("proj-included").textContent = `${result.included_atom_ids.length} 条`;

  $("proj-included-ids").innerHTML = [
    `<span>纳入原子：</span>`,
    ...result.included_atom_ids.map((id) => `<code class="badge badge-ns">${escapeHtml(id)}</code>`),
  ].join("");

  const meter = $("flat-budget-meter");
  if (result.tier === "P-Flat") {
    meter.classList.remove("hidden");
    const pct = Math.min(100, (result.char_count / FLAT_BUDGET) * 100);
    const pctLabel = ((result.char_count / FLAT_BUDGET) * 100).toFixed(1);
    $("flat-budget-text").textContent = `${result.char_count.toLocaleString("zh-CN")} / ${FLAT_BUDGET.toLocaleString("zh-CN")} (${pctLabel}%)`;
    const fill = $("flat-budget-fill");
    fill.style.width = `${pct}%`;
    fill.classList.toggle("warn", pct >= 75 && pct < 95);
    fill.classList.toggle("danger", pct >= 95);
  } else {
    meter.classList.add("hidden");
  }

  const prettyToggle = $("wrap-pretty-toggle");
  if (result.tier === "P-Guard") {
    prettyToggle.classList.remove("hidden");
    if (state.prettyFormat) {
      try {
        $("projection-content").textContent = JSON.stringify(JSON.parse(result.content), null, 2);
      } catch {
        $("projection-content").textContent = result.content;
      }
    } else {
      $("projection-content").textContent = result.content;
    }
  } else {
    prettyToggle.classList.add("hidden");
    $("projection-content").textContent = result.content;
  }
}

async function handleExportProjections() {
  const btn = $("btn-export-projections");
  btn.disabled = true;
  try {
    const res = await api.exportProjections();
    const box = $("export-result");
    box.innerHTML = `
      <strong>已刷新导出三档投影至：</strong><code>${escapeHtml(res.exports_dir)}</code>（纳入 ${res.atom_count} 条未废止记忆）
      <div style="margin-top:6px;display:flex;gap:12px;flex-wrap:wrap;">
        ${res.files.map((f) => `<span><code>${escapeHtml(f.name)}</code>（${f.size_bytes.toLocaleString("zh-CN")} bytes）</span>`).join("")}
      </div>
    `;
    box.classList.remove("hidden");
    toast("已将 P-Full / P-Flat / P-Guard 导出至 exports/");
  } catch (err) {
    toast(`导出失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

/* ===== 视图四：数据主权与灾难重建 ===== */
async function loadEvents() {
  const limit = Number($("events-limit").value) || 50;
  try {
    const events = await api.listEvents(limit);
    state.events = events;
    renderEventsTable(events);
  } catch (err) {
    toast(`加载事件流水失败：${err.message}`, "error");
  }
}

function renderEventsTable(events) {
  const tbody = $("events-tbody");
  if (!events.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted-text" style="text-align:center;padding:24px;">暂无事件流水。</td></tr>`;
    return;
  }

  tbody.innerHTML = events
    .map((ev, idx) => {
      const info = summarizeEventReason(ev);
      return `
        <tr class="event-row" data-idx="${idx}" title="点击展开完整 JSON 事件">
          <td class="mono" style="white-space:nowrap;">${escapeHtml(formatTime(ev.timestamp))}</td>
          <td><span class="badge badge-ns">${escapeHtml(EVENT_TYPE_LABELS[ev.event_type] || ev.event_type)}</span></td>
          <td class="mono">${escapeHtml(ev.atom_id)}</td>
          <td class="mono">${escapeHtml(ev.actor)}</td>
          <td>
            <div>${escapeHtml(info.text)}</div>
            ${info.note ? `<div class="muted-text">${escapeHtml(info.note)}</div>` : ""}
          </td>
        </tr>
        <tr class="event-raw-row hidden" id="event-raw-${idx}">
          <td colspan="5" class="event-raw-cell"><pre class="mono">${escapeHtml(JSON.stringify(ev, null, 2))}</pre></td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll(".event-row").forEach((row) => {
    row.addEventListener("click", () => {
      const raw = $(`event-raw-${row.dataset.idx}`);
      raw.classList.toggle("hidden");
    });
  });
}

function confirmRebuildIndex() {
  openModal({
    title: "确认执行灾难重建实证？",
    bodyHtml: `
      <p style="margin:0;">
        即将执行以下动作验证「数据主权」：
      </p>
      <ol class="chip-list" style="margin:4px 0;">
        <li>计算并记录 <code>events.jsonl</code> 当前字节数与 SHA-256 指纹；</li>
        <li><strong>物理删除</strong>派生索引文件 <code>index.db</code>（含 WAL/SHM）；</li>
        <li>从 <code>events.jsonl</code> 逐行重放全部事件，完整重建 SQLite + FTS5 索引；</li>
        <li>校验 <code>events.jsonl</code> 指纹是否一字节未变。</li>
      </ol>
    `,
    footerButtons: [
      { label: "取消", className: "btn-ghost", onClick: () => closeModal() },
      {
        label: "确认销毁 SQLite 并重建",
        className: "btn-danger",
        onClick: async (btn) => {
          btn.disabled = true;
          try {
            const report = await api.rebuildIndex(true);
            state.lastRebuildReport = report;
            closeModal();
            renderRebuildReport(report);
            toast(`重建完成：重放 ${report.replayed_events} 条事件，耗时 ${report.elapsed_ms.toFixed(2)} ms`);
            await Promise.all([loadHealth(), loadEvents(), loadAtoms()]);
          } catch (err) {
            closeModal();
            toast(`灾难重建失败：${err.message}`, "error");
          }
        },
      },
    ],
  });
}

function renderRebuildReport(report) {
  const box = $("rebuild-report");
  box.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
      <strong>✓ 灾难重建实证通过：SQLite 已物理销毁并从 events.jsonl 完整恢复</strong>
      <span class="badge badge-approved">${report.ledger_unchanged ? "账本指纹一字节未变" : "注意：账本大小变化"}</span>
    </div>
    <div class="rebuild-report-grid">
      <div class="rebuild-cell"><div class="k">重放事件数</div><div class="v mono">${report.replayed_events}</div></div>
      <div class="rebuild-cell"><div class="k">恢复生效原子 (ACTIVE)</div><div class="v mono">${report.active_atoms}</div></div>
      <div class="rebuild-cell"><div class="k">恢复待审提议 (PENDING)</div><div class="v mono">${report.pending_proposals}</div></div>
      <div class="rebuild-cell"><div class="k">重建耗时</div><div class="v mono">${Number(report.elapsed_ms).toFixed(2)} ms</div></div>
      <div class="rebuild-cell"><div class="k">index.db 物理销毁</div><div class="v">${report.db_destroyed ? "是" : "否（已重建表）"}</div></div>
      <div class="rebuild-cell"><div class="k">恢复思维图数</div><div class="v mono">${report.garden_graphs_total ?? 0}</div></div>
      <div class="rebuild-cell"><div class="k">账本 SHA-256 前缀</div><div class="v mono" style="font-size:13px;">${escapeHtml(report.ledger_sha256_prefix || "--")}</div></div>
    </div>
  `;
  box.classList.remove("hidden");
}

/* ===== 初始化与事件绑定 ===== */
function bindEvents() {
  // 主导航
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  // 顶部 KPI 快捷跳转
  document.querySelectorAll(".kpi-card").forEach((card) => {
    card.addEventListener("click", async () => {
      const target = card.dataset.jump;
      if (target === "ledger-occluded") {
        $("filter-temporal").value = "OCCLUDED";
        $("filter-q").value = "";
        await switchView("ledger");
      } else if (target === "ledger") {
        $("filter-temporal").value = "";
        await switchView("ledger");
      } else {
        await switchView(target);
      }
    });
  });

  $("btn-global-refresh").addEventListener("click", async () => {
    await loadHealth();
    await switchView(state.view);
    toast("已同步最新本地账本状态");
  });

  // 视图一筛选
  $("filter-q").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadAtoms(), 160);
  });
  ["filter-namespace", "filter-modality", "filter-reality", "filter-temporal", "filter-superseded"].forEach((id) => {
    $(id).addEventListener("change", () => loadAtoms());
  });
  $("btn-reset-filters").addEventListener("click", () => {
    $("filter-q").value = "";
    $("filter-namespace").value = "";
    $("filter-modality").value = "";
    $("filter-reality").value = "";
    $("filter-temporal").value = "";
    $("filter-superseded").checked = false;
    loadAtoms();
  });

  // 抽屉关闭
  $("btn-close-drawer").addEventListener("click", closeAtomDrawer);
  $("drawer-scrim").addEventListener("click", closeAtomDrawer);

  // 弹窗关闭
  $("btn-close-modal").addEventListener("click", closeModal);
  $("modal-scrim").addEventListener("click", (e) => {
    if (e.target === $("modal-scrim")) closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("modal-scrim").classList.contains("hidden")) {
        closeModal();
      } else if (!$("atom-drawer").classList.contains("hidden")) {
        closeAtomDrawer();
      }
    }
  });

  // 视图二：审批
  $("btn-simulate-proposal").addEventListener("click", simulateAgentProposal);
  document.querySelectorAll(".pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.proposalStatusFilter = btn.dataset.proposalStatus;
      document.querySelectorAll(".pill-btn").forEach((el) => el.classList.toggle("active", el === btn));
      loadProposals();
    });
  });

  // 视图三：编译
  document.querySelectorAll(".tier-card").forEach((btn) => {
    btn.addEventListener("click", () => loadProjection(btn.dataset.tier));
  });
  $("btn-refresh-projection").addEventListener("click", () => loadProjection(state.currentTier));
  $("btn-copy-projection").addEventListener("click", async () => {
    if (!state.currentProjection) return;
    try {
      await copyText(state.currentProjection.content);
      toast(`已复制 ${state.currentTier} 原文（${state.currentProjection.char_count} 字符）`);
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("btn-export-projections").addEventListener("click", handleExportProjections);
  $("chk-pretty-format").addEventListener("change", (e) => {
    state.prettyFormat = e.target.checked;
    if (state.currentProjection) renderProjection(state.currentProjection);
  });

  // 视图四：灾备
  $("btn-rebuild-index").addEventListener("click", confirmRebuildIndex);
  $("btn-refresh-events").addEventListener("click", loadEvents);
  $("events-limit").addEventListener("change", loadEvents);
}

function enterBackstage(view = "ledger") {
  $("garden-topbar").classList.add("hidden");
  $("garden-shell").classList.add("hidden");
  $("backstage-shell").classList.remove("hidden");
  document.body.classList.remove("mode-garden");
  switchView(view);
}

function exitBackstage() {
  closeAtomDrawer();
  $("backstage-shell").classList.add("hidden");
  $("garden-topbar").classList.remove("hidden");
  $("garden-shell").classList.remove("hidden");
  document.body.classList.add("mode-garden");
  refreshGraphs({ silent: true });
}

async function init() {
  fillSelect($("filter-namespace"), NAMESPACE_LABELS, "全部八维空间");
  fillSelect($("filter-modality"), MODALITY_LABELS, "全部语义类别");
  fillSelect($("filter-reality"), REALITY_LABELS, "全部证据来源");
  fillSelect($("filter-temporal"), TEMPORAL_LABELS, "全部时间状态");

  $("btn-enter-backstage").addEventListener("click", () => enterBackstage("ledger"));
  $("btn-exit-backstage").addEventListener("click", exitBackstage);

  initGarden({
    toast,
    openMemoryAtom: async (atomId) => {
      enterBackstage("ledger");
      await openAtomDrawer(atomId);
    },
  });

  bindEvents();
  await Promise.all([loadHealth(), loadAtoms(), loadProposals()]);
}

init();
