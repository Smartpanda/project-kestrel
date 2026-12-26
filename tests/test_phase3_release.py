#!/usr/bin/env python3
"""Phase 3 release gate verification tests for Project Kestrel (stdlib unittest)."""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".run", "__pycache__", "node_modules", ".pytest_cache"}
TEXT_SCAN_ROOTS = ("README.md", "LICENSE", "app", "stack", "benchmarks", "tests", "tools", "docs", ".github")
BINARY_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".icns", ".pdf", ".zip", ".woff", ".woff2"}
PNG_SIG = b"\x89PNG\r\n\x1a\n"
FORBIDDEN_PNG_CHUNKS = {b"tEXt", b"iTXt", b"zTXt", b"eXIf"}
REQUIRED_PNGS = (
    "docs/assets/standard-workflow.png",
    "docs/assets/hud-telemetry.png",
    "docs/assets/token-lab-helios.png",
    "docs/assets/token-lab-matrix.png",
    "docs/assets/bay05-merkaba-chladni.png",
)
REQUIRED_ROUTES = (
    "/health",
    "/chats",
    "/stream",
    "/event",
    "/pin",
    "/api/usage",
    "/api/quota",
    "/api/toys",
    "/api/push",
)
CREDITS_ANCHORS = (
    "bass weaver",
    "sundogsyndicate.com",
    "peakproductionsllc.com",
    "ff.bio/ui/evangelion",
    "hypeframework.org",
    "ai disclosure",
    "mit",
)


def _build_leak_pattern() -> re.Pattern[str]:
    # Assembled dynamically so this test file does not self-match repo scans.
    parts = [
        "/Users/" + "bassweaver",
        "com" + r"\." + "bassweaver",
        "ko" + "bel",
        "192" + r"\." + "168" + r"\.",
        r"\bCT" + r"\s*" + r"10[358]\b",
        r"\bCT" + r"\s*" + r"113\b",
        "/10" + r"5\b",
        "baz" + "zite",
        "storm-" + "stryker",
        "00 " + "Human",
        "power/" + "wake",
        "power/" + "shutdown",
        "sentinel/" + "summary",
        "orb/" + "summary",
        "xps/" + "stats",
        r"\.ts" + r"\.net",
    ]
    return re.compile("|".join(f"(?:{p})" for p in parts), re.IGNORECASE)


def _iter_repo_text_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for entry in TEXT_SCAN_ROOTS:
        target = REPO_ROOT / entry
        if not target.exists():
            continue
        if target.is_file():
            files.append(target)
            continue
        for root, dirs, filenames in os.walk(target):
            dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS]
            root_path = pathlib.Path(root)
            for name in sorted(filenames):
                if name.endswith(".pyc"):
                    continue
                fp = root_path / name
                if fp.suffix.lower() in BINARY_EXTS:
                    continue
                files.append(fp)
    return files


