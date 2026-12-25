import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function parseOutDir(argv) {
  let outDir = path.join(__dirname, "dist", "toys");
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--out") {
      const next = argv[i + 1];
      if (!next) throw new Error("Missing path value after --out");
      outDir = path.resolve(next);
      i += 1;
    } else if (arg.startsWith("--out=")) {
      outDir = path.resolve(arg.slice("--out=".length));
    }
  }
  return outDir;
}

const OUT_DIR = parseOutDir(process.argv.slice(2));
const SOURCE_HTML = path.join(__dirname, "merkaba-chladni.html");

const FORBIDDEN_TOKENS = ["shadow" + "Blur", "gstatic" + ".com"];

function assertClean(label, content) {
  for (const token of FORBIDDEN_TOKENS) {
    if (content.includes(token)) {
      throw new Error(`Forbidden token "${token}" detected in ${label}`);
    }
  }
}

const sourceHtml = fs.readFileSync(SOURCE_HTML, "utf8");
assertClean("merkaba-chladni.html", sourceHtml);

// Extract inline <script> kernel verbatim
const scriptMatch = sourceHtml.match(/<script\b(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/i);
if (!scriptMatch) {
  throw new Error("Could not locate inline <script> kernel in merkaba-chladni.html");
}
const kernelJs = scriptMatch[1].replace(/^\r?\n/, "");
assertClean("merkaba-chladni.js", kernelJs);

// Extract interactive stage & control ribbon markup verbatim from source
const bodyMatch = sourceHtml.match(/<body\b[^>]*>([\s\S]*?)<script\b/i);
if (!bodyMatch) {
  throw new Error("Could not locate body markup before <script> in merkaba-chladni.html");
}
const standaloneStageMarkup = bodyMatch[1].trim();
const rackStageMarkup = standaloneStageMarkup.replace(
  '<canvas id="stage" class="w-full" style="height: 352px;"></canvas>',
  '<canvas id="stage" class="w-full"></canvas>'
);

if (rackStageMarkup === standaloneStageMarkup) {
  throw new Error("Expected standalone canvas inline height style to remove for rack stage");
}

const FAVICON_DATA_URI =
  "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' fill='%23050508'/%3E%3Cpolygon points='16,3 27,23 5,23' fill='none' stroke='%23f59e0b' stroke-width='1.8'/%3E%3Cpolygon points='16,29 5,9 27,9' fill='none' stroke='%23b948ff' stroke-width='1.4'/%3E%3C/svg%3E";

const manifest = [
  {
    id: "merkaba-chladni",
    slot: "01",
    name: "Merkaba 3D Chladni",
    nameJa: "星形八面体クラドニ共鳴器",
    href: "./",
    standaloneHref: "./merkaba-chladni.html",
    helios: "helios[LB-04, GM-05, NR-03+NR-05, VC-00, HF-07]",
    specs: ["DUAL-TRIAD CSG", "16,384 SILICA GRAINS", "A2 110HZ REF"]
  }
];

const toysCss = `/* Sun Dog Helios FUI — Kinetic Toys Unified Stylesheet */
:root,
[data-theme="helios"] {
  --ground: #050508;
  --surface-1: #0b0c12;
  --surface-2: #12141f;
  --foreground: #f3f4f6;
  --muted-foreground: #9aa0b0;
  --card: #0b0c12;
  --card-border: rgba(245, 158, 11, 0.22);
  --border: rgba(245, 158, 11, 0.28);
  --primary: #f59e0b;
  --accent-uv: #b948ff;
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  color-scheme: dark;
}

[data-theme="original"] {
  --ground: #060405;
  --surface-1: #0b0607;
  --surface-2: #12090a;
  --foreground: #f7ede2;
  --muted-foreground: #b99372;
  --card: #0b0607;
  --card-border: rgba(240, 135, 36, 0.30);
  --border: rgba(240, 135, 36, 0.46);
  --primary: #f08724;
  --accent-uv: #e31c18;
  --accent-mint: #5ee39b;
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  color-scheme: dark;
}

[data-theme="modern"] {
  --ground: #09090b;
  --surface-1: #0f0f12;
  --surface-2: #18181b;
  --foreground: #f4f4f5;
  --muted-foreground: #a1a1aa;
  --card: #0f0f12;
  --card-border: rgba(255, 255, 255, 0.10);
  --border: rgba(213, 180, 101, 0.28);
  --primary: #d5b465;
  --accent-uv: #6b7cff;
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  color-scheme: dark;
}

[data-theme="mono"] {
  --ground: #0a0a0a;
  --surface-1: #0e0e0e;
  --surface-2: #171717;
  --foreground: #e9e9e9;
  --muted-foreground: #8a8a8a;
  --card: #0e0e0e;
  --card-border: rgba(255, 255, 255, 0.14);
  --border: rgba(233, 233, 233, 0.24);
  --primary: #e9e9e9;
  --accent-uv: #9a9a9a;
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  color-scheme: dark;
}

*, *::before, *::after {
  box-sizing: border-box;
  border-width: 0;
  border-style: solid;
  border-color: var(--border);
  border-radius: 0px;
}

html {
  line-height: 1.45;
  -webkit-text-size-adjust: 100%;
  background: var(--ground);
  color: var(--foreground);
  overflow-x: hidden;
}

body {
  margin: 0;
  line-height: inherit;
  background: var(--ground);
  color: var(--foreground);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Hiragino Kaku Gothic ProN", "Hiragino Sans", "Yu Gothic UI", "Meiryo", "Noto Sans JP", monospace;
  overflow-x: hidden;
}

.toy-rack-body {
  min-height: 100dvh;
  background: var(--ground);
  color: var(--foreground);
  display: flex;
  flex-direction: column;
}

.toy-standalone-body {
  height: 100dvh;
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--ground);
  color: var(--foreground);
}

.toy-standalone-body > div {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
}

.toy-standalone-body > div > .relative {
  flex: 1 1 auto;
  min-height: 220px;
  position: relative;
}

.toy-standalone-body #stage {
  width: 100%;
  height: 100%;
  display: block;
}

.toy-standalone-body > div > .flex {
  flex: 0 0 auto;
}

button, input, a {
  font: inherit;
  color: inherit;
  margin: 0;
}

button {
  padding: 0;
  background: transparent;
  cursor: pointer;
}

a {
  text-decoration: none;
}

/* Utility classes for embedded resonator markup */
.antialiased { -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; }
.bg-transparent { background-color: transparent; }
.bg-\\[var\\(--card\\)\\] { background-color: var(--card); }
.text-\\[var\\(--foreground\\)\\] { color: var(--foreground); }
.text-\\[var\\(--muted-foreground\\)\\] { color: var(--muted-foreground); }
.border { border-width: 1px; }
.border-t { border-top-width: 1px; }
.border-b { border-bottom-width: 1px; }
.border-\\[var\\(--border\\)\\] { border-color: var(--border); }
.border-\\[var\\(--card-border\\)\\] { border-color: var(--card-border); }
.hover\\:border-\\[var\\(--primary\\)\\]:hover { border-color: var(--primary); }
.flex { display: flex; }
.flex-wrap { flex-wrap: wrap; }
.items-center { align-items: center; }
.justify-between { justify-content: space-between; }
.relative { position: relative; }
.w-full { width: 100%; }
.w-11 { width: 2.75rem; }
.w-20 { width: 5rem; }
.min-w-0 { min-width: 0; }
.m-0 { margin: 0; }
.p-0 { padding: 0; }
.pt-1\\.5 { padding-top: 0.375rem; }
.pb-1 { padding-bottom: 0.25rem; }
.px-0\\.5 { padding-left: 0.125rem; padding-right: 0.125rem; }
.px-1\\.5 { padding-left: 0.375rem; padding-right: 0.375rem; }
.py-0\\.5 { padding-top: 0.125rem; padding-bottom: 0.125rem; }
.gap-1 { gap: 0.25rem; }
.gap-1\\.5 { gap: 0.375rem; }
.gap-x-2 { column-gap: 0.5rem; }
.gap-y-1 { row-gap: 0.25rem; }
.text-xs { font-size: 0.75rem; line-height: 1rem; }
.text-right { text-align: right; }
.font-mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Hiragino Kaku Gothic ProN", "Hiragino Sans", "Yu Gothic UI", "Meiryo", "Noto Sans JP", monospace; }
.tracking-widest { letter-spacing: 0.1em; }
.tabular-nums { font-variant-numeric: tabular-nums; }
.select-none { user-select: none; -webkit-user-select: none; }
.whitespace-nowrap { white-space: nowrap; }

@media (min-width: 640px) {
  .sm\\:gap-1\\.5 { gap: 0.375rem; }
  .sm\\:gap-y-1\\.5 { row-gap: 0.375rem; }
  .sm\\:px-2 { padding-left: 0.5rem; padding-right: 0.5rem; }
  .sm\\:py-1 { padding-top: 0.25rem; padding-bottom: 0.25rem; }
  .sm\\:w-24 { width: 6rem; }
}

/* Shared FUI controls */
.fui-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Hiragino Kaku Gothic ProN", "Hiragino Sans", "Yu Gothic UI", "Meiryo", "Noto Sans JP", monospace;
  font-variant-numeric: tabular-nums;
}

.fui-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.08em;
  border-radius: 0px;
  transition: background-color 140ms var(--ease-out),
              border-color 140ms var(--ease-out),
              color 140ms var(--ease-out);
}

.fui-btn:focus-visible,
.rack-slot-tab:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 1px;
}

#stage {
  touch-action: none;
  cursor: grab;
  display: block;
  width: 100%;
  background: var(--ground);
}

#stage:active {
  cursor: grabbing;
}

.toy-rack-stage #stage {
  height: clamp(352px, calc(100dvh - 178px), 680px);
}

input[type="range"].fui-slider {
  -webkit-appearance: none;
  appearance: none;
  height: 2px;
  background: var(--border);
  outline: none;
  border-radius: 0px;
}

input[type="range"].fui-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 10px;
  height: 16px;
  border-radius: 0px;
  background: var(--primary);
  cursor: pointer;
  border: 1px solid var(--foreground);
}

input[type="range"].fui-slider::-moz-range-thumb {
  width: 10px;
  height: 16px;
  border-radius: 0px;
  background: var(--primary);
  cursor: pointer;
  border: 1px solid var(--foreground);
}

/* Toy Rack Chrome */
.helios-rack-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 0.75rem;
  width: 100%;
  min-width: 0;
  padding: 0.5rem 0.75rem;
  background: var(--surface-1);
  border-bottom: 1px solid var(--border);
  font-size: 0.7rem;
  letter-spacing: 0.09em;
  text-transform: uppercase;
}

.rack-bar-left,
.rack-bar-right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
  min-width: 0;
}

.rack-back,
.rack-clean-link {
  padding: 0.28rem 0.55rem;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--foreground);
  white-space: nowrap;
  font-size: 0.68rem;
}

.rack-back:hover,
.rack-clean-link:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.rack-ledger {
  color: var(--muted-foreground);
  white-space: nowrap;
  font-size: 0.68rem;
}

.rack-slot-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem;
  min-width: 0;
  max-width: 100%;
}

.rack-slot-tab {
  display: inline-flex;
  align-items: center;
  padding: 0.28rem 0.6rem;
  border: 1px solid transparent;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--muted-foreground);
  font-size: 0.68rem;
  letter-spacing: 0.08em;
  white-space: nowrap;
  transition: border-color 140ms var(--ease-out),
              color 140ms var(--ease-out),
              background-color 140ms var(--ease-out);
}

.rack-slot-tab:hover {
  color: var(--foreground);
  border-color: var(--card-border);
}

.rack-slot-tab[aria-current="page"],
.rack-slot-tab.is-active {
  color: var(--primary);
  background: var(--surface-2);
  border-color: var(--card-border);
  border-bottom: 2px solid var(--primary);
}

.rack-main {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 1600px;
  min-width: 0;
  margin: 0 auto;
  padding: 0.5rem 0.75rem 0.75rem;
}

.rack-specimen-header {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.25rem 0.75rem;
  padding: 0.35rem 0 0.45rem;
  border-top: 1px solid transparent;
  min-width: 0;
}

.rack-specimen-title {
  margin: 0;
  font-size: 0.78rem;
  font-weight: 600;
  letter-spacing: 0.09em;
  color: var(--foreground);
  min-width: 0;
}

.rack-specimen-spec {
  margin: 0;
  font-size: 0.68rem;
  letter-spacing: 0.08em;
  color: var(--muted-foreground);
  font-variant-numeric: tabular-nums;
  min-width: 0;
}

.toy-rack-stage {
  width: 100%;
  min-width: 0;
  background: var(--surface-1);
  border-left: 1px solid var(--card-border);
  border-right: 1px solid var(--card-border);
  border-bottom: 1px solid var(--card-border);
}

.toy-rack-stage > div > .flex {
  padding: 0.375rem 0.5rem;
  background: var(--surface-1);
  min-width: 0;
  max-width: 100%;
}

/* Laptop-band compaction (1280px - 1728px) */
@media (min-width: 1280px) and (max-width: 1728px) {
  .helios-rack-bar {
    padding: 0.4rem 0.65rem;
    gap: 0.4rem 0.65rem;
  }
  .rack-main {
    padding: 0.35rem 0.65rem 0.5rem;
  }
  .rack-specimen-header {
    padding: 0.25rem 0 0.35rem;
  }
}

/* Narrow / mobile compaction (<= 640px, verified at 390x844) */
@media (max-width: 640px) {
  .helios-rack-bar {
    padding: 0.4rem 0.5rem;
    gap: 0.35rem 0.5rem;
  }
  .rack-bar-left,
  .rack-bar-right {
    width: 100%;
    justify-content: space-between;
    gap: 0.35rem 0.45rem;
  }
  .rack-ledger {
    white-space: normal;
    font-size: 0.62rem;
    letter-spacing: 0.06em;
  }
  .rack-slot-tabs {
    width: 100%;
    order: 3;
  }
  .rack-slot-tab {
    max-width: 100%;
    white-space: normal;
    font-size: 0.64rem;
    padding: 0.24rem 0.45rem;
    line-height: 1.3;
  }
  .rack-main {
    padding: 0.35rem 0.375rem 0.5rem;
  }
  .rack-specimen-title {
    font-size: 0.68rem;
    letter-spacing: 0.06em;
    overflow-wrap: anywhere;
  }
  .rack-specimen-spec {
    font-size: 0.62rem;
    letter-spacing: 0.05em;
    overflow-wrap: anywhere;
  }
  .toy-rack-stage > div > .flex,
  .toy-standalone-body > div > .flex {
    padding: 0.3rem 0.35rem;
    gap: 0.25rem;
  }
  .fui-btn {
    font-size: 0.68rem;
    padding: 0.25rem 0.4rem;
    letter-spacing: 0.05em;
  }
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    transition-duration: 0.01ms !important;
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
  }
}
`;

const rackJs = `(() => {
  "use strict";

  const nav = document.getElementById("toy-slot-tabs");
  if (!nav || typeof fetch !== "function") return;

  function normalizeSlotPath(href) {
    try {
      return new URL(href, window.location.href).pathname;
    } catch {
      return "";
    }
  }

  function renderSlots(items) {
    if (!Array.isArray(items) || items.length === 0) return;
    const currentPath = window.location.pathname;
    const frag = document.createDocumentFragment();

    for (const item of items) {
      if (!item || !item.id || !item.href) continue;
      const a = document.createElement("a");
      a.className = "rack-slot-tab fui-mono";
      a.href = item.href;
      const shortName = String(item.name || item.id).toUpperCase().replace(" 3D ", " ");
      const shortJa = item.nameJa ? String(item.nameJa).replace("クラドニ共鳴器", "") : "";
      const label = [item.slot, shortName, shortJa].filter(Boolean).join(" · ");
      a.textContent = label;

      const targetPath = normalizeSlotPath(item.href);
      const isCurrent = targetPath === currentPath || (item.id === "merkaba-chladni" && currentPath.endsWith("/"));
      if (isCurrent) {
        a.classList.add("is-active");
        a.setAttribute("aria-current", "page");
      }
      frag.appendChild(a);
    }

    if (frag.childNodes.length > 0) {
      nav.replaceChildren(frag);
    }
  }

  fetch("./toys-manifest.json", { credentials: "same-origin" })
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => renderSlots(data))
    .catch(() => {
      /* Preserve server-rendered default slot tab on offline/file:// access */
    });
})();
`;

const indexHtml = `<!DOCTYPE html>
<html lang="en" data-theme="helios" data-halation="off">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Sun Dog · Bay 05 · Kinetic Toys — Merkaba 3D Chladni</title>
  <link rel="icon" type="image/svg+xml" href="${FAVICON_DATA_URI}" />
  <link rel="stylesheet" href="./toys.css" />
</head>
<body class="toy-rack-body antialiased m-0 p-0 select-none">
  <header class="helios-rack-bar fui-mono">
    <div class="rack-bar-left">
      <a href="/tools/" class="fui-btn rack-back">← /TOOLS</a>
      <span class="rack-ledger">SUN DOG · BAY 05 · KINETIC TOYS</span>
    </div>
    <nav id="toy-slot-tabs" class="rack-slot-tabs" aria-label="Kinetic Toy Slots">
      <a href="./" class="rack-slot-tab fui-mono is-active" aria-current="page">01 · MERKABA CHLADNI · 星形八面体</a>
    </nav>
    <div class="rack-bar-right">
      <a href="./merkaba-chladni.html" class="fui-btn rack-clean-link">CLEAN VIEW ↗</a>
    </div>
  </header>

  <main class="rack-main">
    <section class="rack-specimen-header fui-mono" aria-label="Active Specimen">
      <h1 class="rack-specimen-title">01 // MERKABA 3D CHLADNI RESONATOR · 星形八面体クラドニ共鳴器</h1>
      <p class="rack-specimen-spec">DUAL-TRIAD CSG · 16,384 SILICA GRAINS · A2 110HZ HARMONIC REF</p>
    </section>

    <section class="toy-rack-stage" aria-label="Interactive Resonator Stage">
      ${rackStageMarkup}
    </section>
  </main>

  <script src="./merkaba-chladni.js"></script>
  <script src="./rack.js"></script>
</body>
</html>
`;

const standaloneEmbedHtml = `<!DOCTYPE html>
<html lang="en" data-theme="helios" data-halation="off">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Merkaba 3D Chladni Resonator · 星形八面体クラドニ共鳴器</title>
  <link rel="icon" type="image/svg+xml" href="${FAVICON_DATA_URI}" />
  <link rel="stylesheet" href="./toys.css" />
</head>
<body class="toy-standalone-body antialiased p-0 m-0 select-none">
  ${standaloneStageMarkup}

  <script src="./merkaba-chladni.js"></script>
</body>
</html>
`;

const outputs = {
  "merkaba-chladni.js": kernelJs,
  "toys.css": toysCss,
  "toys-manifest.json": JSON.stringify(manifest, null, 2) + "\n",
  "rack.js": rackJs,
  "index.html": indexHtml,
  "merkaba-chladni.html": standaloneEmbedHtml
};

fs.mkdirSync(OUT_DIR, { recursive: true });

for (const [name, content] of Object.entries(outputs)) {
  assertClean(name, content);
  const dest = path.join(OUT_DIR, name);
  fs.writeFileSync(dest, content, "utf8");
}

console.log(`Built ${Object.keys(outputs).length} artifacts -> ${OUT_DIR}`);
for (const [name, content] of Object.entries(outputs)) {
  console.log(`  ${name}: ${Buffer.byteLength(content, "utf8")} bytes`);
}
