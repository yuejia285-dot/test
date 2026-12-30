import { api } from "./api.js";
import { escapeHtml, formatTime } from "./labels.js";

const NODE_WIDTH = 252;
const NODE_HEIGHT_DEFAULT = 132;
const NODE_HEIGHT_EXPANDED = 236;
const NODE_HEIGHT_DISMISSED = 84;
const COL_GAP = 88;
const ROW_GAP = 24;
const PAD_X = 48;
const PAD_Y = 48;

const UNREAD_STORAGE_KEY = "garden_unread_ready_ids";

const gState = {
  graphs: [],
  activeGraphId: null,
  activeGraph: null,
  expandedNodeIds: new Set(),
  growingHintNodeId: null,
  busyNodeIds: new Set(),
  fermentingIds: new Set(),
  unreadReadyIds: new Set(loadUnreadIds()),
  zoom: 1,
  pollTimer: null,
  config: null,
  hooks: {
    toast: () => {},
    openMemoryAtom: async () => {},
  },
};

function $(id) {
  return document.getElementById(id);
}

function loadUnreadIds() {
  try {
    const raw = localStorage.getItem(UNREAD_STORAGE_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

function saveUnreadIds() {
  try {
    localStorage.setItem(UNREAD_STORAGE_KEY, JSON.stringify([...gState.unreadReadyIds]));
  } catch {
    // 忽略无痕模式存储限制
  }
}

function shortMemoryTag(atomId) {
  if (!atomId) return "";
  return atomId.split("_")[0];
}

function nodeKindMeta(kind) {
  switch (kind) {
    case "SEED":
      return { cls: "gn-seed", label: "种子念头", edgeCls: "edge-grow" };
    case "BRANCH_C":
      return { cls: "gn-branch", label: "跨界分支", edgeCls: "edge-branch" };
    case "FRICTION":
      return { cls: "gn-friction", label: "盲区反驳", edgeCls: "edge-friction" };
    case "MEMORY_LINK":
      return { cls: "gn-memory", label: "记忆土壤", edgeCls: "edge-memory" };
    default:
      return { cls: "gn-branch", label: kind, edgeCls: "edge-grow" };
  }
}

function estimateNodeHeight(node) {
  if (node.dismissed) return NODE_HEIGHT_DISMISSED;
  if (gState.expandedNodeIds.has(node.node_id)) {
    const extra = Math.min(200, Math.ceil((node.detail || "").length / 26) * 20);
    return Math.max(NODE_HEIGHT_EXPANDED, 165 + extra);
  }
  if (gState.growingHintNodeId === node.node_id) {
    return NODE_HEIGHT_DEFAULT + 64;
  }
  return NODE_HEIGHT_DEFAULT;
}

/**
 * 纯原生自动左→右层级树排版（无重叠、零手动拖拽负担）
 */
function computeTreeLayout(graph) {
  const nodes = graph.nodes || [];
  if (!nodes.length) return { positions: new Map(), width: 640, height: 360 };

  const byId = new Map(nodes.map((n) => [n.node_id, n]));
  const childrenMap = new Map(nodes.map((n) => [n.node_id, []]));
  const roots = [];

  for (const n of nodes) {
    if (n.parent_id && byId.has(n.parent_id)) {
      childrenMap.get(n.parent_id).push(n);
    } else {
      roots.push(n);
    }
  }

  // 计算每个子树的垂直高度占用
  const subtreeHeight = new Map();
  const nodeHeights = new Map();
  for (const n of nodes) {
    nodeHeights.set(n.node_id, estimateNodeHeight(n));
  }

  function measure(nodeId) {
    const kids = childrenMap.get(nodeId) || [];
    const ownH = nodeHeights.get(nodeId);
    if (!kids.length) {
      subtreeHeight.set(nodeId, ownH);
      return ownH;
    }
    let total = 0;
    for (const k of kids) {
      total += measure(k.node_id);
    }
    total += ROW_GAP * (kids.length - 1);
    const h = Math.max(ownH, total);
    subtreeHeight.set(nodeId, h);
    return h;
  }

  roots.forEach((r) => measure(r.node_id));

  const positions = new Map();
  let maxRight = 0;
  let maxBottom = 0;

  function place(nodeId, depth, topY) {
    const kids = childrenMap.get(nodeId) || [];
    const ownH = nodeHeights.get(nodeId);
    const spanH = subtreeHeight.get(nodeId);
    const x = PAD_X + depth * (NODE_WIDTH + COL_GAP);
    const y = topY + (spanH - ownH) / 2;

    positions.set(nodeId, { x, y, w: NODE_WIDTH, h: ownH, depth });
    maxRight = Math.max(maxRight, x + NODE_WIDTH);
    maxBottom = Math.max(maxBottom, y + ownH);

    if (kids.length) {
      const kidsTotal =
        kids.reduce((acc, k) => acc + subtreeHeight.get(k.node_id), 0) +
        ROW_GAP * (kids.length - 1);
      let cursorY = topY + (spanH - kidsTotal) / 2;
      for (const k of kids) {
        place(k.node_id, depth + 1, cursorY);
        cursorY += subtreeHeight.get(k.node_id) + ROW_GAP;
      }
    }
  }

  let rootCursorY = PAD_Y;
  for (const r of roots) {
    place(r.node_id, 0, rootCursorY);
    rootCursorY += subtreeHeight.get(r.node_id) + ROW_GAP * 2;
  }

  return {
    positions,
    width: Math.max(760, maxRight + PAD_X),
    height: Math.max(460, maxBottom + PAD_Y),
  };
}

function isBranchDismissed(node, byId) {
  let cursor = node;
  const seen = new Set();
  while (cursor && !seen.has(cursor.node_id)) {
    if (cursor.dismissed) return true;
    seen.add(cursor.node_id);
    cursor = cursor.parent_id ? byId.get(cursor.parent_id) : null;
  }
  return false;
}

/* ===== 异步慢想收件箱 & 轮询 ===== */
function syncPolling() {
  const hasFermenting = gState.graphs.some((g) => g.status === "FERMENTING");
  if (hasFermenting && !gState.pollTimer) {
    gState.pollTimer = setInterval(() => {
      refreshGraphs({ silent: true });
    }, 1200);
  } else if (!hasFermenting && gState.pollTimer) {
    clearInterval(gState.pollTimer);
    gState.pollTimer = null;
  }
}

export async function refreshGraphs({ silent = false, autoSelectFirst = false } = {}) {
  try {
    const graphs = await api.listGardenGraphs("");
    // 检测哪些从 FERMENTING -> READY
    const prevFermenting = new Set(gState.fermentingIds);
    const nowFermenting = new Set();
    let newlyReady = 0;

    for (const g of graphs) {
      if (g.status === "FERMENTING") {
        nowFermenting.add(g.graph_id);
      } else if (g.status === "READY" && prevFermenting.has(g.graph_id)) {
        if (gState.activeGraphId !== g.graph_id) {
          gState.unreadReadyIds.add(g.graph_id);
          saveUnreadIds();
        }
        newlyReady += 1;
      }
    }

    gState.fermentingIds = nowFermenting;
    gState.graphs = graphs;

    if (newlyReady > 0) {
      gState.hooks.toast("后台慢想已长出新分支，点击左侧红点收件箱收获画布");
    }

    if (autoSelectFirst && !gState.activeGraphId && graphs.length) {
      gState.activeGraphId = graphs[0].graph_id;
    }

    if (gState.activeGraphId) {
      const latest = graphs.find((g) => g.graph_id === gState.activeGraphId);
      if (latest) {
        gState.activeGraph = latest;
      }
    }

    renderInbox();
    renderCanvas();
    syncPolling();
  } catch (err) {
    if (!silent) {
      gState.hooks.toast(`加载思维画布失败：${err.message}`, "error");
    }
  }
}

function renderInbox() {
  const list = $("garden-inbox-list");
  if (!list) return;

  const unreadCount = gState.graphs.filter((g) => gState.unreadReadyIds.has(g.graph_id)).length;
  const unreadBadge = $("garden-unread-count");
  if (unreadBadge) {
    unreadBadge.textContent = unreadCount;
    unreadBadge.classList.toggle("hidden", unreadCount === 0);
  }

  if (!gState.graphs.length) {
    list.innerHTML = `<div class="inbox-empty">还没有种下念头。<br/>在上方输入框扔进来一个试试。</div>`;
    return;
  }

  list.innerHTML = gState.graphs
    .map((g) => {
      const active = g.graph_id === gState.activeGraphId;
      const isFermenting = g.status === "FERMENTING";
      const isUnread = gState.unreadReadyIds.has(g.graph_id);
      const title = (g.seed_text || "").trim().slice(0, 22) || "未命名念头";
      const nodeCount = g.nodes?.length || 0;

      return `
        <button type="button" class="inbox-item ${active ? "active" : ""}" data-graph-id="${escapeHtml(g.graph_id)}">
          <div class="inbox-item-top">
            ${
              isFermenting
                ? `<span class="pulse-dot" title="后台发酵中"></span><span class="inbox-status is-fermenting">发酵中…</span>`
                : isUnread
                  ? `<span class="unread-dot" title="新长出，点击查看"></span><span class="inbox-status is-ready">已长出</span>`
                  : `<span class="inbox-status">${g.mode === "ASYNC" ? "慢想" : "发散"}</span>`
            }
            <span class="inbox-time mono">${escapeHtml(formatTime(g.updated_at).slice(5, 16))}</span>
          </div>
          <div class="inbox-title">${escapeHtml(title)}</div>
          <div class="inbox-meta">${nodeCount} 张卡片</div>
        </button>
      `;
    })
    .join("");

  list.querySelectorAll(".inbox-item").forEach((btn) => {
    btn.addEventListener("click", () => selectGraph(btn.dataset.graphId));
  });
}

async function selectGraph(graphId) {
  gState.activeGraphId = graphId;
  gState.expandedNodeIds.clear();
  gState.growingHintNodeId = null;

  if (gState.unreadReadyIds.has(graphId)) {
    gState.unreadReadyIds.delete(graphId);
    saveUnreadIds();
  }

  const cached = gState.graphs.find((g) => g.graph_id === graphId);
  if (cached) {
    gState.activeGraph = cached;
    renderInbox();
    renderCanvas();
  }

  try {
    const fresh = await api.getGardenGraph(graphId);
    gState.activeGraph = fresh;
    const idx = gState.graphs.findIndex((g) => g.graph_id === graphId);
    if (idx >= 0) gState.graphs[idx] = fresh;
    renderInbox();
    renderCanvas();
  } catch (err) {
    gState.hooks.toast(`打开画布失败：${err.message}`, "error");
  }
}

/* ===== 渲染 SVG + HTML 思维画布 ===== */
function renderCanvas() {
  const stage = $("garden-stage");
  const svg = $("garden-svg");
  const nodesLayer = $("garden-nodes");
  const warningBar = $("garden-warning");
  const emptyState = $("garden-empty");

  const graph = gState.activeGraph;
  if (!graph) {
    stage.classList.add("hidden");
    emptyState.classList.remove("hidden");
    warningBar.classList.add("hidden");
    return;
  }

  emptyState.classList.add("hidden");
  stage.classList.remove("hidden");

  if (graph.degraded_warning) {
    warningBar.textContent = `提示：${graph.degraded_warning}`;
    warningBar.classList.remove("hidden");
  } else {
    warningBar.classList.add("hidden");
  }

  const byId = new Map(graph.nodes.map((n) => [n.node_id, n]));
  const layout = computeTreeLayout(graph);

  stage.style.width = `${layout.width}px`;
  stage.style.height = `${layout.height}px`;
  stage.style.transform = `scale(${gState.zoom})`;
  svg.setAttribute("width", String(layout.width));
  svg.setAttribute("height", String(layout.height));
  svg.setAttribute("viewBox", `0 0 ${layout.width} ${layout.height}`);

  $("garden-zoom-label").textContent = `${Math.round(gState.zoom * 100)}%`;

  // 底层 SVG 贝塞尔连线
  const edgesSvg = (graph.edges || [])
    .map((edge) => {
      const from = layout.positions.get(edge.source_id);
      const to = layout.positions.get(edge.target_id);
      const targetNode = byId.get(edge.target_id);
      if (!from || !to || !targetNode) return "";

      const x1 = from.x + from.w;
      const y1 = from.y + from.h / 2;
      const x2 = to.x;
      const y2 = to.y + to.h / 2;
      const dx = Math.max(44, (x2 - x1) * 0.52);
      const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;

      const meta = nodeKindMeta(targetNode.kind);
      const dismissed = isBranchDismissed(targetNode, byId);
      const isMem = edge.kind === "MEMORY_REF" || targetNode.kind === "MEMORY_LINK";

      const midX = (x1 + x2) / 2;
      const midY = (y1 + y2) / 2 - 8;
      const labelSvg = isMem
        ? `<text x="${midX}" y="${midY}" text-anchor="middle" class="edge-label-mem">${escapeHtml(edge.label || "关联记忆")}</text>`
        : "";

      return `
        <path d="${d}" class="garden-edge ${meta.edgeCls} ${dismissed ? "is-dismissed" : ""}" />
        ${labelSvg}
      `;
    })
    .join("");
  svg.innerHTML = edgesSvg;

  // HTML 卡片层
  nodesLayer.innerHTML = graph.nodes
    .map((node) => {
      const pos = layout.positions.get(node.node_id);
      if (!pos) return "";
      const meta = nodeKindMeta(node.kind);
      const isSeed = node.kind === "SEED";
      const isExpanded = gState.expandedNodeIds.has(node.node_id);
      const isBusy = gState.busyNodeIds.has(node.node_id);
      const isHintOpen = gState.growingHintNodeId === node.node_id;
      const branchDimmed = isBranchDismissed(node, byId);
      const memShort = shortMemoryTag(node.memory_atom_id);

      const cornerBadge =
        node.kind === "MEMORY_LINK" && memShort
          ? `<button type="button" class="mem-corner-badge mono" data-atom-id="${escapeHtml(node.memory_atom_id)}" title="点击前往记忆土壤查看 ${escapeHtml(node.memory_atom_id)}">${escapeHtml(memShort)}</button>`
          : "";

      const footerHtml = isSeed
        ? graph.status === "FERMENTING"
          ? `<div class="gn-ferment-hint"><span class="pulse-dot"></span>正在后台慢想发酵中…</div>`
          : ""
        : `
          <div class="gn-actions">
            ${
              node.dismissed
                ? `<button type="button" class="gn-btn gn-btn-restore" data-action="restore" data-node-id="${escapeHtml(node.node_id)}">恢复</button>`
                : `
                  <button type="button" class="gn-btn gn-btn-grow" data-action="grow-toggle" data-node-id="${escapeHtml(node.node_id)}" ${isBusy || branchDimmed ? "disabled" : ""}>
                    ${isBusy ? "生长中…" : "继续生长"}
                  </button>
                  <button type="button" class="gn-btn gn-btn-dismiss" data-action="dismiss" data-node-id="${escapeHtml(node.node_id)}">
                    折起
                  </button>
                `
            }
          </div>
          ${
            isHintOpen && !node.dismissed
              ? `
            <div class="gn-hint-box" data-stop-toggle="1">
              <input type="text" class="gn-hint-input" id="hint-input-${escapeHtml(node.node_id)}" placeholder="追问方向（可选，直接回车生长）" />
              <button type="button" class="gn-btn gn-btn-confirm" data-action="grow-confirm" data-node-id="${escapeHtml(node.node_id)}">生长</button>
            </div>
          `
              : ""
          }
        `;

      return `
        <article
          class="garden-node ${meta.cls} ${isExpanded ? "is-expanded" : ""} ${node.dismissed ? "is-dismissed" : ""} ${branchDimmed && !node.dismissed ? "is-ancestor-dismissed" : ""}"
          style="left:${pos.x}px;top:${pos.y}px;width:${pos.w}px;"
          data-node-id="${escapeHtml(node.node_id)}"
        >
          <div class="gn-head">
            <span class="gn-kind-label">${escapeHtml(meta.label)}</span>
            ${cornerBadge}
          </div>
          <div class="gn-title">${escapeHtml(node.title)}</div>
          <div class="gn-body">${
            isExpanded
              ? `<div class="gn-detail">${escapeHtml(node.detail)}</div>`
              : `<div class="gn-summary">${escapeHtml(node.summary)}</div>`
          }</div>
          ${footerHtml}
        </article>
      `;
    })
    .join("");

  // 绑定卡片交互
  nodesLayer.querySelectorAll(".garden-node").forEach((card) => {
    const nodeId = card.dataset.nodeId;
    card.addEventListener("click", (e) => {
      if (e.target.closest("button") || e.target.closest("[data-stop-toggle]")) return;
      if (gState.expandedNodeIds.has(nodeId)) {
        gState.expandedNodeIds.delete(nodeId);
      } else {
        gState.expandedNodeIds.add(nodeId);
      }
      renderCanvas();
    });
  });

  nodesLayer.querySelectorAll(".mem-corner-badge").forEach((badge) => {
    badge.addEventListener("click", (e) => {
      e.stopPropagation();
      gState.hooks.openMemoryAtom(badge.dataset.atomId);
    });
  });

  nodesLayer.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const action = btn.dataset.action;
      const nodeId = btn.dataset.nodeId;
      if (action === "dismiss") {
        await handleDismiss(nodeId, true);
      } else if (action === "restore") {
        await handleDismiss(nodeId, false);
      } else if (action === "grow-toggle") {
        if (gState.growingHintNodeId === nodeId) {
          gState.growingHintNodeId = null;
          renderCanvas();
        } else {
          gState.growingHintNodeId = nodeId;
          renderCanvas();
          const inp = $(`hint-input-${nodeId}`);
          if (inp) {
            inp.focus();
            inp.addEventListener("keydown", (ev) => {
              if (ev.key === "Enter") {
                ev.preventDefault();
                handleGrow(nodeId, inp.value.trim());
              } else if (ev.key === "Escape") {
                gState.growingHintNodeId = null;
                renderCanvas();
              }
            });
          }
        }
      } else if (action === "grow-confirm") {
        const inp = $(`hint-input-${nodeId}`);
        await handleGrow(nodeId, inp ? inp.value.trim() : "");
      }
    });
  });
}

