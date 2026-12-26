(() => {
  "use strict";

  const MODEL_CATALOG = (window.KESTREL_MODELS && Array.isArray(window.KESTREL_MODELS.families) && window.KESTREL_MODELS.families.length)
    ? window.KESTREL_MODELS
    : null;
  const DEFAULT_FAMILIES = [
    { key: "Carbon", color: "var(--tl-fam-carbon)", fallbackColor: "#f59e0b" },
    { key: "Neon", color: "var(--tl-fam-neon)", fallbackColor: "#b948ff" },
    { key: "Helium", color: "var(--tl-fam-helium)", fallbackColor: "#00b4cc" },
    { key: "Hydrogen", color: "var(--tl-fam-hydrogen)", fallbackColor: "#ffcc00" },
    { key: "Argon", color: "var(--tl-fam-argon)", fallbackColor: "#38bdf8" },
    { key: "Claude", color: "var(--tl-fam-claude)", fallbackColor: "#fb923c" },
    { key: "Flash", color: "var(--tl-fam-flash)", fallbackColor: "#5ee39b" },
    { key: "Local", color: "var(--tl-fam-local)", fallbackColor: "#a3e635" },
    { key: "Openai", color: "var(--tl-fam-openai)", fallbackColor: "#2dd4bf" },
    { key: "Gemini", color: "var(--tl-fam-gemini)", fallbackColor: "#4cc9f0" },
    { key: "Other", color: "var(--tl-fam-other)", fallbackColor: "#a4aebe" }
  ];
  const FAMILIES = MODEL_CATALOG
    ? MODEL_CATALOG.families.map((f) => {
        const raw = String(f.id || "OTHER").toLowerCase();
        const key = raw.charAt(0).toUpperCase() + raw.slice(1);
        const hex = String(f.color || "#a4aebe");
        return { key, color: `var(--tl-fam-${raw}, ${hex})`, fallbackColor: hex, lock: Number(f.lock) || 0 };
      })
    : DEFAULT_FAMILIES;

  const FAMILY_COLOR_MAP = new Map(FAMILIES.map((f) => [f.key.toLowerCase(), f.color]));
  const COBRA_FLAGS = [
    "SALAMI_SLICE",
    "STARVATION_LOOP",
    "SHUTTLE_TAX",
    "THRUST_HOARDING"
  ];
  const GATE_APPROACH = Number((MODEL_CATALOG && MODEL_CATALOG.gates && MODEL_CATALOG.gates.approach) || (65 * 1000));
  const GATE_85K = Number((MODEL_CATALOG && MODEL_CATALOG.gates && MODEL_CATALOG.gates.lock) || (85 * 1000));
  const GATE_120K = Number(
    (MODEL_CATALOG && MODEL_CATALOG.max_lock)
    || (MODEL_CATALOG && Math.max(...MODEL_CATALOG.families.map((f) => Number(f.lock) || 0)))
    || (120 * 1000)
  );
  const DEFAULT_TOY_HREF = "/toys/merkaba-chladni.html";
  const REFRESH_INTERVAL_MS = 15000;
  const COHORT_WINDOW_KEY = "kestrel.cohortWindow";
  const VALID_COHORT_WINDOWS = ["24h", "7d", "30d", "all"];
  const TOY_N = 280;
  const LISSAJOUS_SEGS = 96;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const HEX_GLYPHS = "0123456789ABCDEF";
  const SIX_ANGLES_C = new Float32Array(6);
  const SIX_ANGLES_S = new Float32Array(6);
  for (let i = 0; i < 6; i++) {
    const a = (i * Math.PI) / 3;
    SIX_ANGLES_C[i] = Math.cos(a);
    SIX_ANGLES_S[i] = Math.sin(a);
  }

  function mulberry32(seed) {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function rHash(n) {
    let x = (n | 0) ^ 0x9e3779b9;
    x = Math.imul(x ^ (x >>> 16), 0x85ebca6b);
    x = Math.imul(x ^ (x >>> 13), 0xc2b2ae35);
    return (x ^ (x >>> 16)) >>> 0;
  }

  function scrambleText(targetText, seed, frac) {
    const len = targetText.length;
    if (frac >= 1 || len === 0) return targetText;
    const lockCount = Math.floor(len * frac);
    let out = "";
    for (let i = 0; i < len; i++) {
      const ch = targetText.charAt(i);
      if (i < lockCount || ch === " " || ch === "/" || ch === "." || ch === "%" || ch === "+" || ch === "-") {
        out += ch;
      } else {
        out += HEX_GLYPHS.charAt(rHash(seed + i * 31) & 15);
      }
    }
    return out;
  }

  const reduceMotionQuery = typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : { matches: false };

  const state = {
    deck: "hud",
    deckReady: false,
    flipTimer: null,
    usage: null,
    quota: null,
    toys: null,
    selectedToyHref: DEFAULT_TOY_HREF,
    loadedToyHref: "",
    stageExpanded: false,
    fetchingToys: false,
    demoActive: false,
    quickConnectOpen: false,
    quickConnectManual: false,
    hasLiveData: false,
    quickConnectRendered: false,
    cohortWindow: loadCohortWindow(),
    applyingUpdate: false,
    updateInfo: null,
    filters: {
      query: "",
      gate: "ALL",
      kind: "ALL",
      host: "ALL"
    },
    loadingUsage: false,
    loadingQuota: false,
    usageReqSeq: 0,
    lastRefreshTs: 0,
    refreshTimer: null,
    healthChecked: false,
    rubricSnapshot: {
      mode: "CRUISE",
      deltaG: 0,
      score: 0,
      quotaUsedPct: 0,
      neonRatio: 0,
      heliumRatio: 0,
      depth2Ratio: 0,
      s1Pct: 0,
      tTask: 0,
      leanPct: 0,
      breachTotal: 0,
      breach24h: 0
    },
    hostOccluded: false,
    hostFocused: typeof document.hasFocus === "function" ? document.hasFocus() : true,
    toyVisible: true
  };

  // Kinetic telemetry & dial targets (exp-lerp + 160ms hex-scramble lock)
  const kineticTargets = new Map();
  const quotaTargets = [];
  let scrambleActiveUntil = 0;
  let scrambleSeed = 1337;
  let lastCounterTick = 0;
  let kineticRafId = 0;
  let kineticLastTs = 0;
  let kineticPhase = 0;
  let lastIdleDrawTs = 0;
  let dialEls = null;
  let pulsePtsBuf = new Array(13);

  // Cached theme colors for Canvas2D (updated on init + body MutationObserver)
  const palette = {
    accent: "#f59e0b",
    info: "#00b4cc",
    ok: "#5ee39b",
    warn: "#ffcc00",
    danger: "#ff3300",
    sub: "#b948ff",
    voidRgb: "5, 5, 8",
    lineSoft: "rgba(245, 158, 11, 0.18)",
    textDim: "#7d8496",
    fam: new Array(9).fill("#00b4cc")
  };

  // Pre-allocated resonance sandbox state (zero per-frame allocations)
  const toy = {
    mode: "swarm",
    polarity: 1, // 1 = attract, -1 = repel
    drive: 1.0,
    harmonic: 5,
    w: 1,
    h: 1,
    dpr: 1,
    px: new Float32Array(TOY_N),
    py: new Float32Array(TOY_N),
    vx: new Float32Array(TOY_N),
    vy: new Float32Array(TOY_N),
    famIdx: new Uint8Array(TOY_N),
    famWeights: new Float32Array(9),
    weightedSource: "BALANCED",
    ptrActive: false,
    ptrDown: false,
    ptrX: 0.5,
    ptrY: 0.5,
    impulseAmp: 0,
    shockR: 0,
    shockX: 0.5,
    shockY: 0.5,
    shockAlpha: 0,
    lockedCount: 0,
    lastTelemetryUpdate: 0,
    seeded: false
  };

  // Pre-allocated Lissajous buffer
  const liss = {
    w: 96,
    h: 58,
    dpr: 1,
    xs: new Float32Array(LISSAJOUS_SEGS + 1),
    ys: new Float32Array(LISSAJOUS_SEGS + 1),
    ctx: null,
    canvas: null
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
    return FAMILY_COLOR_MAP.get(String(name || "other").toLowerCase()) || "var(--tl-fam-other)";
  }

  function setReadout(el, text, isZero) {
    if (!el) return;
    el.textContent = text;
    el.dataset.zero = isZero ? "1" : "0";
  }

  function sanitizeHref(href) {
    const raw = String(href || "").trim();
    if (!raw) return DEFAULT_TOY_HREF;
    if (raw.startsWith("//")) return "#";
    const lower = raw.toLowerCase();
    if (lower.startsWith("javascript:") || lower.startsWith("data:") || lower.startsWith("vbscript:")) {
      return "#";
    }
    if (raw.startsWith("/")) return raw;
    if (raw.startsWith("./")) return raw;
    try {
      const parsed = new URL(raw, window.location.origin);
      if (parsed.protocol === "https:" || parsed.protocol === "http:") return parsed.href;
    } catch (_) {}
    return "#";
  }

  function safeToyHref(href) {
    const cleaned = sanitizeHref(href);
    return cleaned === "#" ? DEFAULT_TOY_HREF : cleaned;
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
    for (const id of ["trajectoryModal", "creditsDisclosureModal"]) {
      const dlg = $(id);
      if (dlg && dlg.open) return true;
    }
    return false;
  }

  function syncHudPause(opts = {}) {
    const modalOpen = isAnyBlockingModalOpen();
    document.body.classList.toggle("has-modal-open", modalOpen);
    // Keep #machineCanvas alive behind Token Lab transparent glass panels; pause only on blocking modal.
    window.__KESTREL_HUD_PAUSED = modalOpen;
    if (!modalOpen) {
      if (typeof window.__kestrelHudWake === "function") {
        window.__kestrelHudWake();
      }
      if (
        !opts.skipResize &&
        state.deck === "hud" &&
        !document.body.classList.contains("is-deck-flipping") &&
        typeof window.__kestrelHudResize === "function"
      ) {
        requestAnimationFrame(() => {
          if (!document.body.classList.contains("is-deck-flipping")) {
            window.__kestrelHudResize();
          }
        });
      }
    }
    syncKineticLoop();
  }

  function updateUrlForDeck(deck) {
    try {
      const url = new URL(window.location.href);
      url.hash = deck === "lab" ? "lab" : "hud";
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    } catch (_) {}
  }

  function clearFlipState() {
    if (state.flipTimer) {
      clearTimeout(state.flipTimer);
      state.flipTimer = null;
    }
    document.body.classList.remove("is-deck-flipping");
    delete document.body.dataset.flipDir;
  }

  function setDeck(nextDeck, opts = {}) {
    const prevDeck = state.deck;
    const target = nextDeck === "lab" ? "lab" : "hud";
    const shouldAnimate =
      state.deckReady &&
      prevDeck !== target &&
      opts.animate !== false &&
      !reduceMotionQuery.matches;

    if (shouldAnimate) {
      const wasFlipping = document.body.classList.contains("is-deck-flipping");
      clearFlipState();
      if (wasFlipping) void document.body.offsetWidth;
      state.deck = target;
      document.body.dataset.deck = target;
      document.body.dataset.flipDir = target === "lab" ? "to-lab" : "to-hud";
      document.body.classList.add("is-deck-flipping");
      state.flipTimer = setTimeout(() => {
        clearFlipState();
        if (state.deck === "hud" && typeof window.__kestrelHudResize === "function") {
          window.__kestrelHudResize();
        } else if (state.deck === "lab") {
          resizeToyAndScope();
        }
      }, 300);
    } else {
      clearFlipState();
      state.deck = target;
      document.body.dataset.deck = target;
    }

    const flipBtn = $("deckFlipBtn");
    const flipLabel = $("deckFlipLabel");
    const liveDeck = $("liveHudDeck");
    const labDeck = $("tokenLabDeck");

    if (flipBtn) {
      const toLab = target === "hud";
      flipBtn.dataset.targetDeck = toLab ? "lab" : "hud";
      flipBtn.setAttribute("aria-pressed", String(!toLab));
      flipBtn.setAttribute(
        "aria-label",
        toLab ? "Flip deck to Token Lab (Alt+F)" : "Flip deck to Live HUD (Alt+F)"
      );
      if (flipLabel) {
        flipLabel.textContent = toLab ? "[FLIP // TOKEN LAB" : "[FLIP // LIVE HUD";
      }
    }
    if (liveDeck) liveDeck.setAttribute("aria-hidden", String(target !== "hud"));
    if (labDeck) labDeck.setAttribute("aria-hidden", String(target !== "lab"));

    if (opts.updateUrl !== false) updateUrlForDeck(target);
    syncHudPause({ skipResize: target === "hud" });

    if (
      target === "hud" &&
      !isAnyBlockingModalOpen() &&
      typeof window.__kestrelHudResize === "function"
    ) {
      window.__kestrelHudResize();
    }

    if (target === "hud" && document.body.dataset.view === "glance") {
      delete document.body.dataset.view;
    }

    syncInlineMerkabaFrame();

    if (target === "lab") {
      resizeToyAndScope();
      renderStaticInstrumentsOnce();
      refreshTokenLabData({ force: !state.usage });
      startRefreshTimer();
      syncKineticLoop();
    } else {
      stopRefreshTimer();
      stopKineticLoop();
    }
    if (typeof syncGlancePolling === "function") syncGlancePolling(false);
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
    if (hash === "#hud" || view === "hud") return false;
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
  // Christmas Demo Preview State + First-Flight Quick Connect
  // ---------------------------------------------------------------------------
  const DEMO_DISMISSED_KEY = "kestrel_demo_dismissed";
  const DEMO_HOST = "kestrel-m5-demo";

  const QUICK_CONNECT_TOOLS = [
    {
      id: "claude_code",
      tool: "CLAUDE CODE",
      path: "~/.claude/projects/*.jsonl ($CLAUDE_CONFIG_DIR)",
      cmd: "KESTREL_ADAPTERS=claude_code python3 app/kestrel.py adapters doctor"
    },
    {
      id: "codex",
      tool: "CODEX CLI",
      path: "$CODEX_HOME/sessions/rollout-*.jsonl",
      cmd: "KESTREL_ADAPTERS=codex python3 app/kestrel.py adapters doctor"
    },
    {
      id: "gemini_cli",
      tool: "GEMINI CLI",
      path: "~/.gemini/tmp/*/chats/session-*.json",
      cmd: "KESTREL_ADAPTERS=gemini_cli python3 app/kestrel.py adapters doctor"
    },
    {
      id: "antigravity",
      tool: "ANTIGRAVITY",
      path: "~/.gemini/antigravity ($KESTREL_GEMINI_DIR)",
      cmd: "./stack/install.sh --antigravity && python3 app/kestrel.py launch"
    }
  ];
  const QUICK_CONNECT_PROXY_CMD = "python3 app/kestrel.py proxy --listen 127.0.0.1:4243 --upstream https://api.openai.com";

  function loadCohortWindow() {
    try {
      const saved = window.localStorage && window.localStorage.getItem(COHORT_WINDOW_KEY);
      if (saved && VALID_COHORT_WINDOWS.includes(saved)) return saved;
    } catch (_) {}
    return "7d";
  }

  function saveCohortWindow(win) {
    if (!VALID_COHORT_WINDOWS.includes(win)) return;
    try {
      if (window.localStorage) window.localStorage.setItem(COHORT_WINDOW_KEY, win);
    } catch (_) {}
  }

  function formatCohortBadgeText(win, totalConvs, allTimeConvs) {
    const key = VALID_COHORT_WINDOWS.includes(win) ? win : "7d";
    const labels = {
      "24h": "24H COHORT",
      "7d": "7D COHORT",
      "30d": "30D COHORT",
      "all": "ALL-TIME"
    };
    const base = labels[key] || "7D COHORT";
    const allN = Number(allTimeConvs);
    const totalN = Number(totalConvs);
    if (Number.isFinite(allN) && allN > 0 && Number.isFinite(totalN) && allN !== totalN && key !== "all") {
      return `${base} · ${formatInt(totalN)}/${formatInt(allN)} ALL-TIME`;
    }
    return base;
  }

  function syncCohortWindowUI() {
    const activeWin = VALID_COHORT_WINDOWS.includes(state.cohortWindow) ? state.cohortWindow : "7d";
    const bar = $("tlCohortWindowBar");
    if (bar) {
      const btns = bar.querySelectorAll(".tl-win-btn[data-window]");
      btns.forEach((btn) => {
        const isActive = btn.dataset.window === activeWin;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-pressed", isActive ? "true" : "false");
      });
    }
    const badge = $("tlCohortBadge");
    if (badge) {
      const u = state.usage || {};
      const shownWin = u.window && VALID_COHORT_WINDOWS.includes(u.window) ? u.window : activeWin;
      badge.textContent = formatCohortBadgeText(shownWin, u.total_conversations, u.all_time_conversations);
    }
  }

  function isSafeHttpsUrl(url) {
    if (typeof url !== "string") return false;
    try {
      const parsed = new URL(url.trim());
      return parsed.protocol === "https:";
    } catch (_) {
      return false;
    }
  }

  const UPDATE_APPLY_TIMEOUT_MS = 45000;

  function setUpdateBadgeTooltips(badge, verEl, statusEl, verDetail, statusDetail) {
    const cleanVer = String(verDetail || "").trim();
    const cleanStatus = String(statusDetail || "").trim();
    const full = cleanVer && cleanStatus && cleanVer !== cleanStatus
      ? `${cleanVer} — ${cleanStatus}`
      : (cleanStatus || cleanVer || "Project Kestrel update status");
    if (verEl && cleanVer) verEl.title = cleanVer;
    if (statusEl && cleanStatus) statusEl.title = cleanStatus;
    if (badge) {
      badge.title = full;
      badge.setAttribute("aria-label", full);
    }
  }

  function applyUpdateBadgeState(kind, opts = {}) {
    const badge = $("hudUpdateBadge");
    const verEl = $("hudUpdateVer");
    const statusEl = $("hudUpdateStatus");
    const verLabel = verEl ? (verEl.textContent || "UPD") : "UPD";
    const latestTag = opts.version
      ? "v" + String(opts.version).replace(/^v/i, "")
      : (state.updateInfo && state.updateInfo.latest_version
          ? "v" + String(state.updateInfo.latest_version).replace(/^v/i, "")
          : "");
    const verDetail = opts.verDetail || (latestTag ? `Update ${latestTag} available` : verLabel);

    const MAP = {
      idle: { hidden: true, label: "IDLE", tone: "", detail: "Update check idle" },
      checking: { hidden: true, label: "CHECKING", tone: "info", detail: "Checking for Project Kestrel updates…" },
      up_to_date: {
        hidden: true,
        label: "CURRENT",
        tone: "ok",
        detail: latestTag ? `Project Kestrel is current (${latestTag})` : "Project Kestrel is up to date"
      },
      update_available: {
        hidden: false,
        hideStatus: true,
        label: "UPDATE",
        tone: "info",
        detail: latestTag ? `Project Kestrel ${latestTag} available` : "Project Kestrel update available"
      },
      applying: {
        hidden: false,
        label: "VERIFY SHA256",
        tone: "info",
        detail: "Downloading release and verifying SHA-256 checksum…"
      },
      verifying: {
        hidden: false,
        label: "VERIFY SHA256",
        tone: "info",
        detail: "Verifying release SHA-256 checksum before install…"
      },
      updated: {
        hidden: false,
        label: "RELOAD READY",
        tone: "ok",
        detail: latestTag
          ? `Update ${latestTag} verified and installed — reload window to activate`
          : "Update verified and installed — reload window to activate"
      },
      blocked_dirty_git: {
        hidden: false,
        label: "GIT DIRTY",
        tone: "warn",
        detail: opts.detail || "Auto-update blocked: working tree has uncommitted git changes"
      },
      error: {
        hidden: false,
        label: opts.label || "UPD ERR",
        tone: opts.tone || "danger",
        detail: opts.detail || "Update failed"
      }
    };

    const spec = MAP[kind] || MAP.error;
    const statusText = opts.label || spec.label;
    const statusDetail = opts.detail || spec.detail;
    const tone = opts.tone || spec.tone;

    if (badge) badge.hidden = Boolean(spec.hidden);
    if (verEl && opts.verText) verEl.textContent = opts.verText;
    if (statusEl) {
      if (spec.hideStatus) {
        statusEl.hidden = true;
        statusEl.textContent = "";
        delete statusEl.dataset.tone;
      } else {
        statusEl.hidden = Boolean(spec.hidden);
        statusEl.textContent = statusText;
        if (tone) statusEl.dataset.tone = tone;
        else delete statusEl.dataset.tone;
      }
    }
    setUpdateBadgeTooltips(badge, verEl, statusEl, verDetail, statusDetail);
  }

  async function checkForAppUpdate() {
    if (typeof window === "undefined" || window.location.protocol === "file:") return;
    const badge = $("hudUpdateBadge");
    const verEl = $("hudUpdateVer");
    const applyBtn = $("hudUpdateApplyBtn");
    const relLink = $("hudUpdateReleaseLink");
    if (!badge) return;

    applyUpdateBadgeState("checking");

    let data = null;
    try {
      data = await fetchJson("/api/update", 5000);
    } catch (_) {
      applyUpdateBadgeState("idle");
      return;
    }

    if (!data || data.disabled === true || data.update_available !== true) {
      applyUpdateBadgeState("up_to_date", { version: data && (data.current_version || data.latest_version) });
      return;
    }

    state.updateInfo = data;
    const latestTag = data.latest_version
      ? "v" + String(data.latest_version).replace(/^v/i, "")
      : "";
    const verText = latestTag ? "UPD " + latestTag : "UPD";
    const verDetail = latestTag
      ? `Project Kestrel ${latestTag} available (auto-apply ${data.can_auto_apply === true ? "ready" : "via release page"})`
      : "Project Kestrel update available";
    applyUpdateBadgeState("update_available", {
      version: data.latest_version,
      verText,
      verDetail,
      detail: verDetail
    });
    if (verEl) verEl.textContent = verText;

    if (data.can_auto_apply === true) {
      if (applyBtn) {
        applyBtn.hidden = false;
        applyBtn.disabled = false;
        applyBtn.textContent = "APPLY";
        applyBtn.title = latestTag ? `Download, verify SHA-256, and apply ${latestTag}` : "Download, verify SHA-256, and apply update";
        delete applyBtn.dataset.reload;
      }
      if (relLink) relLink.hidden = true;
    } else {
      if (applyBtn) applyBtn.hidden = true;
      if (relLink) {
        if (isSafeHttpsUrl(data.release_url)) {
          relLink.href = data.release_url.trim();
          relLink.target = "_blank";
          relLink.rel = "noopener noreferrer";
          relLink.title = latestTag ? `Open release notes for ${latestTag}` : "Open GitHub release page";
          relLink.hidden = false;
        } else {
          relLink.hidden = true;
        }
      }
    }
  }

  async function applyAppUpdate() {
    const applyBtn = $("hudUpdateApplyBtn");
    const relLink = $("hudUpdateReleaseLink");
    if (!applyBtn) return;

    if (applyBtn.dataset.reload === "1") {
      window.location.reload();
      return;
    }
    if (state.applyingUpdate) return;

    state.applyingUpdate = true;
    applyBtn.disabled = true;
    applyUpdateBadgeState("verifying");

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timeoutId = controller
      ? setTimeout(() => controller.abort(), UPDATE_APPLY_TIMEOUT_MS)
      : null;

    try {
      const fetchOpts = {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "apply" })
      };
      if (controller) fetchOpts.signal = controller.signal;
      const res = await fetch("/api/update", fetchOpts);
      const payload = await res.json().catch(() => ({}));
      const rawMsg = String(payload.message || payload.error || "").trim();
      const errCode = String(payload.error || "").toLowerCase();
      if (res.ok) {
        applyUpdateBadgeState("updated");
        applyBtn.textContent = "RELOAD";
        applyBtn.dataset.reload = "1";
        applyBtn.title = "Reload Kestrel to activate the verified update";
        applyBtn.disabled = false;
      } else if (res.status === 409 && (errCode === "busy" || errCode === "update_in_progress" || (errCode !== "blocked_dirty_git" && /busy|in[_\s]progress/i.test(rawMsg)))) {
        applyUpdateBadgeState("error", {
          label: "UPD BUSY",
          tone: "warn",
          detail: rawMsg || "Another update operation is already in progress (HTTP 409)"
        });
        applyBtn.hidden = false;
        applyBtn.disabled = false;
      } else if (res.status === 409 || errCode === "blocked_dirty_git") {
        applyUpdateBadgeState("blocked_dirty_git", {
          detail: rawMsg || "Auto-update blocked: working tree has uncommitted git changes"
        });
        applyBtn.hidden = true;
        applyBtn.disabled = false;
        if (relLink && state.updateInfo && isSafeHttpsUrl(state.updateInfo.release_url)) {
          relLink.href = state.updateInfo.release_url.trim();
          relLink.target = "_blank";
          relLink.rel = "noopener noreferrer";
          relLink.hidden = false;
        }
      } else if (res.status === 403) {
        applyUpdateBadgeState("error", {
          label: "LOCALHOST ONLY",
          tone: "danger",
          detail: rawMsg || "Update apply is restricted to localhost requests (HTTP 403)"
        });
        applyBtn.disabled = false;
      } else if (res.status === 422) {
        applyUpdateBadgeState("error", {
          label: "UPD INVALID",
          tone: "danger",
          detail: rawMsg || "Update manifest or SHA-256 verification failed (HTTP 422)"
        });
        applyBtn.disabled = false;
      } else if (res.status === 502) {
        applyUpdateBadgeState("error", {
          label: "UPD ERR 502",
          tone: "danger",
          detail: rawMsg || "Upstream release download or verification failed (HTTP 502)"
        });
        applyBtn.disabled = false;
      } else {
        applyUpdateBadgeState("error", {
          label: "UPD ERR",
          tone: "danger",
          detail: rawMsg || `Update failed with HTTP ${res.status}`
        });
        applyBtn.disabled = false;
      }
    } catch (err) {
      const isAbort = Boolean(err && (err.name === "AbortError" || /abort/i.test(String(err.message || ""))));
      if (isAbort) {
        applyUpdateBadgeState("error", {
          label: "UPD TIMEOUT",
          tone: "danger",
          detail: `Update request timed out after ${Math.round(UPDATE_APPLY_TIMEOUT_MS / 1000)}s — retry or open release page`
        });
      } else {
        const msg = err && err.message ? String(err.message) : "Network error while applying update";
        applyUpdateBadgeState("error", {
          label: "UPD ERR",
          tone: "danger",
          detail: `Update failed: ${msg}`
        });
      }
      applyBtn.disabled = false;
    } finally {
      if (timeoutId !== null) clearTimeout(timeoutId);
      state.applyingUpdate = false;
    }
  }

  function isDemoDismissed() {
    try {
      return window.localStorage && window.localStorage.getItem(DEMO_DISMISSED_KEY) === "1";
    } catch (_) {
      return false;
    }
  }

  function setDemoDismissed(flag) {
    try {
      if (!window.localStorage) return;
      if (flag) window.localStorage.setItem(DEMO_DISMISSED_KEY, "1");
      else window.localStorage.removeItem(DEMO_DISMISSED_KEY);
    } catch (_) {}
  }

  function isLiveUsageEmpty(usage) {
    if (!usage || typeof usage !== "object") return true;
    const convs = Array.isArray(usage.conversations) ? usage.conversations.length : 0;
    return (
      safeNum(usage.total_conversations) === 0 &&
      safeNum(usage.total_calls) === 0 &&
      convs === 0
    );
  }

  function buildDemoUsagePayload() {
    const nowIso = new Date().toISOString();
    const convs = [
      {
        id: "demo-carbon-01",
        title: "Carbon Command // v1.0 Release Flight Plan",
        family: "Carbon",
        model: "Gemini Carbon (High)",
        calls: 9,
        total_tokens: 92400,
        peak_context: 58400,
        avg_context: 44200,
        is_subagent: false,
        host: DEMO_HOST,
        spark: [18200, 26400, 34900, 41200, 48600, 53100, 58400],
        sparkline: [18200, 26400, 34900, 41200, 48600, 53100, 58400]
      },
      {
        id: "demo-neon-s1",
        title: "Shard 1 // Adapter & Proxy Verification",
        family: "Neon",
        model: "Gemini Neon (High)",
        calls: 7,
        total_tokens: 58900,
        peak_context: 61200,
        avg_context: 41800,
        is_subagent: true,
        host: DEMO_HOST,
        spark: [14100, 24800, 36200, 47900, 55400, 61200],
        sparkline: [14100, 24800, 36200, 47900, 55400, 61200]
      },
      {
        id: "demo-neon-s2",
        title: "Shard 2 // Helios HUD & Audio Polish",
        family: "Neon",
        model: "Gemini Neon (High)",
        calls: 6,
        total_tokens: 54200,
        peak_context: 56800,
        avg_context: 39400,
        is_subagent: true,
        host: DEMO_HOST,
        spark: [12600, 21900, 33400, 44100, 51200, 56800],
        sparkline: [12600, 21900, 33400, 44100, 51200, 56800]
      },
      {
        id: "demo-neon-s3",
        title: "Shard 3 // Release Packaging & Docs",
        family: "Neon",
        model: "Gemini Neon (High)",
        calls: 6,
        total_tokens: 51700,
        peak_context: 52900,
        avg_context: 37200,
        is_subagent: true,
        host: DEMO_HOST,
        spark: [11800, 20400, 31500, 42000, 48700, 52900],
        sparkline: [11800, 20400, 31500, 42000, 48700, 52900]
      },
      {
        id: "demo-helium-b1",
        title: "Helium Leaf // Token Lab Quick-Connect",
        family: "Helium",
        model: "Gemini Helium (High)",
        calls: 6,
        total_tokens: 41800,
        peak_context: 43800,
        avg_context: 29400,
        is_subagent: true,
        host: DEMO_HOST,
        spark: [9400, 17200, 26800, 35100, 43800],
        sparkline: [9400, 17200, 26800, 35100, 43800]
      },
      {
        id: "demo-helium-v1",
        title: "Helium Gate // Pytest & DOM Smoke Audit",
        family: "Helium",
        model: "Gemini Helium (High)",
        calls: 4,
        total_tokens: 26400,
        peak_context: 31200,
        avg_context: 21600,
        is_subagent: true,
        host: DEMO_HOST,
        spark: [8200, 15900, 24600, 31200],
        sparkline: [8200, 15900, 24600, 31200]
      }
    ];
    return {
      host_name: DEMO_HOST,
      generated: nowIso,
      simulated_preview: true,
      window: state.cohortWindow,
      all_time_conversations: 6,
      total_conversations: 6,
      total_calls: 42,
      total_tokens: 348600,
      rubric_v2: {
        score: 94,
        grade: "A",
        s1_rate_pct: 92.0,
        median_t_task: 51400,
        lean_call_rate_pct: 95.2,
        lock_breaches_24h: 0,
        lock_breaches_total: 0,
        glide_path: {
          mode: "AFTERBURNER",
          delta_g: -0.24,
          quota_used_pct: 32.0,
          target_burn_pct: 56.0,
          hours_to_reset: 10.6
        },
        tier_compliance: {
          neon_shard_flights: 3,
          helium_leaf_flights: 2,
          depth2_compliant_pct: 100.0,
          subagent_over_110k: 0
        },
        anti_cobra_flags: {
          SALAMI_SLICE: false,
          STARVATION_LOOP: false,
          SHUTTLE_TAX: false,
          THRUST_HOARDING: false
        }
      },
      family_totals: {
        Carbon: { calls: 9, tokens: 92400, avg_context: 44200, peak_context: 58400 },
        Neon: { calls: 19, tokens: 164800, avg_context: 41800, peak_context: 61200 },
        Helium: { calls: 10, tokens: 68200, avg_context: 29400, peak_context: 43800 },
        Claude: { calls: 4, tokens: 23200, avg_context: 24500, peak_context: 36100 }
      },
      conversations: convs,
      nodes: [
        {
          name: DEMO_HOST,
          status: "online",
          source: "simulated-preview",
          last_seen: nowIso,
          conversations: 6,
          calls: 42,
          tokens: 348600
        }
      ]
    };
  }

  function buildDemoQuotaPayload() {
    const resetAt = new Date(Date.now() + 18.5 * 3600 * 1000).toISOString();
    return {
      plan: "DEMO // AFTERBURNER",
      pools: [
        { id: "GEMINI_PRO", name: "GEMINI_PRO", remaining_pct: 71.4, reset_at: resetAt },
        { id: "CLAUDE_SONNET", name: "CLAUDE_SONNET", remaining_pct: 64.8, reset_at: resetAt },
        { id: "CODEX_POOL", name: "CODEX_POOL", remaining_pct: 82.0, reset_at: resetAt },
        { id: "HELIUM_FAST", name: "HELIUM_FAST", remaining_pct: 91.5, reset_at: resetAt }
      ]
    };
  }

  function buildDemoGlancePayload() {
    const lock = GATE_120K;
    const ctx = 58400;
    return {
      main: {
        cid: "demo-carbon-01",
        title: "Carbon Command // v1.0 Release Flight Plan",
        family: "Carbon",
        gate: "ok",
        ctx,
        lock,
        pct: lock > 0 ? Math.round((ctx / lock) * 1000) / 10 : 0,
        window: 200000
      },
      subagents: { active: 5 },
      alerts: { sent: 0, failed: 0 }
    };
  }

  const DEMO_TRAJECTORIES = {
    "demo-carbon-01": {
      id: "demo-carbon-01",
      title: "Carbon Command // v1.0 Release Flight Plan",
      peak_context: 58400,
      total_tokens: 92400,
      calls: [
        { turn: 1, model: "Gemini Carbon (High)", family: "Carbon", context_tokens: 18200, output_tokens: 940, cached_tokens: 11200, total_tokens: 19140, tool_name: "read_file", gate_flag: "OK" },
        { turn: 2, model: "Gemini Carbon (High)", family: "Carbon", context_tokens: 26400, output_tokens: 1280, cached_tokens: 17900, total_tokens: 27680, tool_name: "run_command", gate_flag: "OK" },
        { turn: 3, model: "Gemini Carbon (High)", family: "Carbon", context_tokens: 34900, output_tokens: 1410, cached_tokens: 25400, total_tokens: 36310, tool_name: "invoke_subagent", gate_flag: "OK" },
        { turn: 4, model: "Gemini Carbon (High)", family: "Carbon", context_tokens: 41200, output_tokens: 820, cached_tokens: 33200, total_tokens: 42020, tool_name: "invoke_subagent", gate_flag: "OK" },
        { turn: 5, model: "Gemini Carbon (High)", family: "Carbon", context_tokens: 48600, output_tokens: 960, cached_tokens: 39800, total_tokens: 49560, tool_name: "send_message", gate_flag: "OK" },
        { turn: 6, model: "Gemini Carbon (High)", family: "Carbon", context_tokens: 53100, output_tokens: 1120, cached_tokens: 46100, total_tokens: 54220, tool_name: "run_command", gate_flag: "OK" },
        { turn: 7, model: "Gemini Carbon (High)", family: "Carbon", context_tokens: 58400, output_tokens: 1350, cached_tokens: 51200, total_tokens: 59750, tool_name: "send_message", gate_flag: "OK" }
      ]
    },
    "demo-neon-s1": {
      id: "demo-neon-s1",
      title: "Shard 1 // Adapter & Proxy Verification",
      peak_context: 61200,
      total_tokens: 58900,
      calls: [
        { turn: 1, model: "Gemini Neon (High)", family: "Neon", context_tokens: 14100, output_tokens: 680, cached_tokens: 9400, total_tokens: 14780, tool_name: "run_command", gate_flag: "OK" },
        { turn: 2, model: "Gemini Neon (High)", family: "Neon", context_tokens: 24800, output_tokens: 920, cached_tokens: 13500, total_tokens: 25720, tool_name: "read_file", gate_flag: "OK" },
        { turn: 3, model: "Gemini Neon (High)", family: "Neon", context_tokens: 36200, output_tokens: 1140, cached_tokens: 22900, total_tokens: 37340, tool_name: "edit_file", gate_flag: "OK" },
        { turn: 4, model: "Gemini Neon (High)", family: "Neon", context_tokens: 47900, output_tokens: 1080, cached_tokens: 33400, total_tokens: 48980, tool_name: "run_command", gate_flag: "OK" },
        { turn: 5, model: "Gemini Neon (High)", family: "Neon", context_tokens: 55400, output_tokens: 760, cached_tokens: 44100, total_tokens: 56160, tool_name: "run_command", gate_flag: "OK" },
        { turn: 6, model: "Gemini Neon (High)", family: "Neon", context_tokens: 61200, output_tokens: 890, cached_tokens: 52300, total_tokens: 62090, tool_name: "send_message", gate_flag: "OK" }
      ]
    },
    "demo-neon-s2": {
      id: "demo-neon-s2",
      title: "Shard 2 // Helios HUD & Audio Polish",
      peak_context: 56800,
      total_tokens: 54200,
      calls: [
        { turn: 1, model: "Gemini Neon (High)", family: "Neon", context_tokens: 12600, output_tokens: 640, cached_tokens: 8200, total_tokens: 13240, tool_name: "read_file", gate_flag: "OK" },
        { turn: 2, model: "Gemini Neon (High)", family: "Neon", context_tokens: 21900, output_tokens: 890, cached_tokens: 12100, total_tokens: 22790, tool_name: "edit_file", gate_flag: "OK" },
        { turn: 3, model: "Gemini Neon (High)", family: "Neon", context_tokens: 33400, output_tokens: 1020, cached_tokens: 20400, total_tokens: 34420, tool_name: "edit_file", gate_flag: "OK" },
        { turn: 4, model: "Gemini Neon (High)", family: "Neon", context_tokens: 44100, output_tokens: 780, cached_tokens: 31200, total_tokens: 44880, tool_name: "run_command", gate_flag: "OK" },
        { turn: 5, model: "Gemini Neon (High)", family: "Neon", context_tokens: 51200, output_tokens: 910, cached_tokens: 41600, total_tokens: 52110, tool_name: "run_command", gate_flag: "OK" },
        { turn: 6, model: "Gemini Neon (High)", family: "Neon", context_tokens: 56800, output_tokens: 740, cached_tokens: 48900, total_tokens: 57540, tool_name: "send_message", gate_flag: "OK" }
      ]
    },
    "demo-neon-s3": {
      id: "demo-neon-s3",
      title: "Shard 3 // Release Packaging & Docs",
      peak_context: 52900,
      total_tokens: 51700,
      calls: [
        { turn: 1, model: "Gemini Neon (High)", family: "Neon", context_tokens: 11800, output_tokens: 520, cached_tokens: 7600, total_tokens: 12320, tool_name: "read_file", gate_flag: "OK" },
        { turn: 2, model: "Gemini Neon (High)", family: "Neon", context_tokens: 20400, output_tokens: 940, cached_tokens: 11200, total_tokens: 21340, tool_name: "edit_file", gate_flag: "OK" },
        { turn: 3, model: "Gemini Neon (High)", family: "Neon", context_tokens: 31500, output_tokens: 1180, cached_tokens: 19400, total_tokens: 32680, tool_name: "write_file", gate_flag: "OK" },
        { turn: 4, model: "Gemini Neon (High)", family: "Neon", context_tokens: 42000, output_tokens: 680, cached_tokens: 29800, total_tokens: 42680, tool_name: "run_command", gate_flag: "OK" },
        { turn: 5, model: "Gemini Neon (High)", family: "Neon", context_tokens: 48700, output_tokens: 790, cached_tokens: 39100, total_tokens: 49490, tool_name: "run_command", gate_flag: "OK" },
        { turn: 6, model: "Gemini Neon (High)", family: "Neon", context_tokens: 52900, output_tokens: 610, cached_tokens: 45800, total_tokens: 53510, tool_name: "send_message", gate_flag: "OK" }
      ]
    },
    "demo-helium-b1": {
      id: "demo-helium-b1",
      title: "Helium Leaf // Token Lab Quick-Connect",
      peak_context: 43800,
      total_tokens: 41800,
      calls: [
        { turn: 1, model: "Gemini Helium (High)", family: "Helium", context_tokens: 9400, output_tokens: 490, cached_tokens: 6100, total_tokens: 9890, tool_name: "read_file", gate_flag: "OK" },
        { turn: 2, model: "Gemini Helium (High)", family: "Helium", context_tokens: 17200, output_tokens: 860, cached_tokens: 8900, total_tokens: 18060, tool_name: "edit_file", gate_flag: "OK" },
        { turn: 3, model: "Gemini Helium (High)", family: "Helium", context_tokens: 26800, output_tokens: 1040, cached_tokens: 16200, total_tokens: 27840, tool_name: "edit_file", gate_flag: "OK" },
        { turn: 4, model: "Gemini Helium (High)", family: "Helium", context_tokens: 35100, output_tokens: 710, cached_tokens: 25100, total_tokens: 35810, tool_name: "run_command", gate_flag: "OK" },
        { turn: 5, model: "Gemini Helium (High)", family: "Helium", context_tokens: 43800, output_tokens: 620, cached_tokens: 33400, total_tokens: 44420, tool_name: "send_message", gate_flag: "OK" }
      ]
    },
    "demo-helium-v1": {
      id: "demo-helium-v1",
      title: "Helium Gate // Pytest & DOM Smoke Audit",
      peak_context: 31200,
      total_tokens: 26400,
      calls: [
        { turn: 1, model: "Gemini Helium (High)", family: "Helium", context_tokens: 8200, output_tokens: 420, cached_tokens: 5100, total_tokens: 8620, tool_name: "run_command", gate_flag: "OK" },
        { turn: 2, model: "Gemini Helium (High)", family: "Helium", context_tokens: 15900, output_tokens: 640, cached_tokens: 7800, total_tokens: 16540, tool_name: "run_command", gate_flag: "OK" },
        { turn: 3, model: "Gemini Helium (High)", family: "Helium", context_tokens: 24600, output_tokens: 590, cached_tokens: 14900, total_tokens: 25190, tool_name: "run_command", gate_flag: "OK" },
        { turn: 4, model: "Gemini Helium (High)", family: "Helium", context_tokens: 31200, output_tokens: 480, cached_tokens: 22900, total_tokens: 31680, tool_name: "send_message", gate_flag: "OK" }
      ]
    }
  };

  async function copyCommandText(text, btn) {
    const cmd = String(text || "");
    if (!cmd) return false;
    let ok = false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(cmd);
        ok = true;
      }
    } catch (_) {}
    if (!ok) {
      try {
        const ta = document.createElement("textarea");
        ta.value = cmd;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-9999px";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand("copy");
        document.body.removeChild(ta);
      } catch (_) {
        ok = false;
      }
    }
    if (btn) {
      const prev = btn.dataset.origLabel || btn.textContent || "[COPY]";
      btn.dataset.origLabel = prev;
      if (btn._copyTimer) clearTimeout(btn._copyTimer);
      if (ok) {
        btn.textContent = "COPIED";
        btn.dataset.copied = "1";
      } else {
        btn.textContent = "SELECT";
        btn.dataset.copied = "0";
      }
      btn._copyTimer = setTimeout(() => {
        btn.textContent = prev;
        delete btn.dataset.copied;
      }, 1400);
    }
    return ok;
  }

  function renderQuickConnectCard() {
    const grid = $("tlQuickConnectGrid");
    const proxy = $("tlQuickConnectProxy");
    if (grid && !state.quickConnectRendered) {
      grid.innerHTML = QUICK_CONNECT_TOOLS.map((t) => `
        <div class="tl-qc-card" data-qc-tool="${escapeHtml(t.id)}">
          <div class="tl-qc-card-head">
            <span class="tl-qc-tool">${escapeHtml(t.tool)}</span>
          </div>
          <div class="tl-qc-path">${escapeHtml(t.path)}</div>
          <div class="tl-qc-cmd-row">
            <code class="tl-qc-cmd">${escapeHtml(t.cmd)}</code>
            <button type="button" class="tl-btn tl-qc-copy-btn" data-qc-copy="${escapeHtml(t.cmd)}" aria-label="Copy ${escapeHtml(t.tool)} command">[COPY]</button>
          </div>
        </div>
      `).join("");
      state.quickConnectRendered = true;
    }
    if (proxy && !proxy.dataset.rendered) {
      proxy.innerHTML = `
        <div class="tl-qc-proxy-bar">
          <div class="tl-qc-proxy-meta">
            <span class="tl-qc-tool">OPENAI-COMPATIBLE PROXY (OPT-IN)</span>
            <span class="tl-qc-path">Captures /v1/* token usage to .run/proxy_events.jsonl · zero prompt/auth logging</span>
          </div>
          <div class="tl-qc-cmd-row tl-qc-proxy-cmd">
            <code class="tl-qc-cmd">${escapeHtml(QUICK_CONNECT_PROXY_CMD)}</code>
            <button type="button" class="tl-btn tl-qc-copy-btn" data-qc-copy="${escapeHtml(QUICK_CONNECT_PROXY_CMD)}" aria-label="Copy OpenAI-compatible proxy command">[COPY]</button>
          </div>
        </div>
      `;
      proxy.dataset.rendered = "1";
    }
  }

  function syncDemoAndQuickConnectUI() {
    const banner = $("tlDemoBanner");
    if (banner) banner.hidden = !state.demoActive;

    const toggleBtn = $("tlDemoToggleBtn");
    if (toggleBtn) {
      toggleBtn.textContent = state.demoActive ? "[DEMO PREVIEW · EXIT]" : "[LOAD DEMO]";
      toggleBtn.setAttribute("aria-pressed", state.demoActive ? "true" : "false");
      toggleBtn.classList.toggle("is-active", state.demoActive);
    }

    const qcCard = $("tlQuickConnectCard");
    if (qcCard) qcCard.hidden = !state.quickConnectOpen;

    const qcToggleBtn = $("tlQuickConnectToggleBtn");
    if (qcToggleBtn) {
      qcToggleBtn.setAttribute("aria-expanded", state.quickConnectOpen ? "true" : "false");
      qcToggleBtn.classList.toggle("is-active", state.quickConnectOpen);
    }

    const statusBadge = $("tlSyncBadge");
    if (statusBadge && state.demoActive) {
      statusBadge.textContent = "SIMULATED PREVIEW";
      statusBadge.className = "tl-badge is-demo";
    }
  }

  function applyDemoPreview() {
    state.demoActive = true;
    state.usage = buildDemoUsagePayload();
    state.quota = buildDemoQuotaPayload();
    renderOverview();
    renderModelMatrix();
    renderQuotaMeters();
    populateHostFilter();
    renderLedger();
    renderFleetNodes();
    if (!glanceState.lastData || !glanceState.lastData.main || !safeNum(glanceState.lastData.main.ctx)) {
      renderGlancePayload(buildDemoGlancePayload());
    }
    state.lastRefreshTs = Date.now();
    const updated = $("tlLastUpdated");
    if (updated) updated.textContent = "PREVIEW // SIMULATED FLIGHT";
    syncDemoAndQuickConnectUI();
  }

  function clearDemoToCleanState(msg = "AWAITING LIVE TELEMETRY // CONNECT AN AGENT BELOW") {
    state.demoActive = false;
    state.usage = null;
    state.quota = null;
    renderEmptyStates(msg);
    const qBox = $("tlQuotaList");
    if (qBox) qBox.innerHTML = `<div class="tl-empty">NO /API/QUOTA TELEMETRY</div>`;
    const statusBadge = $("tlSyncBadge");
    if (statusBadge) {
      statusBadge.textContent = "STANDBY";
      statusBadge.className = "tl-badge is-info";
    }
    const updated = $("tlLastUpdated");
    if (updated) updated.textContent = "NO LIVE FLIGHTS YET";
    if (!state.quickConnectManual) {
      state.quickConnectOpen = true;
    }
    syncDemoAndQuickConnectUI();
  }

  // ---------------------------------------------------------------------------
  // Data Fetching & Normalization
  // ---------------------------------------------------------------------------
  async function refreshTokenLabData({ force = false } = {}) {
    if (state.loadingUsage && !force) return;
    renderQuickConnectCard();
    const statusBadge = $("tlSyncBadge");
    if (statusBadge && !state.demoActive) {
      statusBadge.textContent = "SYNCING";
      statusBadge.className = "tl-badge is-info";
    }

    const reqSeq = ++state.usageReqSeq;
    const reqWindow = state.cohortWindow;
    state.loadingUsage = true;
    state.loadingQuota = true;

    const [usageRes, quotaRes] = await Promise.allSettled([
      fetchJson("/api/usage?window=" + encodeURIComponent(reqWindow), 8000),
      fetchJson("/api/quota", 6000)
    ]);

    if (reqSeq !== state.usageReqSeq) return;

    state.loadingUsage = false;
    state.loadingQuota = false;

    const usageOk = usageRes.status === "fulfilled" && usageRes.value;
    const quotaOk = quotaRes.status === "fulfilled" && quotaRes.value;
    const hasAllTime = usageOk && safeNum(usageRes.value.all_time_conversations, 0) > 0;
    const liveHasData = usageOk && (!isLiveUsageEmpty(usageRes.value) || hasAllTime);

    if (liveHasData) {
      state.hasLiveData = true;
      // Auto-disengage Demo Mode immediately when real live data arrives.
      state.demoActive = false;
      state.usage = usageRes.value;
      if (!state.quickConnectManual) state.quickConnectOpen = false;
      renderOverview();
      renderModelMatrix();
      populateHostFilter();
      renderLedger();
      renderFleetNodes();

      if (quotaOk) {
        state.quota = quotaRes.value;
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
        if (quotaOk) {
          statusBadge.textContent = "LIVE SYNC";
          statusBadge.className = "tl-badge is-live";
        } else {
          statusBadge.textContent = "PARTIAL";
          statusBadge.className = "tl-badge is-warn";
        }
      }
      syncDemoAndQuickConnectUI();
      return;
    }

    // Cold-start empty live data (or offline with zero prior live data)
    if (!state.hasLiveData) {
      if (!state.quickConnectManual) state.quickConnectOpen = true;
      if (!isDemoDismissed()) {
        applyDemoPreview();
        return;
      }
      state.demoActive = false;
      if (usageOk) {
        state.usage = usageRes.value;
        renderEmptyStates("AWAITING LIVE TELEMETRY // CONNECT AN AGENT BELOW");
      } else {
        renderEmptyStates("AWAITING /API/USAGE TELEMETRY");
      }
      if (quotaOk) {
        state.quota = quotaRes.value;
        renderQuotaMeters();
      } else if (!state.quota) {
        const qBox = $("tlQuotaList");
        if (qBox) qBox.innerHTML = `<div class="tl-empty">NO /API/QUOTA TELEMETRY</div>`;
      }
      state.lastRefreshTs = Date.now();
      const updated = $("tlLastUpdated");
      if (updated) {
        updated.textContent = usageOk
          ? "NO LIVE FLIGHTS YET"
          : `POLL ${formatTimestamp(state.lastRefreshTs)}`;
      }
      if (statusBadge) {
        statusBadge.textContent = usageOk ? "STANDBY" : "OFFLINE";
        statusBadge.className = usageOk ? "tl-badge is-info" : "tl-badge is-danger";
      }
      syncDemoAndQuickConnectUI();
      return;
    }

    // Had prior live data and poll failed transiently: keep prior live state visible.
    if (quotaOk) {
      state.quota = quotaRes.value;
      renderQuotaMeters();
    }
    state.lastRefreshTs = Date.now();
    if (statusBadge) {
      statusBadge.textContent = quotaOk ? "PARTIAL" : "OFFLINE";
      statusBadge.className = quotaOk ? "tl-badge is-warn" : "tl-badge is-danger";
    }
    syncDemoAndQuickConnectUI();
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
    const gp = r.glide_path || r.glide || {};
    const rawDeltaG = safeNum(gp.delta_g ?? r.delta_g, 0);
    const normDeltaG = Math.abs(rawDeltaG) > 1.0 ? rawDeltaG / 100.0 : rawDeltaG;
    const deltaG = Math.max(-1.0, Math.min(1.0, normDeltaG));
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
      mode: String(gp.mode ?? r.glide_mode ?? r.delta_g_mode ?? "CRUISE").toUpperCase(),
      deltaG,
      quotaUsedPct: safeNum(gp.quota_used_pct ?? r.quota_used_pct ?? 0),
      hoursToReset: safeNum(gp.hours_to_reset ?? r.hours_to_reset ?? 0),
      neonFlights: safeNum(tier.neon_shard_flights ?? r.neon_shard_flights ?? 0),
      heliumFlights: safeNum(tier.helium_leaf_flights ?? r.helium_leaf_flights ?? 0),
      depth2Pct: safeNum(tier.depth2_compliant_pct ?? r.depth2_compliant_pct ?? 0),
      subOver110k: safeNum(tier.subagent_over_110k ?? r.subagent_over_110k ?? 0),
      flags
    };
  }

  // ---------------------------------------------------------------------------
  // Kinetic SVG Instrument Initializers & Theme Palette Cache
  // ---------------------------------------------------------------------------
  function readPaletteFromCss() {
    const cs = getComputedStyle(document.body);
    const get = (k, fb) => (cs.getPropertyValue(k) || "").trim() || fb;
    palette.accent = get("--tl-accent", palette.accent);
    palette.info = get("--tl-info", palette.info);
    palette.ok = get("--tl-ok", palette.ok);
    palette.warn = get("--tl-warn", palette.warn);
    palette.danger = get("--tl-danger", palette.danger);
    palette.sub = get("--tl-sub", palette.sub);
    palette.voidRgb = get("--bg-void-rgb", palette.voidRgb);
    palette.lineSoft = get("--line-soft", palette.lineSoft);
    palette.textDim = get("--text-dim", palette.textDim);
    for (let i = 0; i < FAMILIES.length; i++) {
      const k = "--tl-fam-" + FAMILIES[i].key.toLowerCase();
      palette.fam[i] = get(k, FAMILIES[i].fallbackColor || palette.info);
    }
  }

  function svgArcPath(cx, cy, r, startDeg, endDeg) {
    const s = ((startDeg - 90) * Math.PI) / 180;
    const e = ((endDeg - 90) * Math.PI) / 180;
    const x1 = cx + r * Math.cos(s);
    const y1 = cy + r * Math.sin(s);
    const x2 = cx + r * Math.cos(e);
    const y2 = cy + r * Math.sin(e);
    const large = Math.abs(endDeg - startDeg) > 180 ? 1 : 0;
    return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
  }

  function buildMiniDialSvg(id, size, radius, colorVar) {
    const el = $(id);
    if (!el) return null;
    const cx = size / 2;
    const cy = size / 2;
    const r = radius;
    const arcLen = 2 * Math.PI * r * 0.75;
    let ticks = "";
    for (let i = 0; i <= 12; i++) {
      const deg = -135 + (i / 12) * 270;
      const rad = ((deg - 90) * Math.PI) / 180;
      const rIn = i % 3 === 0 ? r - 5 : r - 3;
      const rOut = r - 0.5;
      ticks += `<line x1="${(cx + rIn * Math.cos(rad)).toFixed(2)}" y1="${(cy + rIn * Math.sin(rad)).toFixed(2)}" x2="${(cx + rOut * Math.cos(rad)).toFixed(2)}" y2="${(cy + rOut * Math.sin(rad)).toFixed(2)}" stroke="var(--line-mid)" stroke-width="${i % 3 === 0 ? 1.1 : 0.6}" />`;
    }
    const d = svgArcPath(cx, cy, r, -135, 135);
    el.innerHTML = `
      ${ticks}
      <path d="${d}" fill="none" stroke="var(--line-quiet)" stroke-width="2.2" />
      <path class="tl-dial-arc" d="${d}" fill="none" stroke="${colorVar}" stroke-width="2.2" stroke-dasharray="${arcLen.toFixed(2)}" stroke-dashoffset="${arcLen.toFixed(2)}" />
      <g class="tl-dial-needle" transform="rotate(-135 ${cx} ${cy})">
        <line x1="${cx}" y1="${cy - r + 5.5}" x2="${cx}" y2="${cy - r + 0.5}" stroke="var(--text-main)" stroke-width="1.4" />
      </g>
      <circle cx="${cx}" cy="${cy}" r="1.4" fill="${colorVar}" opacity="0.55" />
    `;
    return {
      arc: el.querySelector(".tl-dial-arc"),
      needle: el.querySelector(".tl-dial-needle"),
      cx,
      cy,
      arcLen,
      current: 0,
      target: 0
    };
  }

  function initStaticDials() {
    if (dialEls) return;
    const rubricEl = $("tlRubricDialSvg");
    let rubric = null;
    if (rubricEl) {
      const cx = 56;
      const cy = 56;
      const r = 45;
      const arcLen = 2 * Math.PI * r * 0.75;
      let ticks = "";
      for (let i = 0; i <= 36; i++) {
        const deg = -135 + (i / 36) * 270;
        const rad = ((deg - 90) * Math.PI) / 180;
        const major = i % 6 === 0;
        const rIn = major ? 49 : 51;
        const rOut = 54;
        ticks += `<line x1="${(cx + rIn * Math.cos(rad)).toFixed(2)}" y1="${(cy + rIn * Math.sin(rad)).toFixed(2)}" x2="${(cx + rOut * Math.cos(rad)).toFixed(2)}" y2="${(cy + rOut * Math.sin(rad)).toFixed(2)}" stroke="${major ? "var(--text-mid)" : "var(--line-mid)"}" stroke-width="${major ? 1.15 : 0.65}" />`;
      }
      const d = svgArcPath(cx, cy, r, -135, 135);
      rubricEl.innerHTML = `
        <g class="tl-rubric-breathe">
          <circle cx="${cx}" cy="${cy}" r="36" fill="none" stroke="currentColor" stroke-opacity="0.24" stroke-width="0.8" stroke-dasharray="6 4 1 4" />
        </g>
        ${ticks}
        <path d="${d}" fill="none" stroke="var(--line-quiet)" stroke-width="3.2" />
        <path class="tl-rubric-arc" d="${d}" fill="none" stroke="currentColor" stroke-width="3.2" stroke-dasharray="${arcLen.toFixed(2)}" stroke-dashoffset="${arcLen.toFixed(2)}" />
        <g class="tl-rubric-needle" transform="rotate(-135 ${cx} ${cy})">
          <line x1="${cx}" y1="${cy - r - 3.5}" x2="${cx}" y2="${cy - r + 4.5}" stroke="var(--text-main)" stroke-width="1.6" />
        </g>
      `;
      rubric = {
        arc: rubricEl.querySelector(".tl-rubric-arc"),
        needle: rubricEl.querySelector(".tl-rubric-needle"),
        cx,
        cy,
        arcLen,
        current: 0,
        target: 0
      };
    }

    const glideEl = $("tlGlideDialSvg");
    let glide = null;
    if (glideEl) {
      const cx = 44;
      const cy = 46;
      const r = 34;
      let ticks = "";
      for (let i = -5; i <= 5; i++) {
        const deg = (i / 5) * 70;
        const rad = ((deg - 90) * Math.PI) / 180;
        const major = i === 0 || Math.abs(i) === 5;
        const rIn = major ? r - 6 : r - 3.5;
        ticks += `<line x1="${(cx + rIn * Math.cos(rad)).toFixed(2)}" y1="${(cy + rIn * Math.sin(rad)).toFixed(2)}" x2="${(cx + r * Math.cos(rad)).toFixed(2)}" y2="${(cy + r * Math.sin(rad)).toFixed(2)}" stroke="${i === 0 ? "var(--text-main)" : "var(--line-mid)"}" stroke-width="${major ? 1.15 : 0.7}" />`;
      }
      const baseArc = svgArcPath(cx, cy, r, -70, 70);
      const cruiseArc = svgArcPath(cx, cy, r - 2.5, -10.5, 10.5);
      glideEl.innerHTML = `
        <path d="${baseArc}" fill="none" stroke="var(--line-quiet)" stroke-width="2" />
        <path d="${cruiseArc}" fill="none" stroke="var(--tl-ok)" stroke-opacity="0.72" stroke-width="3" />
        ${ticks}
        <g class="tl-glide-needle" transform="rotate(0 ${cx} ${cy})">
          <line x1="${cx}" y1="${cy}" x2="${cx}" y2="${cy - r + 3}" stroke="var(--tl-accent)" stroke-width="1.6" />
          <circle cx="${cx}" cy="${cy - r + 3}" r="1.7" fill="var(--text-main)" />
        </g>
        <circle cx="${cx}" cy="${cy}" r="2.2" fill="var(--text-main)" />
      `;
      glide = {
        needle: glideEl.querySelector(".tl-glide-needle"),
        cx,
        cy,
        current: 0,
        target: 0
      };
    }

    const triadEl = $("tlMagiTriadSvg");
    let triad = null;
    if (triadEl) {
      const cx = 46;
      const cy = 50;
      const maxR = 34;
      const angles = [-Math.PI / 2, Math.PI / 6, (5 * Math.PI) / 6];
      const triPts = (rad) => angles.map((a) => `${(cx + rad * Math.cos(a)).toFixed(1)},${(cy + rad * Math.sin(a)).toFixed(1)}`).join(" ");
      let axes = "";
      for (let i = 0; i < 3; i++) {
        axes += `<line x1="${cx}" y1="${cy}" x2="${(cx + maxR * Math.cos(angles[i])).toFixed(1)}" y2="${(cy + maxR * Math.sin(angles[i])).toFixed(1)}" stroke="var(--line-quiet)" stroke-width="0.7" />`;
      }
      triadEl.innerHTML = `
        <polygon points="${triPts(maxR)}" fill="none" stroke="var(--line-mid)" stroke-width="0.8" />
        <polygon points="${triPts(maxR * 0.66)}" fill="none" stroke="var(--line-quiet)" stroke-width="0.6" stroke-dasharray="2 2" />
        <polygon points="${triPts(maxR * 0.33)}" fill="none" stroke="var(--line-quiet)" stroke-width="0.6" />
        ${axes}
        <polygon class="tl-triad-poly" points="${triPts(4)}" fill="var(--tl-info)" fill-opacity="0.22" stroke="var(--tl-info)" stroke-width="1.35" />
        <circle class="tl-triad-p0" cx="${cx}" cy="${cy - 4}" r="2.2" fill="var(--tl-ok)" />
        <circle class="tl-triad-p1" cx="${cx + 3}" cy="${cy + 2}" r="2.2" fill="var(--tl-fam-neon)" />
        <circle class="tl-triad-p2" cx="${cx - 3}" cy="${cy + 2}" r="2.2" fill="var(--tl-fam-helium)" />
        <text x="${cx}" y="11" text-anchor="middle" font-size="6.8" fill="var(--text-dim)" font-family="var(--font-mono)">D2</text>
        <text x="84" y="75" text-anchor="end" font-size="6.8" fill="var(--text-dim)" font-family="var(--font-mono)">NEO</text>
        <text x="8" y="75" text-anchor="start" font-size="6.8" fill="var(--text-dim)" font-family="var(--font-mono)">HEL</text>
      `;
      triad = {
        poly: triadEl.querySelector(".tl-triad-poly"),
        p0: triadEl.querySelector(".tl-triad-p0"),
        p1: triadEl.querySelector(".tl-triad-p1"),
        p2: triadEl.querySelector(".tl-triad-p2"),
        cx,
        cy,
        maxR,
        angles,
        curr: [0.15, 0.15, 0.15],
        targ: [0.15, 0.15, 0.15]
      };
    }

    dialEls = {
      convs: buildMiniDialSvg("tlDialConvs", 44, 17, "var(--tl-info)"),
      calls: buildMiniDialSvg("tlDialCalls", 44, 17, "var(--tl-accent)"),
      tokens: buildMiniDialSvg("tlDialTokens", 44, 17, "var(--tl-fam-neon)"),
      nodes: buildMiniDialSvg("tlDialNodes", 44, 17, "var(--tl-ok)"),
      rubric,
      glide,
      triad,
      pulseLine: $("tlToolbarPulseLine"),
      pulsePip: $("tlToolbarPulsePip")
    };
  }

  function registerCounterTarget(id, targetVal, fmtFn, isZeroFn) {
    const el = $(id);
    if (!el) return;
    const prev = kineticTargets.get(id);
    if (!prev) {
      kineticTargets.set(id, {
        el,
        current: reduceMotionQuery.matches ? targetVal : 0,
        target: targetVal,
        fmtFn,
        isZeroFn: isZeroFn || ((v) => Math.abs(v) < 0.001)
      });
    } else {
      prev.el = el;
      prev.target = targetVal;
      prev.fmtFn = fmtFn;
      prev.isZeroFn = isZeroFn || prev.isZeroFn;
      if (reduceMotionQuery.matches) prev.current = targetVal;
    }
  }

  function triggerScramble() {
    if (reduceMotionQuery.matches) return;
    scrambleSeed = (scrambleSeed + 7919) >>> 0;
    scrambleActiveUntil = performance.now() + 160;
  }

  function applyMiniDial(dial, ratio) {
    if (!dial || !dial.arc || !dial.needle) return;
    const r = Math.max(0, Math.min(1, ratio));
    dial.arc.setAttribute("stroke-dashoffset", (dial.arcLen * (1 - r)).toFixed(2));
    dial.needle.setAttribute("transform", `rotate(${(-135 + r * 270).toFixed(1)} ${dial.cx} ${dial.cy})`);
  }

  function updateAllDials(alpha) {
    if (!dialEls) return false;
    let moving = false;
    const miniKeys = ["convs", "calls", "tokens", "nodes"];
    for (let i = 0; i < miniKeys.length; i++) {
      const d = dialEls[miniKeys[i]];
      if (!d) continue;
      const diff = d.target - d.current;
      if (Math.abs(diff) > 0.002) {
        d.current += diff * alpha;
        moving = true;
      } else {
        d.current = d.target;
      }
      applyMiniDial(d, d.current);
    }
    if (dialEls.rubric) {
      const rb = dialEls.rubric;
      const diff = rb.target - rb.current;
      if (Math.abs(diff) > 0.002) {
        rb.current += diff * alpha;
        moving = true;
      } else {
        rb.current = rb.target;
      }
      applyMiniDial(rb, rb.current);
    }
    if (dialEls.glide) {
      const g = dialEls.glide;
      const diff = g.target - g.current;
      if (Math.abs(diff) > 0.001) {
        g.current += diff * alpha;
        moving = true;
      } else {
        g.current = g.target;
      }
      const deg = Math.max(-70, Math.min(70, g.current * 70));
      g.needle.setAttribute("transform", `rotate(${deg.toFixed(1)} ${g.cx} ${g.cy})`);
    }
    if (dialEls.triad) {
      const t = dialEls.triad;
      let ptsStr = "";
      for (let i = 0; i < 3; i++) {
        const diff = t.targ[i] - t.curr[i];
        if (Math.abs(diff) > 0.002) {
          t.curr[i] += diff * alpha;
          moving = true;
        } else {
          t.curr[i] = t.targ[i];
        }
        const rr = 4 + Math.max(0, Math.min(1, t.curr[i])) * (t.maxR - 4);
        const px = t.cx + rr * Math.cos(t.angles[i]);
        const py = t.cy + rr * Math.sin(t.angles[i]);
        ptsStr += `${px.toFixed(1)},${py.toFixed(1)} `;
        const pip = i === 0 ? t.p0 : (i === 1 ? t.p1 : t.p2);
        if (pip) {
          pip.setAttribute("cx", px.toFixed(1));
          pip.setAttribute("cy", py.toFixed(1));
        }
      }
      if (t.poly) t.poly.setAttribute("points", ptsStr.trim());
    }
    return moving;
  }

  function stepCounters(now, dt) {
    const alpha = reduceMotionQuery.matches ? 1 : (1 - Math.exp(-9 * dt));
    const scrFrac = now < scrambleActiveUntil ? 1 - (scrambleActiveUntil - now) / 160 : 1;
    let moving = scrFrac < 1;

    kineticTargets.forEach((item) => {
      if (!item.el) return;
      const diff = item.target - item.current;
      if (Math.abs(diff) > Math.max(0.01, Math.abs(item.target) * 0.001) && alpha < 1) {
        item.current += diff * alpha;
        moving = true;
      } else {
        item.current = item.target;
      }
      const txt = item.fmtFn(item.current);
      item.el.textContent = scrFrac < 1 ? scrambleText(txt, scrambleSeed, scrFrac) : txt;
      item.el.dataset.zero = item.isZeroFn(item.target) ? "1" : "0";
    });

    for (let i = 0; i < quotaTargets.length; i++) {
      const qt = quotaTargets[i];
      if (!qt.el) continue;
      const diff = qt.target - qt.current;
      if (Math.abs(diff) > 0.05 && alpha < 1) {
        qt.current += diff * alpha;
        moving = true;
      } else {
        qt.current = qt.target;
      }
      qt.el.textContent = formatPct(qt.current);
      if (qt.dial) applyMiniDial(qt.dial, qt.current / 100);
    }

    if (updateAllDials(alpha)) moving = true;
    return moving;
  }

  // ---------------------------------------------------------------------------
  // Section 01: Flight Overview & Rubric v2
  // ---------------------------------------------------------------------------
  function renderOverview() {
    initStaticDials();
    syncCohortWindowUI();
    const u = state.usage || {};
    const nodes = Array.isArray(u.nodes) ? u.nodes : [];
    const activeNodes = nodes.filter((n) => String(n.status || "").toLowerCase() !== "offline").length || nodes.length;

    const totalConvs = safeNum(u.total_conversations);
    const totalCalls = safeNum(u.total_calls);
    const totalTokens = safeNum(u.total_tokens);

    registerCounterTarget("tlKpiConvs", totalConvs, formatInt, (v) => v === 0);
    registerCounterTarget("tlKpiCalls", totalCalls, formatInt, (v) => v === 0);
    registerCounterTarget("tlKpiTokens", totalTokens, formatCompact, (v) => v === 0);
    registerCounterTarget("tlKpiNodes", activeNodes, formatInt, (v) => v === 0);

    const tkNote = $("tlKpiTokensNote");
    if (tkNote) tkNote.textContent = `${formatInt(totalTokens)} TOTAL TOKENS`;
    const ndNote = $("tlKpiNodesNote");
    if (ndNote) ndNote.textContent = u.host_name ? `HOST: ${String(u.host_name).toUpperCase()}` : `${nodes.length} REGISTERED`;

    const tagConvs = $("tlTagConvs");
    if (tagConvs) tagConvs.textContent = totalConvs > 0 ? "LIVE" : "IDX";
    const tagCalls = $("tlTagCalls");
    if (tagCalls) tagCalls.textContent = `AVG ${(totalCalls / Math.max(1, totalConvs)).toFixed(0)}/F`;
    const tagTokens = $("tlTagTokens");
    if (tagTokens) tagTokens.textContent = totalTokens > 0 ? `${Math.round(totalTokens / Math.max(1, totalCalls) / 1000)}K/C` : "VOL";
    const tagNodes = $("tlTagNodes");
    if (tagNodes) tagNodes.textContent = nodes.length ? `${activeNodes}/${nodes.length}` : "SYNC";

    const rb = extractRubric(u);
    state.rubricSnapshot = {
      mode: rb.mode,
      deltaG: rb.deltaG,
      score: rb.score,
      quotaUsedPct: rb.quotaUsedPct,
      neonRatio: Math.min(1, rb.neonFlights / Math.max(1, totalConvs)),
      heliumRatio: Math.min(1, rb.heliumFlights / Math.max(1, totalConvs)),
      depth2Ratio: Math.max(0, Math.min(1, rb.depth2Pct / 100)),
      s1Pct: rb.s1Rate,
      tTask: rb.medianTTask,
      leanPct: rb.leanRate,
      breachTotal: rb.lockTotal,
      breach24h: rb.lock24h
    };

    const gradeBox = $("tlGradeBox");
    if (gradeBox) gradeBox.dataset.grade = rb.grade.slice(0, 1);
    const gradeLetter = $("tlGradeLetter");
    if (gradeLetter) gradeLetter.textContent = rb.grade || "—";

    registerCounterTarget("tlGradeScore", rb.score, (v) => `${Math.round(v)} / 100`, () => false);
    registerCounterTarget("tlMetricS1", rb.s1Rate, (v) => formatPct(v), () => false);
    registerCounterTarget("tlMetricTTask", rb.medianTTask, formatInt, () => false);
    registerCounterTarget("tlMetricLean", rb.leanRate, (v) => formatPct(v), () => false);
    setReadout($("tlMetricBreaches"), `${formatInt(rb.lock24h)} / ${formatInt(rb.lockTotal)}`, rb.lock24h === 0 && rb.lockTotal === 0);

    const barS1 = $("tlBarS1");
    if (barS1) barS1.style.width = `${Math.max(0, Math.min(100, rb.s1Rate)).toFixed(1)}%`;
    const barTTask = $("tlBarTTask");
    if (barTTask) barTTask.style.width = `${Math.max(0, Math.min(100, (rb.medianTTask / GATE_120K) * 100)).toFixed(1)}%`;
    const barLean = $("tlBarLean");
    if (barLean) barLean.style.width = `${Math.max(0, Math.min(100, rb.leanRate)).toFixed(1)}%`;
    const barBreaches = $("tlBarBreaches");
    if (barBreaches) barBreaches.style.width = `${Math.max(0, Math.min(100, (rb.lockTotal / Math.max(10, totalConvs)) * 100)).toFixed(1)}%`;

    if (dialEls) {
      dialEls.convs && (dialEls.convs.target = Math.min(1, totalConvs / Math.max(50, totalConvs * 1.15 || 50)));
      dialEls.calls && (dialEls.calls.target = Math.min(1, totalCalls / Math.max(500, totalCalls * 1.15 || 500)));
      dialEls.tokens && (dialEls.tokens.target = Math.min(1, Math.log10(Math.max(1, totalTokens)) / 8));
      dialEls.nodes && (dialEls.nodes.target = Math.min(1, activeNodes / Math.max(1, nodes.length || 4)));
      dialEls.rubric && (dialEls.rubric.target = Math.max(0, Math.min(1, rb.score / 100)));
      dialEls.glide && (dialEls.glide.target = Math.max(-1.0, Math.min(1.0, rb.deltaG)));
      if (dialEls.triad) {
        dialEls.triad.targ[0] = state.rubricSnapshot.depth2Ratio;
        dialEls.triad.targ[1] = state.rubricSnapshot.neonRatio;
        dialEls.triad.targ[2] = state.rubricSnapshot.heliumRatio;
      }
    }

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
      const markerPos = Math.max(2, Math.min(98, 50 + rb.deltaG * 50));
      glideMarker.style.left = `${markerPos}%`;
      const dgStr = `${rb.deltaG >= 0 ? "+" : ""}${rb.deltaG.toFixed(2)}`;
      glideMarker.title = `24H ΔG ${dgStr} · ${rb.mode} (CRUISE ±0.15, range -1.00..+1.00)`;
    }
    registerCounterTarget("tlDeltaG", rb.deltaG, (v) => (v >= 0 ? "+" : "") + v.toFixed(2), () => false);
    registerCounterTarget("tlQuotaUsed", rb.quotaUsedPct, (v) => formatPct(v), () => false);
    const hrsReset = $("tlHoursReset");
    if (hrsReset) hrsReset.textContent = rb.hoursToReset > 0 ? `${rb.hoursToReset.toFixed(1)}h` : "—";

    const convTotal = Math.max(1, safeNum(u.total_conversations, 1));
    const neonPct = Math.min(100, (rb.neonFlights / convTotal) * 100);
    const heliumPct = Math.min(100 - neonPct, (rb.heliumFlights / convTotal) * 100);
    const otherPct = Math.max(0, 100 - neonPct - heliumPct);
    const sN = $("tlTierNeonSeg");
    const sH = $("tlTierHeliumSeg");
    const sO = $("tlTierOtherSeg");
    if (sN) sN.style.width = `${neonPct.toFixed(1)}%`;
    if (sH) sH.style.width = `${heliumPct.toFixed(1)}%`;
    if (sO) sO.style.width = `${otherPct.toFixed(1)}%`;

    registerCounterTarget("tlTierNeonCount", rb.neonFlights, formatInt, (v) => v === 0);
    registerCounterTarget("tlTierHeliumCount", rb.heliumFlights, formatInt, (v) => v === 0);
    registerCounterTarget("tlTierDepth2", rb.depth2Pct, (v) => formatPct(v), () => false);
    setReadout($("tlTierOver110"), formatInt(rb.subOver110k), rb.subOver110k === 0);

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

    syncToyWeightsFromUsage(false);
    triggerScramble();
    if (reduceMotionQuery.matches) stepCounters(performance.now(), 0.05);
    else syncKineticLoop();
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
    const titleEl = $("tlQuotaTitle");
    const isLocalTelemetry = Boolean(q.telemetry_only) || String(q.plan || "").toLowerCase() === "local-telemetry";
    const groupEntries = Array.isArray(q.groups)
      ? q.groups
      : (q.groups && typeof q.groups === "object" ? Object.values(q.groups) : []);
    const total24h = q.total_tokens_24h != null
      ? Math.max(0, safeNum(q.total_tokens_24h, 0))
      : groupEntries.reduce((acc, g) => acc + Math.max(0, safeNum(g && (g.tokens_24h ?? g.tokens), 0)), 0);

    if (titleEl) titleEl.textContent = isLocalTelemetry ? "24H TOKEN BURN / SHARE" : "LIVE QUOTA POOLS";
    if (planTag) {
      planTag.textContent = isLocalTelemetry
        ? `LOCAL-TELEMETRY · ${formatCompact(total24h)} TOK / 24H`
        : (q.plan ? `PLAN: ${String(q.plan).toUpperCase()}` : "LIVE POOLS");
    }
    if (!list) return;

    const items = [];
    if (isLocalTelemetry) {
      const pushTelemetryEntry = (label, raw) => {
        if (!raw || typeof raw !== "object") return;
        const resolvedLabel = String(label || raw.label || raw.name || raw.id || raw.model || "OTHER");
        const tokens24h = Math.max(0, safeNum(raw.tokens_24h ?? raw.tokens, 0));
        const sharePct = Math.max(
          0,
          Math.min(
            100,
            raw.share_pct != null
              ? safeNum(raw.share_pct, 0)
              : (total24h > 0 ? (tokens24h / total24h) * 100 : 0)
          )
        );
        const famKey = String(raw.family || resolvedLabel).toUpperCase();
        const famMeta = FAMILIES.find((f) => f.key.toUpperCase() === famKey);
        const color = tokens24h > 0
          ? (famMeta ? famMeta.color : "var(--tl-accent, #00b4cc)")
          : "rgba(255,255,255,0.22)";
        items.push({
          label: resolvedLabel,
          tokens24h,
          pct: sharePct,
          reset: "",
          kind: `24H · ${formatCompact(tokens24h)} TOK`,
          barColor: color,
          dialColor: color,
          telemetry: true
        });
      };

      const ingestTelemetry = (coll) => {
        if (!coll) return;
        if (Array.isArray(coll)) {
          coll.forEach((entry) => pushTelemetryEntry(entry.label || entry.name || entry.id || entry.model, entry));
        } else if (typeof coll === "object") {
          Object.entries(coll).forEach(([k, v]) => pushTelemetryEntry(k, v));
        }
      };

      ingestTelemetry(q.groups);
      if (items.length === 0) ingestTelemetry(q.models);
    } else {
      const pushEntry = (label, raw, kind) => {
        if (!raw || typeof raw !== "object") return;
        const pct = safeNum(
          raw.remaining_pct ?? raw.pct_remaining ?? (raw.used_pct != null ? 100 - safeNum(raw.used_pct) : null) ??
          (raw.remaining != null && raw.limit ? (safeNum(raw.remaining) / Math.max(1, safeNum(raw.limit))) * 100 : 0)
        );
        const reset = raw.reset_at ?? raw.resets_at ?? raw.reset_in ?? raw.reset ?? "";
        items.push({ label: String(label || raw.name || raw.id || "POOL"), pct: Math.max(0, Math.min(100, pct)), reset, kind, telemetry: false });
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
    }

    if (items.length === 0) {
      list.innerHTML = `<div class="tl-empty">NO QUOTA POOLS REPORTED</div>`;
      return;
    }

    quotaTargets.length = 0;
    list.innerHTML = items.slice(0, 12).map((item, idx) => {
      const cls = item.telemetry ? "" : (item.pct < 15 ? "is-danger" : (item.pct < 35 ? "is-warn" : ""));
      const fillStyle = item.telemetry
        ? `width:${item.pct.toFixed(1)}%;background:${item.barColor};`
        : `width:${item.pct.toFixed(1)}%;`;
      return `
        <div class="tl-quota-item">
          <div class="tl-quota-row">
            <svg class="tl-quota-dial" id="tlQuotaDial_${idx}" width="40" height="40" viewBox="0 0 40 40" aria-hidden="true"></svg>
            <div class="tl-quota-body">
              <div class="tl-quota-head">
                <span class="tl-quota-name">${escapeHtml(item.label)} <span class="tl-meta">[${escapeHtml(item.kind)}]</span></span>
                <span class="tl-quota-pct ${cls}" id="tlQuotaPct_${idx}">${formatPct(item.pct)}</span>
              </div>
              <div class="tl-quota-bar">
                <div class="tl-quota-bar-fill ${cls}" style="${fillStyle}"></div>
              </div>
              ${item.reset ? `<div class="tl-quota-reset">RESET: ${escapeHtml(formatTimestamp(item.reset))}</div>` : ""}
            </div>
          </div>
        </div>
      `;
    }).join("");

    items.slice(0, 12).forEach((item, idx) => {
      const strokeVar = item.telemetry
        ? item.dialColor
        : (item.pct < 15 ? "var(--tl-danger)" : (item.pct < 35 ? "var(--tl-warn)" : "var(--tl-ok)"));
      const dial = buildMiniDialSvg(`tlQuotaDial_${idx}`, 40, 15, strokeVar);
      const pctEl = $(`tlQuotaPct_${idx}`);
      if (dial) {
        dial.current = reduceMotionQuery.matches ? item.pct / 100 : 0;
        dial.target = item.pct / 100;
        applyMiniDial(dial, dial.current);
      }
      quotaTargets.push({
        el: pctEl,
        dial,
        current: reduceMotionQuery.matches ? item.pct : 0,
        target: item.pct
      });
    });
    if (reduceMotionQuery.matches) stepCounters(performance.now(), 0.05);
    else syncKineticLoop();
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
    let peak = -1;
    let peakIdx = 0;
    for (let i = 0; i < pts.length; i++) {
      if (pts[i] >= peak) {
        peak = pts[i];
        peakIdx = i;
      }
    }
    const peakX = pts.length > 1 ? (pad + peakIdx * xStep) : (w - pad);
    const peakY = yOf(Math.max(0, peak));
    const coords = pts.length > 1
      ? pts.map((v, i) => `${(pad + i * xStep).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ")
      : `${pad},${yOf(pts[0]).toFixed(1)} ${w - pad},${yOf(pts[0]).toFixed(1)}`;
    const stroke = peak >= GATE_120K ? "var(--tl-danger)" : (peak >= GATE_85K ? "var(--tl-warn)" : "var(--tl-info)");
    const y65 = yOf(GATE_APPROACH).toFixed(1);
    const y85 = yOf(GATE_85K).toFixed(1);
    const y120 = yOf(GATE_120K).toFixed(1);
    return `
      <svg class="tl-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
        <line x1="0" y1="${y120}" x2="${w}" y2="${y120}" stroke="var(--tl-danger)" stroke-opacity="0.55" stroke-width="0.7" stroke-dasharray="2 2" />
        <line x1="0" y1="${y85}" x2="${w}" y2="${y85}" stroke="var(--tl-warn)" stroke-opacity="0.55" stroke-width="0.7" stroke-dasharray="2 2" />
        <line x1="0" y1="${y65}" x2="${w}" y2="${y65}" stroke="var(--line-quiet)" stroke-width="0.6" />
        <polyline fill="none" stroke="${stroke}" stroke-width="1.5" points="${coords}" />
        <circle cx="${peakX.toFixed(1)}" cy="${peakY.toFixed(1)}" r="2.2" fill="${stroke}" stroke="var(--bg-void)" stroke-width="0.8" />
        <line class="tl-spark-scan" x1="2" y1="0" x2="2" y2="${h}" stroke="${stroke}" stroke-opacity="0.5" stroke-width="0.8" />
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
      const fill = val >= GATE_120K ? "var(--tl-danger)" : (val >= GATE_85K ? "var(--tl-warn)" : "var(--tl-info)");
      return `<circle cx="${xOf(i).toFixed(1)}" cy="${yOf(val).toFixed(1)}" r="3.2" fill="${fill}" />`;
    }).join("");

    const y85 = yOf(GATE_85K).toFixed(1);
    const y120 = yOf(GATE_120K).toFixed(1);
    const gate85Lbl = `${Math.round(GATE_85K / 1000)}K`;
    const gate120Lbl = `${Math.round(GATE_120K / 1000)}K`;
    const gridTicks = [0, 40000, GATE_APPROACH, GATE_85K, GATE_120K, Math.ceil(maxVal / 20000) * 20000];
    const gridLines = gridTicks.filter((v, idx, arr) => v <= maxVal && arr.indexOf(v) === idx).map((v) => {
      const y = yOf(v).toFixed(1);
      const isLock = v === GATE_85K || v === GATE_120K;
      const isTarget = v === GATE_APPROACH;
      const stroke = v === GATE_120K ? "var(--tl-danger)" : (v === GATE_85K ? "var(--tl-warn)" : (isTarget ? "var(--line-soft)" : "var(--line-quiet)"));
      const strokeOp = isLock ? "0.75" : (isTarget ? "0.9" : "0.7");
      const labelColor = v === GATE_120K ? "var(--tl-danger)" : (v === GATE_85K ? "var(--tl-warn)" : "var(--text-dim)");
      return `
        <line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="${stroke}" stroke-opacity="${strokeOp}" stroke-width="${isLock ? 1.2 : 0.7}" ${isLock ? 'stroke-dasharray="5 3"' : (isTarget ? 'stroke-dasharray="2 4"' : "")} />
        <text x="${padL - 8}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="${labelColor}" font-family="var(--font-mono)">${Math.round(v / 1000)}K</text>
      `;
    }).join("");

    return `
      <svg class="traj-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Turn-by-turn context token trajectory with ${gate85Lbl} and ${gate120Lbl} threshold lines">
        <rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" fill="var(--bg-cell)" fill-opacity="0.35" stroke="var(--line-quiet)" stroke-width="0.7" />
        ${gridLines}
        <text x="${w - padR}" y="${Number(y120) - 4}" text-anchor="end" font-size="9.5" fill="var(--tl-danger)" font-family="var(--font-mono)">${gate120Lbl} HARD LOCK</text>
        <text x="${w - padR}" y="${Number(y85) - 4}" text-anchor="end" font-size="9.5" fill="var(--tl-warn)" font-family="var(--font-mono)">${gate85Lbl} WARN LOCK</text>
        ${calls.length > 1 ? `<polyline fill="none" stroke="var(--tl-info)" stroke-width="2" points="${poly}" />` : ""}
        ${dots}
        <text x="${padL}" y="${h - 6}" font-size="10" fill="var(--text-dim)" font-family="var(--font-mono)">TURN 1</text>
        <text x="${w - padR}" y="${h - 6}" text-anchor="end" font-size="10" fill="var(--text-dim)" font-family="var(--font-mono)">TURN ${calls.length}</text>
      </svg>
    `;
  }

  function renderTrajectoryModalBody(conv, convId) {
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
  }

  async function openTrajectoryModal(convId) {
    const dlg = $("trajectoryModal");
    if (!dlg || !convId) return;
    $("trajTitle").textContent = `FLIGHT // ${convId}`;
    $("trajBody").innerHTML = `<div class="tl-empty">LOADING TRAJECTORY...</div>`;
    if (typeof dlg.showModal === "function") dlg.showModal();
    else dlg.setAttribute("open", "open");
    syncHudPause();

    if (state.demoActive && DEMO_TRAJECTORIES[convId]) {
      renderTrajectoryModalBody(DEMO_TRAJECTORIES[convId], convId);
      return;
    }

    try {
      const data = await fetchJson(`/api/usage?conversation=${encodeURIComponent(convId)}`, 8000);
      const conv = (data && data.conversation) || {};
      renderTrajectoryModalBody(conv, convId);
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
      const origin = (window.location.origin && window.location.origin !== "null") ? window.location.origin : "http://127.0.0.1:4242";
      snippetEl.textContent = `python3 app/push_client.py --server ${origin}`;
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
  // Inline 3D Merkaba Feed & Theme Sync
  // ---------------------------------------------------------------------------
  const DEFAULT_TOY_SPEC = "DUAL-TRIAD CSG · 16,384 SILICA GRAINS · A2 110HZ";

  function syncMerkabaTheme() {
    const frame = $("tlToyMerkabaFrame");
    if (!frame || !frame.src || frame.src === "about:blank") return;
    try {
      const doc = frame.contentDocument;
      if (doc && doc.documentElement) {
        doc.documentElement.dataset.theme = document.body.dataset.theme || "helios";
        doc.documentElement.dataset.halation = document.body.dataset.halation || "off";
      }
    } catch (_) {}
  }

  function updateToySpecFromList(toys) {
    const specEl = $("tlToy3dSpec");
    if (!specEl) return;
    const list = Array.isArray(toys) ? toys : [];
    const active = list.find((t) => safeToyHref(t.href) === state.selectedToyHref) || list[0];
    if (active && Array.isArray(active.specs) && active.specs.length > 0) {
      specEl.textContent = active.specs.map((s) => String(s).trim()).filter(Boolean).join(" · ");
    } else {
      specEl.textContent = DEFAULT_TOY_SPEC;
    }
  }

  function renderToySelector(toys) {
    const strip = $("tlInlineToyList");
    if (!strip) return;
    const list = Array.isArray(toys) ? toys : [];
    if (list.length <= 1) {
      strip.hidden = true;
      strip.innerHTML = "";
      updateToySpecFromList(list);
      return;
    }
    strip.hidden = false;
    strip.innerHTML = list.map((t) => {
      const href = safeToyHref(t.href);
      const active = href === state.selectedToyHref;
      const label = t.slot ? `[${t.slot}] ${t.name || t.id}` : (t.name || t.id || "TOY");
      return `<button type="button" class="tl-btn ${active ? "is-active" : ""}" data-toy-href="${escapeHtml(href)}">${escapeHtml(label)}</button>`;
    }).join("");
    updateToySpecFromList(list);
  }

  function syncInlineMerkabaFrame({ forceReload = false } = {}) {
    const isMerkaba = toy.mode === "merkaba";
    const shouldLoad = state.deck === "lab" && isMerkaba;
    const section = $("tlToySection");
    if (section) section.dataset.toyActiveMode = toy.mode;

    const wrap = $("tlToy3dWrap");
    const ctrl3d = $("tlToy3dControls");
    const ctrl2d = $("tlToy2dControls");
    const syncBtn = $("tlToySyncFeedBtn");
    const standalone = $("tlToyStandaloneLink");
    const frame = $("tlToyMerkabaFrame");

    if (ctrl3d) ctrl3d.hidden = !isMerkaba;
    if (ctrl2d) ctrl2d.hidden = isMerkaba;
    if (syncBtn) syncBtn.hidden = !isMerkaba;
    if (standalone) standalone.hidden = !isMerkaba;

    const targetHref = safeToyHref(state.selectedToyHref || DEFAULT_TOY_HREF);
    if (standalone) standalone.href = targetHref;

    if (shouldLoad) {
      if (wrap) {
        wrap.hidden = false;
        wrap.setAttribute("aria-hidden", "false");
      }
      if (frame && (forceReload || state.loadedToyHref !== targetHref)) {
        frame.src = targetHref;
        state.loadedToyHref = targetHref;
      } else if (frame && frame.contentDocument && frame.contentDocument.readyState === "complete") {
        syncMerkabaTheme();
      }
      if (!state.toys && !state.fetchingToys) {
        fetchToys({ refresh: false });
      }
    } else {
      if (wrap) {
        wrap.hidden = true;
        wrap.setAttribute("aria-hidden", "true");
      }
      if (frame && (state.loadedToyHref || frame.getAttribute("src") !== "about:blank")) {
        frame.src = "about:blank";
      }
      state.loadedToyHref = "";
    }
  }

  function loadToyHref(href, { forceReload = false } = {}) {
    state.selectedToyHref = safeToyHref(href);
    if (state.toys && Array.isArray(state.toys.toys)) {
      renderToySelector(state.toys.toys);
    }
    syncInlineMerkabaFrame({ forceReload });
  }

  async function fetchToys({ refresh = false } = {}) {
    if (state.fetchingToys) return;
    state.fetchingToys = true;
    const badge = $("tlToyFeedBadge");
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
      const preferred = list.find((t) => safeToyHref(t.href) === DEFAULT_TOY_HREF) || list[0];
      if (preferred && (!state.selectedToyHref || !list.some((t) => safeToyHref(t.href) === state.selectedToyHref))) {
        state.selectedToyHref = safeToyHref(preferred.href);
      } else if (!state.selectedToyHref) {
        state.selectedToyHref = DEFAULT_TOY_HREF;
      }
      renderToySelector(list);
      if (state.deck === "lab" && toy.mode === "merkaba") {
        syncInlineMerkabaFrame({ forceReload: refresh });
      }
    } catch (_) {
      if (badge) {
        badge.textContent = "BUNDLED";
        badge.className = "tl-badge is-warn";
      }
      if (!state.selectedToyHref) state.selectedToyHref = DEFAULT_TOY_HREF;
      renderToySelector([]);
    } finally {
      state.fetchingToys = false;
    }
  }

  function setToyMode(nextMode) {
    const allowed = new Set(["swarm", "chladni", "phase", "merkaba"]);
    const target = allowed.has(nextMode) ? nextMode : "swarm";
    toy.mode = target;
    const section = $("tlToySection");
    if (section) section.dataset.toyActiveMode = target;
    const modeGroup = $("tlToyModeGroup");
    if (modeGroup) {
      modeGroup.querySelectorAll("[data-toy-mode]").forEach((el) => {
        el.classList.toggle("is-active", el.dataset.toyMode === target);
      });
    }
    syncInlineMerkabaFrame();
    updateToyHudLabels();
    if (target !== "merkaba") {
      resizeToyAndScope();
      if (reduceMotionQuery.matches) renderStaticInstrumentsOnce();
      else syncKineticLoop();
    } else {
      syncKineticLoop();
    }
  }

  function activateInlineMerkabaToy() {
    if (state.deck !== "lab") setDeck("lab");
    setToyMode("merkaba");
    const section = $("tlToySection");
    if (section && typeof section.scrollIntoView === "function") {
      section.scrollIntoView({ behavior: reduceMotionQuery.matches ? "auto" : "smooth", block: "center" });
    }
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
    syncHudPause();
  }

  // ---------------------------------------------------------------------------
  // Helios Kinetic Resonance Sandbox (#tlToyCanvas) + Lissajous + Pulse
  // ---------------------------------------------------------------------------
  let toyCanvas = null;
  let toyCtx = null;

  function syncToyWeightsFromUsage(reseedParticles) {
    const u = state.usage || {};
    let total = 0;
    for (let i = 0; i < FAMILIES.length; i++) {
      const entry = normalizeFamilyEntry(u.family_totals, u.model_stats, FAMILIES[i].key);
      const val = Math.max(0, entry.tokens);
      toy.famWeights[i] = val;
      total += val;
    }
    if (total <= 0) {
      for (let i = 0; i < 9; i++) toy.famWeights[i] = 1 / 9;
      toy.weightedSource = "BALANCED";
    } else {
      for (let i = 0; i < 9; i++) toy.famWeights[i] /= total;
      toy.weightedSource = "LIVE 9-FAM";
    }

    const rng = mulberry32(reseedParticles ? ((Date.now() ^ 0x51a7f3) >>> 0) : 0x2026cafe);
    let cursor = 0;
    let cum = 0;
    for (let f = 0; f < 9; f++) {
      cum += toy.famWeights[f];
      const end = f === 8 ? TOY_N : Math.min(TOY_N, Math.round(cum * TOY_N));
      while (cursor < end) {
        toy.famIdx[cursor] = f;
        if (reseedParticles || !toy.seeded) {
          const ang = rng() * Math.PI * 2;
          const rad = 0.08 + Math.sqrt(rng()) * 0.40;
          toy.px[cursor] = 0.5 + Math.cos(ang) * rad;
          toy.py[cursor] = 0.5 + Math.sin(ang) * rad * 0.9;
          toy.vx[cursor] = -Math.sin(ang) * 0.06;
          toy.vy[cursor] = Math.cos(ang) * 0.06;
        }
        cursor++;
      }
    }
    toy.seeded = true;
    updateToyHudLabels();
  }

  function resizeToyAndScope() {
    if (!toyCanvas) {
      toyCanvas = $("tlToyCanvas");
      toyCtx = toyCanvas ? toyCanvas.getContext("2d") : null;
    }
    if (toyCanvas && toyCtx) {
      const w = Math.max(
        1,
        Math.floor(toyCanvas.clientWidth || toyCanvas.offsetWidth || toyCanvas.getBoundingClientRect().width)
      );
      const h = Math.max(
        1,
        Math.floor(toyCanvas.clientHeight || toyCanvas.offsetHeight || toyCanvas.getBoundingClientRect().height)
      );
      const dpr = Math.min(window.devicePixelRatio || 1, state.hostFocused ? 1.5 : 1);
      if (toy.w !== w || toy.h !== h || toy.dpr !== dpr) {
        toy.w = w;
        toy.h = h;
        toy.dpr = dpr;
        toyCanvas.width = Math.max(1, Math.round(w * dpr));
        toyCanvas.height = Math.max(1, Math.round(h * dpr));
      }
      toyCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    if (!liss.canvas) {
      liss.canvas = $("tlLissajousCanvas");
      liss.ctx = liss.canvas ? liss.canvas.getContext("2d") : null;
    }
    if (liss.canvas && liss.ctx) {
      const w = Math.max(
        1,
        Math.floor(liss.canvas.clientWidth || liss.canvas.offsetWidth || liss.canvas.getBoundingClientRect().width || 96)
      );
      const h = Math.max(
        1,
        Math.floor(liss.canvas.clientHeight || liss.canvas.offsetHeight || liss.canvas.getBoundingClientRect().height || 58)
      );
      const dpr = Math.min(window.devicePixelRatio || 1, state.hostFocused ? 1.5 : 1);
      if (liss.w !== w || liss.h !== h || liss.dpr !== dpr) {
        liss.w = w;
        liss.h = h;
        liss.dpr = dpr;
        liss.canvas.width = Math.max(1, Math.round(w * dpr));
        liss.canvas.height = Math.max(1, Math.round(h * dpr));
      }
      liss.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
  }

  function updateToyHudLabels() {
    const modeLbl = toy.mode.toUpperCase();
    const polLbl = toy.polarity > 0 ? "ATTRACT" : "REPEL";
    const hMode = $("tlToyHudMode");
    if (hMode) hMode.textContent = `MODE: ${modeLbl} // ${polLbl}`;
    const hLocked = $("tlToyHudLocked");
    if (hLocked) {
      if (toy.mode === "chladni") {
        const pct = Math.round((toy.lockedCount / TOY_N) * 100);
        hLocked.textContent = `LOCKED: ${pct}% (${toy.lockedCount}/${TOY_N})`;
      } else {
        hLocked.textContent = `WEIGHTS: ${toy.weightedSource}`;
      }
    }
    const hDrive = $("tlToyHudDrive");
    if (hDrive) hDrive.textContent = `N=${TOY_N} · K=${toy.harmonic} · D=${toy.drive.toFixed(2)}`;
    const ro = $("tlToyTelemetryReadout");
    if (ro) {
      if (toy.mode === "merkaba") {
        ro.textContent = "3D MERKABA // 16,384 SILICA GRAINS · DUAL-TRIAD CSG";
      } else if (toy.mode === "chladni") {
        const pct = Math.round((toy.lockedCount / TOY_N) * 100);
        ro.textContent = `CHLADNI // K=${toy.harmonic} · ${pct}% NODAL LOCK`;
      } else if (toy.mode === "phase") {
        ro.textContent = `PHASE // ${state.rubricSnapshot.mode} · K=${toy.harmonic} · D=${toy.drive.toFixed(2)}`;
      } else {
        ro.textContent = `SWARM // ${TOY_N} GRAINS · ${polLbl} · D=${toy.drive.toFixed(2)}`;
      }
    }
  }

  function triggerToyImpulse(nx, ny) {
    toy.shockX = nx != null ? nx : 0.5;
    toy.shockY = ny != null ? ny : 0.5;
    toy.shockR = 0.01;
    toy.shockAlpha = 0.9;
    toy.impulseAmp = 1.0;
    for (let i = 0; i < TOY_N; i++) {
      const dx = toy.px[i] - toy.shockX;
      const dy = toy.py[i] - toy.shockY;
      const dist = Math.hypot(dx, dy) + 0.03;
      const kick = (0.28 * toy.drive) / dist;
      toy.vx[i] += (dx / dist) * Math.min(0.65, kick) * toy.polarity;
      toy.vy[i] += (dy / dist) * Math.min(0.65, kick) * toy.polarity;
    }
    if (reduceMotionQuery.matches) {
      renderStaticInstrumentsOnce();
    } else {
      syncKineticLoop();
    }
  }

  // Hexagonal 6-wavevector Chladni standing wave psi(x,y)
  function evalHexChladni(x, y, k, angleOff) {
    const ca = Math.cos(angleOff);
    const sa = Math.sin(angleOff);
    let sum = 0;
    for (let i = 0; i < 6; i++) {
      const kx = SIX_ANGLES_C[i] * ca - SIX_ANGLES_S[i] * sa;
      const ky = SIX_ANGLES_C[i] * sa + SIX_ANGLES_S[i] * ca;
      sum += Math.cos(k * (x * kx + y * ky));
    }
    return sum / 6;
  }

  function stepToyPhysics(dt, phase) {
    if (!toy.seeded) syncToyWeightsFromUsage(false);
    const damp = Math.exp(-2.6 * dt);
    const drive = toy.drive;
    const pol = toy.polarity;
    const dg = Math.max(-1.0, Math.min(1.0, safeNum(state.rubricSnapshot.deltaG, 0)));
    toy.impulseAmp *= Math.exp(-3.4 * dt);
    if (toy.shockAlpha > 0.01) {
      toy.shockR += dt * 0.72;
      toy.shockAlpha *= Math.exp(-3.2 * dt);
    } else {
      toy.shockAlpha = 0;
    }

    if (toy.mode === "swarm") {
      const orbR = 0.22 + Math.min(0.14, Math.abs(dg) * 0.14);
      const ax1 = 0.5 + Math.cos(phase * 0.55) * orbR;
      const ay1 = 0.5 + Math.sin(phase * 0.55) * orbR * 0.72;
      const ax2 = 0.5 - Math.cos(phase * 0.55) * orbR;
      const ay2 = 0.5 - Math.sin(phase * 0.55) * orbR * 0.72;
      for (let i = 0; i < TOY_N; i++) {
        let x = toy.px[i];
        let y = toy.py[i];
        let vx = toy.vx[i];
        let vy = toy.vy[i];

        const d1x = ax1 - x;
        const d1y = ay1 - y;
        const r1 = d1x * d1x + d1y * d1y + 0.012;
        const d2x = ax2 - x;
        const d2y = ay2 - y;
        const r2 = d2x * d2x + d2y * d2y + 0.012;

        // Tangential swirl + MAGI dipole pull
        const f1 = (0.042 * drive) / r1;
        const f2 = (0.042 * drive) / r2;
        vx += (d1x * f1 + d2x * f2 - (y - 0.5) * 0.14 * drive) * dt;
        vy += (d1y * f1 + d2y * f2 + (x - 0.5) * 0.14 * drive) * dt;

        if (toy.ptrActive) {
          const pdx = toy.ptrX - x;
          const pdy = toy.ptrY - y;
          const pr2 = pdx * pdx + pdy * pdy + 0.006;
          const pf = ((toy.ptrDown ? 0.11 : 0.055) * drive * pol) / pr2;
          vx += pdx * pf * dt;
          vy += pdy * pf * dt;
        }

        // Gentle centering pull to keep field lively inside frame
        vx += (0.5 - x) * 0.45 * dt;
        vy += (0.5 - y) * 0.45 * dt;

        vx *= damp;
        vy *= damp;
        x += vx * dt;
        y += vy * dt;

        if (x < 0.02) { x = 0.02; vx = Math.abs(vx) * 0.65; }
        else if (x > 0.98) { x = 0.98; vx = -Math.abs(vx) * 0.65; }
        if (y < 0.04) { y = 0.04; vy = Math.abs(vy) * 0.65; }
        else if (y > 0.96) { y = 0.96; vy = -Math.abs(vy) * 0.65; }

        toy.px[i] = x;
        toy.py[i] = y;
        toy.vx[i] = vx;
        toy.vy[i] = vy;
      }
      toy.lockedCount = 0;
    } else if (toy.mode === "chladni") {
      const k = 3.2 + toy.harmonic * 1.45 + (toy.ptrActive ? (toy.ptrY - 0.5) * 4.5 : 0);
      const angOff = toy.ptrActive ? (toy.ptrX - 0.5) * 1.4 : phase * 0.04;
      const eps = 0.008;
      let locked = 0;
      const cDamp = Math.exp(-5.0 * dt);
      for (let i = 0; i < TOY_N; i++) {
        let x = toy.px[i];
        let y = toy.py[i];
        const sx = (x - 0.5) * 2.0;
        const sy = (y - 0.5) * 1.6;
        const psi = evalHexChladni(sx, sy, k, angOff);
        const aPsi = Math.abs(psi);
        if (aPsi < 0.12) locked++;

        const gx = Math.abs(evalHexChladni(sx + eps, sy, k, angOff)) - Math.abs(evalHexChladni(sx - eps, sy, k, angOff));
        const gy = Math.abs(evalHexChladni(sx, sy + eps, k, angOff)) - Math.abs(evalHexChladni(sx, sy - eps, k, angOff));
        const mag = 1 / (Math.hypot(gx, gy) + 0.04);
        const push = (0.36 * drive * (0.25 + aPsi) * pol) * mag;

        let vx = (toy.vx[i] - gx * push * dt) * cDamp;
        let vy = (toy.vy[i] - gy * push * dt) * cDamp;
        if (aPsi > 0.08) {
          vx += (Math.sin(i * 1.7 + phase * 1.3) * 0.025 * aPsi) * dt;
          vy += (Math.cos(i * 2.3 + phase * 1.1) * 0.025 * aPsi) * dt;
        }
        if (toy.ptrDown) {
          const pdx = toy.ptrX - x;
          const pdy = toy.ptrY - y;
          const pr = Math.hypot(pdx, pdy) + 0.04;
          vx += (pdx / pr) * 0.22 * pol * dt;
          vy += (pdy / pr) * 0.22 * pol * dt;
        }
        x += vx * dt;
        y += vy * dt;
        if (x < 0.03) { x = 0.03; vx = Math.abs(vx) * 0.4; }
        else if (x > 0.97) { x = 0.97; vx = -Math.abs(vx) * 0.4; }
        if (y < 0.05) { y = 0.05; vy = Math.abs(vy) * 0.4; }
        else if (y > 0.95) { y = 0.95; vy = -Math.abs(vy) * 0.4; }
        toy.px[i] = x;
        toy.py[i] = y;
        toy.vx[i] = vx;
        toy.vy[i] = vy;
      }
      toy.lockedCount = locked;
    } else {
      // Phase mode: particles ride multi-family harmonic Lissajous orbits
      const aBase = Math.max(1, Math.round(toy.harmonic * 0.5 + (toy.ptrActive ? toy.ptrX * 3 : 1)));
      const bBase = Math.max(2, Math.round(aBase + 1 + (toy.ptrActive ? toy.ptrY * 2 : 0)));
      for (let i = 0; i < TOY_N; i++) {
        const fam = toy.famIdx[i];
        const t = (i / TOY_N) * Math.PI * 2 + phase * (0.4 + drive * 0.35);
        const radX = 0.28 + (fam % 4) * 0.045;
        const radY = 0.28 + ((fam + 1) % 3) * 0.055;
        const tx = 0.5 + Math.sin(aBase * t + fam * 0.32) * radX;
        const ty = 0.5 + Math.sin(bBase * t + phase * 0.25) * radY;
        const lerp = 1 - Math.exp(-(4.5 + drive) * dt);
        toy.px[i] += (tx - toy.px[i]) * lerp;
        toy.py[i] += (ty - toy.py[i]) * lerp;
      }
      toy.lockedCount = 0;
    }
  }

  function renderToyCanvas(phase) {
    if (!toyCtx || toy.w < 4 || toy.h < 4) return;
    const ctx = toyCtx;
    const w = toy.w;
    const h = toy.h;
    ctx.clearRect(0, 0, w, h);

    // Subtle glass reticle crosshair + concentric guide rings
    ctx.strokeStyle = palette.lineSoft;
    ctx.lineWidth = 0.7;
    ctx.beginPath();
    ctx.moveTo(w * 0.5, 0);
    ctx.lineTo(w * 0.5, h);
    ctx.moveTo(0, h * 0.5);
    ctx.lineTo(w, h * 0.5);
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(w * 0.5, h * 0.5, Math.min(w, h) * 0.36, 0, Math.PI * 2);
    ctx.stroke();

    if (toy.mode === "phase") {
      // Multi-family phase ribbons
      const aBase = Math.max(1, Math.round(toy.harmonic * 0.5 + (toy.ptrActive ? toy.ptrX * 3 : 1)));
      const bBase = Math.max(2, Math.round(aBase + 1 + (toy.ptrActive ? toy.ptrY * 2 : 0)));
      for (let f = 0; f < 5; f++) {
        ctx.strokeStyle = palette.fam[f];
        ctx.globalAlpha = 0.28;
        ctx.lineWidth = 1.05;
        ctx.beginPath();
        const radX = w * (0.28 + (f % 4) * 0.045);
        const radY = h * (0.28 + ((f + 1) % 3) * 0.055);
        for (let s = 0; s <= LISSAJOUS_SEGS; s++) {
          const t = (s / LISSAJOUS_SEGS) * Math.PI * 2;
          const x = w * 0.5 + Math.sin(aBase * t + f * 0.32) * radX;
          const y = h * 0.5 + Math.sin(bBase * t + phase * 0.25) * radY;
          if (s === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    } else if (toy.mode === "swarm") {
      // Draw faint dipole markers
      const dg = Math.max(-1.0, Math.min(1.0, safeNum(state.rubricSnapshot.deltaG, 0)));
      const orbR = 0.22 + Math.min(0.14, Math.abs(dg) * 0.14);
      const ax1 = (0.5 + Math.cos(phase * 0.55) * orbR) * w;
      const ay1 = (0.5 + Math.sin(phase * 0.55) * orbR * 0.72) * h;
      const ax2 = (0.5 - Math.cos(phase * 0.55) * orbR) * w;
      const ay2 = (0.5 - Math.sin(phase * 0.55) * orbR * 0.72) * h;
      ctx.strokeStyle = palette.accent;
      ctx.globalAlpha = 0.45;
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      ctx.moveTo(ax1, ay1);
      ctx.lineTo(ax2, ay2);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(ax1, ay1, 4, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(ax2, ay2, 4, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    // Shockwave ring on click / impulse
    if (toy.shockAlpha > 0.01) {
      ctx.strokeStyle = toy.polarity > 0 ? palette.info : palette.danger;
      ctx.globalAlpha = toy.shockAlpha;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(toy.shockX * w, toy.shockY * h, toy.shockR * Math.min(w, h), 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    // Draw grains (zero shadowBlur, batch crisp rects/ticks)
    const k = 3.2 + toy.harmonic * 1.45 + (toy.ptrActive ? (toy.ptrY - 0.5) * 4.5 : 0);
    const angOff = toy.ptrActive ? (toy.ptrX - 0.5) * 1.4 : phase * 0.04;
    const isChladni = toy.mode === "chladni";
    for (let i = 0; i < TOY_N; i++) {
      const x = toy.px[i] * w;
      const y = toy.py[i] * h;
      const fColor = palette.fam[toy.famIdx[i]];
      if (isChladni) {
        const aPsi = Math.abs(evalHexChladni((toy.px[i] - 0.5) * 2.0, (toy.py[i] - 0.5) * 1.6, k, angOff));
        if (aPsi < 0.12) {
          ctx.fillStyle = fColor;
          ctx.globalAlpha = 0.96;
          ctx.fillRect(x - 1.7, y - 1.7, 3.4, 3.4);
        } else {
          ctx.fillStyle = palette.textDim;
          ctx.globalAlpha = 0.48;
          ctx.fillRect(x - 1.1, y - 1.1, 2.2, 2.2);
        }
      } else {
        ctx.fillStyle = fColor;
        ctx.globalAlpha = 0.85;
        ctx.fillRect(x - 1.5, y - 1.5, 3, 3);
        const vx = toy.vx[i];
        const vy = toy.vy[i];
        if (toy.mode === "swarm" && (vx * vx + vy * vy) > 0.002) {
          ctx.strokeStyle = fColor;
          ctx.globalAlpha = 0.35;
          ctx.lineWidth = 0.8;
          ctx.beginPath();
          ctx.moveTo(x, y);
          ctx.lineTo(x - vx * 18, y - vy * 18);
          ctx.stroke();
        }
      }
    }
    ctx.globalAlpha = 1;
  }

  function renderLissajousScope(phase) {
    if (!liss.ctx || liss.w < 4 || liss.h < 4) return;
    const ctx = liss.ctx;
    const w = liss.w;
    const h = liss.h;
    ctx.clearRect(0, 0, w, h);

    // Subtle phosphor crosshair
    ctx.strokeStyle = palette.lineSoft;
    ctx.lineWidth = 0.6;
    ctx.beginPath();
    ctx.moveTo(w * 0.5, 2);
    ctx.lineTo(w * 0.5, h - 2);
    ctx.moveTo(2, h * 0.5);
    ctx.lineTo(w - 2, h * 0.5);
    ctx.stroke();

    const mode = state.rubricSnapshot.mode;
    const a = mode === "AFTERBURNER" ? 4 : (mode === "CONSERVE" ? 2 : 3);
    const b = mode === "AFTERBURNER" ? 3 : (mode === "CONSERVE" ? 1 : 2);
    const dg = Math.max(-1.0, Math.min(1.0, safeNum(state.rubricSnapshot.deltaG, 0)));
    const delta = phase * 0.65 + dg * 3.1;
    const rx = w * 0.38;
    const ry = h * 0.36;

    for (let i = 0; i <= LISSAJOUS_SEGS; i++) {
      const th = (i / LISSAJOUS_SEGS) * Math.PI * 2;
      liss.xs[i] = w * 0.5 + Math.sin(a * th + delta) * rx;
      liss.ys[i] = h * 0.5 + Math.sin(b * th) * ry;
    }

    ctx.strokeStyle = mode === "CONSERVE" ? palette.warn : (mode === "AFTERBURNER" ? palette.info : palette.ok);
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    ctx.moveTo(liss.xs[0], liss.ys[0]);
    for (let i = 1; i <= LISSAJOUS_SEGS; i++) {
      ctx.lineTo(liss.xs[i], liss.ys[i]);
    }
    ctx.stroke();

    const idx = Math.floor(((phase * 0.35) % 1) * LISSAJOUS_SEGS);
    ctx.fillStyle = palette.accent;
    ctx.fillRect(liss.xs[idx] - 1.5, liss.ys[idx] - 1.5, 3, 3);
  }

  function renderToolbarPulse(phase) {
    if (!dialEls || !dialEls.pulseLine) return;
    for (let i = 0; i < 13; i++) {
      const x = i * 3;
      const env = Math.exp(-Math.pow((i - 6) / 2.2, 2));
      const y = 7 - Math.sin(i * 1.45 - phase * 4.2) * (1.2 + env * 4.6);
      pulsePtsBuf[i] = `${x},${y.toFixed(1)}`;
    }
    dialEls.pulseLine.setAttribute("points", pulsePtsBuf.join(" "));
    if (dialEls.pulsePip) {
      const pipI = Math.floor(((phase * 1.1) % 1) * 12);
      const env = Math.exp(-Math.pow((pipI - 6) / 2.2, 2));
      const py = 7 - Math.sin(pipI * 1.45 - phase * 4.2) * (1.2 + env * 4.6);
      dialEls.pulsePip.setAttribute("cx", String(pipI * 3));
      dialEls.pulsePip.setAttribute("cy", py.toFixed(1));
    }
  }

  function setKineticBadge(active) {
    const pill = $("tlKineticStatus");
    const txt = $("tlKineticStatusText");
    if (pill) pill.dataset.active = active ? "1" : "0";
    if (txt) txt.textContent = reduceMotionQuery.matches ? "STATIC" : (active ? "60HZ SYNC" : "IDLE");
  }

  function renderStaticInstrumentsOnce() {
    initStaticDials();
    readPaletteFromCss();
    resizeToyAndScope();
    if (!toy.seeded) syncToyWeightsFromUsage(false);
    if (toy.mode !== "merkaba") {
      // Prime deterministic resting frame
      for (let i = 0; i < 18; i++) stepToyPhysics(0.032, 0.9 + i * 0.032);
      renderToyCanvas(1.4);
    }
    renderLissajousScope(1.4);
    renderToolbarPulse(1.4);
    stepCounters(performance.now(), 0.05);
    updateToyHudLabels();
    setKineticBadge(false);
  }

  function shouldRunKineticLoop() {
    return (
      state.deck === "lab" &&
      !isAnyBlockingModalOpen() &&
      !document.hidden &&
      !state.hostOccluded &&
      !document.body.classList.contains("is-occluded") &&
      !reduceMotionQuery.matches
    );
  }

  function stopKineticLoop() {
    if (kineticRafId) {
      cancelAnimationFrame(kineticRafId);
      kineticRafId = 0;
    }
    kineticLastTs = 0;
    setKineticBadge(false);
  }

  function syncKineticLoop() {
    if (!shouldRunKineticLoop()) {
      stopKineticLoop();
      return;
    }
    if (!kineticRafId) {
      kineticLastTs = 0;
      setKineticBadge(true);
      kineticRafId = requestAnimationFrame(kineticTick);
    }
  }

  function kineticTick(ts) {
    if (!shouldRunKineticLoop()) {
      kineticRafId = 0;
      setKineticBadge(false);
      return;
    }
    const rawDt = kineticLastTs ? (ts - kineticLastTs) / 1000 : 0.016;
    const dt = Math.min(Math.max(rawDt, 0.001), 0.05);
    kineticLastTs = ts;
    kineticPhase += dt;

    const countersMoving = stepCounters(ts, dt);
    const isMerkaba = toy.mode === "merkaba";
    const activeInteraction = countersMoving || (!isMerkaba && (toy.ptrActive || toy.shockAlpha > 0.01 || toy.mode === "swarm" || toy.mode === "phase"));

    // Throttle idle background rendering to ~30fps when no interaction/counter lerp is active
    const shouldDraw = activeInteraction || (ts - lastIdleDrawTs >= 33);
    if (shouldDraw) {
      lastIdleDrawTs = ts;
      if (!isMerkaba && state.toyVisible && toyCtx) {
        stepToyPhysics(dt, kineticPhase);
        renderToyCanvas(kineticPhase);
        if (ts - toy.lastTelemetryUpdate > 240) {
          toy.lastTelemetryUpdate = ts;
          updateToyHudLabels();
        }
      }
      renderLissajousScope(kineticPhase);
      renderToolbarPulse(kineticPhase);
    }
    kineticRafId = requestAnimationFrame(kineticTick);
  }

  function bindToyControls() {
    const modeGroup = $("tlToyModeGroup");
    if (modeGroup) {
      modeGroup.addEventListener("click", (ev) => {
        const btn = ev.target.closest("[data-toy-mode]");
        if (!btn) return;
        setToyMode(btn.dataset.toyMode);
      });
    }

    const polBtn = $("tlToyPolarityBtn");
    if (polBtn) {
      polBtn.addEventListener("click", () => {
        toy.polarity = toy.polarity > 0 ? -1 : 1;
        polBtn.dataset.polarity = toy.polarity > 0 ? "attract" : "repel";
        polBtn.textContent = toy.polarity > 0 ? "POLARITY: ATTRACT" : "POLARITY: REPEL";
        updateToyHudLabels();
        if (reduceMotionQuery.matches) renderStaticInstrumentsOnce();
      });
    }

    const driveRange = $("tlToyDriveRange");
    const driveVal = $("tlToyDriveVal");
    if (driveRange) {
      driveRange.addEventListener("input", () => {
        toy.drive = Math.max(0.2, Math.min(2.4, safeNum(driveRange.value, 1.0)));
        if (driveVal) driveVal.textContent = toy.drive.toFixed(2);
        updateToyHudLabels();
        if (reduceMotionQuery.matches) renderStaticInstrumentsOnce();
      });
    }

    const harmRange = $("tlToyHarmonicRange");
    const harmVal = $("tlToyHarmonicVal");
    if (harmRange) {
      harmRange.addEventListener("input", () => {
        toy.harmonic = Math.max(1, Math.min(12, Math.round(safeNum(harmRange.value, 5))));
        if (harmVal) harmVal.textContent = String(toy.harmonic);
        updateToyHudLabels();
        if (reduceMotionQuery.matches) renderStaticInstrumentsOnce();
      });
    }

    $("tlToyImpulseBtn")?.addEventListener("click", () => triggerToyImpulse(0.5, 0.5));
    $("tlToyReseedBtn")?.addEventListener("click", () => {
      syncToyWeightsFromUsage(true);
      if (reduceMotionQuery.matches) renderStaticInstrumentsOnce();
    });
    $("tlToySyncFeedBtn")?.addEventListener("click", () => fetchToys({ refresh: true }));
    $("tlInlineToyList")?.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-toy-href]");
      if (btn) loadToyHref(btn.dataset.toyHref);
    });
    $("tlToyStageExpandBtn")?.addEventListener("click", () => {
      state.stageExpanded = !state.stageExpanded;
      const stageEl = $("tlToyStage");
      const expandBtn = $("tlToyStageExpandBtn");
      if (stageEl) stageEl.classList.toggle("is-expanded", state.stageExpanded);
      if (expandBtn) {
        expandBtn.setAttribute("aria-pressed", String(state.stageExpanded));
        expandBtn.textContent = state.stageExpanded ? "COLLAPSE \u2921" : "EXPAND \u2922";
      }
      if (toy.mode === "merkaba") {
        syncMerkabaTheme();
        try {
          $("tlToyMerkabaFrame")?.contentWindow?.dispatchEvent(new Event("resize"));
        } catch (_) {}
      } else {
        resizeToyAndScope();
        if (reduceMotionQuery.matches) renderStaticInstrumentsOnce();
      }
    });
    $("tlToyMerkabaFrame")?.addEventListener("load", syncMerkabaTheme);

    const stage = $("tlToyStage");
    if (stage) {
      const updatePtr = (ev) => {
        const r = stage.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return;
        toy.ptrX = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
        toy.ptrY = Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height));
      };
      stage.addEventListener("pointerenter", (ev) => {
        if (toy.mode === "merkaba") return;
        toy.ptrActive = true;
        updatePtr(ev);
      });
      stage.addEventListener("pointermove", (ev) => {
        if (toy.mode === "merkaba") return;
        toy.ptrActive = true;
        updatePtr(ev);
      });
      stage.addEventListener("pointerdown", (ev) => {
        if (toy.mode === "merkaba") return;
        toy.ptrActive = true;
        toy.ptrDown = true;
        updatePtr(ev);
        triggerToyImpulse(toy.ptrX, toy.ptrY);
      });
      stage.addEventListener("pointerup", () => { toy.ptrDown = false; });
      stage.addEventListener("pointerleave", () => { toy.ptrActive = false; toy.ptrDown = false; });

      if (typeof ResizeObserver === "function") {
        const ro = new ResizeObserver(() => {
          if (state.deck === "lab") {
            if (toy.mode === "merkaba") {
              syncMerkabaTheme();
              try {
                $("tlToyMerkabaFrame")?.contentWindow?.dispatchEvent(new Event("resize"));
              } catch (_) {}
            } else {
              resizeToyAndScope();
              if (reduceMotionQuery.matches) renderStaticInstrumentsOnce();
            }
          }
        });
        ro.observe(stage);
      }

      if (typeof IntersectionObserver === "function") {
        const io = new IntersectionObserver((entries) => {
          state.toyVisible = entries.some((e) => e.isIntersecting);
        }, { threshold: 0.05 });
        io.observe(stage);
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Glance View (GM-01 Vernier Gauge + Visibility-Gated 5s Poller) & Phone Tabs
  // ---------------------------------------------------------------------------
  const GLANCE_POLL_MS = 5000;
  const PHONE_TABS = ["glance", "context", "flight", "more"];
  const phoneMediaQuery = window.matchMedia("(max-width: 480px)");
  const glanceState = {
    tab: "glance",
    timer: null,
    inFlight: false,
    lastData: null,
  };

  function isGlanceUrlView() {
    const view = (new URLSearchParams(window.location.search).get("view") || "").toLowerCase();
    return view === "glance";
  }

  function isGlanceActive() {
    if (document.body.dataset.view === "glance") return true;
    return phoneMediaQuery.matches && state.deck === "lab" && glanceState.tab === "glance";
  }

  function formatGlanceTokens(n) {
    const val = Number(n) || 0;
    if (val >= 1000) return `${(val / 1000).toFixed(val >= 10000 ? 0 : 1)}K`;
    return String(Math.round(val));
  }

  function renderGlanceGauge(pct, gate) {
    const svg = $("tlGlanceGaugeSvg");
    if (!svg) return;
    const clamped = Math.max(0, Math.min(1, (Number(pct) || 0) / 100));
    const cx = 78;
    const cy = 78;
    const r = 62;
    const startDeg = 135;
    const sweepDeg = 270;
    const toRad = (deg) => (deg * Math.PI) / 180;
    const pt = (deg, rad) => [
      (cx + Math.cos(toRad(deg)) * rad).toFixed(2),
      (cy + Math.sin(toRad(deg)) * rad).toFixed(2),
    ];
    const arcPath = (a0, a1, rad) => {
      const span = Math.max(0.01, a1 - a0);
      const [x0, y0] = pt(a0, rad);
      const [x1, y1] = pt(a1, rad);
      const large = span > 180 ? 1 : 0;
      return `M ${x0} ${y0} A ${rad} ${rad} 0 ${large} 1 ${x1} ${y1}`;
    };

    const g = String(gate || "ok").toLowerCase();
    const activeColor =
      g === "hard" || g === "lock"
        ? "var(--tl-danger, #ff3300)"
        : g === "approach"
          ? "var(--tl-accent, #f59e0b)"
          : "var(--tl-ok, #5ee39b)";

    let ticks = "";
    const totalTicks = 36;
    for (let i = 0; i <= totalTicks; i++) {
      const frac = i / totalTicks;
      const deg = startDeg + sweepDeg * frac;
      const major = i % 6 === 0;
      const r1 = r - 7;
      const r2 = r1 - (major ? 8 : 4);
      const [x1, y1] = pt(deg, r1);
      const [x2, y2] = pt(deg, r2);
      const lit = clamped > 0 && frac <= clamped;
      const stroke = lit ? activeColor : "rgba(255,255,255,0.16)";
      ticks += `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${stroke}" stroke-width="${major ? 1.5 : 1}" />`;
    }

    const bgArc = arcPath(startDeg, startDeg + sweepDeg, r);
    const fgArc =
      clamped > 0.002
        ? `<path d="${arcPath(startDeg, startDeg + sweepDeg * clamped, r)}" fill="none" stroke="${activeColor}" stroke-width="5" stroke-linecap="butt" />`
        : "";
    svg.innerHTML =
      `<path d="${bgArc}" fill="none" stroke="rgba(255,255,255,0.10)" stroke-width="5" stroke-linecap="butt" />` +
      fgArc +
      ticks;
  }

  function renderGlancePayload(data) {
    if (!data || typeof data !== "object") return;
    glanceState.lastData = data;
    const main = data.main && typeof data.main === "object" ? data.main : {};
    const subs = data.subagents && typeof data.subagents === "object" ? data.subagents : {};
    const alerts = data.alerts && typeof data.alerts === "object" ? data.alerts : {};

    const gate = String(main.gate || "ok").toLowerCase();
    const pct = Number(main.pct) || 0;
    const ctx = Number(main.ctx) || 0;
    const lock = Number(main.lock) || 0;
    const family = String(main.family || "OTHER").toUpperCase();
    const win = main.window ? formatGlanceTokens(main.window) : "—";

    const card = $("tlGlanceCard");
    if (card) card.dataset.gate = gate;

    const badge = $("tlGlanceGateBadge");
    if (badge) {
      badge.dataset.gate = gate;
      badge.textContent = gate.toUpperCase();
      badge.className =
        gate === "hard" || gate === "lock"
          ? "tl-badge is-danger"
          : gate === "approach"
            ? "tl-badge is-warn"
            : "tl-badge is-live";
    }

    const elPct = $("tlGlancePct");
    if (elPct) elPct.textContent = `${pct.toFixed(1)}%`;

    const elRatio = $("tlGlanceRatio");
    if (elRatio) {
      elRatio.textContent = lock > 0
        ? `${formatGlanceTokens(ctx)} / ${formatGlanceTokens(lock)}`
        : `${formatGlanceTokens(ctx)} / —`;
    }

    const elTitle = $("tlGlanceChatTitle");
    if (elTitle) {
      const titleText = String(main.title || "").trim();
      elTitle.textContent = titleText || (main.cid ? `SESSION // ${main.cid}` : "STANDBY // AWAITING TELEMETRY");
    }

    const elFam = $("tlGlanceFamily");
    if (elFam) elFam.textContent = family;
    const elGate = $("tlGlanceGateText");
    if (elGate) elGate.textContent = `GATE: ${gate.toUpperCase()}`;
    const elWin = $("tlGlanceWindow");
    if (elWin) elWin.textContent = `WIN: ${win}`;

    const elSubs = $("tlGlanceSubs");
    if (elSubs) elSubs.textContent = String(Number(subs.active) || 0);
    const elSent = $("tlGlanceAlertsSent");
    if (elSent) elSent.textContent = String(Number(alerts.sent) || 0);
    const elFail = $("tlGlanceAlertsFail");
    if (elFail) elFail.textContent = String(Number(alerts.failed) || 0);

    renderGlanceGauge(pct, gate);
  }

  async function pollGlanceOnce() {
    if (glanceState.inFlight || window.location.protocol === "file:") return;
    if (document.visibilityState !== "visible") return;
    glanceState.inFlight = true;
    try {
      const data = await fetchJson("/api/glance", 3500);
      renderGlancePayload(data);
    } catch (_) {
      // Keep last known readout if offline
    } finally {
      glanceState.inFlight = false;
    }
  }

  function stopGlancePolling() {
    if (glanceState.timer) {
      clearInterval(glanceState.timer);
      glanceState.timer = null;
    }
  }

  function syncGlancePolling(immediate = false) {
    const shouldPoll = isGlanceActive() && document.visibilityState === "visible";
    if (!shouldPoll) {
      stopGlancePolling();
      return;
    }
    if (immediate || !glanceState.lastData) {
      pollGlanceOnce();
    }
    if (!glanceState.timer) {
      glanceState.timer = setInterval(() => {
        if (document.visibilityState === "visible" && isGlanceActive()) {
          pollGlanceOnce();
        } else {
          stopGlancePolling();
        }
      }, GLANCE_POLL_MS);
    }
  }

  function setPhoneTab(nextTab, opts = {}) {
    const tab = PHONE_TABS.includes(nextTab) ? nextTab : "glance";
    glanceState.tab = tab;
    document.body.dataset.phoneTab = tab;

    const bar = $("phoneTabBar");
    if (bar) {
      bar.querySelectorAll('[role="tab"]').forEach((btn) => {
        const active = btn.dataset.phoneTab === tab;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", String(active));
        btn.setAttribute("tabindex", active ? "0" : "-1");
      });
    }

    if (tab !== "glance" && document.body.dataset.view === "glance") {
      delete document.body.dataset.view;
    }

    if (opts.activateDeck !== false && state.deck !== "lab") {
      setDeck("lab", { updateUrl: false, animate: false });
    }
    if (tab === "more" && state.deck === "lab") {
      resizeToyAndScope();
      syncKineticLoop();
    }
    syncGlancePolling(tab === "glance");
  }

  function showAlertStrip(payload) {
    const strip = $("tlAlertStrip");
    if (!strip) return;
    const p = payload && typeof payload === "object" ? payload : {};
    const tagEl = $("tlAlertTag");
    const msgEl = $("tlAlertMsg");
    const isSubagentFinish = p.kind === "subagent_finish";
    const ctxRaw = p.context_tokens ?? p.ctx ?? p.final_ctx;
    const lockRaw = p.lock_limit ?? p.lock;
    const hasCtx = typeof ctxRaw === "number" && Number.isFinite(ctxRaw);
    const hasLock = typeof lockRaw === "number" && Number.isFinite(lockRaw) && lockRaw > 0;

    if (isSubagentFinish) {
      const parts = ["SUBAGENT FINISHED"];
      if (p.family) parts.push(String(p.family).toUpperCase());
      if (hasCtx) parts.push(formatGlanceTokens(ctxRaw));
      if (typeof p.duration_ms === "number" && Number.isFinite(p.duration_ms) && p.duration_ms >= 0) {
        const sec = p.duration_ms / 1000;
        parts.push(`${sec.toFixed(sec >= 10 ? 0 : 1)}s`);
      }
      if (p.title) parts.push(String(p.title));
      if (tagEl) tagEl.textContent = "DONE";
      if (msgEl) msgEl.textContent = parts.join(" · ");
      strip.hidden = false;
      return;
    }

    const kind = String(p.gate || p.kind || p.level || "ALERT").toUpperCase();
    const parts = [];
    if (p.family) parts.push(String(p.family).toUpperCase());
    if (p.message) parts.push(String(p.message));
    else if (p.title) parts.push(String(p.title));
    if (hasCtx && hasLock) {
      parts.push(`${formatGlanceTokens(ctxRaw)}/${formatGlanceTokens(lockRaw)}`);
    } else if (hasCtx) {
      parts.push(formatGlanceTokens(ctxRaw));
    }
    if (tagEl) tagEl.textContent = kind;
    if (msgEl) msgEl.textContent = parts.length ? parts.join(" · ") : "CONTEXT GATE ALERT";
    strip.hidden = false;
  }

  // ---------------------------------------------------------------------------
  // Event Wiring
  // ---------------------------------------------------------------------------
  function bindEvents() {
    bindToyControls();
    $("deckFlipBtn")?.addEventListener("click", () => {
      setDeck(state.deck === "lab" ? "hud" : "lab");
    });
    $("hudUpdateApplyBtn")?.addEventListener("click", () => {
      applyAppUpdate();
    });
    const cohortBar = $("tlCohortWindowBar");
    if (cohortBar) {
      cohortBar.addEventListener("click", (ev) => {
        const btn = ev.target.closest(".tl-win-btn[data-window]");
        if (!btn) return;
        const win = btn.dataset.window;
        if (!VALID_COHORT_WINDOWS.includes(win)) return;
        state.cohortWindow = win;
        saveCohortWindow(win);
        syncCohortWindowUI();
        triggerScramble();
        stepCounters(performance.now(), 1);
        if (state.demoActive && !state.hasLiveData) {
          state.usage = buildDemoUsagePayload();
          renderOverview();
        }
        refreshTokenLabData({ force: true });
      });
    }
    $("tlAlertDismiss")?.addEventListener("click", () => {
      const strip = $("tlAlertStrip");
      if (strip) strip.hidden = true;
    });
    window.addEventListener("kestrel:alert", (ev) => {
      showAlertStrip(ev.detail || {});
    });

    const phoneTabBar = $("phoneTabBar");
    if (phoneTabBar) {
      phoneTabBar.addEventListener("click", (ev) => {
        const btn = ev.target.closest('[role="tab"][data-phone-tab]');
        if (!btn) return;
        setPhoneTab(btn.dataset.phoneTab, { activateDeck: true });
      });
      phoneTabBar.addEventListener("keydown", (ev) => {
        const tabs = Array.from(phoneTabBar.querySelectorAll('[role="tab"][data-phone-tab]'));
        if (!tabs.length) return;
        const curIdx = tabs.indexOf(document.activeElement);
        if (ev.key === "ArrowRight" || ev.key === "ArrowLeft" || ev.key === "Home" || ev.key === "End") {
          ev.preventDefault();
          let nextIdx = curIdx >= 0 ? curIdx : 0;
          if (ev.key === "ArrowRight") nextIdx = (nextIdx + 1) % tabs.length;
          else if (ev.key === "ArrowLeft") nextIdx = (nextIdx - 1 + tabs.length) % tabs.length;
          else if (ev.key === "Home") nextIdx = 0;
          else if (ev.key === "End") nextIdx = tabs.length - 1;
          tabs[nextIdx].focus();
        } else if ((ev.key === "Enter" || ev.key === " ") && curIdx >= 0) {
          ev.preventDefault();
          setPhoneTab(tabs[curIdx].dataset.phoneTab, { activateDeck: true });
        }
      });
    }

    if (typeof phoneMediaQuery.addEventListener === "function") {
      phoneMediaQuery.addEventListener("change", () => {
        syncGlancePolling(false);
      });
    }
    $("footerToyBtn")?.addEventListener("click", activateInlineMerkabaToy);
    $("creditsBtn")?.addEventListener("click", openCreditsModal);

    $("tlRefreshBtn")?.addEventListener("click", () => refreshTokenLabData({ force: true }));

    renderQuickConnectCard();
    syncDemoAndQuickConnectUI();

    $("tlDemoToggleBtn")?.addEventListener("click", () => {
      if (state.demoActive) {
        setDemoDismissed(true);
        clearDemoToCleanState();
      } else {
        setDemoDismissed(false);
        applyDemoPreview();
      }
    });

    $("tlDemoExitBtn")?.addEventListener("click", () => {
      setDemoDismissed(true);
      clearDemoToCleanState();
    });

    const toggleQuickConnect = () => {
      state.quickConnectOpen = !state.quickConnectOpen;
      state.quickConnectManual = true;
      renderQuickConnectCard();
      syncDemoAndQuickConnectUI();
    };
    $("tlDemoConnectBtn")?.addEventListener("click", toggleQuickConnect);
    $("tlQuickConnectToggleBtn")?.addEventListener("click", toggleQuickConnect);

    $("tlQuickConnectCloseBtn")?.addEventListener("click", () => {
      state.quickConnectOpen = false;
      state.quickConnectManual = true;
      syncDemoAndQuickConnectUI();
    });

    $("tlQuickConnectCard")?.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-qc-copy]");
      if (!btn) return;
      copyCommandText(btn.dataset.qcCopy || "", btn);
    });

    window.addEventListener("kestrel:live-event", () => {
      if (state.demoActive) {
        refreshTokenLabData({ force: true });
      }
    });

    $("tlCopySnippetBtn")?.addEventListener("click", async () => {
      const btn = $("tlCopySnippetBtn");
      const text = $("tlPushSnippet")?.textContent || "";
      if (!text) return;
      await copyCommandText(text, btn);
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

    ["trajectoryModal", "creditsDisclosureModal"].forEach((id) => {
      const dlg = $(id);
      if (!dlg) return;
      dlg.addEventListener("click", (ev) => {
        if (ev.target === dlg) closeDialog(dlg);
      });
      dlg.addEventListener("close", syncHudPause);
      dlg.addEventListener("cancel", syncHudPause);
    });

    // Global Deck & Modal Hotkeys (Alt+F flip, Alt+1 HUD, Alt+2 Lab, Alt+5 Inline 3D Merkaba, Esc closes dialog)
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
        } else if (ev.key === "f" || ev.key === "F") {
          ev.preventDefault();
          setDeck(state.deck === "lab" ? "hud" : "lab");
        } else if (ev.key === "5") {
          ev.preventDefault();
          activateInlineMerkabaToy();
        }
      }
    });

    window.addEventListener("hashchange", () => {
      const hash = (window.location.hash || "").toLowerCase();
      if (hash === "#lab") setDeck("lab", { updateUrl: false });
      else if (hash === "#hud") setDeck("hud", { updateUrl: false });
      else if (!hash && state.deck === "lab" && !shouldAutoSelectLabByLocation()) {
        setDeck("hud", { updateUrl: false });
      }
    });

    // Chain host visibility hook cleanly (preserving HUD's original handler)
    const prevHostVis = window.__setKestrelHostVisibility;
    window.__setKestrelHostVisibility = (payload = {}) => {
      if (typeof payload.occluded === "boolean") state.hostOccluded = payload.occluded;
      if (typeof payload.focused === "boolean") state.hostFocused = payload.focused;
      if (typeof prevHostVis === "function") prevHostVis(payload);
      if (state.deck === "lab") {
        resizeToyAndScope();
        syncKineticLoop();
      }
    };

    document.addEventListener("visibilitychange", () => {
      syncKineticLoop();
      syncGlancePolling(document.visibilityState === "visible");
    });
    window.addEventListener("focus", () => {
      state.hostFocused = true;
      if (state.deck === "lab") {
        resizeToyAndScope();
        syncKineticLoop();
      }
    });
    window.addEventListener("blur", () => {
      state.hostFocused = false;
      if (state.deck === "lab") resizeToyAndScope();
    });

    if (typeof MutationObserver === "function") {
      const mo = new MutationObserver(() => {
        readPaletteFromCss();
        syncMerkabaTheme();
        if (state.deck === "lab" && reduceMotionQuery.matches) {
          if (toy.mode !== "merkaba") renderToyCanvas(1.4);
          renderLissajousScope(1.4);
        }
      });
      mo.observe(document.body, { attributes: true, attributeFilter: ["data-theme", "class"] });
    }
  }

  function init() {
    initStaticDials();
    syncCohortWindowUI();
    renderGlanceGauge(0, "ok");
    readPaletteFromCss();
    bindEvents();
    const glanceUrl = isGlanceUrlView();
    const hash = (window.location.hash || "").toLowerCase();
    const viewParam = (new URLSearchParams(window.location.search).get("view") || "").toLowerCase();
    const explicitHud = hash === "#hud" || viewParam === "hud";
    const startPhoneGlance = phoneMediaQuery.matches && !explicitHud;
    const startInLab = glanceUrl || startPhoneGlance || shouldAutoSelectLabByLocation();
    if (glanceUrl) {
      document.body.dataset.view = "glance";
    }
    setPhoneTab("glance", { activateDeck: false });
    setDeck(startInLab ? "lab" : "hud", { updateUrl: false, animate: false });
    state.deckReady = true;
    syncGlancePolling(glanceUrl || startPhoneGlance);
    if (!startInLab) {
      detectStandaloneLabMode();
    }
    setTimeout(checkForAppUpdate, 1500);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
