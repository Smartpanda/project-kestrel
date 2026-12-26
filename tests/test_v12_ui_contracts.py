"""Contract tests for Project Kestrel v1.2 UI: cohort window, Delta_G normalization, update badge."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = ROOT / "app" / "index.html"
TOKEN_LAB_JS = ROOT / "app" / "token-lab-ui.js"


def _extract_js_function(source: str, func_name: str) -> str:
    """Extract a top-level (possibly async) JS function declaration using brace matching."""
    match = re.search(rf"(?:async\s+)?function\s+{re.escape(func_name)}\s*\(", source)
    if not match:
        raise AssertionError(f"Could not find JS function {func_name}")
    start = match.start()
    paren_depth = 0
    idx = match.end() - 1
    while idx < len(source):
        ch = source[idx]
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
            if paren_depth == 0:
                idx += 1
                break
        idx += 1
    brace_start = source.find("{", idx)
    if brace_start == -1:
        raise AssertionError(f"Could not find opening brace for JS function {func_name}")
    depth = 0
    in_str: str | None = None
    escaped = False
    for idx in range(brace_start, len(source)):
        ch = source[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"Unclosed braces in JS function {func_name}")


class TestV12UiContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = INDEX_HTML.read_text(encoding="utf-8")
        cls.js = TOKEN_LAB_JS.read_text(encoding="utf-8")
        style_m = re.search(
            r'<style\s+id="kestrelV12Styles">(.*?)</style>',
            cls.html,
            flags=re.DOTALL,
        )
        cls.v12_css = style_m.group(1) if style_m else ""

    def test_cohort_window_dom_and_defaults(self) -> None:
        bar_m = re.search(
            r'<div[^>]*id="tlCohortWindowBar"[^>]*>(.*?)</div>',
            self.html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(bar_m, "Missing #tlCohortWindowBar in app/index.html")
        bar_html = bar_m.group(0)
        self.assertIn('class="tl-win-bar"', bar_html)
        self.assertIn('role="group"', bar_html)
        self.assertIn('aria-label="Cohort Window"', bar_html)

        for win in ("24h", "7d", "30d", "all"):
            btn_m = re.search(
                rf'<button[^>]*class="tl-win-btn[^"]*"[^>]*data-window="{win}"[^>]*>',
                bar_html,
            )
            self.assertIsNotNone(btn_m, f"Missing .tl-win-btn[data-window={win!r}]")
            tag = btn_m.group(0)
            if win == "7d":
                self.assertIn("is-active", tag)
                self.assertIn('aria-pressed="true"', tag)
            else:
                self.assertNotIn("is-active", tag)
                self.assertIn('aria-pressed="false"', tag)

        self.assertIn('id="tlCohortBadge"', self.html)
        self.assertIn("7D COHORT", self.html)

        sec_m = re.search(
            r'<section[^>]*id="tlOverviewSection"[^>]*>.*?</section>',
            self.html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(sec_m)
        sec_html = sec_m.group(0)
        self.assertIn('class="tl-sec-head-meta"', sec_html)
        self.assertIn("tlCohortWindowBar", sec_html)
        self.assertIn("tlCohortBadge", sec_html)
        self.assertIn(
            "CONTEXT ENVELOPE LOCKS: 65K TARGET · 85K WARN · 110K SUB · 120K HARD",
            sec_html,
        )

    def test_hud_update_badge_dom_inside_topbar(self) -> None:
        topbar_m = re.search(
            r'<header\s+class="top-bar">(.*?)</header>',
            self.html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(topbar_m, "Missing <header class='top-bar'>")
        topbar = topbar_m.group(1)

        badge_m = re.search(
            r'<div[^>]*id="hudUpdateBadge"[^>]*>(.*?)</div>',
            topbar,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(badge_m, "Missing #hudUpdateBadge inside .top-bar")
        badge_open = badge_m.group(0).split(">", 1)[0]
        self.assertIn("hidden", badge_open)
        self.assertIn('aria-live="polite"', badge_open)
        self.assertIn('id="hudUpdateVer"', badge_m.group(1))
        self.assertIn('id="hudUpdateApplyBtn"', badge_m.group(1))
        self.assertIn('id="hudUpdateStatus"', badge_m.group(1))

        link_m = re.search(r'<a[^>]*id="hudUpdateReleaseLink"[^>]*>', badge_m.group(1))
        self.assertIsNotNone(link_m, "Missing #hudUpdateReleaseLink")
        link_tag = link_m.group(0)
        self.assertIn('target="_blank"', link_tag)
        self.assertIn('rel="noopener noreferrer"', link_tag)
        self.assertIn("hidden", link_tag)

        # Ensure #hudUpdateBadge sits immediately after #sseStatus inside .brand-cluster
        sse_idx = topbar.find('id="sseStatus"')
        badge_idx = topbar.find('id="hudUpdateBadge"')
        controls_idx = topbar.find('class="controls-cluster"')
        self.assertGreater(sse_idx, -1)
        self.assertGreater(badge_idx, sse_idx)
        self.assertGreater(controls_idx, badge_idx)

    def test_helios_fui_css_invariants_and_no_popups(self) -> None:
        link_idx = self.html.find('<link rel="stylesheet" href="/token-lab-ui.css">')
        style_idx = self.html.find('<style id="kestrelV12Styles">')
        self.assertGreater(link_idx, -1)
        self.assertGreater(style_idx, link_idx, "kestrelV12Styles must follow token-lab-ui.css")

        self.assertIn("border-radius: 0;", self.v12_css)
        self.assertIn("font-variant-numeric: tabular-nums;", self.v12_css)
        self.assertIn("rgba(245, 158, 11, 0.55)", self.v12_css)
        self.assertIn("transition: none;", self.v12_css)
        self.assertRegex(
            self.v12_css,
            r"#hudUpdateBadge\[hidden\],\s*#hudUpdateBadge\s+\[hidden\]\s*\{\s*display:\s*none\s*!important;",
        )
        self.assertNotIn("scale(", self.v12_css)
        self.assertNotIn("@keyframes", self.v12_css)

        for bp in ("1728px", "1540px", "1460px", "1380px", "1280px"):
            self.assertIn(f"max-width: {bp}", self.v12_css, f"Missing responsive breakpoint {bp}")

        # Verify .hud-upd-status compaction breakpoints & flex shrink guards
        self.assertRegex(self.v12_css, r"\.hud-upd-act\s*\{[^}]*flex-shrink:\s*0;", )
        self.assertRegex(self.v12_css, r"\.hud-upd-act\s*\{[^}]*white-space:\s*nowrap;", )
        self.assertRegex(self.v12_css, r"\.hud-update-badge\s*\{[^}]*min-width:\s*0;", )
        for bp, max_w in (("1460px", "112px"), ("1380px", "88px"), ("1280px", "76px")):
            m = re.search(rf"@media\s*\(max-width:\s*{bp}\)\s*\{{(.*?)\n  \}}", self.v12_css, flags=re.DOTALL)
            self.assertIsNotNone(m, f"Could not extract @media (max-width: {bp})")
            self.assertIn(f"max-width: {max_w}", m.group(1), f"Missing .hud-upd-status max-width: {max_w} at {bp}")
            self.assertNotIn("display: none", m.group(1), f"Must not hide controls at {bp}")

        # Must never hide core top-bar controls in v12 styles
        for core_id in ("#deckFlipBtn", "#btnTheme", "#btnMute", "#btnDroneMute", "#sfxVolWrap", "#btnReset"):
            self.assertNotIn(core_id, self.v12_css)

        # No native modal popups in token-lab-ui.js
        self.assertNotRegex(self.js, r"(?<!\w)(?:window\.)?alert\s*\(")
        self.assertNotRegex(self.js, r"(?<!\w)(?:window\.)?confirm\s*\(")

    def test_delta_g_legacy_and_normalized_equivalence(self) -> None:
        cases = [
            (0.24, 24, 0.24),
            (-0.35, -35, -0.35),
            (1.0, 100, 1.0),
            (150, 1.5, 1.0),
            (-150, -1.5, -1.0),
            (0, 0, 0.0),
        ]

        if shutil.which("node"):
            safe_num_src = _extract_js_function(self.js, "safeNum")
            extract_src = _extract_js_function(self.js, "extractRubric")
            script = f"""
{safe_num_src}
{extract_src}
const makeUsage = (val, legacyTop) => legacyTop
  ? {{ rubric_v2: {{ delta_g: val }} }}
  : {{ rubric_v2: {{ glide_path: {{ delta_g: val }} }} }};
