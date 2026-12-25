(() => {
  "use strict";

  const nav = document.getElementById("toy-slot-tabs");
  if (!nav || typeof fetch !== "function") return;

  function sanitizeToyHref(href) {
    if (typeof href !== "string") return "#";
    const raw = href.trim();
    if (!raw || raw.startsWith("//")) return "#";
    const lower = raw.toLowerCase();
    if (
      lower.startsWith("javascript:") ||
      lower.startsWith("data:") ||
      lower.startsWith("vbscript:")
    ) {
      return "#";
    }
    if ((raw.startsWith("./") && !raw.startsWith(".//")) || raw.startsWith("/toys/")) {
      return raw;
    }
    try {
      const parsed = new URL(raw);
      return parsed.protocol === "https:" ? raw : "#";
    } catch {
      return "#";
    }
  }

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
      const safeHref = sanitizeToyHref(item.href);
      const a = document.createElement("a");
      a.className = "rack-slot-tab fui-mono";
      a.href = safeHref;
      const shortName = String(item.name || item.id).toUpperCase().replace(" 3D ", " ");
      const shortJa = item.nameJa ? String(item.nameJa).replace("クラドニ共鳴器", "") : "";
      const label = [item.slot, shortName, shortJa].filter(Boolean).join(" · ");
      a.textContent = label;

      if (safeHref !== "#") {
        const targetPath = normalizeSlotPath(safeHref);
        const isCurrent = targetPath === currentPath || (item.id === "merkaba-chladni" && currentPath.endsWith("/"));
        if (isCurrent) {
          a.classList.add("is-active");
          a.setAttribute("aria-current", "page");
        }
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
