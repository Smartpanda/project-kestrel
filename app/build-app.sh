#!/usr/bin/env bash
set -euo pipefail

# Build and install Project Kestrel.app (native Swift AppKit + WKWebView app).
# Usage:
#   ./build-app.sh                 # Build ./Project Kestrel.app + install /Applications/Project Kestrel.app
#   ./build-app.sh --local-only    # Build ./Project Kestrel.app only
#   ./build-app.sh --user-apps-only # Install /Applications/Project Kestrel.app (or ~/Applications fallback) only
#   ./build-app.sh --uninstall     # Stop server, remove .app bundles and .run/

export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_NAME="Project Kestrel.app"
LOCAL_APP="${PROJECT_DIR}/${APP_NAME}"
if [[ -w "/Applications" ]]; then
  APPS_DIR="/Applications"
else
  APPS_DIR="${HOME}/Applications"
fi
INSTALLED_APP="${APPS_DIR}/${APP_NAME}"
LEGACY_USER_APP="${HOME}/Applications/${APP_NAME}"
CTL_SH="${PROJECT_DIR}/ctl.sh"
RUN_DIR="${KESTREL_RUN_DIR:-${PROJECT_DIR}/.run}"
STAGE_DIR="${RUN_DIR}/build-stage"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  printf '[build-app.sh] python3 not found in PATH\n' >&2
  exit 1
fi

MODE="both"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --local-only) MODE="local" ;;
    --user-apps-only) MODE="user" ;;
    --uninstall) MODE="uninstall" ;;
    -h|--help)
      sed -n '4,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      printf '[build-app.sh] unknown flag: %s\n' "$1" >&2
      exit 2
      ;;
  esac
  shift
done

cleanup() {
  rm -rf "$STAGE_DIR"
}
trap cleanup EXIT

if [[ "$MODE" == "uninstall" ]]; then
  if [[ -x "$CTL_SH" ]]; then
    "$CTL_SH" stop --all || true
  fi
  rm -rf "$LOCAL_APP" "/Applications/${APP_NAME}" "${HOME}/Applications/${APP_NAME}" "$RUN_DIR"
  printf '[build-app.sh] uninstalled %s from project, /Applications, and %s/Applications\n' "$APP_NAME" "$HOME"
  exit 0
fi

if [[ ! -x "$CTL_SH" ]]; then
  printf '[build-app.sh] missing executable controller: %s\n' "$CTL_SH" >&2
  exit 1
fi

rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

ICON_PNG="${STAGE_DIR}/icon_1024.png"
ICONSET_DIR="${STAGE_DIR}/applet.iconset"
ICON_ICNS="${STAGE_DIR}/applet.icns"
SWIFT_SRC="${STAGE_DIR}/main.swift"
BUILT_APP="${STAGE_DIR}/${APP_NAME}"
MACOS_DIR="${BUILT_APP}/Contents/MacOS"
RESOURCES_DIR="${BUILT_APP}/Contents/Resources"

# 1. Generate 1024x1024 Evangelion/Kestrel tactical HUD icon (zero deps).
"$PYTHON_BIN" - "$ICON_PNG" <<'PY'
import math
import struct
import sys
import zlib

out_path = sys.argv[1]
SIZE = 1024
HALF = SIZE * 0.5

def write_png(path: str, width: int, height: int, raw_rows: bytes) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(raw_rows, level=6)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)