const out = {{
  p024: extractRubric(makeUsage(0.24, false)).deltaG,
  p24: extractRubric(makeUsage(24, true)).deltaG,
  n035: extractRubric(makeUsage(-0.35, false)).deltaG,
  n35: extractRubric(makeUsage(-35, true)).deltaG,
  p1: extractRubric(makeUsage(1.0, false)).deltaG,
  p100: extractRubric(makeUsage(100, true)).deltaG,
  p150: extractRubric(makeUsage(150, true)).deltaG,
  n150: extractRubric(makeUsage(-150, true)).deltaG,
  zero: extractRubric(makeUsage(0, false)).deltaG,
  legacyGlideAlias: extractRubric({{ rubric_v2: {{ glide: {{ delta_g: -35, mode: "CONSERVE" }} }} }})
}};
console.log(JSON.stringify(out));
"""
            proc = subprocess.run(
                ["node", "-e", script],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            res = json.loads(proc.stdout.strip())
            self.assertAlmostEqual(res["p024"], res["p24"], places=6)
            self.assertAlmostEqual(res["p024"], 0.24, places=6)
            self.assertAlmostEqual(res["n035"], res["n35"], places=6)
            self.assertAlmostEqual(res["n035"], -0.35, places=6)
            self.assertAlmostEqual(res["p1"], res["p100"], places=6)
            self.assertAlmostEqual(res["p1"], 1.0, places=6)
            self.assertAlmostEqual(res["p150"], 1.0, places=6)
            self.assertAlmostEqual(res["n150"], -1.0, places=6)
            self.assertAlmostEqual(res["zero"], 0.0, places=6)
            self.assertAlmostEqual(res["legacyGlideAlias"]["deltaG"], -0.35, places=6)
            self.assertEqual(res["legacyGlideAlias"]["mode"], "CONSERVE")
        else:
            # Regex/logic fallback when node is unavailable
            self.assertIn("Math.abs(rawDeltaG) > 1.0 ? rawDeltaG / 100.0 : rawDeltaG", self.js)
            self.assertIn("Math.max(-1.0, Math.min(1.0, normDeltaG))", self.js)
            for norm, leg, expected in cases:
                for raw in (norm, leg):
                    n = raw / 100.0 if abs(raw) > 1.0 else raw
                    clamped = max(-1.0, min(1.0, n))
                    self.assertAlmostEqual(clamped, expected, places=6)

        # Glide dial & Bay-05 consumers must not peg at ±0.5
        self.assertNotIn("Math.max(-0.5, Math.min(0.5, rb.deltaG))", self.js)
        self.assertIn("dialEls.glide.target = Math.max(-1.0, Math.min(1.0, rb.deltaG))", self.js)
        self.assertIn("Math.max(-70, Math.min(70, g.current * 70))", self.js)
        self.assertNotIn("(g.current / 0.5) * 70", self.js)
        self.assertNotIn("Math.abs(dg) * 0.2", self.js)
        self.assertGreaterEqual(self.js.count("Math.abs(dg) * 0.14"), 2)

    def test_endpoints_persistence_and_status_strings(self) -> None:
        for token in (
            'COHORT_WINDOW_KEY = "kestrel.cohortWindow"',
            'VALID_COHORT_WINDOWS = ["24h", "7d", "30d", "all"]',
            'fetchJson("/api/usage?window=" + encodeURIComponent(reqWindow), 8000)',
            "fetchJson(`/api/usage?conversation=${encodeURIComponent(convId)}`, 8000)",
            'fetchJson("/api/update", 5000)',
            "setTimeout(checkForAppUpdate, 1500);",
            'fetch("/api/update"',
            'JSON.stringify({ action: "apply" })',
            'parsed.protocol === "https:"',
            "UPDATE_APPLY_TIMEOUT_MS = 45000",
            "CURRENT",
            "VERIFY SHA256",
            "RELOAD READY",
            "GIT DIRTY",
            "UPD BUSY",
            "UPD TIMEOUT",
            "UPD ERR",
            "LOCALHOST ONLY",
            "all_time_conversations",
        ):
            self.assertIn(token, self.js, f"Missing expected JS contract token: {token}")

        if shutil.which("node"):
            https_fn = _extract_js_function(self.js, "isSafeHttpsUrl")
            script = f"""
{https_fn}
console.log(JSON.stringify({{
  ok: isSafeHttpsUrl("https://github.com/org/repo/releases/tag/v1.2.0"),
  http: isSafeHttpsUrl("http://github.com/org/repo"),
  js: isSafeHttpsUrl("javascript:alert(1)"),
  data: isSafeHttpsUrl("data:text/html,hi"),
  empty: isSafeHttpsUrl(""),
  nonStr: isSafeHttpsUrl(null)
}}));
"""
            proc = subprocess.run(
                ["node", "-e", script],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            res = json.loads(proc.stdout.strip())
            self.assertTrue(res["ok"])
            self.assertFalse(res["http"])
            self.assertFalse(res["js"])
            self.assertFalse(res["data"])
            self.assertFalse(res["empty"])
            self.assertFalse(res["nonStr"])

    def test_update_badge_tooltips_and_apply_boundaries(self) -> None:
        if not shutil.which("node"):
            self.skipTest("node not installed")
        https_fn = _extract_js_function(self.js, "isSafeHttpsUrl")
        tt_fn = _extract_js_function(self.js, "setUpdateBadgeTooltips")
        badge_fn = _extract_js_function(self.js, "applyUpdateBadgeState")
        apply_fn = _extract_js_function(self.js, "applyAppUpdate")
        script = f"""
