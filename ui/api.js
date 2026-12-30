async function request(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.body !== undefined && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(url, { ...options, headers });
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const message =
      (data && typeof data === "object" && (data.detail || data.message)) ||
      (typeof data === "string" ? data : `HTTP ${res.status}`);
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  return data;
}

export const api = {
  getHealth: () => request("/api/health"),

  listAtoms: (filters = {}) => {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) {
      if (v === undefined || v === null || v === "" || v === false) continue;
      params.set(k, String(v));
    }
    const qs = params.toString();
    return request(`/api/atoms${qs ? `?${qs}` : ""}`);
  },

  getAtomDetail: (atomId) => request(`/api/atoms/${encodeURIComponent(atomId)}`),

  mutateAtom: (atomId, body) =>
    request(`/api/atoms/${encodeURIComponent(atomId)}/mutate`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listEvents: (limit = 50) => request(`/api/events?limit=${encodeURIComponent(limit)}`),

  listProposals: (status = "") => {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return request(`/api/proposals${qs}`);
  },

  createProposal: (body) =>
    request("/api/proposals", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  approveProposal: (proposalId, reviewNote = "") =>
    request(`/api/proposals/${encodeURIComponent(proposalId)}/approve`, {
      method: "POST",
      body: JSON.stringify({ review_note: reviewNote }),
    }),

  rejectProposal: (proposalId, reviewNote = "") =>
    request(`/api/proposals/${encodeURIComponent(proposalId)}/reject`, {
      method: "POST",
      body: JSON.stringify({ review_note: reviewNote }),
    }),

  getProjection: (tier) => request(`/api/projections/${encodeURIComponent(tier)}`),

  exportProjections: () =>
    request("/api/projections/export", {
      method: "POST",
    }),

  rebuildIndex: (destroyDb = true) =>
    request("/api/admin/rebuild-index", {
      method: "POST",
      body: JSON.stringify({ destroy_db: destroyDb }),
    }),

  // ===== M2: 议会与权限闸门 =====
  getParliamentSettings: () => request("/api/parliament/settings"),

  saveParliamentSettings: (settings) =>
    request("/api/parliament/settings", {
      method: "POST",
      body: JSON.stringify(settings),
    }),

  listDecisions: (status = "") => {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return request(`/api/decisions${qs}`);
  },

  getDecisionMetrics: () => request("/api/decisions/metrics"),

  getDecision: (decisionId) => request(`/api/decisions/${encodeURIComponent(decisionId)}`),

  lockPrior: (payload) =>
    request("/api/decisions/lock-prior", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deliberateDecision: (decisionId, settingsOverride = null) =>
    request(`/api/decisions/${encodeURIComponent(decisionId)}/deliberate`, {
      method: "POST",
      body: settingsOverride ? JSON.stringify(settingsOverride) : undefined,
    }),

  manualCompleteDecision: (decisionId, skepticRaw, explorerRaw) =>
    request(`/api/decisions/${encodeURIComponent(decisionId)}/manual-complete`, {
      method: "POST",
      body: JSON.stringify({ skeptic_raw: skepticRaw, explorer_raw: explorerRaw }),
    }),

  closeDecision: (decisionId, payload) =>
    request(`/api/decisions/${encodeURIComponent(decisionId)}/close`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  inspectGate: (payload) =>
    request("/api/gate/inspect", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // ===== M2: 思维生长画布（Thought Garden） =====
  listGardenGraphs: (status = "") => {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return request(`/api/garden/graphs${qs}`);
  },

  getGardenGraph: (graphId) => request(`/api/garden/graphs/${encodeURIComponent(graphId)}`),

  plantGardenSeed: (seedText, mode = "SYNC") =>
    request("/api/garden/plant", {
      method: "POST",
      body: JSON.stringify({ seed_text: seedText, mode }),
    }),

  growGardenNode: (graphId, nodeId, userHint = "") =>
    request(`/api/garden/graphs/${encodeURIComponent(graphId)}/grow`, {
      method: "POST",
      body: JSON.stringify({ node_id: nodeId, user_hint: userHint }),
    }),

  dismissGardenNode: (graphId, nodeId, dismissed) =>
    request(`/api/garden/graphs/${encodeURIComponent(graphId)}/nodes/${encodeURIComponent(nodeId)}/dismiss`, {
      method: "POST",
      body: JSON.stringify({ dismissed }),
    }),

  getGardenConfig: () => request("/api/garden/config"),

  saveGardenConfig: (cfg) =>
    request("/api/garden/config", {
      method: "POST",
      body: JSON.stringify(cfg),
    }),
};