def seg_dist_sq(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx = bx - ax
    vy = by - ay
    wx = px - ax
    wy = py - ay
    c1 = vx * wx + vy * wy
    if c1 <= 0.0:
        return wx * wx + wy * wy
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        dx = px - bx
        dy = py - by
        return dx * dx + dy * dy
    t = c1 / c2
    dx = px - (ax + t * vx)
    dy = py - (ay + t * vy)
    return dx * dx + dy * dy

def clamp01(v: float) -> float:
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return v

def blend(r: float, g: float, b: float, sr: float, sg: float, sb: float, a: float):
    inv = 1.0 - a
    return (r * inv + sr * a, g * inv + sg * a, b * inv + sb * a)

# Squircle geometry: ~96px outer margin matching macOS Big Sur/Tahoe icon grid
R_OUT = 416.0
POWER = 4.6
BORDER_W = 14.0
INNER_R = R_OUT - BORDER_W

# Precomputed tactical segments: (ax, ay, bx, by, half_width, color_rgb, aa)
SEGMENTS = [
    # Bold angular Kestrel/EVA windhover chevron (primary amber #ff6a00)
    (266.0, 566.0, 512.0, 316.0, 29.0, (255, 106, 0)),
    (512.0, 316.0, 758.0, 566.0, 29.0, (255, 106, 0)),
    # Inner swept wing brace (brighter amber #ff8c1a)
    (360.0, 624.0, 512.0, 470.0, 17.0, (255, 140, 26)),
    (512.0, 470.0, 664.0, 624.0, 17.0, (255, 140, 26)),
    # Lower horizontal HUD datum bars
    (286.0, 712.0, 456.0, 712.0, 9.5, (255, 106, 0)),
    (568.0, 712.0, 738.0, 712.0, 9.5, (255, 106, 0)),
    # Vertical centerline nadir tick
    (512.0, 594.0, 512.0, 752.0, 7.0, (255, 106, 0)),
    # Corner reticle ticks (Evangelion FUI framing)
    (204.0, 236.0, 286.0, 236.0, 7.0, (255, 106, 0)),
    (204.0, 236.0, 204.0, 318.0, 7.0, (255, 106, 0)),
    (738.0, 236.0, 820.0, 236.0, 7.0, (255, 106, 0)),
    (820.0, 236.0, 820.0, 318.0, 7.0, (255, 106, 0)),
    (204.0, 788.0, 286.0, 788.0, 7.0, (255, 106, 0)),
    (204.0, 706.0, 204.0, 788.0, 7.0, (255, 106, 0)),
    (738.0, 788.0, 820.0, 788.0, 7.0, (255, 106, 0)),
    (820.0, 706.0, 820.0, 788.0, 7.0, (255, 106, 0)),
]

# Phosphor-green live telemetry beacon centered in the chevron throat
DOT_X, DOT_Y, DOT_R = 512.0, 712.0, 28.0
DOT_GLOW_R = 64.0
# Upper zenith diamond marker (subtle green tick)
Z_X, Z_Y, Z_R = 512.0, 240.0, 14.0

# Precompute per-segment bounding boxes for fast culling
SEG_BOXES = []
for ax, ay, bx, by, hw, col in SEGMENTS:
    pad = hw + 2.5
    SEG_BOXES.append((
        min(ax, bx) - pad, max(ax, bx) + pad,
        min(ay, by) - pad, max(ay, by) + pad,
        ax, ay, bx, by, hw, col,
    ))

raw = bytearray()
inv_r_out = 1.0 / R_OUT
inv_inner_r = 1.0 / INNER_R
sqrt = math.sqrt

for y in range(SIZE):
    raw.append(0)  # PNG filter type None
    py = y + 0.5
    dy_c = abs(py - HALF)
    dy_pow = (dy_c * inv_r_out) ** POWER
    dy_in_pow = (dy_c * inv_inner_r) ** POWER
    scanline = (y % 12) == 0 or (y % 12) == 1
    row_segs = [s for s in SEG_BOXES if s[2] <= py <= s[3]]

    row = bytearray(SIZE * 4)
    idx = 0
    for x in range(SIZE):
        px = x + 0.5
        dx_c = abs(px - HALF)
        sq = (dx_c * inv_r_out) ** POWER + dy_pow
        if sq > 1.08:
            idx += 4
            continue

        # Anti-aliased superellipse distance approximation
        d_norm = sq ** (1.0 / POWER)
        outer_alpha = clamp01((1.0 - d_norm) * 180.0)
        if outer_alpha <= 0.0:
            idx += 4
            continue

        # Matte obsidian background (#0b0c10) with subtle radial vignette
        r_dist = (dx_c * dx_c + dy_c * dy_c) * (1.0 / (R_OUT * R_OUT))
        bg_lift = max(0.0, 1.0 - r_dist) * 10.0
        r = 11.0 + bg_lift * 0.6
        g = 12.0 + bg_lift * 0.7
        b = 16.0 + bg_lift * 1.1

        # Subtle HUD scanline texture inside icon
        if scanline:
            r += 3.0
            g += 3.0
            b += 4.0

        # Subtle tactical amber border (#ff6a00)
        sq_in = (dx_c * inv_inner_r) ** POWER + dy_in_pow
        d_in = sq_in ** (1.0 / POWER)
        border_a = clamp01((d_in - 1.0) * 160.0)
        if border_a > 0.0:
            r, g, b = blend(r, g, b, 255.0, 106.0, 0.0, border_a * 0.90)

        # Very faint amber inner hairline inset (margin 30px inside border)
        if 0.895 <= d_norm <= 0.902:
            r, g, b = blend(r, g, b, 255.0, 106.0, 0.0, 0.28)

        # Geometric segments
        for minx, maxx, _miny, _maxy, ax, ay, bx, by, hw, col in row_segs:
            if minx <= px <= maxx:
                d = sqrt(seg_dist_sq(px, py, ax, ay, bx, by))
                a = clamp01((hw + 1.0 - d) * 0.75)
                if a > 0.0:
                    r, g, b = blend(r, g, b, col[0], col[1], col[2], a)

        # Upper zenith diamond tick (amber)
        zd = abs(px - Z_X) + abs(py - Z_Y)
        if zd <= Z_R + 2.0:
            za = clamp01((Z_R + 1.0 - zd) * 0.8)
            r, g, b = blend(r, g, b, 255.0, 140.0, 26.0, za)

        # Subtle phosphor-green glow + crisp live telemetry dot (#39ff14)
        gd = sqrt((px - DOT_X) ** 2 + (py - DOT_Y) ** 2)
        if gd < DOT_GLOW_R:
            glow = ((1.0 - gd / DOT_GLOW_R) ** 2) * 0.38
            r, g, b = blend(r, g, b, 57.0, 255.0, 20.0, glow)
            if gd < DOT_R + 2.0:
                da = clamp01((DOT_R + 1.0 - gd) * 0.75)
                r, g, b = blend(r, g, b, 57.0, 255.0, 20.0, da)

        row[idx] = int(round(min(255.0, max(0.0, r))))
        row[idx + 1] = int(round(min(255.0, max(0.0, g))))
        row[idx + 2] = int(round(min(255.0, max(0.0, b))))
        row[idx + 3] = int(round(outer_alpha * 255.0))
        idx += 4

    raw.extend(row)

write_png(out_path, SIZE, SIZE, bytes(raw))
PY

# 2. Build .iconset via sips and compile applet.icns via iconutil.
mkdir -p "$ICONSET_DIR"
for spec in \
  "16 icon_16x16.png" \
  "32 icon_16x16@2x.png" \
  "32 icon_32x32.png" \
  "64 icon_32x32@2x.png" \
  "128 icon_128x128.png" \
  "256 icon_128x128@2x.png" \
  "256 icon_256x256.png" \
  "512 icon_256x256@2x.png" \
  "512 icon_512x512.png" \
  "1024 icon_512x512@2x.png"
do
  sz="${spec%% *}"
  fname="${spec#* }"
  /usr/bin/sips -s format png -z "$sz" "$sz" "$ICON_PNG" --out "${ICONSET_DIR}/${fname}" >/dev/null
done
/usr/bin/iconutil -c icns "$ICONSET_DIR" -o "$ICON_ICNS"

# 3. Emit native Swift AppKit + WKWebView source.
# Escape backslashes/quotes in baked CTL_SH path for Swift string literal.
ESCAPED_CTL="$("$PYTHON_BIN" -c 'import sys; s=sys.argv[1]; print(s.replace("\\", "\\\\").replace("\"", "\\\""))' "$CTL_SH")"