const UPDATE_APPLY_TIMEOUT_MS = 45000;
function makeEl(id) {{
  const attrs = {{}};
  return {{
    id, hidden: false, disabled: false, textContent: "", title: "", href: "",
    target: "", rel: "", dataset: {{}},
    setAttribute(k, v) {{ attrs[k] = String(v); }},
    getAttribute(k) {{ return attrs[k] ?? null; }},
  }};
}}
const els = {{
  hudUpdateBadge: makeEl("hudUpdateBadge"),
  hudUpdateVer: makeEl("hudUpdateVer"),
  hudUpdateApplyBtn: makeEl("hudUpdateApplyBtn"),
  hudUpdateReleaseLink: makeEl("hudUpdateReleaseLink"),
  hudUpdateStatus: makeEl("hudUpdateStatus"),
}};
const $ = (id) => els[id] || null;
const state = {{
  applyingUpdate: false,
  updateInfo: {{ latest_version: "1.2.1", release_url: "https://github.com/org/repo/releases/tag/v1.2.1" }},
}};
let fetchImpl = async () => ({{ ok: true, status: 200, json: async () => ({{ ok: true }}) }});
const fetch = (url, opts) => fetchImpl(url, opts);
const window = {{ location: {{ reload() {{}} }} }};

{https_fn}
{tt_fn}
{badge_fn}
{apply_fn}