/* ===== 操作：种下念头 / 继续生长 / 折起恢复 ===== */
async function handlePlant(mode) {
  const input = $("garden-seed-input");
  const text = input.value.trim();
  if (!text) {
    input.focus();
    gState.hooks.toast("先写下一个念头、纠结或问题吧", "warn");
    return;
  }

  const syncBtn = $("btn-plant-sync");
  const asyncBtn = $("btn-plant-async");
  syncBtn.disabled = true;
  asyncBtn.disabled = true;

  try {
    const graph = await api.plantGardenSeed(text, mode);
    input.value = "";
    gState.activeGraphId = graph.graph_id;
    gState.activeGraph = graph;
    gState.expandedNodeIds.clear();
    gState.growingHintNodeId = null;
    gState.unreadReadyIds.delete(graph.graph_id);
    saveUnreadIds();

    if (mode === "ASYNC") {
      gState.fermentingIds.add(graph.graph_id);
      gState.hooks.toast("已放进后台慢想收件箱，发酵完成后红点提醒");
    } else {
      gState.hooks.toast("念头已发散生长");
    }
    await refreshGraphs({ silent: true });
    const vp = $("garden-viewport");
    if (vp) {
      vp.scrollTo({ left: 0, top: 0, behavior: "smooth" });
    }
  } catch (err) {
    gState.hooks.toast(`种下念头失败：${err.message}`, "error");
  } finally {
    syncBtn.disabled = false;
    asyncBtn.disabled = false;
  }
}

