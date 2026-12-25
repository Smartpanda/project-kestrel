(() => {
  "use strict";

  const FAMILIES = [
    { key: "Helium", color: "#00b4cc" },
    { key: "Neon", color: "#b948ff" },
    { key: "Carbon", color: "#ff3300" },
    { key: "Hydrogen", color: "#ffcc00" },
    { key: "Argon", color: "#38bdf8" },
    { key: "Claude", color: "#f59e0b" },
    { key: "Flash", color: "#5ee39b" },
    { key: "Local", color: "#a3a3a3" },
    { key: "Other", color: "#7c8599" }
  ];

  const FAMILY_COLOR_MAP = new Map(FAMILIES.map((f) => [f.key.toLowerCase(), f.color]));
  const COBRA_FLAGS = [
    "SALAMI_SLICE",
    "STARVATION_LOOP",
    "SHUTTLE_TAX",
    "THRUST_HOARDING"
  ];
  const GATE_85K = 85000;
  const GATE_120K = 120000;
  const DEFAULT_TOY_HREF = "/toys/merkaba-chladni.html";
  const REFRESH_INTERVAL_MS = 15000;

  const state = {
    deck: "hud",
    usage: null,
    quota: null,
    toys: null,
    activeToyHref: "",
    filters: {
      query: "",
      gate: "ALL",
      kind: "ALL",
      host: "ALL"
    },
    loadingUsage: false,
    loadingQuota: false,
    lastRefreshTs: 0,
    refreshTimer: null,
    healthChecked: false
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeNum(value, fallback = 0) {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback;
  }

  function formatInt(value) {
    return Math.round(safeNum(value)).toLocaleString("en-US");
  }

  function formatCompact(value) {
    const n = safeNum(value);
    if (n >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
    if (n >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
    if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
    return String(Math.round(n));
  }

  function formatPct(value, digits = 1) {
    return `${safeNum(value).toFixed(digits)}%`;
  }

  function formatTimestamp(ts) {
    if (!ts) return "—";
    const d = typeof ts === "number"
      ? new Date(ts < 1e12 ? ts * 1000 : ts)
      : new Date(ts);
    if (Number.isNaN(d.getTime())) return String(ts);
    return d.toISOString().replace("T", " ").slice(0, 19) + "Z";
  }

  function familyColor(name) {
    return FAMILY_COLOR_MAP.get(String(name || "other").toLowerCase()) || "#7c8599";
  }

  function sanitizeHref(href) {
    const raw = String(href || "").trim();
    if (!raw) return DEFAULT_TOY_HREF;
    if (raw.startsWith("/")) return raw;
    try {
      const parsed = new URL(raw, window.location.origin);
      if (parsed.protocol === "https:" || parsed.protocol === "http:") return parsed.href;
    } catch (_) {}
    return DEFAULT_TOY_HREF;
  }

  async function fetchJson(url, timeoutMs = 4500) {
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
    try {
      const res = await fetch(url, {
        cache: "no-store",
        signal: ctrl ? ctrl.signal : undefined
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return await res.json();
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  // ---------------------------------------------------------------------------
  // Deck Isolation & Live HUD Pause Hook
  // ---------------------------------------------------------------------------
  function isAnyBlockingModalOpen() {
    for (const id of ["toyBayModal", "trajectoryModal", "creditsDisclosureModal"]) {
      const dlg = $(id);
      if (dlg && dlg.open) return true;
    }
    return false;
  }

  function syncHudPause() {
    const modalOpen = isAnyBlockingModalOpen();
    const paused = state.deck === "lab" || modalOpen;
    document.body.classList.toggle("has-modal-open", modalOpen);
    window.__KESTREL_HUD_PAUSED = paused;
    if (!paused) {
      if (typeof window.__kestrelHudWake === "function") {
        window.__kestrelHudWake();
      }
      if (typeof window.__kestrelHudResize === "function") {
        requestAnimationFrame(() => window.__kestrelHudResize());
      }
    }
  }

  function updateUrlForDeck(deck) {
    try {
      const url = new URL(window.location.href);
      if (deck === "lab") {
        url.hash = "lab";
      } else if (url.hash === "#lab") {
        url.hash = "";
      }
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    } catch (_) {}
  }

  function setDeck(nextDeck, opts = {}) {
    const target = nextDeck === "lab" ? "lab" : "hud";
    state.deck = target;
    document.body.dataset.deck = target;

    const btnHud = $("modeBtnHud");
    const btnLab = $("modeBtnLab");
    const liveDeck = $("liveHudDeck");
    const labDeck = $("tokenLabDeck");

    if (btnHud) {
      btnHud.classList.toggle("is-active", target === "hud");
      btnHud.setAttribute("aria-pressed", String(target === "hud"));
    }
    if (btnLab) {
      btnLab.classList.toggle("is-active", target === "lab");
      btnLab.setAttribute("aria-pressed", String(target === "lab"));
    }
    if (liveDeck) liveDeck.setAttribute("aria-hidden", String(target !== "hud"));
    if (labDeck) labDeck.setAttribute("aria-hidden", String(target !== "lab"));

    if (opts.updateUrl !== false) updateUrlForDeck(target);
    syncHudPause();

    if (target === "lab") {
      refreshTokenLabData({ force: !state.usage });
      startRefreshTimer();
    } else {
      stopRefreshTimer();
    }
  }

  function startRefreshTimer() {
    stopRefreshTimer();
    state.refreshTimer = setInterval(() => {
      if (state.deck === "lab" && !document.hidden) {
        refreshTokenLabData({ force: false });
      }
    }, REFRESH_INTERVAL_MS);
  }

  function stopRefreshTimer() {
    if (state.refreshTimer) {
      clearInterval(state.refreshTimer);
      state.refreshTimer = null;
    }
  }

  function shouldAutoSelectLabByLocation() {
    const path = window.location.pathname || "";
    const hash = (window.location.hash || "").toLowerCase();
    const view = (new URLSearchParams(window.location.search).get("view") || "").toLowerCase();
    const host = (window.location.hostname || "").toLowerCase();
    return (
      path === "/lab" ||
      path.startsWith("/lab/") ||
      hash === "#lab" ||
      view === "lab" ||
      host === "token.lab"
    );
  }

  async function detectStandaloneLabMode() {
    if (state.healthChecked || window.location.protocol === "file:") return;
    state.healthChecked = true;
    try {
      const health = await fetchJson("/health", 2500);
      if (health && typeof health === "object" && health.sse_stream !== true) {
        setDeck("lab", { updateUrl: false });
      }
    } catch (_) {
      // Leave current deck unchanged if /health is unreachable
    }
  }

  // ---------------------------------------------------------------------------
  // Data Fetching & Normalization
  // ---------------------------------------------------------------------------
  async function refreshTokenLabData({ force = false } = {}) {
    if (state.loadingUsage && !force) return;
    const statusBadge = $("tlSyncBadge");
    if (statusBadge) {
      statusBadge.textContent = "SYNCING";
      statusBadge.className = "tl-badge is-info";
    }

    state.loadingUsage = true;
    state.loadingQuota = true;

    const [usageRes, quotaRes] = await Promise.allSettled([
      fetchJson("/api/usage", 8000),
      fetchJson("/api/quota", 6000)
    ]);

    state.loadingUsage = false;
    state.loadingQuota = false;

    let okCount = 0;
    if (usageRes.status === "fulfilled" && usageRes.value) {
      state.usage = usageRes.value;
      okCount += 1;
      renderOverview();
      renderModelMatrix();
      populateHostFilter();
      renderLedger();
      renderFleetNodes();
    } else if (!state.usage) {
      renderEmptyStates("AWAITING /API/USAGE TELEMETRY");
    }

    if (quotaRes.status === "fulfilled" && quotaRes.value) {
      state.quota = quotaRes.value;
      okCount += 1;
      renderQuotaMeters();
    } else if (!state.quota) {
      const qBox = $("tlQuotaList");
      if (qBox) qBox.innerHTML = `<div class="tl-empty">NO /API/QUOTA TELEMETRY</div>`;
    }

    state.lastRefreshTs = Date.now();
    const updated = $("tlLastUpdated");
    if (updated) {
      const serverTs = state.usage && (state.usage.generated || state.usage.last_push);
      updated.textContent = serverTs
        ? `DATA ${formatTimestamp(serverTs)}`
        : `POLL ${formatTimestamp(state.lastRefreshTs)}`;
    }
    if (statusBadge) {
      if (okCount === 2) {
        statusBadge.textContent = "LIVE SYNC";
        statusBadge.className = "tl-badge is-live";
      } else if (okCount === 1) {
        statusBadge.textContent = "PARTIAL";
        statusBadge.className = "tl-badge is-warn";
      } else {
        statusBadge.textContent = "OFFLINE";
        statusBadge.className = "tl-badge is-danger";
      }
    }
  }

  function renderEmptyStates(msg) {
    const ledgerBody = $("tlLedgerBody");
    if (ledgerBody) {
      ledgerBody.innerHTML = `<tr><td colspan="8"><div class="tl-empty">${escapeHtml(msg)}</div></td></tr>`;
    }
    const nodesGrid = $("tlNodesGrid");
    if (nodesGrid) {
      nodesGrid.innerHTML = `<div class="tl-empty">${escapeHtml(msg)}</div>`;
    }
  }

  function extractRubric(usage) {
    const r = (usage && usage.rubric_v2) || {};
    const glide = r.glide_path || r.glide || {};
    const tier = r.tier_compliance || r.compliance || r.tiers || {};
    const flags = r.anti_cobra_flags || r.flags || r.anti_cobra || {};
    return {
      score: safeNum(r.score ?? r.total_score ?? 0),
      grade: String(r.grade || "—").toUpperCase(),
      s1Rate: safeNum(r.s1_rate_pct ?? r.s1_pct ?? 0),
      medianTTask: safeNum(r.median_t_task ?? r.med_t_task ?? 0),
      leanRate: safeNum(r.lean_call_rate_pct ?? r.lean_rate_pct ?? 0),
      lock24h: safeNum(r.lock_breaches_24h ?? r.breaches_24h ?? 0),
      lockTotal: safeNum(r.lock_breaches_total ?? r.breaches_total ?? 0),
      mode: String(glide.mode ?? r.glide_mode ?? r.delta_g_mode ?? "CRUISE").toUpperCase(),
      deltaG: safeNum(glide.delta_g ?? r.delta_g ?? 0),
      quotaUsedPct: safeNum(glide.quota_used_pct ?? r.quota_used_pct ?? 0),
      hoursToReset: safeNum(glide.hours_to_reset ?? r.hours_to_reset ?? 0),
      neonFlights: safeNum(tier.neon_shard_flights ?? r.neon_shard_flights ?? 0),
      heliumFlights: safeNum(tier.helium_leaf_flights ?? r.helium_leaf_flights ?? 0),
      depth2Pct: safeNum(tier.depth2_compliant_pct ?? r.depth2_compliant_pct ?? 0),
      subOver110k: safeNum(tier.subagent_over_110k ?? r.subagent_over_110k ?? 0),
      flags
    };
  }

  // ---------------------------------------------------------------------------
  // Section 01: Flight Overview & Rubric v2
  // ---------------------------------------------------------------------------
  function renderOverview() {
    const u = state.usage || {};
    const nodes = Array.isArray(u.nodes) ? u.nodes : [];
    const activeNodes = nodes.filter((n) => String(n.status || "").toLowerCase() !== "offline").length || nodes.length;

    $("tlKpiConvs").textContent = formatInt(u.total_conversations);
    $("tlKpiCalls").textContent = formatInt(u.total_calls);
    $("tlKpiTokens").textContent = formatCompact(u.total_tokens);
    $("tlKpiTokensNote").textContent = `${formatInt(u.total_tokens)} TOTAL TOKENS`;
    $("tlKpiNodes").textContent = formatInt(activeNodes);
    $("tlKpiNodesNote").textContent = u.host_name ? `HOST: ${String(u.host_name).toUpperCase()}` : `${nodes.length} REGISTERED`;

    const rb = extractRubric(u);
    const gradeBox = $("tlGradeBox");
    if (gradeBox) gradeBox.dataset.grade = rb.grade.slice(0, 1);
    $("tlGradeLetter").textContent = rb.grade || "—";
    $("tlGradeScore").textContent = `${Math.round(rb.score)} / 100`;
    $("tlMetricS1").textContent = formatPct(rb.s1Rate);
    $("tlMetricTTask").textContent = formatInt(rb.medianTTask);
    $("tlMetricLean").textContent = formatPct(rb.leanRate);
    $("tlMetricBreaches").textContent = `${formatInt(rb.lock24h)} / ${formatInt(rb.lockTotal)}`;

    const glideBadge = $("tlGlideBadge");
    if (glideBadge) {
      glideBadge.textContent = rb.mode;
      glideBadge.className = "tl-badge " + (
        rb.mode === "CONSERVE" ? "is-warn" :
        rb.mode === "AFTERBURNER" ? "is-info" : "is-live"
      );
    }
    const glideFill = $("tlGlideFill");
    if (glideFill) {
      glideFill.style.width = `${Math.max(0, Math.min(100, rb.quotaUsedPct))}%`;
      glideFill.dataset.mode = rb.mode;
    }
    const glideMarker = $("tlGlideMarker");
    if (glideMarker) {
      const markerPos = Math.max(2, Math.min(98, 50 + rb.deltaG * 40));
      glideMarker.style.left = `${markerPos}%`;
    }
    $("tlDeltaG").textContent = (rb.deltaG >= 0 ? "+" : "") + rb.deltaG.toFixed(2);
    $("tlQuotaUsed").textContent = formatPct(rb.quotaUsedPct);
    $("tlHoursReset").textContent = rb.hoursToReset > 0 ? `${rb.hoursToReset.toFixed(1)}h` : "—";

    const convTotal = Math.max(1, safeNum(u.total_conversations, 1));
    const neonPct = Math.min(100, (rb.neonFlights / convTotal) * 100);
    const heliumPct = Math.min(100 - neonPct, (rb.heliumFlights / convTotal) * 100);
    const otherPct = Math.max(0, 100 - neonPct - heliumPct);
    $("tlTierNeonSeg").style.width = `${neonPct.toFixed(1)}%`;
    $("tlTierHeliumSeg").style.width = `${heliumPct.toFixed(1)}%`;
    $("tlTierOtherSeg").style.width = `${otherPct.toFixed(1)}%`;

    $("tlTierNeonCount").textContent = formatInt(rb.neonFlights);
    $("tlTierHeliumCount").textContent = formatInt(rb.heliumFlights);
    $("tlTierDepth2").textContent = formatPct(rb.depth2Pct);
    $("tlTierOver110").textContent = formatInt(rb.subOver110k);

    const flagStrip = $("tlFlagStrip");
    if (flagStrip) {
      flagStrip.innerHTML = COBRA_FLAGS.map((flagName) => {
        const lower = flagName.toLowerCase();
        const raw = rb.flags[flagName] ?? rb.flags[lower];
        const tripped = Boolean(raw && (raw === true || raw === 1 || raw.tripped === true || (typeof raw === "number" && raw > 0) || (typeof raw === "string" && raw.toUpperCase() !== "OK" && raw.toUpperCase() !== "NOMINAL" && raw.toUpperCase() !== "CLEAN")));
        const count = raw && typeof raw === "object" ? raw.count : (typeof raw === "number" ? raw : null);
        const label = tripped ? (count != null ? `TRIP (${formatInt(count)})` : "TRIPPED") : "NOMINAL";
        return `
          <div class="tl-flag-cell" data-tripped="${tripped ? "1" : "0"}">
            <span class="tl-flag-name">${escapeHtml(flagName)}</span>
            <span class="tl-flag-state">${escapeHtml(label)}</span>
          </div>
        `;
      }).join("");
    }
  }

  // ---------------------------------------------------------------------------
  // Section 02: Model & Quota Matrix
  // ---------------------------------------------------------------------------
  function normalizeFamilyEntry(totals, modelStats, famName) {
    const lower = famName.toLowerCase();
    let entry = null;
    if (totals && typeof totals === "object") {
      for (const [k, v] of Object.entries(totals)) {
        if (k.toLowerCase() === lower) {
          entry = v;
          break;
        }
      }
    }
    let calls = 0;
    let tokens = 0;
    let avgCtx = 0;
    let peakCtx = 0;

    if (typeof entry === "number") {
      tokens = entry;
    } else if (entry && typeof entry === "object") {
      calls = safeNum(entry.calls ?? entry.count ?? 0);
      tokens = safeNum(entry.tokens ?? entry.total_tokens ?? 0);
      avgCtx = safeNum(entry.avg_context ?? entry.avg_ctx ?? entry.avg_context_tokens ?? 0);
      peakCtx = safeNum(entry.peak_context ?? entry.peak_ctx ?? entry.max_context_tokens ?? 0);
    }

    // Backfill from model_stats if family_totals omits calls/ctx
    if (modelStats) {
      const statsArr = Array.isArray(modelStats)
        ? modelStats
        : Object.entries(modelStats).map(([model, v]) => ({ model, ...(typeof v === "object" ? v : { tokens: v }) }));
      let aggCalls = 0;
      let aggTokens = 0;
      let weightedCtx = 0;
      let maxCtx = 0;
      for (const s of statsArr) {
        if (String(s.family || "").toLowerCase() !== lower) continue;
        const c = safeNum(s.calls ?? s.count ?? 0);
        const t = safeNum(s.tokens ?? s.total_tokens ?? 0);
        const a = safeNum(s.avg_context ?? s.avg_ctx ?? s.avg_context_tokens ?? 0);
        const p = safeNum(s.peak_context ?? s.peak_ctx ?? s.max_context_tokens ?? 0);
        aggCalls += c;
        aggTokens += t;
        weightedCtx += a * Math.max(1, c);
        if (p > maxCtx) maxCtx = p;
      }
      if (!calls && aggCalls) calls = aggCalls;
      if (!tokens && aggTokens) tokens = aggTokens;
      if (!avgCtx && aggCalls) avgCtx = weightedCtx / aggCalls;
      if (!peakCtx && maxCtx) peakCtx = maxCtx;
    }

    return { family: famName, calls, tokens, avgCtx, peakCtx };
  }

  function renderModelMatrix() {
    const u = state.usage || {};
    const tbody = $("tlFamilyBody");
    if (!tbody) return;

    const rows = FAMILIES.map((f) => ({
      ...normalizeFamilyEntry(u.family_totals, u.model_stats, f.key),
      color: f.color
    }));
    const grandTotal = rows.reduce((acc, r) => acc + r.tokens, 0) || safeNum(u.total_tokens, 0) || 1;

    tbody.innerHTML = rows.map((r) => {
      const share = grandTotal > 0 ? (r.tokens / grandTotal) * 100 : 0;
      return `
        <tr>
          <td><span style="display:inline-block;width:8px;height:8px;background:${r.color};margin-right:6px;vertical-align:middle;"></span><strong>${escapeHtml(r.family)}</strong></td>
          <td class="num">${formatInt(r.calls)}</td>
          <td class="num">${formatCompact(r.tokens)}</td>
          <td class="num">${r.avgCtx ? formatCompact(r.avgCtx) : "—"}</td>
          <td class="num">${r.peakCtx ? formatCompact(r.peakCtx) : "—"}</td>
          <td class="num">${formatPct(share)}</td>
          <td>
            <div class="tl-bar-inline" aria-hidden="true">
              <div class="tl-bar-inline-fill" style="width:${Math.min(100, share).toFixed(1)}%;background:${r.color};"></div>
            </div>
          </td>
        </tr>
      `;
    }).join("");
  }

  function renderQuotaMeters() {
    const q = state.quota || {};
    const list = $("tlQuotaList");
    const planTag = $("tlQuotaPlan");
    if (planTag) planTag.textContent = q.plan ? `PLAN: ${String(q.plan).toUpperCase()}` : "LIVE POOLS";
    if (!list) return;

    const items = [];
    const pushEntry = (label, raw, kind) => {
      if (!raw || typeof raw !== "object") return;
      const pct = safeNum(
        raw.remaining_pct ?? raw.pct_remaining ?? (raw.used_pct != null ? 100 - safeNum(raw.used_pct) : null) ??
        (raw.remaining != null && raw.limit ? (safeNum(raw.remaining) / Math.max(1, safeNum(raw.limit))) * 100 : 0)
      );
      const reset = raw.reset_at ?? raw.resets_at ?? raw.reset_in ?? raw.reset ?? "";
      items.push({ label: String(label || raw.name || raw.id || "POOL"), pct: Math.max(0, Math.min(100, pct)), reset, kind });
    };

    const ingestCollection = (coll, kind) => {
      if (!coll) return;
      if (Array.isArray(coll)) {
        coll.forEach((entry) => pushEntry(entry.name || entry.label || entry.id || entry.model, entry, kind));
      } else if (typeof coll === "object") {
        Object.entries(coll).forEach(([k, v]) => pushEntry(k, v, kind));
      }
    };

    ingestCollection(q.pools, "POOL");
    ingestCollection(q.groups, "GROUP");
    if (items.length === 0) ingestCollection(q.models, "MODEL");

    if (items.length === 0) {
      list.innerHTML = `<div class="tl-empty">NO QUOTA POOLS REPORTED</div>`;
      return;
    }

    list.innerHTML = items.slice(0, 12).map((item) => {
      const cls = item.pct < 15 ? "is-danger" : (item.pct < 35 ? "is-warn" : "");
      return `
        <div class="tl-quota-item">
          <div class="tl-quota-head">
            <span class="tl-quota-name">${escapeHtml(item.label)} <span class="tl-meta">[${item.kind}]</span></span>
            <span class="tl-quota-pct ${cls}">${formatPct(item.pct)}</span>
          </div>
          <div class="tl-quota-bar">
            <div class="tl-quota-bar-fill ${cls}" style="width:${item.pct.toFixed(1)}%;"></div>
          </div>
          ${item.reset ? `<div class="tl-quota-reset">RESET: ${escapeHtml(formatTimestamp(item.reset))}</div>` : ""}
        </div>
      `;
    }).join("");
  }

  // ---------------------------------------------------------------------------
  // Section 03: Session Flight Ledger + Sparkline + Trajectory Modal
  // ---------------------------------------------------------------------------
  function populateHostFilter() {
    const sel = $("tlHostFilter");
    if (!sel) return;
    const prev = state.filters.host;
    const hosts = new Set();
    const convs = Array.isArray(state.usage && state.usage.conversations) ? state.usage.conversations : [];
    const nodes = Array.isArray(state.usage && state.usage.nodes) ? state.usage.nodes : [];
    convs.forEach((c) => { if (c.host || c.node) hosts.add(String(c.host || c.node)); });
    nodes.forEach((n) => { if (n.name) hosts.add(String(n.name)); });

    const options = [`<option value="ALL">ALL HOSTS</option>`];
    Array.from(hosts).sort().forEach((h) => {
      options.push(`<option value="${escapeHtml(h)}">${escapeHtml(h)}</option>`);
    });
    sel.innerHTML = options.join("");
    sel.value = hosts.has(prev) ? prev : "ALL";
    state.filters.host = sel.value;
  }

  function extractSparkSeries(conv) {
    const raw = conv.spark || conv.context_series || conv.trajectory || conv.ctx_series;
    if (Array.isArray(raw) && raw.length) {
      return raw.map((v) => (typeof v === "object" ? safeNum(v.context_tokens ?? v.ctx ?? v.tokens) : safeNum(v)));
    }
    const peak = safeNum(conv.peak_context ?? conv.peak_ctx ?? conv.max_context_tokens ?? 0);
    const avg = safeNum(conv.avg_context ?? conv.avg_ctx ?? peak * 0.6);
    return peak > 0 ? [Math.round(avg * 0.45), Math.round(avg), peak] : [0];
  }

  function buildSparkSvg(series) {
    const w = 132;
    const h = 28;
    const pad = 2;
    const pts = series.length ? series : [0];
    const maxVal = Math.max(GATE_120K * 1.08, ...pts);
    const yOf = (val) => h - pad - ((Math.max(0, val) / maxVal) * (h - pad * 2));
    const xStep = pts.length > 1 ? (w - pad * 2) / (pts.length - 1) : 0;
    const coords = pts.length > 1
      ? pts.map((v, i) => `${(pad + i * xStep).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ")
      : `${pad},${yOf(pts[0]).toFixed(1)} ${w - pad},${yOf(pts[0]).toFixed(1)}`;
    const peak = Math.max(...pts);
    const stroke = peak >= GATE_120K ? "#ff3300" : (peak >= GATE_85K ? "#f59e0b" : "#00b4cc");
    const y85 = yOf(GATE_85K).toFixed(1);
    const y120 = yOf(GATE_120K).toFixed(1);
    return `
      <svg class="tl-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
        <line x1="0" y1="${y120}" x2="${w}" y2="${y120}" stroke="rgba(255,51,0,0.45)" stroke-width="0.7" stroke-dasharray="2 2" />
        <line x1="0" y1="${y85}" x2="${w}" y2="${y85}" stroke="rgba(245,158,11,0.5)" stroke-width="0.7" stroke-dasharray="2 2" />
        <polyline fill="none" stroke="${stroke}" stroke-width="1.5" points="${coords}" />
      </svg>
    `;
  }

  function isSubagentConv(conv) {
    return Boolean(
      conv.is_subagent ||
      conv.subagent ||
      String(conv.kind || conv.role || conv.type || "").toLowerCase() === "subagent" ||
      Boolean(conv.parent_id)
    );
  }

  function renderLedger() {
    const body = $("tlLedgerBody");
    const countEl = $("tlLedgerCount");
    if (!body) return;

    const convs = Array.isArray(state.usage && state.usage.conversations) ? state.usage.conversations : [];
    const q = state.filters.query.trim().toLowerCase();
    const filtered = convs.filter((c) => {
      const id = String(c.id || c.conversation_id || "").toLowerCase();
      const title = String(c.title || "").toLowerCase();
      const model = String(c.model || c.primary_model || c.family || "").toLowerCase();
      const host = String(c.host || c.node || "");
      const peak = safeNum(c.peak_context ?? c.peak_ctx ?? c.max_context_tokens ?? 0);
      const sub = isSubagentConv(c);

      if (q && !id.includes(q) && !title.includes(q) && !model.includes(q)) return false;
      if (state.filters.host !== "ALL" && host !== state.filters.host) return false;
      if (state.filters.kind === "MAIN" && sub) return false;
      if (state.filters.kind === "SUBAGENT" && !sub) return false;
      if (state.filters.gate === "OVER85" && peak < GATE_85K) return false;
      if (state.filters.gate === "OVER120" && peak < GATE_120K) return false;
      if (state.filters.gate === "CLEAN" && peak >= GATE_85K) return false;
      return true;
    });

    if (countEl) countEl.textContent = `${formatInt(filtered.length)} / ${formatInt(convs.length)} FLIGHTS`;
    if (filtered.length === 0) {
      body.innerHTML = `<tr><td colspan="8"><div class="tl-empty">NO MATCHING FLIGHTS</div></td></tr>`;
      return;
    }

    body.innerHTML = filtered.slice(0, 200).map((c) => {
      const cid = String(c.id || c.conversation_id || "");
      const title = String(c.title || cid || "Untitled Flight");
      const host = String(c.host || c.node || (state.usage && state.usage.host_name) || "—");
      const family = String(c.family || "Other");
      const model = String(c.model || c.primary_model || family);
      const calls = safeNum(c.calls ?? c.call_count ?? 0);
      const tokens = safeNum(c.total_tokens ?? c.tokens ?? 0);
      const peak = safeNum(c.peak_context ?? c.peak_ctx ?? c.max_context_tokens ?? 0);
      const gateCls = peak >= GATE_120K ? "is-danger" : (peak >= GATE_85K ? "is-warn" : "is-live");
      const gateLbl = peak >= GATE_120K ? "OVER 120K" : (peak >= GATE_85K ? "OVER 85K" : "CLEAN");
      const subTag = isSubagentConv(c) ? `<span class="tl-badge is-info" style="margin-left:4px;">SUB</span>` : "";
      const spark = buildSparkSvg(extractSparkSeries(c));
      return `
        <tr class="is-clickable" data-conv-id="${escapeHtml(cid)}" tabindex="0" role="button" aria-label="Open trajectory for ${escapeHtml(title)}">
          <td>
            <div class="tl-conv-title">${escapeHtml(title)}${subTag}</div>
            <div class="tl-conv-id">${escapeHtml(cid)}</div>
          </td>
          <td><span style="color:${familyColor(family)};font-weight:700;">${escapeHtml(model)}</span></td>
          <td>${escapeHtml(host)}</td>
          <td class="num">${formatInt(calls)}</td>
          <td class="num">${formatCompact(tokens)}</td>
          <td class="num">${formatCompact(peak)}</td>
          <td><span class="tl-badge ${gateCls}">${gateLbl}</span></td>
          <td>${spark}</td>
        </tr>
      `;
    }).join("");
  }

  function buildLargeTrajectorySvg(calls) {
    const w = 960;
    const h = 210;
    const padL = 56;
    const padR = 16;
    const padT = 14;
    const padB = 26;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const values = calls.map((c) => safeNum(c.context_tokens ?? c.ctx_tokens ?? 0));
    const maxVal = Math.max(GATE_120K * 1.15, ...values, 10000);
    const yOf = (v) => padT + plotH - (Math.max(0, v) / maxVal) * plotH;
    const xOf = (i) => padL + (calls.length > 1 ? (i / (calls.length - 1)) * plotW : plotW / 2);

    const poly = calls.map((c, i) => `${xOf(i).toFixed(1)},${yOf(values[i]).toFixed(1)}`).join(" ");
    const dots = calls.map((c, i) => {
      const val = values[i];
      const fill = val >= GATE_120K ? "#ff3300" : (val >= GATE_85K ? "#f59e0b" : "#00b4cc");
      return `<circle cx="${xOf(i).toFixed(1)}" cy="${yOf(val).toFixed(1)}" r="3.2" fill="${fill}" />`;
    }).join("");

    const y85 = yOf(GATE_85K).toFixed(1);
    const y120 = yOf(GATE_120K).toFixed(1);
    const gridTicks = [0, 40000, 85000, 120000, Math.ceil(maxVal / 20000) * 20000];
    const gridLines = gridTicks.filter((v) => v <= maxVal).map((v) => {
      const y = yOf(v).toFixed(1);
      const isLock = v === 85000 || v === 120000;
      const stroke = v === 120000 ? "rgba(255,51,0,0.75)" : (v === 85000 ? "rgba(245,158,11,0.75)" : "rgba(255,255,255,0.08)");
      const labelColor = v === 120000 ? "#ff6644" : (v === 85000 ? "#ffb020" : "#8b94a8");
      return `
        <line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="${stroke}" stroke-width="${isLock ? 1.2 : 0.7}" ${isLock ? 'stroke-dasharray="5 3"' : ""} />
        <text x="${padL - 8}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="${labelColor}" font-family="ui-monospace, monospace">${Math.round(v / 1000)}K</text>
      `;
    }).join("");

    return `
      <svg class="traj-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Turn-by-turn context token trajectory with 85K and 120K threshold lines">
        ${gridLines}
        <text x="${w - padR}" y="${Number(y120) - 4}" text-anchor="end" font-size="9.5" fill="#ff6644" font-family="ui-monospace, monospace">120K HARD LOCK</text>
        <text x="${w - padR}" y="${Number(y85) - 4}" text-anchor="end" font-size="9.5" fill="#ffb020" font-family="ui-monospace, monospace">85K WARN LOCK</text>
        ${calls.length > 1 ? `<polyline fill="none" stroke="#00b4cc" stroke-width="2" points="${poly}" />` : ""}
        ${dots}
        <text x="${padL}" y="${h - 6}" font-size="10" fill="#8b94a8" font-family="ui-monospace, monospace">TURN 1</text>
        <text x="${w - padR}" y="${h - 6}" text-anchor="end" font-size="10" fill="#8b94a8" font-family="ui-monospace, monospace">TURN ${calls.length}</text>
      </svg>
    `;
  }

  async function openTrajectoryModal(convId) {
    const dlg = $("trajectoryModal");
    if (!dlg || !convId) return;
    $("trajTitle").textContent = `FLIGHT // ${convId}`;
    $("trajBody").innerHTML = `<div class="tl-empty">LOADING TRAJECTORY...</div>`;
    if (typeof dlg.showModal === "function") dlg.showModal();
    else dlg.setAttribute("open", "open");
    syncHudPause();

    try {
      const data = await fetchJson(`/api/usage?conversation=${encodeURIComponent(convId)}`, 8000);
      const conv = (data && data.conversation) || {};
      const calls = Array.isArray(conv.calls) ? conv.calls : [];
      $("trajTitle").textContent = conv.title ? `${conv.title} // ${convId}` : `FLIGHT // ${convId}`;

      const peakCtx = calls.reduce((m, c) => Math.max(m, safeNum(c.context_tokens)), safeNum(conv.peak_context));
      const totalTok = calls.reduce((s, c) => s + safeNum(c.total_tokens), safeNum(conv.total_tokens));
      const totalOut = calls.reduce((s, c) => s + safeNum(c.output_tokens), 0);

      const chartHtml = calls.length
        ? `<div class="traj-chart-wrap">${buildLargeTrajectorySvg(calls)}</div>`
        : `<div class="tl-empty">NO TURN-LEVEL CALL DATA</div>`;

      const rowsHtml = calls.map((c, idx) => {
        const flag = String(c.gate_flag || "OK").toUpperCase();
        const flagCls = flag.includes("120") || flag.includes("BREACH") ? "is-danger" : (flag.includes("85") || flag.includes("WARN") ? "is-warn" : "is-live");
        return `
          <tr>
            <td class="num">${formatInt(c.turn ?? idx + 1)}</td>
            <td>${escapeHtml(c.model || "—")}</td>
            <td><span style="color:${familyColor(c.family)};font-weight:700;">${escapeHtml(c.family || "Other")}</span></td>
            <td class="num">${formatInt(c.context_tokens)}</td>
            <td class="num">${formatInt(c.output_tokens)}</td>
            <td class="num">${formatInt(c.cached_tokens)}</td>
            <td>${escapeHtml(c.tool_name || "—")}</td>
            <td><span class="tl-badge ${flagCls}">${escapeHtml(flag)}</span></td>
          </tr>
        `;
      }).join("");

      $("trajBody").innerHTML = `
        <div class="traj-meta-strip">
          <div class="tl-mini-stat"><div class="tl-mini-stat-lbl">TURNS / CALLS</div><div class="tl-mini-stat-val">${formatInt(calls.length)}</div></div>
          <div class="tl-mini-stat"><div class="tl-mini-stat-lbl">PEAK CONTEXT</div><div class="tl-mini-stat-val">${formatCompact(peakCtx)}</div></div>
          <div class="tl-mini-stat"><div class="tl-mini-stat-lbl">OUTPUT TOKENS</div><div class="tl-mini-stat-val">${formatCompact(totalOut)}</div></div>
          <div class="tl-mini-stat"><div class="tl-mini-stat-lbl">TOTAL TOKENS</div><div class="tl-mini-stat-val">${formatCompact(totalTok)}</div></div>
        </div>
        ${chartHtml}
        <div class="tl-table-wrap">
          <table class="tl-table">
            <thead>
              <tr>
                <th class="num">TURN</th>
                <th>MODEL</th>
                <th>FAMILY</th>
                <th class="num">CTX TOKENS</th>
                <th class="num">OUTPUT</th>
                <th class="num">CACHED</th>
                <th>TOOL</th>
                <th>GATE</th>
              </tr>
            </thead>
            <tbody>${rowsHtml || `<tr><td colspan="8"><div class="tl-empty">NO CALLS RECORDED</div></td></tr>`}</tbody>
          </table>
        </div>
      `;
    } catch (err) {
      $("trajBody").innerHTML = `<div class="tl-empty">FAILED TO LOAD TRAJECTORY (${escapeHtml(err.message || "ERROR")})</div>`;
    }
  }

  // ---------------------------------------------------------------------------
  // Section 04: Fleet Nodes
  // ---------------------------------------------------------------------------
  function renderFleetNodes() {
    const grid = $("tlNodesGrid");
    const snippetEl = $("tlPushSnippet");
    if (snippetEl) {
      const host = window.location.host || "<host>:4242";
      snippetEl.textContent = `python3 app/push_client.py --server http://${host}`;
    }
    if (!grid) return;

    const nodes = Array.isArray(state.usage && state.usage.nodes) ? state.usage.nodes : [];
    if (nodes.length === 0) {
      grid.innerHTML = `<div class="tl-empty">NO FLEET NODES CONNECTED</div>`;
      return;
    }

    grid.innerHTML = nodes.map((n) => {
      const statusRaw = String(n.status || "online").toLowerCase();
      const statusCls = statusRaw === "online" ? "is-live" : (statusRaw === "stale" ? "is-warn" : "is-danger");
      return `
        <div class="tl-node-card" data-status="${escapeHtml(statusRaw)}">
          <div class="tl-node-head">
            <span class="tl-node-name">${escapeHtml(n.name || "node")}</span>
            <span class="tl-badge ${statusCls}">${escapeHtml(statusRaw.toUpperCase())}</span>
          </div>
          <div class="tl-node-meta">SRC: ${escapeHtml(n.source || "local")} · SEEN: ${escapeHtml(formatTimestamp(n.last_seen))}</div>
          <div class="tl-node-stats">
            <div class="tl-mini-stat"><div class="tl-mini-stat-lbl">CONVS</div><div class="tl-mini-stat-val">${formatInt(n.conversations ?? n.total_conversations)}</div></div>
            <div class="tl-mini-stat"><div class="tl-mini-stat-lbl">CALLS</div><div class="tl-mini-stat-val">${formatInt(n.calls ?? n.total_calls)}</div></div>
            <div class="tl-mini-stat"><div class="tl-mini-stat-lbl">TOKENS</div><div class="tl-mini-stat-val">${formatCompact(n.tokens ?? n.total_tokens)}</div></div>
          </div>
        </div>
      `;
    }).join("");
  }

  // ---------------------------------------------------------------------------
  // Bay-05 Kinetic Toy Easter Egg Modal
  // ---------------------------------------------------------------------------
  function renderToySelector(toys) {
    const strip = $("toyBayList");
    if (!strip) return;
    if (!Array.isArray(toys) || toys.length === 0) {
      strip.innerHTML = `<span class="tl-meta">DEFAULT BAY</span>`;
      return;
    }
    strip.innerHTML = toys.map((t) => {
      const href = sanitizeHref(t.href);
      const active = href === state.activeToyHref;
      const label = t.slot ? `[${t.slot}] ${t.name || t.id}` : (t.name || t.id || "TOY");
      return `<button type="button" class="tl-btn ${active ? "is-active" : ""}" data-toy-href="${escapeHtml(href)}">${escapeHtml(label)}</button>`;
    }).join("");
  }

  function loadToyHref(href) {
    const frame = $("toyBayFrame");
    const safe = sanitizeHref(href);
    state.activeToyHref = safe;
    if (frame) frame.src = safe;
    if (state.toys && Array.isArray(state.toys.toys)) {
      renderToySelector(state.toys.toys);
    }
  }

  async function fetchToys({ refresh = false } = {}) {
    const badge = $("toyFeedBadge");
    if (badge) {
      badge.textContent = "SYNCING";
      badge.className = "tl-badge is-info";
    }
    try {
      const url = refresh ? "/api/toys?refresh=1" : "/api/toys";
      const data = await fetchJson(url, 6000);
      state.toys = data;
      const src = String((data && data.source) || "local_fallback");
      if (badge) {
        if (src === "merged") {
          badge.textContent = "LIVE FEED";
          badge.className = "tl-badge is-live";
        } else {
          badge.textContent = "BUNDLED";
          badge.className = "tl-badge is-warn";
        }
      }
      const list = Array.isArray(data && data.toys) ? data.toys : [];
      renderToySelector(list);
      const preferred = list.find((t) => sanitizeHref(t.href) === DEFAULT_TOY_HREF) || list[0];
      if (preferred && !state.activeToyHref) {
        loadToyHref(preferred.href);
      } else if (!state.activeToyHref) {
        loadToyHref(DEFAULT_TOY_HREF);
      } else if (refresh && state.activeToyHref) {
        loadToyHref(state.activeToyHref);
      }
    } catch (_) {
      if (badge) {
        badge.textContent = "BUNDLED";
        badge.className = "tl-badge is-warn";
      }
      if (!state.activeToyHref) loadToyHref(DEFAULT_TOY_HREF);
    }
  }

  function openToyBayModal() {
    const dlg = $("toyBayModal");
    if (!dlg) return;
    if (!dlg.open) {
      if (typeof dlg.showModal === "function") dlg.showModal();
      else dlg.setAttribute("open", "open");
    }
    syncHudPause();
    fetchToys({ refresh: false });
  }

  function teardownToyBayFrame() {
    const frame = $("toyBayFrame");
    if (frame) frame.src = "about:blank";
    state.activeToyHref = "";
    syncHudPause();
  }

  function openCreditsModal() {
    const dlg = $("creditsDisclosureModal");
    if (!dlg || dlg.open) return;
    if (typeof dlg.showModal === "function") dlg.showModal();
    else dlg.setAttribute("open", "open");
    syncHudPause();
  }

  function closeDialog(dlg) {
    if (!dlg) return;
    if (typeof dlg.close === "function" && dlg.open) dlg.close();
    else dlg.removeAttribute("open");
    if (dlg.id === "toyBayModal") teardownToyBayFrame();
    else syncHudPause();
  }

  // ---------------------------------------------------------------------------
  // Event Wiring
  // ---------------------------------------------------------------------------
  function bindEvents() {
    $("modeBtnHud")?.addEventListener("click", () => setDeck("hud"));
    $("modeBtnLab")?.addEventListener("click", () => setDeck("lab"));
    $("modeBtnToys")?.addEventListener("click", openToyBayModal);
    $("footerToyBtn")?.addEventListener("click", openToyBayModal);
    $("creditsBtn")?.addEventListener("click", openCreditsModal);

    $("tlRefreshBtn")?.addEventListener("click", () => refreshTokenLabData({ force: true }));
    $("toySyncBtn")?.addEventListener("click", () => fetchToys({ refresh: true }));

    $("toyBayList")?.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-toy-href]");
      if (btn) loadToyHref(btn.dataset.toyHref);
    });

    $("tlCopySnippetBtn")?.addEventListener("click", async () => {
      const btn = $("tlCopySnippetBtn");
      const text = $("tlPushSnippet")?.textContent || "";
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        if (btn) {
          btn.textContent = "COPIED";
          setTimeout(() => { btn.textContent = "COPY CMD"; }, 1400);
        }
      } catch (_) {
        if (btn) {
          btn.textContent = "SELECT & COPY";
          setTimeout(() => { btn.textContent = "COPY CMD"; }, 1600);
        }
      }
    });

    // Ledger Filters
    $("tlSearchInput")?.addEventListener("input", (ev) => {
      state.filters.query = ev.target.value || "";
      renderLedger();
    });
    $("tlHostFilter")?.addEventListener("change", (ev) => {
      state.filters.host = ev.target.value || "ALL";
      renderLedger();
    });
    $("tlGateFilterGroup")?.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-gate]");
      if (!btn) return;
      state.filters.gate = btn.dataset.gate;
      ev.currentTarget.querySelectorAll("[data-gate]").forEach((el) => {
        el.classList.toggle("is-active", el === btn);
      });
      renderLedger();
    });
    $("tlKindFilterGroup")?.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-kind]");
      if (!btn) return;
      state.filters.kind = btn.dataset.kind;
      ev.currentTarget.querySelectorAll("[data-kind]").forEach((el) => {
        el.classList.toggle("is-active", el === btn);
      });
      renderLedger();
    });

    // Ledger Row Click / Keyboard
    const ledgerBody = $("tlLedgerBody");
    if (ledgerBody) {
      ledgerBody.addEventListener("click", (ev) => {
        const row = ev.target.closest("tr[data-conv-id]");
        if (row) openTrajectoryModal(row.dataset.convId);
      });
      ledgerBody.addEventListener("keydown", (ev) => {
        if (ev.key !== "Enter" && ev.key !== " ") return;
        const row = ev.target.closest("tr[data-conv-id]");
        if (row) {
          ev.preventDefault();
          openTrajectoryModal(row.dataset.convId);
        }
      });
    }

    // Dialog close buttons, backdrop clicks, and mandatory Toy cleanup
    document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dlg = $(btn.dataset.closeDialog);
        closeDialog(dlg);
      });
    });

    ["trajectoryModal", "toyBayModal", "creditsDisclosureModal"].forEach((id) => {
      const dlg = $(id);
      if (!dlg) return;
      dlg.addEventListener("click", (ev) => {
        if (ev.target === dlg) closeDialog(dlg);
      });
      if (id === "toyBayModal") {
        dlg.addEventListener("close", teardownToyBayFrame);
        dlg.addEventListener("cancel", teardownToyBayFrame);
      } else {
        dlg.addEventListener("close", syncHudPause);
        dlg.addEventListener("cancel", syncHudPause);
      }
    });

    // Global Deck & Modal Hotkeys (Alt+1 HUD, Alt+2 Lab, Alt+5 Bay-05, Esc closes dialog)
    window.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        const openDlgs = Array.from(document.querySelectorAll("dialog.fui-dialog[open]"));
        if (openDlgs.length) {
          ev.preventDefault();
          closeDialog(openDlgs[openDlgs.length - 1]);
          return;
        }
      }
      if (ev.altKey && !ev.metaKey && !ev.ctrlKey) {
        if (ev.key === "1") {
          ev.preventDefault();
          setDeck("hud");
        } else if (ev.key === "2") {
          ev.preventDefault();
          setDeck("lab");
        } else if (ev.key === "5") {
          ev.preventDefault();
          openToyBayModal();
        }
      }
    });

    window.addEventListener("hashchange", () => {
      if (window.location.hash === "#lab") setDeck("lab", { updateUrl: false });
      else if (!window.location.hash && state.deck === "lab" && !shouldAutoSelectLabByLocation()) {
        setDeck("hud", { updateUrl: false });
      }
    });
  }

  function init() {
    bindEvents();
    const startInLab = shouldAutoSelectLabByLocation();
    setDeck(startInLab ? "lab" : "hud", { updateUrl: false });
    if (!startInLab) {
      detectStandaloneLabMode();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