(async () => {{
  const snap = () => ({{
    applying: state.applyingUpdate,
    badgeHidden: els.hudUpdateBadge.hidden,
    badgeTitle: els.hudUpdateBadge.title,
    badgeAria: els.hudUpdateBadge.getAttribute("aria-label"),
    verTitle: els.hudUpdateVer.title,
    statusText: els.hudUpdateStatus.textContent,
    statusTitle: els.hudUpdateStatus.title,
    statusTone: els.hudUpdateStatus.dataset.tone || "",
    btnHidden: els.hudUpdateApplyBtn.hidden,
    btnDisabled: els.hudUpdateApplyBtn.disabled,
    btnText: els.hudUpdateApplyBtn.textContent,
    linkHidden: els.hudUpdateReleaseLink.hidden,
  }});

  // Tooltips across lifecycle states
  els.hudUpdateVer.textContent = "UPD v1.2.1";
  const states = {{}};
  for (const s of ["idle", "checking", "up_to_date", "update_available", "applying", "verifying", "updated", "blocked_dirty_git", "error"]) {{
    applyUpdateBadgeState(s, {{ version: "1.2.1" }});
    states[s] = snap();
  }}

  // 1) AbortError / timeout recovery
  let sawSignal = false;
  fetchImpl = async (_u, opts) => {{
    sawSignal = Boolean(opts && opts.signal);
    const e = new Error("Aborted");
    e.name = "AbortError";
    throw e;
  }};
  await applyAppUpdate();
  const abortRes = snap();

  // 2) 409 busy keeps APPLY visible & re-enabled
  fetchImpl = async () => ({{
    ok: false, status: 409,
    json: async () => ({{ error: "busy", message: "Another update worker is running" }})
  }});
  await applyAppUpdate();
  const busyRes = snap();

  // 3) 409 dirty git hides APPLY and shows safe release link
  fetchImpl = async () => ({{
    ok: false, status: 409,
    json: async () => ({{ error: "blocked_dirty_git", message: "Dirty worktree detected in repo" }})
  }});
  await applyAppUpdate();
  const dirtyRes = snap();

  // 4) 502 error unlocks APPLY with full message in title
  els.hudUpdateApplyBtn.hidden = false;
  fetchImpl = async () => ({{
    ok: false, status: 502,
    json: async () => ({{ error: "upstream_502", message: "SHA-256 asset download returned 502" }})
  }});
  await applyAppUpdate();
  const err502Res = snap();

  // 5) 403 localhost only
  fetchImpl = async () => ({{
    ok: false, status: 403,
    json: async () => ({{ error: "forbidden", message: "Localhost required" }})
  }});
  await applyAppUpdate();
  const err403Res = snap();

  // 6) 422 manifest error
  fetchImpl = async () => ({{
    ok: false, status: 422,
    json: async () => ({{ error: "sha256_mismatch", message: "Checksum mismatch on bundle" }})
  }});
  await applyAppUpdate();
  const err422Res = snap();

  console.log(JSON.stringify({{ states, sawSignal, abortRes, busyRes, dirtyRes, err502Res, err403Res, err422Res }}));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
        proc = subprocess.run(
            ["node", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        res = json.loads(proc.stdout.strip())
        for name, st in res["states"].items():
            self.assertTrue(st["badgeTitle"], f"Missing badge.title for state {name}")
            self.assertTrue(st["badgeAria"], f"Missing badge aria-label for state {name}")
            self.assertTrue(st["verTitle"], f"Missing ver.title for state {name}")
            self.assertTrue(st["statusTitle"], f"Missing status.title for state {name}")
        self.assertEqual(res["states"]["up_to_date"]["statusText"], "CURRENT")
        self.assertEqual(res["states"]["verifying"]["statusText"], "VERIFY SHA256")
        self.assertEqual(res["states"]["updated"]["statusText"], "RELOAD READY")
        self.assertEqual(res["states"]["blocked_dirty_git"]["statusText"], "GIT DIRTY")
        self.assertEqual(res["states"]["error"]["statusText"], "UPD ERR")

        self.assertTrue(res["sawSignal"])
        self.assertFalse(res["abortRes"]["applying"])
        self.assertFalse(res["abortRes"]["btnDisabled"])
        self.assertEqual(res["abortRes"]["statusText"], "UPD TIMEOUT")
        self.assertIn("45s", res["abortRes"]["statusTitle"])

        self.assertFalse(res["busyRes"]["applying"])
        self.assertFalse(res["busyRes"]["btnDisabled"])
        self.assertFalse(res["busyRes"]["btnHidden"])
        self.assertEqual(res["busyRes"]["statusText"], "UPD BUSY")
        self.assertIn("Another update worker", res["busyRes"]["statusTitle"])

        self.assertFalse(res["dirtyRes"]["applying"])
        self.assertTrue(res["dirtyRes"]["btnHidden"])
        self.assertFalse(res["dirtyRes"]["linkHidden"])
        self.assertEqual(res["dirtyRes"]["statusText"], "GIT DIRTY")
        self.assertIn("Dirty worktree", res["dirtyRes"]["statusTitle"])

        self.assertFalse(res["err502Res"]["applying"])
        self.assertFalse(res["err502Res"]["btnDisabled"])
        self.assertEqual(res["err502Res"]["statusText"], "UPD ERR 502")
        self.assertIn("502", res["err502Res"]["statusTitle"])

        self.assertFalse(res["err403Res"]["applying"])
        self.assertEqual(res["err403Res"]["statusText"], "LOCALHOST ONLY")
        self.assertFalse(res["err422Res"]["applying"])
        self.assertEqual(res["err422Res"]["statusText"], "UPD INVALID")

    def test_refresh_token_lab_data_rejects_stale_out_of_order_response(self) -> None:
        if not shutil.which("node"):
            self.skipTest("node not installed")
        refresh_fn = _extract_js_function(self.js, "refreshTokenLabData")
        script = f"""
const pending = [];
const state = {{
  cohortWindow: "24h",
  loadingUsage: false,
  loadingQuota: false,
  usageReqSeq: 0,
  demoActive: false,
  hasLiveData: false,
  usage: null,
  quota: null,
  quickConnectManual: true,
  quickConnectOpen: false,
  lastRefreshTs: 0,
}};
const $ = () => null;
const safeNum = (v, d = 0) => (Number.isFinite(Number(v)) ? Number(v) : d);
const isLiveUsageEmpty = (u) => !u || !u.total_conversations;
const renderQuickConnectCard = () => {{}};
const renderOverview = () => {{}};
const renderModelMatrix = () => {{}};
const populateHostFilter = () => {{}};
const renderLedger = () => {{}};
const renderFleetNodes = () => {{}};
const renderQuotaMeters = () => {{}};
const syncDemoAndQuickConnectUI = () => {{}};
const formatTimestamp = () => "00:00";
const fetchJson = (url) => new Promise((resolve) => pending.push({{ url, resolve }}));

{refresh_fn}

(async () => {{
  const p1 = refreshTokenLabData({{ force: true }});
  state.cohortWindow = "30d";
  const p2 = refreshTokenLabData({{ force: true }});

  // Resolve newer request (30d) first, then older stale request (24h)
  pending[2].resolve({{ window: "30d", total_conversations: 30, all_time_conversations: 30 }});
  pending[3].resolve({{ pools: [] }});
  await p2;

  pending[0].resolve({{ window: "24h", total_conversations: 1, all_time_conversations: 30 }});
  pending[1].resolve({{ pools: [] }});
  await p1;

  console.log(JSON.stringify({{
    reqSeq: state.usageReqSeq,
    finalWindow: state.usage && state.usage.window,
    finalTotal: state.usage && state.usage.total_conversations,
    cohortWindow: state.cohortWindow,
    loadingUsage: state.loadingUsage,
  }}));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
        proc = subprocess.run(
            ["node", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res["reqSeq"], 2)
        self.assertEqual(res["finalWindow"], "30d")
        self.assertEqual(res["finalTotal"], 30)
        self.assertEqual(res["cohortWindow"], "30d")
        self.assertFalse(res["loadingUsage"])

    def test_glide_path_24h_labels_arc_scale_and_demo_consistency(self) -> None:
        # HTML labels & scale ticks
        self.assertIn("滑空 // DELTA_G GLIDE PATH · 24H", self.html)
        self.assertIn(
            'title="24H rolling token burn vs 24H UTC-day elapsed target (CRUISE ±0.15)"',
            self.html,
        )
        for lbl in ("DELTA_G (24H)", "24H QUOTA EST", "UTC RESET"):
            self.assertIn(lbl, self.html)
        scale_m = re.search(
            r'<div class="tl-glide-scale"[^>]*>(.*?)</div>',
            self.html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(scale_m)
        ticks = re.findall(r"<span>([^<]+)</span>", scale_m.group(1))
        self.assertEqual(ticks, ["-1.00", "-0.50", "0.00", "+0.50", "+1.00"])

        # JS cruise arc (±0.15 * 70° = ±10.5°) and linear marker formula
        self.assertIn("svgArcPath(cx, cy, r - 2.5, -10.5, 10.5)", self.js)
        self.assertNotIn("svgArcPath(cx, cy, r - 2.5, -21, 21)", self.js)
        self.assertIn("50 + rb.deltaG * 50", self.js)
        self.assertNotIn("50 + rb.deltaG * 40", self.js)
        self.assertIn("glideMarker.title =", self.js)

        # Demo payload consistency against engine threshold rules
        demo_m = re.search(r"glide_path:\s*\{([^}]+)\}", self.js)
        self.assertIsNotNone(demo_m)
        demo_block = demo_m.group(1)
        mode_m = re.search(r'mode:\s*"([^"]+)"', demo_block)
        dg_m = re.search(r"delta_g:\s*(-?\d+(?:\.\d+)?)", demo_block)
        q_m = re.search(r"quota_used_pct:\s*(-?\d+(?:\.\d+)?)", demo_block)
        t_m = re.search(r"target_burn_pct:\s*(-?\d+(?:\.\d+)?)", demo_block)
        self.assertTrue(all((mode_m, dg_m, q_m, t_m)))
        mode, dg, quota_pct, target_pct = (
            mode_m.group(1),
            float(dg_m.group(1)),
            float(q_m.group(1)),
            float(t_m.group(1)),
        )
        self.assertAlmostEqual(dg, (quota_pct - target_pct) / 100.0, places=2)
        if mode == "AFTERBURNER":
            self.assertLess(dg, -0.15)
            self.assertLess(quota_pct, 65.0)
        elif mode == "CONSERVE":
            self.assertTrue(quota_pct >= 90.0 or dg > 0.15)
        else:
            self.assertTrue(-0.15 <= dg <= 0.15)

        # Backend engine & dyad_prescriptions cross-layer checks
        import datetime as dt
        import sys
        import tempfile

        app_dir = str(ROOT / "app")
        if app_dir not in sys.path:
            sys.path.insert(0, app_dir)
        import dyad_prescriptions
        import token_lab_engine as tle

        # Numeric-string epoch support
        self.assertEqual(tle._parse_iso_ts("1735200000"), 1735200000.0)
        self.assertEqual(tle._parse_iso_ts("1735200000000"), 1735200000.0)
        self.assertEqual(tle._parse_iso_ts("nan"), 0.0)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            eng = tle.TokenLabEngine(
                gemini_dir=root,
                run_dir=root / "run",
                toys_dir=ROOT / "app" / "toys",
                toy_feed_urls=(),
            )
            now = dt.datetime(2026, 6, 1, 12, 0, 30, tzinfo=dt.timezone.utc)
            recent_iso = (now - dt.timedelta(hours=2)).isoformat().replace("+00:00", "Z")
            future_skew_iso = (now + dt.timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
            c_ok = {
                "id": "ok",
                "family": "CARBON",
                "is_subagent": False,
                "peak_context": 50_000,
                "total_tokens": 2_500_000,
                "call_count": 5,
                "updated_at": recent_iso,
                "calls": [],
            }
            c_future = {
                **c_ok,
                "id": "future",
                "total_tokens": 5_000_000,
                "updated_at": future_skew_iso,
            }
            # Passing convs=[] with convs_24h=[c_ok, c_future] uses convs_24h and rejects future skew
            rub = eng._compute_rubric_v2([], [], convs_24h=[c_ok, c_future], now_dt=now)
            gp = rub["glide_path"]
            self.assertEqual(gp["quota_used_pct"], 50.0)
            self.assertEqual(gp["mode"], "CRUISE")
            self.assertEqual(gp["delta_g"], 0.0)

            gr = dyad_prescriptions.kestrel_grade(
                root / "run",
                prefer_live=False,
                live_usage={"rubric_v2": {"grade": "A", "score": 92, "glide_path": {"mode": "AFTERBURNER", "delta_g": -0.24}}},
            )
            self.assertEqual(gr["delta_g"], "AFTERBURNER")
            self.assertEqual(gr["delta_g_offset"], -0.24)
            self.assertIn("dG=AFTERBURNER", gr["summary"])

    def test_token_lab_js_syntax(self) -> None:
        if not shutil.which("node"):
            self.skipTest("node not installed")
        proc = subprocess.run(
            ["node", "--check", str(TOKEN_LAB_JS)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

    def test_running_state_frontend_contracts(self) -> None:
        html = self.html
        for token in (
            'data-set-state="RUNNING"',
            'title="Hotkey 6"',
            'data-pipe="RUNNING"',
            "grid-template-columns: repeat(6, minmax(0, 1fr));",
            'const VALID_STATES = ["IDLE", "THINKING", "EXECUTING", "RUNNING", "SUBAGENT", "COMPLETE"];',
            'RUNNING: "OP-04"',
            'SUBAGENT: "OP-05"',
            'COMPLETE: "OP-06"',
            'RUNNING: "04 // 実行"',
            'RUNNING: "演算実行 // CODE-RUN"',
            'RUNNING: "実行 · RUN"',
            'RUNNING: "RUN"',
            "--eva-run: #3898ff;",
            "--eva-run: #00d4e8;",
            "--eva-run: #22b8cf;",
            "--eva-run: #ededed;",
            "function drawRunningLayer(",
            "drawRunningLayer(cx, cy, minDim, anim.t, wRun, reduced, pal);",
            'body[data-state="RUNNING"] .hazard-strip',
            'body[data-state="RUNNING"] .strike-badge',
            'key === "6"',
        ):
            self.assertIn(token, html, f"Missing RUNNING contract token: {token}")
        self.assertNotIn("ctx.shadowBlur", html[html.find("function drawRunningLayer("):html.find("function drawSubagentLayer(")])
        for bp in ("1728px", "1480px", "1366px", "1280px"):
            self.assertIn(f"max-width: {bp}", html, f"Missing responsive breakpoint {bp}")


if __name__ == "__main__":
    unittest.main()