async function handleGrow(nodeId, hint = "") {
  if (!gState.activeGraphId) return;
  gState.busyNodeIds.add(nodeId);
  gState.growingHintNodeId = null;
  renderCanvas();
  try {
    const updated = await api.growGardenNode(gState.activeGraphId, nodeId, hint);
    gState.activeGraph = updated;
    const idx = gState.graphs.findIndex((g) => g.graph_id === updated.graph_id);
    if (idx >= 0) gState.graphs[idx] = updated;
    gState.hooks.toast("已顺着该分支长出下一层卡片");
  } catch (err) {
    gState.hooks.toast(`继续生长失败：${err.message}`, "error");
  } finally {
    gState.busyNodeIds.delete(nodeId);
    renderInbox();
    renderCanvas();
  }
}

async function handleDismiss(nodeId, dismissed) {
  if (!gState.activeGraphId) return;
  try {
    const updated = await api.dismissGardenNode(gState.activeGraphId, nodeId, dismissed);
    gState.activeGraph = updated;
    if (dismissed) {
      gState.expandedNodeIds.delete(nodeId);
      gState.growingHintNodeId = null;
    }
    const idx = gState.graphs.findIndex((g) => g.graph_id === updated.graph_id);
    if (idx >= 0) gState.graphs[idx] = updated;
    renderInbox();
    renderCanvas();
    gState.hooks.toast(dismissed ? "已折起该方向（不删历史，可随时恢复）" : "已恢复该节点");
  } catch (err) {
    gState.hooks.toast(`操作失败：${err.message}`, "error");
  }
}

