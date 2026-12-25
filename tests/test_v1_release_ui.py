"""Contract tests for Project Kestrel v1.0 release UI, security, demo mode, and quick-connect."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_APP_SH = ROOT / "app" / "build-app.sh"
INDEX_HTML = ROOT / "app" / "index.html"
TOKEN_LAB_JS = ROOT / "app" / "token-lab-ui.js"
TOKEN_LAB_CSS = ROOT / "app" / "token-lab-ui.css"
RACK_JS = ROOT / "app" / "toys" / "rack.js"


def _extract_js_function(source: str, func_name: str) -> str:
    """Extract a top-level JS function declaration using brace matching."""
    match = re.search(rf"function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{", source)
    assert match, f"Could not find JS function {func_name}"
    start = match.start()
    brace_start = match.end() - 1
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


def _run_node_json(script: str) -> dict:
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return json.loads(proc.stdout.strip())


def test_build_app_hud_title() -> None:
    src = BUILD_APP_SH.read_text(encoding="utf-8")
    assert 'private let hudTitle = "PROJECT KESTREL // TELEMETRY"' in src
    assert "KESTREL // HYPE TELEMETRY" not in src


def test_index_html_sfx_and_procedural_chime() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert "state-complete-lock" not in html
    assert "playCompleteChime" in html
    assert "Layer A" in html
    assert "Layer B" in html
    assert "Layer C" in html
    assert "auditionAll" in html
    expected_cues = [
        "ui-tick",
        "ui-press",
        "ui-detent",
        "ui-latch-on",
        "ui-latch-off",
        "state-thinking",
        "state-executing",
        "state-subagent",
        "drone-bed-mid",
        "drone-bed-sub",
    ]
    for cue in expected_cues:
        assert cue in html, f"Missing expected WAV cue {cue} in app/index.html"


def test_index_html_console_warn_prefixes() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'console.warn("project-kestrel' in html or "console.warn('[project-kestrel" in html or "project-kestrel" in html
    assert 'console.warn("kestrel-hype' not in html
    assert "console.warn('kestrel-hype" not in html


def test_index_html_credits_and_wip_controls() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    for credit in ["antialgorithm", "mankidev", "Evangelion UI", "Hype", "Bass Weaver"]:
        assert credit in html, f"Missing credit token {credit!r} in app/index.html"
    assert "btnDroneMute" in html
    assert "kestrel_hype_drone_muted" in html
    assert "tlAlertStrip" in html


def test_token_lab_sanitize_href_runtime() -> None:
    js = TOKEN_LAB_JS.read_text(encoding="utf-8")
    fn_src = _extract_js_function(js, "sanitizeHref")
    script = f"""
const DEFAULT_TOY_HREF = "/toys/merkaba-chladni.html";
const window = {{ location: {{ origin: "http://127.0.0.1:4242" }} }};
{fn_src}
const cases = {{
  protoRel: sanitizeHref("//evil.com"),
  jsScheme: sanitizeHref("javascript:alert(1)"),
  dataScheme: sanitizeHref("data:text/html,<h1>x</h1>"),
  vbScheme: sanitizeHref("vbscript:msgbox(1)"),
  empty: sanitizeHref(""),
  rootRel: sanitizeHref("/toys/merkaba-chladni.html"),
  dotRel: sanitizeHref("./merkaba-chladni.html"),
  httpsAbs: sanitizeHref("https://example.com")
}};
console.log(JSON.stringify(cases));
"""
    res = _run_node_json(script)
    assert res["protoRel"] == "#"
    assert res["jsScheme"] == "#"
    assert res["dataScheme"] == "#"
    assert res["vbScheme"] == "#"
    assert res["empty"] == "/toys/merkaba-chladni.html"
    assert res["rootRel"] == "/toys/merkaba-chladni.html"
    assert res["dotRel"] == "./merkaba-chladni.html"
    assert res["httpsAbs"] in ("https://example.com", "https://example.com/")


def test_token_lab_render_fleet_nodes_uses_origin() -> None:
    js = TOKEN_LAB_JS.read_text(encoding="utf-8")
    fn_src = _extract_js_function(js, "renderFleetNodes")
    assert "window.location.origin" in fn_src
    assert "http://${host}" not in fn_src
    assert "python3 app/push_client.py --server ${origin}" in fn_src


def test_rack_js_href_validation_runtime() -> None:
    rack = RACK_JS.read_text(encoding="utf-8")
    match = re.search(r"function\s+(\w*href\w*|\w*Href\w*|\w*Url\w*|\w*url\w*)\s*\(", rack)
    assert match, "Expected an href/url sanitizer helper in app/toys/rack.js"
    fn_name = match.group(1)
    fn_src = _extract_js_function(rack, fn_name)
    script = f"""
const window = {{ location: {{ origin: "http://127.0.0.1:4242" }} }};
const location = window.location;
{fn_src}
const cases = {{
  dotRel: {fn_name}("./merkaba-chladni.html"),
  rootRel: {fn_name}("/toys/merkaba-chladni.html"),
  httpsAbs: {fn_name}("https://example.com/toy"),
  protoRel: {fn_name}("//evil.com"),
  jsScheme: {fn_name}("javascript:alert(1)"),
  dataScheme: {fn_name}("data:text/html,x")
}};
console.log(JSON.stringify(cases));
"""
    res = _run_node_json(script)
    assert res["dotRel"] == "./merkaba-chladni.html"
    assert res["rootRel"] == "/toys/merkaba-chladni.html"
    assert res["httpsAbs"] == "https://example.com/toy"
    assert res["protoRel"] == "#"
    assert res["jsScheme"] == "#"
    assert res["dataScheme"] == "#"


def test_demo_mode_and_quick_connect_markers() -> None:
    js = TOKEN_LAB_JS.read_text(encoding="utf-8")
    css = TOKEN_LAB_CSS.read_text(encoding="utf-8")
    html = INDEX_HTML.read_text(encoding="utf-8")

    for marker in [
        "SIMULATED PREVIEW",
        "kestrel_demo_dismissed",
        "AFTERBURNER",
        "s1_rate_pct",
        "Carbon",
        "Neon",
        "Helium",
        "CLAUDE CODE",
        "CODEX CLI",
        "GEMINI CLI",
        "ANTIGRAVITY",
        "proxy",
        "clipboard",
    ]:
        assert marker in js, f"Missing marker {marker!r} in app/token-lab-ui.js"

    for css_marker in [
        ".tl-badge.is-demo",
        ".tl-demo-banner",
        ".tl-quick-connect",
        ".tl-qc-grid",
        ".tl-qc-copy-btn",
        ".tl-qc-proxy-bar",
    ]:
        assert css_marker in css, f"Missing style {css_marker!r} in app/token-lab-ui.css"

    assert "FIRST-FLIGHT QUICK CONNECT" in html
    for html_id in [
        "tlDemoBanner",
        "tlDemoToggleBtn",
        "tlDemoExitBtn",
        "tlDemoConnectBtn",
        "tlQuickConnectCard",
        "tlQuickConnectGrid",
        "tlQuickConnectProxy",
        "tlQuickConnectToggleBtn",
        "tlQuickConnectCloseBtn",
    ]:
        assert html_id in html, f"Missing anchor id {html_id!r} in app/index.html"
