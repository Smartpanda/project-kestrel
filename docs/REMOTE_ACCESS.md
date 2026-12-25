# Remote Access & Installable PWA

Project Kestrel binds to `127.0.0.1:4242` by default with zero authentication in local loopback mode. When exposing the HUD to a phone or secondary workstation, run in `--remote` mode behind an HTTPS terminator so pairing authentication, cookie security, and Progressive Web App (PWA) installation all work correctly.

---

## Primary Path — Tailscale (`tailscale serve`)

Tailscale gives you private HTTPS on your MagicDNS tailnet hostname (referred to below as `<mac>.<tailnet-dns>`, visible in `tailscale status`) without opening router ports or exposing Kestrel to the public internet.

### 1. Start Kestrel in remote mode

Allow your Tailscale MagicDNS hostname so the `Host` header check passes (blocks DNS rebinding):

```bash
python3 app/kestrel.py serve --remote --allowed-host <mac>.<tailnet-dns>
```

### 2. Terminate HTTPS with `tailscale serve`

Proxy HTTPS port `443` on your tailnet hostname to local Kestrel:

```bash
tailscale serve --bg --https=443 http://127.0.0.1:4242
```

> **Warning:** **Never use `tailscale funnel`.** `funnel` exposes your HUD publicly outside your tailnet; `tailscale serve` keeps traffic private to devices authenticated on your tailnet.

### 3. Pair and install the PWA on your phone

Generate the pairing URL (and terminal UTF-8 QR code if `qrencode` is installed on `PATH`):

```bash
python3 app/kestrel.py pair --host <mac>.<tailnet-dns>
```

- Open the printed `https://<mac>.<tailnet-dns>/pair?token=...` link on your phone.
- Kestrel validates the token, sets an `HttpOnly; SameSite=Strict; Secure` session cookie (`kestrel_session`), and redirects (`302`) to `/` to strip the token from the URL bar.
- In mobile Safari / Chrome: **Share → Add to Home Screen** (or **Install App**). HTTPS is required for iOS and Android to register `sw.js` and allow standalone PWA installation.

### Snippet Redaction & Forwarding Headers

Remote requests automatically blank `task` and `prompt_snippet` fields and mark payloads with `"redacted": true` in `/stream` (snapshot and live events), `/chats`, and `/api/usage`.

- To reveal or hide snippets for the current browser session, use the HUD toggle, which calls `POST /api/prefs` with `{"show_snippets": true}` or `{"show_snippets": false}` and sets the `kestrel_snippets` cookie.
- Because `tailscale serve` forwards to `127.0.0.1`, Kestrel treats any request carrying `X-Forwarded-For`, `X-Forwarded-Proto`, `Tailscale-User-Login`, `Cf-Connecting-Ip`, or `Cf-Access-Jwt-Assertion` as remote. After bringing up `tailscale serve`, confirm those headers are present on proxied requests (for example, check that an unauthenticated request gets `401` and remote responses include `"redacted": true`). If a proxy setup sends no forwarding headers, run with `--remote` so authentication remains enforced on all non-public routes.

---

## Second Supported Path — Cloudflare Tunnel + Access (Own Domain)

If you prefer accessing Kestrel at a hostname on your own Cloudflare-managed domain, run it behind Cloudflare Tunnel (`cloudflared`) and Cloudflare Access.

> **Note:** Live tunnel, DNS record, and Cloudflare Access provisioning are **not** performed automatically by Kestrel. Treat live provisioning as a separate approved infrastructure step after Phase 1 verification passes.

### 1. Configure `cloudflared` ingress

Add an ingress rule pointing your placeholder hostname `kestrel.<your-domain>` to Kestrel's local listener:

```yaml
ingress:
  - hostname: kestrel.<your-domain>
    service: http://127.0.0.1:4242
  - service: http_status:404
```

### 2. Configure Cloudflare Access

Create a self-hosted Cloudflare Access application covering `kestrel.<your-domain>` with an explicit **email allowlist policy** restricting access to your own email address(es).

### 3. Start Kestrel with `--remote` and `--allowed-host`

```bash
python3 app/kestrel.py serve --remote --allowed-host kestrel.<your-domain>
```

### 4. Pair your device (defense in depth)

The Kestrel pairing token is **still required** behind Cloudflare Access:

```bash
python3 app/kestrel.py pair --host kestrel.<your-domain>
```

Open the generated `https://kestrel.<your-domain>/pair?token=...` link once per browser/device to establish the `kestrel_session` cookie.

Both `Cf-Connecting-Ip` and `Cf-Access-Jwt-Assertion` mark requests as remote (presence only; Phase 1 does not perform cryptographic JWT verification inside Kestrel — authentication is enforced by Access at the edge plus the Kestrel pairing token at the origin).

---

## Known Limitations

- **Cursor custom-endpoint traffic:** Cursor routes custom-endpoint requests through Cursor's cloud rather than directly from localhost, so `app/proxy.py` cannot intercept Cursor traffic on `127.0.0.1`. Do **not** expose `app/proxy.py` publicly to work around this.
- **What the local proxy covers:** `python3 app/kestrel.py proxy` is intended for local OpenAI-compatible clients such as Continue, Open WebUI, and scripts.
- **No wildcard CORS in any mode:** `Access-Control-Allow-Origin: *` is removed in both local and remote modes (same-origin only). Cross-origin `fetch` or `EventSource` requests and unexpected `Host` headers are rejected.