cat > "$SWIFT_SRC" <<EOF
import AppKit
import Foundation
import WebKit

private let fallbackCtlPath = "${ESCAPED_CTL}"
private let hudTitle = "PROJECT KESTREL // TELEMETRY"
private let defaultWidth: CGFloat = 1280
private let defaultHeight: CGFloat = 820
private let initialRetryWindowSeconds: TimeInterval = 3.0
private let initialRetryDelaySeconds: TimeInterval = 0.2
private let stopTimeoutSeconds: TimeInterval = 3.0

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var ctlPath: String = fallbackCtlPath
    private var runDirURL: URL!
    private var targetURLFileURL: URL!
    private var configuredHost: String = "127.0.0.1"
    private var configuredPort: String = "4242"
    private var baseURL: URL!
    private var compactURL: URL!
    private var currentTargetURL: URL!
    private var lastAppliedTargetFileSignature: String?
    private var retryDeadline: Date?
    private var retryWorkItem: DispatchWorkItem?
    private var isNavigatingInitial = false
    private var visibilityObservers: [NSObjectProtocol] = []
    private let lifecycleQueue = DispatchQueue(label: "io.github.smartpanda.project-kestrel.lifecycle", qos: .userInitiated)

    func applicationDidFinishLaunching(_ notification: Notification) {
        let env = ProcessInfo.processInfo.environment
        configuredHost = nonEmpty(env["KESTREL_HYPE_HOST"]) ?? "127.0.0.1"
        configuredPort = nonEmpty(env["KESTREL_HYPE_PORT"]) ?? "4242"

        let hostForURL = configuredHost.contains(":") && !configuredHost.hasPrefix("[")
            ? "[\(configuredHost)]"
            : configuredHost
        baseURL = URL(string: "http://\(hostForURL):\(configuredPort)/")!
        compactURL = URL(string: "http://\(hostForURL):\(configuredPort)/?compact=1")!

        ctlPath = resolveCtlPath()
        let ctlURL = URL(fileURLWithPath: ctlPath)
        runDirURL = ctlURL.deletingLastPathComponent().appendingPathComponent(".run", isDirectory: true)
        targetURLFileURL = runDirURL.appendingPathComponent("target_url")

        currentTargetURL = resolveInitialTargetURL()

        NSApp.setActivationPolicy(.regular)
        setupMenuBar()
        setupWindowAndWebView()

        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        startServerAndLoadInitial()
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        applyTargetURLFileIfChanged(forceReloadIfEmpty: false)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        let switched = applyTargetURLFileIfChanged(forceReloadIfEmpty: false)
        if !flag || !window.isVisible {
            window.makeKeyAndOrderFront(nil)
        }
        if !switched && webView.url == nil {
            loadURL(currentTargetURL, resetRetryWindow: true)
        }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        retryWorkItem?.cancel()
        for observer in visibilityObservers {
            NotificationCenter.default.removeObserver(observer)
        }
        visibilityObservers.removeAll()
        runCtlSync(arguments: ["stop"], timeout: stopTimeoutSeconds)
    }

    private func pushHostVisibility() {
        guard let window = window, let webView = webView else { return }
        let occluded = !window.occlusionState.contains(.visible)
        let focused = NSApp.isActive && window.isKeyWindow
        let js = "window.__setKestrelHostVisibility && window.__setKestrelHostVisibility({ occluded: \(occluded), focused: \(focused) })"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func registerVisibilityObservers() {
        guard let window = window else { return }
        let nc = NotificationCenter.default
        let names: [(Notification.Name, Any?)] = [
            (NSWindow.didChangeOcclusionStateNotification, window),
            (NSWindow.didBecomeKeyNotification, window),
            (NSWindow.didResignKeyNotification, window),
            (NSApplication.didBecomeActiveNotification, NSApp),
            (NSApplication.didResignActiveNotification, NSApp),
        ]
        for (name, obj) in names {
            let token = nc.addObserver(forName: name, object: obj, queue: .main) { [weak self] _ in
                self?.pushHostVisibility()
            }
            visibilityObservers.append(token)
        }
    }

    // MARK: - Setup

    private func setupWindowAndWebView() {
        let contentRect = NSRect(x: 0, y: 0, width: defaultWidth, height: defaultHeight)
        window = NSWindow(
            contentRect: contentRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 0.024, green: 0.016, blue: 0.02, alpha: 1.0)
        window.title = hudTitle
        window.isReleasedWhenClosed = false
        window.center()

        let config = WKWebViewConfiguration()
        config.mediaTypesRequiringUserActionForPlayback = []

        webView = WKWebView(frame: contentRect, configuration: config)
        webView.autoresizingMask = [.width, .height]
        if #available(macOS 13.3, *) {
            webView.isInspectable = true
        }
        webView.navigationDelegate = self
        webView.uiDelegate = self

        window.contentView = webView
        registerVisibilityObservers()
    }

    private func setupMenuBar() {
        let mainMenu = NSMenu()

        // App menu
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu(title: "Project Kestrel")
        let fullItem = NSMenuItem(title: "Full HUD", action: #selector(openFullHUD), keyEquivalent: "1")
        fullItem.target = self
        appMenu.addItem(fullItem)

        let compactItem = NSMenuItem(title: "Compact HUD", action: #selector(openCompactHUD), keyEquivalent: "2")
        compactItem.target = self
        appMenu.addItem(compactItem)

        let reloadItem = NSMenuItem(title: "Reload HUD", action: #selector(reloadHUD), keyEquivalent: "r")
        reloadItem.target = self
        appMenu.addItem(reloadItem)

        let browserItem = NSMenuItem(title: "Open in Default Browser", action: #selector(openInDefaultBrowser), keyEquivalent: "b")
        browserItem.target = self
        appMenu.addItem(browserItem)

        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(NSMenuItem(title: "Hide Project Kestrel", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"))
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(NSMenuItem(title: "Stop Server & Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))

        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // File menu
        let fileMenuItem = NSMenuItem()
        let fileMenu = NSMenu(title: "File")
        fileMenu.addItem(NSMenuItem(title: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))
        fileMenuItem.submenu = fileMenu
        mainMenu.addItem(fileMenuItem)

        // Edit menu
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        NSApp.mainMenu = mainMenu
    }

    // MARK: - Actions

    @objc private func openFullHUD() {
        currentTargetURL = baseURL
        writeTargetURLFile(baseURL)
        loadURL(baseURL, resetRetryWindow: true)
        window.makeKeyAndOrderFront(nil)
    }

    @objc private func openCompactHUD() {
        currentTargetURL = compactURL
        writeTargetURLFile(compactURL)
        loadURL(compactURL, resetRetryWindow: true)
        window.makeKeyAndOrderFront(nil)
    }

    @objc private func reloadHUD() {
        if webView.url != nil {
            webView.reload()
        } else {
            loadURL(currentTargetURL, resetRetryWindow: true)
        }
    }

    @objc private func openInDefaultBrowser() {
        let url = webView.url ?? currentTargetURL ?? baseURL!
        NSWorkspace.shared.open(url)
    }

    // MARK: - URL & ctl.sh Resolution

    private func nonEmpty(_ value: String?) -> String? {
        guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    private func resolveCtlPath() -> String {
        let fm = FileManager.default
        if let envCtl = nonEmpty(ProcessInfo.processInfo.environment["KESTREL_HYPE_CTL"]),
           fm.isExecutableFile(atPath: envCtl) {
            return envCtl
        }
        let siblingCtl = Bundle.main.bundleURL
            .deletingLastPathComponent()
            .appendingPathComponent("ctl.sh")
            .path
        if fm.isExecutableFile(atPath: siblingCtl) {
            return siblingCtl
        }
        return fallbackCtlPath
    }

    private func isLocalHost(_ host: String?) -> Bool {
        guard let h = host?.lowercased() else { return false }
        return h == "127.0.0.1" || h == "localhost" || h == "::1" || h == configuredHost.lowercased()
    }

    private func validatedLocalURL(_ raw: String?) -> URL? {
        guard let text = nonEmpty(raw),
              let url = URL(string: text),
              let scheme = url.scheme?.lowercased(),
              scheme == "http",
              isLocalHost(url.host) else {
            return nil
        }
        return url
    }

    private func readTargetURLFile() -> (url: URL, signature: String)? {
        let fm = FileManager.default
        guard fm.fileExists(atPath: targetURLFileURL.path),
              let raw = try? String(contentsOf: targetURLFileURL, encoding: .utf8),
              let url = validatedLocalURL(raw) else {
            return nil
        }
        let attrs = try? fm.attributesOfItem(atPath: targetURLFileURL.path)
        let mtime = (attrs?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        let sig = "\(url.absoluteString)|\(mtime)"
        return (url, sig)
    }

    private func writeTargetURLFile(_ url: URL) {
        let fm = FileManager.default
        try? fm.createDirectory(at: runDirURL, withIntermediateDirectories: true)
        let tmpURL = runDirURL.appendingPathComponent("target_url.tmp.\(getpid())")
        if let data = "\(url.absoluteString)\n".data(using: .utf8) {
            try? data.write(to: tmpURL, options: .atomic)
            _ = try? fm.replaceItemAt(targetURLFileURL, withItemAt: tmpURL)
            if fm.fileExists(atPath: tmpURL.path) {
                try? fm.removeItem(at: targetURLFileURL)
                try? fm.moveItem(at: tmpURL, to: targetURLFileURL)
            }
            if let entry = readTargetURLFile() {
                lastAppliedTargetFileSignature = entry.signature
            }
        }
    }

    private func resolveInitialTargetURL() -> URL {
        let args = CommandLine.arguments
        var i = 1
        var argCompact = false
        while i < args.count {
            let arg = args[i]
            if arg == "--url", i + 1 < args.count {
                if let custom = validatedLocalURL(args[i + 1]) {
                    return custom
                }
                i += 1
            } else if arg.hasPrefix("--url=") {
                let raw = String(arg.dropFirst("--url=".count))
                if let custom = validatedLocalURL(raw) {
                    return custom
                }
            } else if arg == "--compact" {
                argCompact = true
            }
            i += 1
        }
        if argCompact {
            return compactURL
        }
        if let entry = readTargetURLFile() {
            lastAppliedTargetFileSignature = entry.signature
            return entry.url
        }
        return baseURL
    }

    @discardableResult
    private func applyTargetURLFileIfChanged(forceReloadIfEmpty: Bool) -> Bool {
        guard let entry = readTargetURLFile() else {
            if forceReloadIfEmpty && webView.url == nil {
                loadURL(currentTargetURL, resetRetryWindow: true)
                return true
            }
            return false
        }
        let sigChanged = entry.signature != lastAppliedTargetFileSignature
        let urlChanged = entry.url.absoluteString != webView.url?.absoluteString
        if sigChanged || urlChanged {
            lastAppliedTargetFileSignature = entry.signature
            currentTargetURL = entry.url
            if urlChanged || webView.url == nil {
                loadURL(entry.url, resetRetryWindow: true)
                return true
            }
        }
        return false
    }

    // MARK: - Server Lifecycle

    private func makeCtlProcess(arguments: [String]) -> Process {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: ctlPath)
        process.arguments = arguments
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "\(NSHomeDirectory())/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:\(env["PATH"] ?? "")"
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        return process
    }

    private func startServerAndLoadInitial() {
        lifecycleQueue.async { [weak self] in
            guard let self = self else { return }
            let process = self.makeCtlProcess(arguments: ["start"])
            do {
                try process.run()
                process.waitUntilExit()
            } catch {
                // Continue to load attempt; server may already be running externally.
            }
            DispatchQueue.main.async { [weak self] in
                guard let self = self else { return }
                self.isNavigatingInitial = true
                self.loadURL(self.currentTargetURL, resetRetryWindow: true)
            }
        }
    }

    private func runCtlSync(arguments: [String], timeout: TimeInterval) {
        let process = makeCtlProcess(arguments: arguments)
        let done = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in
            done.signal()
        }
        do {
            try process.run()
        } catch {
            return
        }
        if done.wait(timeout: .now() + timeout) == .timedOut {
            if process.isRunning {
                process.terminate()
                _ = done.wait(timeout: .now() + 0.5)
            }
        }
    }

    // MARK: - Navigation & Retry

    private func loadURL(_ url: URL, resetRetryWindow: Bool) {
        retryWorkItem?.cancel()
        retryWorkItem = nil
        if resetRetryWindow {
            retryDeadline = Date().addingTimeInterval(initialRetryWindowSeconds)
        }
        let req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10.0)
        webView.load(req)
    }

    private func scheduleRetryIfAllowed(for url: URL?) {
        guard let deadline = retryDeadline, Date() < deadline else {
            isNavigatingInitial = false
            retryDeadline = nil
            return
        }
        let target = url ?? currentTargetURL ?? baseURL!
        retryWorkItem?.cancel()
        let item = DispatchWorkItem { [weak self] in
            guard let self = self else { return }
            self.loadURL(target, resetRetryWindow: false)
        }
        retryWorkItem = item
        DispatchQueue.main.asyncAfter(deadline: .now() + initialRetryDelaySeconds, execute: item)
    }

    // MARK: - WKNavigationDelegate

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url,
              let scheme = url.scheme?.lowercased() else {
            decisionHandler(.allow)
            return
        }
        if (scheme == "http" || scheme == "https"), !isLocalHost(url.host) {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        isNavigatingInitial = false
        retryDeadline = nil
        retryWorkItem?.cancel()
        retryWorkItem = nil
        if let loaded = webView.url, validatedLocalURL(loaded.absoluteString) != nil {
            currentTargetURL = loaded
        }
        pushHostVisibility()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled {
            return
        }
        if isNavigatingInitial || retryDeadline != nil {
            scheduleRetryIfAllowed(for: currentTargetURL)
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled {
            return
        }
        if isNavigatingInitial || retryDeadline != nil {
            scheduleRetryIfAllowed(for: currentTargetURL)
        }
    }

    // MARK: - WKUIDelegate

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url, let scheme = url.scheme?.lowercased() {
            if (scheme == "http" || scheme == "https"), !isLocalHost(url.host) {
                NSWorkspace.shared.open(url)
            } else {
                webView.load(navigationAction.request)
            }
        }
        return nil
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
EOF

# 4. Compile native Swift binary into .app bundle.
mkdir -p "$MACOS_DIR" "$RESOURCES_DIR"
/usr/bin/xcrun swiftc -O -framework AppKit -framework WebKit "$SWIFT_SRC" -o "${MACOS_DIR}/ProjectKestrel"

# 5. Stamp custom icon + clean Info.plist metadata.
cp "$ICON_ICNS" "${RESOURCES_DIR}/applet.icns"

PLIST="${BUILT_APP}/Contents/Info.plist"
cat > "$PLIST" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleExecutable</key>
	<string>ProjectKestrel</string>
	<key>CFBundleIdentifier</key>
	<string>io.github.smartpanda.project-kestrel</string>
	<key>CFBundleName</key>
	<string>Project Kestrel</string>
	<key>CFBundleDisplayName</key>
	<string>Project Kestrel</string>
	<key>CFBundleShortVersionString</key>
	<string>1.1.0</string>
	<key>CFBundleVersion</key>
	<string>1.1.0</string>
	<key>CFBundleIconFile</key>
	<string>applet</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>LSMinimumSystemVersion</key>
	<string>13.0</string>
	<key>NSHighResolutionCapable</key>
	<true/>
	<key>NSAppTransportSecurity</key>
	<dict>
		<key>NSAllowsLocalNetworking</key>
		<true/>
	</dict>
</dict>
</plist>
PLIST
/usr/bin/plutil -lint "$PLIST" >/dev/null

# 6. Clear stray xattrs and ad-hoc sign after mutating Info.plist/applet.icns.
xattr -cr "$BUILT_APP" 2>/dev/null || true
/usr/bin/codesign --force --deep --sign - "$BUILT_APP"

# 7. Install to requested destination(s) and register with LaunchServices.
install_bundle() {
  local dest="$1"
  mkdir -p "$(dirname "$dest")"
  rm -rf "$dest"
  /usr/bin/ditto "$BUILT_APP" "$dest"
  xattr -cr "$dest" 2>/dev/null || true
  /usr/bin/codesign --force --deep --sign - "$dest"
}

if [[ "$MODE" == "both" || "$MODE" == "local" ]]; then
  install_bundle "$LOCAL_APP"
  if [[ -x "$LSREGISTER" ]]; then
    "$LSREGISTER" -f "$LOCAL_APP"
  fi
  printf '[build-app.sh] built %s\n' "$LOCAL_APP"
fi

if [[ "$MODE" == "both" || "$MODE" == "user" ]]; then
  if [[ "$INSTALLED_APP" != "$LEGACY_USER_APP" ]]; then
    rm -rf "$LEGACY_USER_APP"
  fi
  install_bundle "$INSTALLED_APP"
  if [[ -x "$LSREGISTER" ]]; then
    # Register installed copy last so Raycast/Spotlight prefer it.
    "$LSREGISTER" -f "$INSTALLED_APP"
  fi
  /usr/bin/mdimport "$INSTALLED_APP" >/dev/null 2>&1 || true
  printf '[build-app.sh] installed %s\n' "$INSTALLED_APP"
fi
