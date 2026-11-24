English · [Türkçe](tr/ADMIN-UI.md)

# Admin UI (`/ui`)

mt5-trader carries a small, read-mostly admin panel: mode, account, EA link, positions, bots,
command queue, settings, a setup guide and the log. It is plain HTML/CSS/JS (no build, no external CDN/fonts),
built on `stack_ui` (the vendored, optional komuta-stack-ui package; updated with `stack-ui/scripts/sync-ui.sh`) and runs under `/ui` on the **bridge port** (`HTTP_PORT`, default 8081).

Contents

1. [Screens](#1-screens)
2. [What the panel does and never does](#2-what-the-panel-does-and-never-does)
3. [Setup](#3-setup)
4. [Security model](#4-security-model)
5. [Trade-offs](#5-trade-offs)
6. [Environment variables](#6-environment-variables)
7. [Developer notes](#7-developer-notes)
8. [What was verified and what was not](#8-what-was-verified-and-what-was-not)

## 1. Screens

| Page | What it shows | Action |
|---|---|---|
| **Overview** (`/ui/`) | A large mode badge (DRY / DEMO / LIVE / LOCKED), the account (equity, balance, free/used margin, leverage, account type demo/real, account number only the last 3 digits), the EA link (last sync, version; a silent-EA warning), bridge/MCP (local or open, tool count, Telegram), kill-switch, today's P/L (realised + open), the first 8 positions, recent events | — |
| **Positions and orders** | Live tables (3 s); the owner label comes from the magic: manual / bridge (`EA_MAGIC`), bot name, strategy name | **Close** a position, **cancel** a pending order, **close all** (preview + confirmation) |
| **Bots and strategies** | The `BOT_*` ceilings; for each unit the state, symbol/timeframe/magic, positions, open P/L, realised today, usage bars (daily loss, open positions, largest lot), the kill-switch reason | **Stop**, and for bots **Stop + close positions** (preview + confirmation). No starting: Telegram `/botbaslat`, `/strateji ac` |
| **Commands and events** | Command queue states: waiting (`queued`), sent (`sent`), acknowledged (`done`), failed (`failed`/`expired`/`unknown`), `dry`; the event log | State filter |
| **Settings** | Locked safeguards (MODE, LIVE_ACK, CONFIRM_TRADES, MAX_LOT, MAX_RISK_PERCENT, …), bot ceilings, aliases, panel access, the change log | Only `DEFAULT_SYMBOL`, `DEFAULT_LOT` (≤ `MAX_LOT`), `SYMBOL_ALIASES` can be edited / reset |
| **Setup guide** | A 4-step live checklist: Telegram (is there a token, is the bot running, the number of allowed chats), the steps to log in to the MT5 account over VNC, the EA build checklist (`install-ea.sh` paths, `Result: 0 errors`), an Exness server note; the state of secret values (`…last4`) | — |
| **Log** | `order.error`, kill-switch and strategy errors; WARNING+ application records of this process (secrets `***`, no tracebacks) | Refresh |

Light and dark theme (`prefers-color-scheme`, selectable with the button in the top bar), a bottom menu under 860 px
(Overview, Trades, Bots, History, Settings; Setup and Log are sub-tabs of Settings), and under 640 px tables switch to a
card view.

## 2. What the panel does and never does

It does (all behind sign-in, all CSRF-protected):

- **Risk-reducing actions**, in two steps: the server calls the **same** `confirm=True` tool that Telegram and MCP use
  (`mt5.close`, `mt5.close_all`, `mt5.cancel`, `mt5.bot_stop`, `mt5.strategy_stop`) with no shortcut
  (`allow_shortcut=False`) → the tool's own preview is shown in the confirmation dialog → a second call with a single-use,
  argument-bound `confirm_id`. So all of the core's safeguards apply: in `MODE=demo` a real account
  is refused (`not_demo_account`), `live` without `LIVE_ACK` is locked (`live_not_acknowledged`), in `dry` it is only
  recorded, and if the EA is offline, `ea_offline`.
- **Safe settings:** `DEFAULT_SYMBOL`, `DEFAULT_LOT` (never above `MAX_LOT`), `SYMBOL_ALIASES`. The value is written to
  `DATA_DIR/ui-settings.db` (mode 600), overrides the environment variable, survives a restart;
  each change is recorded as who/when/old/new. "Reset" returns to the environment value.

It never does (the tests verify the **absence** of these endpoints, `tests/test_ui.py`):

- opening a new order (buy/sell, limit/stop), **starting** a bot or strategy (that needs the Telegram confirmation flow);
- changing the mode (`MODE`, `LIVE_ACK`), turning off `CONFIRM_TRADES`, raising limits such as `MAX_LOT`/`BOT_*`;
- any generic endpoint that calls an arbitrary tool;
- showing a secret back: `TELEGRAM_BOT_TOKEN`, `BRIDGE_TOKEN`, `EA_TOKEN`, `HOOK_SECRET`, `PASSWORD` appear only as
  "defined/undefined" and `…last4`; no secret is entered through the UI;
- managing the bridge gate: with `mount_ui(bridge_panel=False)` there is **no** `/ui/api/bridge` (switching the surface on/off, minting a bridge token),
  because a bridge token can open orders. The gate is managed only through the CLI ([BRIDGES.md](BRIDGES.md));
- switching off sign-in protection: with `mount_ui(allow_protection_off=False)` this flow does not exist in mt5-trader (protection is always on even if
  `UI_FORCE_PROTECTION` is not given).

## 3. Setup

### a) Komuta, default manifest (`komuta.yaml`)

The bridge port is not open to the outside (`HTTP_HOST=127.0.0.1`); only the remote screen (noVNC, 3000) is published. The UI
runs but is **not visible from outside**; because `UI_AUTH=komuta` and no Komuta identity arrives, it is closed anyway.
This is the right mode for the first setup (logging in to MT5 over VNC).

### b) Komuta, UI open (`examples/komuta-arayuz.yaml`)

1. First install with the default manifest and log in to the MT5 account from the remote screen (the session stays on the `/config` disk).
2. Apply `examples/komuta-arayuz.yaml` as a revision with the same Stack name. Differences: the bridge/UI port 8081 is
   primary, `HTTP_HOST=0.0.0.0`, `access.signIn: true`, `UI_AUTH=komuta`, `UI_ALLOWED_HOSTS=<service-host>`,
   `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true`; noVNC is not published.
3. In the Komuta console or Komuta MCP (this cannot be expressed in the manifest):
   - turn **forward the visitor identity to the app** on (`x-komuta-identity`, an ES256 JWT);
   - the machine paths are **exempt** from sign-in: `/health`, `/bridge/`, `/mcp`, `/hook/` (their own token/HMAC protections continue);
   - if you wish, only certain emails: `UI_ALLOWED_EMAILS`.
4. Put the service's public host in `UI_ALLOWED_HOSTS` (e.g. `mt5-trader-xxxx.komuta.app`).
5. Open `https://<service-host>/ui/`. If identity forwarding is off, an "Erişim yok" (no access) page appears (403); this is the safe
   default where the UI does not open without an identity.

Verification: `python ../stack-spec/tools/validate_stack.py examples/komuta-arayuz.yaml --allow-placeholders --strict`.

### c) Self-hosted / docker compose (`UI_AUTH=password`)

The default `UI_AUTH=komuta` stays (money risk); choose password mode deliberately. `.env`:

```bash
UI_AUTH=password
UI_FORCE_PROTECTION=1          # recommended: forbids switching off the panel protection
# UI_PASSWORD=<at least 8>     # if given, first-time setup is skipped, the password changes only from env
# UI_SESSION_SECRET=<...>      # if given, sessions are not dropped on restart
```

**First-time setup** (if `UI_PASSWORD` is empty): `/ui/` redirects you to `/ui/setup`. The form asks for the **setup code**
written once to the process log at start:

```
Kurulum kodu / setup code (one-time, changes on restart): XXXX-XXXX-XXXX
```

In Docker `docker compose logs mt5-trader`, on Komuta the service's **Logs** tab. The code is single-use, changes on
restart, case and hyphens do not matter; after 5 wrong attempts per IP in 15 min, or 20 in total, setup
locks (restart). The password must be at least 12 characters and is stored with scrypt in `DATA_DIR/ui-auth.json` (mode 600).
If you forget the password: press **Parolamı unuttum** ("I forgot my password") on the sign-in page (`/ui/reset`). A single-use code valid for 15 minutes is written to the service log (Komuta console → Logs, search for `sıfırlama`); enter the code and the new password, and on saving all old sessions are closed. If the password comes from the `UI_PASSWORD` environment variable, change it there. Your own code: `UI_SETUP_CODE`.

The panel has password change and closing all sessions. `stack_ui`'s **switch protection off** flow is disabled in mt5-trader
(`allow_protection_off=False`; tested). `UI_FORCE_PROTECTION=1` in the manifests states the same rule in the environment (double assurance).

After `docker compose up --build`, `http://127.0.0.1:8081/ui/` (compose publishes the bridge port only to 127.0.0.1).
If you will expose it to an outside network, put a TLS reverse proxy in front.

### d) Local trial without MT5 (run on this machine)

```bash
MODE=dry UI_AUTH=password EA_TOKEN=<8+ chars> DATA_DIR=/tmp/mt5-ui .venv/bin/python -m mt5_trader.main
# use the code on the "Kurulum kodu / setup code" line of the log at http://127.0.0.1:8081/ui/setup
# (or skip first-time setup by giving UI_PASSWORD=<8+ chars>)
# in another terminal the EA simulator (live data):
.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token <the same EA_TOKEN>
# browser: http://127.0.0.1:8081/ui/
```

## 4. Security model

| Topic | Protection |
|---|---|
| Place | `/ui` is attached only to the bridge app; the EA listener (127.0.0.1:8080, `/ea/sync`) has no `/ui` and the bridge has no `/ea` (tested). |
| Identity, `komuta` (default) | Only the `x-komuta-identity` JWT: ES256, a `kid` in the published key set, `iss=komuta-access`, `aud` = `UI_ALLOWED_HOSTS` (otherwise the request host), `exp`/`nbf`/`sid`/`sub`. The `x-komuta-user-id`/`-email` headers are ignored. With no identity, 403 + a redirect page. The `cryptography` package is required (it is in the dependencies). |
| Identity, `password` | The first-time setup code (in the log, single-use) + a scrypt password, or `UI_PASSWORD` (≥ 8); a signed HttpOnly + SameSite=Strict cookie (Secure on HTTPS), 5 failures per IP in 5 min → 429, sessions drop when the password changes. Protection cannot be switched off (`allow_protection_off=False`, tested). |
| Bridge gate | The panel can neither see nor change the gate (`bridge_panel=False`, `/ui/api/bridge` 404, tested); the gate is open by default and managed with the CLI. |
| Misconfiguration | An unknown `UI_AUTH`, a missing password, `off` without `UI_ALLOW_INSECURE` → the UI is closed (403). |
| CSRF | All write endpoints (`POST/PUT/DELETE /ui/api/...`) require `X-CSRF-Token` = the `skui_csrf` cookie and a same-host `Origin`/`Referer` (tested). |
| Core safeguards | Risk-reducing actions call the tool itself: the mode, demo account, LIVE_ACK, EA offline and kill-switch checks cannot be bypassed; the confirmation is single-use and argument-bound (cannot be used for another ticket, tested). |
| Secret leakage | The API and pages contain no secret values (tested: all GET endpoints + pages are scanned). Error texts and the log are masked with `redact`. The account number is only the last 3 digits. |
| Headers | A strict CSP (no inline script/style, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `nosniff`, `/ui/api` `no-store`. |
| Audit | Setting changes are in the `ui-settings.db` audit table; each confirmed action appears in the log as a `UI action … by <user>` line. |

## 5. Trade-offs

- **Exposing it = opening the bridge.** The UI is on the bridge port; publishing the UI also publishes `/bridge`, `/mcp`, `/hook`.
  These are protected by token/HMAC and `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` closes the confirmation shortcut over MCP/HTTP;
  still, the attack surface grows.
- **The remote screen goes away.** Komuta publishes a single primary port; the UI manifest does not publish noVNC. If you need to log in to MT5
  again, return to the default manifest (the session stays on `/config`).
- **Komuta sign-in blocks machines too.** `access.signIn` applies to the whole service; unless the exemption for `/health`, `/bridge/`,
  `/mcp`, `/hook/` is given from the console/MCP, ai-bot, n8n and MCP clients cannot reach the bridge.
- **If `UI_ALLOWED_HOSTS` is empty** `aud` is checked against the request host; since the host header can be
  changed by the client, fill it in to guard against carrying over an identity issued to another Komuta service.
- **The panel can only reduce risk.** Opening orders, starting bots and changing the mode deliberately stay only in the Telegram confirmation
  flow (or in an environment variable); even if the panel is taken over, no money movement can be started; in the worst case
  positions are closed / bots are stopped.
- **Single replica.** Confirmation ids and session revocations are in memory.

## 6. Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `UI_ENABLED` | `true` | `false` → `/ui` is not attached at all |
| `UI_AUTH` | `komuta` | `komuta`, `password`, `off` (only with `UI_ALLOW_INSECURE=1`; not recommended) |
| `UI_ALLOWED_HOSTS` | — | hosts accepted for the identity token's `aud` (fill it in when the UI is published) |
| `UI_ALLOWED_EMAILS` | — | allowed emails (if empty, everyone Komuta lets in) |
| `UI_PASSWORD` | — | password mode (≥ 8 characters); if empty, first-time setup |
| `UI_SETUP_CODE` | random (in the log) | the first-time setup code |
| `UI_FORCE_PROTECTION` | `1` in the manifests | forbids switching protection off; mt5-trader already forbids it in code |
| `UI_SESSION_SECRET` | random | the session signing key (for persistent sessions) |
| `UI_SESSION_TTL` | `43200` | session lifetime (s) |
| `UI_COOKIE_SECURE` | `auto` | `auto`, `true`, `false` |
| `DATA_DIR` | `data` (`/config/mt5-trader` in the image) | `ui-settings.db`, `ui-secrets.json` |

## 7. Developer notes

- Code: `src/mt5_trader/ui_api.py` (endpoints, `mount_admin_ui`), pages in `src/mt5_trader/ui/` (`app.js` shared
  helpers and the two-step action, one `.js` per page, `app.css` on top of the kit's tokens). Wiring:
  `main.build_app()` → `create_app` + `mount_admin_ui`.
- A new page: the `add-ui-page` skill. Do not write inline script/style (CSP); add text with `KUI.el`/`textContent`.
- When adding a new action, wire only a risk-reducing `confirm=True` tool with `two_step(...)` and deliberately update the list of write endpoints in
  `tests/test_ui.py::test_no_order_opening_mode_or_start_endpoints`.
- Tests: `.venv/bin/python -m pytest -q tests/test_ui.py`.

## 8. What was verified and what was not

Verified (on this machine): pytest (`tests/test_ui.py`: 401/403 without identity, CSRF rejection, secret scan, data schema,
core safeguards, the absence of forbidden endpoints, locks); a real server was run with `MODE=dry` and `MODE=demo` + `UI_AUTH=password`,
live data was streamed with the EA simulator and all pages were browsed in the browser at 1440 px and 375 px, in light and dark
theme; the close, cancel, bot-stop and settings-save flows were tried from the browser; with the default
`UI_AUTH=komuta` the "Erişim yok" page was seen for a request without identity.

Not verified: sign-in with a real Komuta identity token (not published on Komuta), Komuta path rules and the identity
forwarding setting, actions with a real MT5/EA, the EA build status lines inside the image (`ea_build_status`).