/* ===== 轻设置弹窗 ===== */
async function loadGardenConfig() {
  try {
    const cfg = await api.getGardenConfig();
    gState.config = cfg;
    $("gc-provider").value = cfg.provider || "mock";
    $("gc-model").value = cfg.model || "";
    $("gc-base-url").value = cfg.base_url || "";
    $("gc-api-key-env").value = cfg.api_key_env || "OPENAI_API_KEY";
    updateConfigHint(cfg.provider);
  } catch {
    // 非阻塞
  }
}

function updateConfigHint(provider) {
  const hint = $("gc-hint");
  if (!hint) return;
  if (provider === "mock") {
    hint.textContent = "离线内置体验引擎，断网也能瞬间发散。";
  } else if (provider === "ollama") {
    hint.textContent = "连接本机 Ollama（默认端口 11434），填模型名如 qwen2.5。";
  } else {
    hint.textContent = "仅填环境变量名（如 OPENAI_API_KEY），勿填明文密钥。";
  }
}

async function handleSaveConfig() {
  const errBox = $("gc-error");
  errBox.classList.add("hidden");
  const btn = $("btn-gc-save");
  btn.disabled = true;
  try {
    const payload = {
      provider: $("gc-provider").value,
      model: $("gc-model").value.trim() || "mock-garden-v1",
      base_url: $("gc-base-url").value.trim(),
      api_key_env: $("gc-api-key-env").value.trim() || "OPENAI_API_KEY",
      timeout_sec: 45.0,
    };
    const saved = await api.saveGardenConfig(payload);
    gState.config = saved;
    $("garden-settings-popover").classList.add("hidden");
    gState.hooks.toast("已保存思维画布模型配置");
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}

function setZoom(next) {
  gState.zoom = Math.max(0.55, Math.min(1.6, Math.round(next * 100) / 100));
  if (gState.activeGraph) renderCanvas();
}

export function initGarden(hooks) {
  gState.hooks = { ...gState.hooks, ...hooks };

  $("btn-plant-sync").addEventListener("click", () => handlePlant("SYNC"));
  $("btn-plant-async").addEventListener("click", () => handlePlant("ASYNC"));

  $("garden-seed-input").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      handlePlant("SYNC");
    }
  });

  // 一键示例种子
  document.querySelectorAll("[data-seed-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("garden-seed-input").value = btn.dataset.seedPreset;
      handlePlant("SYNC");
    });
  });

  // 折叠设置
  $("btn-garden-settings").addEventListener("click", (e) => {
    e.stopPropagation();
    const pop = $("garden-settings-popover");
    const willOpen = pop.classList.contains("hidden");
    pop.classList.toggle("hidden");
    if (willOpen) loadGardenConfig();
  });
  $("btn-gc-close").addEventListener("click", () => {
    $("garden-settings-popover").classList.add("hidden");
  });
  $("gc-provider").addEventListener("change", (e) => updateConfigHint(e.target.value));
  $("btn-gc-save").addEventListener("click", handleSaveConfig);

  // 缩放控制
  $("btn-zoom-in").addEventListener("click", () => setZoom(gState.zoom + 0.1));
  $("btn-zoom-out").addEventListener("click", () => setZoom(gState.zoom - 0.1));
  $("btn-zoom-reset").addEventListener("click", () => {
    setZoom(1);
    $("garden-viewport").scrollTo({ left: 0, top: 0, behavior: "smooth" });
  });
  $("garden-viewport").addEventListener(
    "wheel",
    (e) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        setZoom(gState.zoom + (e.deltaY < 0 ? 0.08 : -0.08));
      }
    },
    { passive: false }
  );

  // 移动端收件箱开关
  const toggleInboxBtn = $("btn-toggle-inbox");
  if (toggleInboxBtn) {
    toggleInboxBtn.addEventListener("click", () => {
      $("garden-inbox").classList.toggle("is-open");
    });
  }

  refreshGraphs({ autoSelectFirst: true });
  loadGardenConfig();
}