def _parse_png(path: pathlib.Path) -> tuple[int, int, list[bytes], bytes]:
    raw = path.read_bytes()
    if not raw.startswith(PNG_SIG):
        raise AssertionError(f"{path}: invalid PNG signature")
    pos = 8
    width = height = 0
    chunk_types: list[bytes] = []
    non_idat = bytearray()
    while pos < len(raw):
        if pos + 8 > len(raw):
            raise AssertionError(f"{path}: truncated PNG chunk header")
        length = struct.unpack("!I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        data_end = pos + 8 + length
        crc_end = data_end + 4
        if crc_end > len(raw):
            raise AssertionError(f"{path}: truncated PNG chunk payload for {ctype!r}")
        cdata = raw[pos + 8 : data_end]
        chunk_types.append(ctype)
        if ctype == b"IHDR":
            if length < 8:
                raise AssertionError(f"{path}: invalid IHDR length {length}")
            width, height = struct.unpack("!II", cdata[:8])
        if ctype != b"IDAT":
            non_idat.extend(ctype)
            non_idat.extend(cdata)
        pos = crc_end
        if ctype == b"IEND":
            break
    return width, height, chunk_types, bytes(non_idat)


class Phase3ReleaseTests(unittest.TestCase):
    def test_license_contents(self) -> None:
        lic = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", lic)
        self.assertIn("Copyright (c) 2026 Bass Weaver", lic)

    def test_readme_structure_links_routes_and_credits(self) -> None:
        readme_path = REPO_ROOT / "README.md"
        self.assertTrue(readme_path.is_file(), "README.md missing")
        text = readme_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertGreaterEqual(len(lines), 140, f"README.md too short: {len(lines)} lines")

        required_links = (
            "benchmarks/VANILLA_VS_STACKED.md",
            "stack/install.sh",
            "LICENSE",
            *REQUIRED_PNGS,
        )
        for rel in required_links:
            self.assertIn(rel, text, f"README.md missing reference to {rel}")
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Linked file missing on disk: {rel}")

        for route in REQUIRED_ROUTES:
            self.assertIn(route, text, f"README.md missing route {route}")

        low = text.lower()
        for anchor in CREDITS_ANCHORS:
            self.assertIn(anchor, low, f"README.md missing credits/disclosure anchor: {anchor!r}")

    def test_full_repo_zero_leak_scan(self) -> None:
        pattern = _build_leak_pattern()
        hits: list[str] = []
        for fp in _iter_repo_text_files():
            try:
                content = fp.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for m in pattern.finditer(content):
                rel = fp.relative_to(REPO_ROOT)
                hits.append(f"{rel}: {m.group(0)!r}")
                if len(hits) >= 20:
                    break
            if len(hits) >= 20:
                break
        self.assertEqual(hits, [], f"Leak pattern matches found: {hits}")

    def test_png_assets_binary_hygiene(self) -> None:
        pattern = _build_leak_pattern()
        seen_bytes: set[bytes] = set()
        for rel in REQUIRED_PNGS:
            fp = REPO_ROOT / rel
            self.assertTrue(fp.is_file(), f"Missing PNG asset: {rel}")
            raw = fp.read_bytes()
            self.assertGreater(len(raw), 10_000, f"{rel}: suspiciously small ({len(raw)} bytes)")
            self.assertLess(len(raw), 600_000, f"{rel}: exceeds size budget ({len(raw)} bytes)")
            width, height, chunks, non_idat = _parse_png(fp)
            self.assertGreaterEqual(width, 1280, f"{rel}: width {width} < 1280")
            self.assertGreaterEqual(height, 720, f"{rel}: height {height} < 720")
            forbidden = [c.decode("ascii", "replace") for c in chunks if c in FORBIDDEN_PNG_CHUNKS]
            self.assertEqual(forbidden, [], f"{rel}: contains ancillary metadata chunks {forbidden}")
            leak = pattern.search(non_idat.decode("latin1"))
            self.assertIsNone(leak, f"{rel}: leak match in non-IDAT bytes: {leak}")
            seen_bytes.add(raw)
        self.assertEqual(len(seen_bytes), len(REQUIRED_PNGS), "PNG preview images must be distinct")

    def test_version_parity_across_surfaces(self) -> None:
        app_dir = str(REPO_ROOT / "app")
        if app_dir not in sys.path:
            sys.path.insert(0, app_dir)
        import dyad_mcp  # type: ignore[import-not-found]
        import updater  # type: ignore[import-not-found]

        expected = updater.APP_VERSION
        self.assertEqual(
            dyad_mcp.MCP_SERVER_INFO["version"],
            expected,
            "dyad_mcp.MCP_SERVER_INFO['version'] drifted from updater.APP_VERSION",
        )

        build_app_text = (REPO_ROOT / "app" / "build-app.sh").read_text(encoding="utf-8")
        for key in ("CFBundleShortVersionString", "CFBundleVersion"):
            m = re.search(rf"<key>{key}</key>\s*<string>([^<]+)</string>", build_app_text)
            self.assertIsNotNone(m, f"Missing {key} in app/build-app.sh")
            self.assertEqual(
                m.group(1),
                expected,
                f"app/build-app.sh {key}={m.group(1)!r} != updater.APP_VERSION {expected!r}",
            )

        readme_lines = (REPO_ROOT / "README.md").read_text(encoding="utf-8").splitlines()
        badge_line = next((line for line in readme_lines[:10] if line.startswith("> **`v")), "")
        m_badge = re.match(r"^>\s*\*\*`v([^`]+)`\*\*", badge_line)
        self.assertIsNotNone(m_badge, f"Missing top version badge in README.md: {badge_line!r}")
        self.assertEqual(
            m_badge.group(1),
            expected,
            f"README.md top version badge {m_badge.group(1)!r} != updater.APP_VERSION {expected!r}",
        )

    def test_operator_cli_ergonomics(self) -> None:
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        commands = [
            [sys.executable, str(REPO_ROOT / "app" / "kestrel.py"), "--help"],
            [sys.executable, str(REPO_ROOT / "app" / "server.py"), "--help"],
            [sys.executable, str(REPO_ROOT / "app" / "push_client.py"), "--help"],
        ]
        if os.name != "nt":
            commands.extend([
                ["bash", str(REPO_ROOT / "app" / "ctl.sh"), "--help"],
                ["bash", str(REPO_ROOT / "app" / "build-app.sh"), "--help"],
                ["bash", str(REPO_ROOT / "stack" / "install.sh"), "--dry-run"],
            ])
        elif shutil.which("pwsh"):
            commands.append(
                ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(REPO_ROOT / "app" / "build-win.ps1"), "-DryRun"]
            )
        for cmd in commands:
            proc = subprocess.run(
                cmd,
                cwd=str(REPO_ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Command failed ({proc.returncode}): {' '.join(cmd)}\nSTDERR: {proc.stderr[-500:]}",
            )


if __name__ == "__main__":
    unittest.main()
