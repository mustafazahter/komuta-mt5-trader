<div align="center">

<img src="assets/komuta-stack-banner.svg" alt="Komuta Stack" width="100%">

# 📈 mt5-trader

**MetaTrader 5 on Wine with a remote screen, deployed on [Komuta](https://komuta.io) from one `komuta.yaml`.**
Optional layers on top: an admin panel, a Telegram command bot (Turkish commands, button confirmations) and a bridge (MCP, webhooks). Demo-first safety. Rule-based, you stay in control.

[![Komuta Stack](https://img.shields.io/badge/Komuta-Stack-0A7EA4)](https://komuta.io/docs/stacks/stacks)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MetaTrader 5](https://img.shields.io/badge/MetaTrader-5-1F6FEB)](mt5/KomutaBridgeEA.mq5)
[![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP-6E56CF)](docs/BRIDGES.md)
[![Default: DEMO](https://img.shields.io/badge/default-DEMO-brightgreen)](docs/SAFETY.md)
[![Tests](https://img.shields.io/badge/tests-pytest-success)](tests/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

English · [Türkçe](README.tr.md) · [Setup](docs/SETUP.md) · [Commands](docs/COMMANDS.md) · [Safety rules](docs/SAFETY.md) · [Security](docs/SECURITY.md) · [Bridges](docs/BRIDGES.md) · [Channels](docs/CHANNELS.md) · [EA protocol](docs/EA-PROTOCOL.md) · [FAQ](docs/FAQ.md)

</div>

---

> ⚠️ **Risk warning and disclaimer.**
> - **This is a development environment, not a finished trading product.** It is shared as is, without any warranty (see [LICENSE](LICENSE)).
> - **Test everything yourself.** Run it on a demo account first, for long enough to see restarts, alerts and every order type you plan to use. Real MT5/Wine behaviour has not been verified end to end.
> - **No responsibility.** The authors and contributors of this repository are not responsible for any loss, missed trade, wrong order, outage or other damage from using it. Every trade it places is your own decision and your own responsibility.
> - **Not investment advice.** Nothing here, the example strategy included, is a recommendation. Automated trading can lose money on a real account.
> - The default install trades **DEMO accounts only**; going live takes two deliberate settings. Before that, read [docs/SAFETY.md](docs/SAFETY.md).

## Contents

- [What is it?](#what-is-it)
- [Architecture](#architecture)
- [Install in 5 minutes](#install-in-5-minutes)
- [What it looks like in Telegram](#what-it-looks-like-in-telegram)
- [Algo trading](#algo-trading)
- [Options](#options)
- [Admin UI](#admin-ui)
- [Safety rules](#safety-rules)
- [Security](#security)
- [Developer area](#developer-area)
- [Bridges: MCP, ai-bot, n8n](#bridges-mcp-ai-bot-n8n)
- [Good to know](#good-to-know)
- [FAQ](#faq)
- [License](#license)

## What is it?

One Komuta service containing **MetaTrader 5** on Wine with a **remote screen** (this is the core: log in to your
account in the browser), the **KomutaBridgeEA** expert advisor and a Python **core**. On top of it, all optional:
the **admin panel** (`/ui`), the **Telegram bot** and the **bridge** (HTTP, MCP, webhooks).
With the bot: type `/al altin lot 0.02 sl 1990` in Telegram; the bot shows a preview with **Confirm / Cancel** buttons, the EA places
the order in MT5 and the bot reports the result. The same actions are tools for the HTTP bridge, MCP (Claude) and other
stacks (`mt5.buy`, `mt5.close`, …), and actions in the panel ([Admin panel](#admin-ui)). Another chat channel: [docs/CHANNELS.md](docs/CHANNELS.md).

| Feature | In short |
|---|---|
| 💬 Turkish commands | `/al` (buy), `/sat` (sell), `/kapat 50%` (close), `/sl`, `/tp`, `/be` (breakeven), `/iptal` (cancel), `/pozisyonlar`, `/bakiye`, `/fiyat`, `/risk`, `/mod` |
| 🎯 Smart orders | a bare number is a price; limit/stop picked automatically; lot or `risk 1%` + SL sizing; aliases (`altin`) |
| ✅ Confirmation | every money-moving action: preview + one-time confirmation (Telegram buttons, MCP two steps) |
| 🛡️ Mode guards | `demo` (DEMO accounts only), `dry` (nothing sent), `live` (only with `LIVE_ACK`) — enforced by the core **and** the EA |
| 🖥️ Remote screen | MT5 in your browser (noVNC): on the default manifest on its own port, with the panel manifest through `/ui/vnc/` on the single published port |
| 🧭 Admin panel | optional `/ui`: live account, positions, bots, setup wizard and every Telegram action ([below](#admin-ui)) |
| 🔌 Bridge + MCP | kit protocol v1: `/bridge/*`, `/mcp`, `/hook/*`; **closed** by default |
| 📣 Events | `order.opened`, `order.closed`, `order.error`, `pending.filled` → signed webhooks (n8n) |
| 🧩 Plugins | `plugins/*.py`: your own tools, commands, risk rules |
| 🔧 Solved MT5 problems | Wine 11.21 + Win11 registry, Exness server list, WinINet fallback, EA watchdog (from tradegram) |

## Architecture

```mermaid
flowchart LR
    U[You<br/>Telegram] -- "/al altin sl 1990" --> BOT
    subgraph S["Komuta service (one image, dz-premium)"]
        direction LR
        BOT[Telegram bot<br/>confirm buttons] --> CORE
        BR[Bridge / MCP / hooks<br/>:8081 · closed by default] --> CORE
        CORE[(mt5_trader core<br/>queue · mode guards · SQLite)]
        EAL[EA listener<br/>127.0.0.1:8080 /ea/sync] --> CORE
        subgraph W[Wine]
            MT5[MetaTrader 5] --- EA[KomutaBridgeEA]
        end
        EA -- "sync every second<br/>X-EA-Token" --> EAL
        VNC[noVNC :3000 or /ui/vnc/<br/>Komuta sign-in + password] --- MT5
    end
    MT5 <--> BRK[(Broker<br/>e.g. Exness)]
    CORE -- "signed webhook" --> N8N[n8n / other systems]
    CL[Claude / ai-bot] -. "if the bridge is open" .-> BR
```

Flow: command → the core validates (mode, risk, SL/TP side, lot) → preview + confirmation → queue → the EA picks it up on the next sync,
executes it, sends the `ack` + `opened` events → the bot writes the result and the event goes to the webhook. Details: [EA-PROTOCOL.md](docs/EA-PROTOCOL.md).

## Install in 5 minutes

### A) On Komuta (recommended)

1. **Fork** this repo (the repository address in `komuta.yaml` is a placeholder; the console lets you pick the repo from your Git connection).
2. `console.komuta.io/stacks/new` → **Source** → **komuta.yaml** → paste the file (or upload it) → **Create plan**.
3. You do **not** fill the placeholders by hand: before the plan is created the console opens a window and asks for the values
   the YAML leaves open (the **project**, the **Git connection** and the **repository** from that connection's repo list) and writes
   your answers into the YAML. Nothing runs until you approve the plan. Filling `komuta.yaml` by hand first is still possible and optional.
4. Enter the secrets: `bot-token` (BotFather), `vnc-password`, `allowed-chat-ids` (if you do not know yours, send `/id` to the bot later).
5. **Publish.** The first start installs MT5 (a few minutes).
6. Open the service URL (remote screen) → log in to your **demo** account in MT5 → send `/mod` in Telegram: `EA: bağlı` (connected).

On the Komuta side: [quick start](https://komuta.io/docs/getting-started/quick-start) · [Stacks](https://komuta.io/docs/stacks/stacks) · [komuta.yaml reference](https://komuta.io/docs/stacks/stack-manifest-reference).

**"Install on Komuta" link (for a public repo).** The console can open a template from a public GitHub file
(at most 1 MiB; the link only pre-loads the file, nothing runs without your approval):

```
https://console.komuta.io/stacks/new?template=https://github.com/mustafazahter/komuta-mt5-trader/blob/main/komuta.yaml
```

While this repo is private, install with the paste flow above.

> **Before you redeploy, save your MT5 layout** with **File → Profiles → Save As…** and **Template → Save Template…**,
> so the charts, indicators and drawings you set up on the remote screen come back (details: [docs/SETUP.md](docs/SETUP.md#charts-and-redeploys-back-up-your-mt5-layout-first)).

> **Applying account details:** MT5 reads the account only when it starts. After you save it in the panel, press **Restart
> MT5** in the header: the confirmation lists what is interrupted (the EA is offline for 1-3 minutes, EA bots and strategies
> are stopped, open positions and orders are NOT closed and stay at the broker).

> **Keep the EA chart open:** the XAUUSD chart that opens on top of the others looks blank until an account is
> connected; KomutaBridgeEA runs on it. If it is closed, the watchdog restarts MT5 after about 4 minutes and the chart
> opens again; orders resume once it is back.

> **Logging in to MT5:** on the remote screen use **File → Login to Trade Account** (account number, password, server).
> (**File → Open an Account** is for creating a new account.) Or skip the remote screen:
> enter the account in the panel (Account and connection) and turn **Log in to the account automatically** on.

Step by step, screens and troubleshooting: [docs/SETUP.md](docs/SETUP.md). Installing with MCP: `.claude/skills/deploy-to-komuta`.

### B) Locally with docker compose

```bash
scripts/setup.sh            # interactive; writes .env, generates secrets locally, sends nothing
docker compose up --build   # remote screen http://127.0.0.1:3000 · bridge http://127.0.0.1:8081
```

### C) Core only (no MT5)

```bash
uv venv --python 3.12 && uv pip install --python .venv/bin/python -e ".[dev]"
MODE=dry EA_TOKEN=yerel-ea-token-123 BRIDGE_TOKEN=yerel-kopru-token-123 .venv/bin/python -m mt5_trader.main
.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token yerel-ea-token-123   # second terminal
curl -s 127.0.0.1:8081/health
```

## What it looks like in Telegram

```
You:  /al altin lot 0.02 sl 1990 tp 2050
Bot:  ⚠️ Onay gerekli / Confirmation required: mt5.buy
      AL / BUY XAUUSD 0.02 lot — piyasa / market
      Yaklaşık giriş / approx. entry: 2000.3
      SL: 1990
      TP: 2050
      Mod / mode: demo
      [ ✅ Onayla / Confirm ]  [ ❌ İptal / Cancel ]
You:  (Confirm)
Bot:  ✅ Açıldı (pozisyon) #100001 XAUUSD 0.02 lot @ 2000.3

You:  /al 1995
Bot:  … BUY XAUUSD 0.01 lot — limit (bekleyen)  Fiyat: 1995 …
```

Grammar: `/al [symbol] [@price|price] [lot 0.1|0.1x] [sl N] [tp N] [risk 1%]`. All commands, examples and error messages: [docs/COMMANDS.md](docs/COMMANDS.md).

## Algo trading

Run MT5's algo trading from Telegram, in two layers behind one guard:

| | EA bot | Python strategy |
|---|---|---|
| Where | `experts/<name>/` (`.ex5`/`.mq5` + `bot.yaml`) | `strategies/*.py` (`@strategy` + `async def on_bar`) |
| Start | `/botbaslat <name> [symbol] [tf]` | `/strateji ac <name>` |
| How | the bridge EA opens a chart and loads your EA from a template | the core fetches bars (`GET_BARS`); orders use the same queue |

- **Starting always needs a confirm button** and shows the limits; demo-only in `MODE=demo`, `LIVE_ACK` for live.
- Each bot/strategy has its **own magic**; limits: max lot, max open positions, daily loss (`BOT_*`; `bot.yaml` cannot exceed them).
- **Kill-switch:** on breach the unit stops, that magic's positions are closed, `bot.killed` + a Telegram 🛑. A silent EA means bots are considered stopped.
- Other commands: `/botlar`, `/botdurdur`, `/botdurum`, `/otoislem`, `/strateji liste|kapat|durum`.
- Examples: [`experts/ornek/`](experts/ornek/) (placeholder, no EA file), [`strategies/ornek_ma_cross.py`](strategies/ornek_ma_cross.py) (off by default; **not investment advice**).
- Guides: [BOTS.md](docs/BOTS.md) · [ADD-EA.md](docs/ADD-EA.md) · [WRITE-A-STRATEGY.md](docs/WRITE-A-STRATEGY.md).

> **Verify on first install:** the bot template (`.tpl`) format and `ChartApplyTemplate` behaviour are yet to be tried on a live
> MT5; check them on a demo account with the steps in [ADD-EA → First-install check](docs/ADD-EA.md#first-install-check).

## Options

| Variable | Default | Meaning |
|---|---|---|
| `MODE` | `demo` | `demo` / `dry` / `live` |
| `LIVE_ACK` | — | exactly `I-ACCEPT-THE-RISK` to unlock live |
| `CONFIRM_TRADES` | `true` | Telegram confirm buttons |
| `DEFAULT_SYMBOL` | `XAUUSD` | on Exness usually `XAUUSDm` |
| `SYMBOL_ALIASES` | `altin=XAUUSD,gold=XAUUSD` | aliases |
| `DEFAULT_LOT` / `MAX_LOT` | `0.01` / `1` | default and maximum lot |
| `MAX_RISK_PERCENT` | `2` | max % of balance lost at the SL |
| `HTTP_HOST` / `HTTP_PORT` | `127.0.0.1` / `8081` | bridge + MCP |
| `EA_PORT` | `8080` | EA listener (always 127.0.0.1) |
| `BROKER_SERVERS` | `auto` | import the broker's MT5 server list once: `auto` (from the login server), a broker key (`exness`, `xm`, …) or `0` |
| `MT5_LOGIN` / `MT5_PASSWORD` / `MT5_SERVER` | — | optional automatic login (password as a Secret) |
| `WEBHOOKS_OUT_URL` / `_SECRET` | — | event webhook |
| `CMD_TTL_S` | `30` | lifetime of a command that cannot be sent |
| `BOT_MAX_LOT` / `BOT_MAX_POSITIONS` / `BOT_DAILY_LOSS_PERCENT` | `0.1` (set in the manifests and `.env.example`; unset = `MAX_LOT`) / `3` / `3` | ceilings for bots and strategies ([SAFETY](docs/SAFETY.md)) |
| `STRATEGY_POLL_S` | `10` | strategy bar-check interval |

| Manifest | When | Monthly (approx.) |
|---|---|---|
| [`komuta.yaml`](komuta.yaml) | default: Telegram + remote screen, bridge closed | dz-premium ~36 USD + disk `Small` (10 GB) |
| [`examples/komuta-kopru-acik.yaml`](examples/komuta-kopru-acik.yaml) | if MCP / ai-bot / n8n will call tools (only the bridge port is published, no remote screen: install with the default first and log in to MT5, then apply this) | same |
| [`examples/komuta-n8n-ile.yaml`](examples/komuta-n8n-ile.yaml) | sending events to n8n | same |
| [`examples/komuta-arayuz.yaml`](examples/komuta-arayuz.yaml) | the admin panel published (bridge/panel port primary; the remote screen is served through the panel at `/ui/vnc/`) | same |
| [`examples/komuta-ai-bot-ile-kopru.yaml`](examples/komuta-ai-bot-ile-kopru.yaml) | the ai-bot side (a separate stack) | + dz-dev ~9 USD |
| `deploy/combined/Dockerfile` | a single service with ai-bot ([COMBINED.md](docs/COMBINED.md)) | dz-premium ~36 USD |

Storage: SQLite on the `/config` disk (built in, nothing extra to add).

## Admin UI

The core of the image is MetaTrader 5 with its remote screen; the panel, the Telegram bot and the bridge are optional
layers. The panel lives at `/ui` on the bridge port: a large mode badge, account and EA link, live position/order
tables (owner label from the magic number), bots with usage bars, the command queue, settings, a setup guide and the
log. Light/dark theme, mobile friendly, no build step and no external requests.

What the panel has today (details in [docs/ADMIN-UI.md](docs/ADMIN-UI.md)):

- **First-run wizard:** language, panel access, Telegram, MT5 account; values given by the environment show as filled and masked ([§3e](docs/ADMIN-UI.md#e-first-run-setup-wizard)).
- **TR / EN switch** in the top bar, remembered in the browser and on the server ([§1](docs/ADMIN-UI.md#1-screens)).
- **"Open remote screen" button** ("VNC aç" in Turkish) opens MT5's screen through `/ui/vnc/` on the single published port; needs `VNC_PROXY_ENABLED=true`, single-use 30 s tickets ([§3](docs/ADMIN-UI.md#remote-screen-through-the-panel-uivnc)).
- **Account & connection page:** effective vs boot mode, masked account, EA link, remote screen state, a 4-step checklist ([§1](docs/ADMIN-UI.md#1-screens)).
- **Every Telegram command is also a panel action** through the fixed registry: two-step confirm, typed phrase in live mode ([§2a](docs/ADMIN-UI.md#2a-action-registry-telegram-parity)).
- **Runtime mode switch** from the panel and from Telegram `/mod`: the choice is saved and restored after a restart (live only for the same account), live phrase, running units stopped on every mode change ([§2b](docs/ADMIN-UI.md#2b-mode-switch-modeset)).
- **Separate demo and live MT5 accounts** (optional profiles): switching the mode restarts MT5 with that account; live applies only when the live account reports, open positions need an explicit acknowledgement ([§2b-1](docs/ADMIN-UI.md#2b-1-account-profiles-separate-demo-and-live-mt5-accounts)).
- **Skeleton loaders and smooth page transitions**, off under reduced motion ([§1](docs/ADMIN-UI.md#1-screens)).

- **Can:** everything a Telegram command can do (open orders, SL/TP, close / partial close / close all, cancel,
  breakeven, start/stop bots and strategies) through a fixed action registry: a preview, then a single-use confirmation
  bound to the user and the exact params (live mode also asks you to type a phrase such as `XAUUSD BUY 0.01`), always
  through the core's mode/account/limit/kill-switch guards. It edits only `DEFAULT_SYMBOL`, `DEFAULT_LOT`, `SYMBOL_ALIASES`.
  It can switch the mode (dry/demo/live) at runtime with the `mode.set` action: two steps, `LIVE I-ACCEPT-THE-RISK`
  typed for live plus preconditions; the choice survives restarts (a saved live only for the same MT5 account).
- **Never:** write `MODE`/`LIVE_ACK` to the environment, turn `CONFIRM_TRADES` off, raise a limit, call an arbitrary tool, or show a
  secret (only `…last4`).
- **Auth:** default `UI_AUTH=auto` (Komuta identity when the edge forwards it, otherwise the panel password: first-time setup with the one-time setup code from the log, "forgot my password" writes a fresh code to the log, or `UI_PASSWORD`; `UI_FORCE_PROTECTION=1` is recommended). `UI_AUTH=komuta` (identity only) and `UI_AUTH=password` (password only) remain available.
- **Reach:** the default manifest keeps the bridge, and with it the UI, private. To publish the UI use
  [`examples/komuta-arayuz.yaml`](examples/komuta-arayuz.yaml) (noVNC's own port is then not published; the remote screen is served through the panel at `/ui/vnc/`, see above).

```bash
MODE=dry UI_AUTH=password UI_PASSWORD=<8+ chars> EA_TOKEN=<8+ chars> DATA_DIR=/tmp/mt5-ui .venv/bin/python -m mt5_trader.main
# browser: http://127.0.0.1:8081/ui/
```

Screens, security model and trade-offs: [docs/ADMIN-UI.md](docs/ADMIN-UI.md).

> **NOTE: `UI_ALLOWED_HOSTS`.** Once the panel is published you may see a banner: "Set `UI_ALLOWED_HOSTS` to tighten identity checks."
> Without the variable the Komuta identity token's audience is checked against the request's `Host` header, which the client
> can change; with it, only your hosts are accepted. The banner is advisory: everything works as is. It is shown once
> and has a **Tekrar gösterme / Don't show again** button that hides it for good in that browser (`localStorage` key
> `mt5ui.hide.config-banner`). To clear it for good, set `UI_ALLOWED_HOSTS` to the public host(s), comma-separated (for example
> the platform address plus a custom domain). It is a plain runtime environment change (restart the service).
>
> **While installing `examples/komuta-arayuz.yaml`:** the console asks for `servis-host` (the value of `UI_ALLOWED_HOSTS`).
> The service's host is assigned at the first deploy, so **leave it empty** (the placeholder text stays as it is);
> after the first deploy, set `UI_ALLOWED_HOSTS` to the real host under the service's settings in Komuta.

## Safety rules

How the system protects your money, in short (full rules table, "what happens when…" scenarios and the limits to keep in mind:
[docs/SAFETY.md](docs/SAFETY.md)):

- **You own your manual orders** (panel, Telegram, remote screen), with or without a stop loss; the system guards
  against automation and mistakes.
- **Demo by default:** `live` needs `LIVE_ACK` in the environment or a two-step runtime switch with the phrase
  `LIVE I-ACCEPT-THE-RISK` and preconditions, only from the panel or Telegram, never from the bridge, MCP or a tool.
- **Nothing moves money in one step:** panel ids are single-use, 60 s, bound to user + action + params; MCP is always two-step.
- **Automation must carry a stop loss** (`BOT_REQUIRE_SL`, `BRIDGE_REQUIRE_SL`); units have ceilings and a kill-switch.
- **A mode change stops units** but never closes positions or cancels pending orders.
- **After a crash** nothing is sent late, stopped units are never auto-closed, and you get one restart report.
- **Limits are checked on EA syncs only**, a broker can gap past a stop, and manual remote-screen trades are invisible
  to the system. Use a real stop loss and test on demo first.

## Security

- **Demo first:** with `MODE=demo` a real account → every trade is refused (core and EA). `live` only with `LIVE_ACK`; `dry` never sends to the EA.
- **No unconfirmed money movement:** Telegram buttons, a mandatory two-step MCP, a single-use `confirm_id` bound to the arguments.
- **Closed doors:** bridge/MCP only inside the container by default; `/ea/sync` only on 127.0.0.1 (404 on the bridge port, tested).
- **Remote screen:** Komuta sign-in + VNC password. Classic VNC passwords only use the **first 8 characters**, so the
  open-bridge manifest does not publish the remote screen at all. Behind the panel (`/ui/vnc/`, `VNC_PROXY_ENABLED=true`) it adds the panel sign-in, a single-use 30 s ticket and an `Origin` check.
- **Secrets** only as Komuta Secrets; no value in the repo, the manifest or the log. Secret scan: `stack-spec/tools/validate_stack.py`.
- **The admin UI** acts only through a fixed two-step action registry (live phrase in live mode) and cannot change the limits; the mode can be switched only by the panel `mode.set` action or Telegram `/mod dry|demo|live` (two steps, live phrase `LIVE I-ACCEPT-THE-RISK` + preconditions, saved and restored with an account guard), never by the bridge, MCP or a tool; closed without an identity, write endpoints are CSRF-protected ([docs/ADMIN-UI.md](docs/ADMIN-UI.md)).
- Details and the price of opening the bridge: [docs/SECURITY.md](docs/SECURITY.md), [docs/BRIDGES.md](docs/BRIDGES.md).

## Developer area

`plugins/*.py` load at startup: `@tool` (bridge/MCP tool), `@command` (Telegram), `register_rule` (risk rule).
Examples: [`plugins/ornek_arac.py`](plugins/ornek_arac.py), [`plugins/ornek_komut.py`](plugins/ornek_komut.py).

```bash
.venv/bin/python -m pytest -q                                      # end to end with the EA simulator
.venv/bin/python -m stack_kit tools --module mt5_trader.kit_module # all tools
```

Claude Code skills (`.claude/skills/`): `add-mt5-command`, `add-order-type`, `add-risk-rule`, `ea-protocol-change`, `add-ea-bot`, `add-python-strategy`, `add-channel` (a channel other than Telegram: [docs/CHANNELS.md](docs/CHANNELS.md))
plus the shared `add-tool`, `add-hook`, `add-bridge`, `emit-event`, `add-mcp-client`, `deploy-to-komuta`, `validate-stack`.
Guide: [docs/DEVELOPER.md](docs/DEVELOPER.md). Public API for combined services: `mt5_trader.setup(stack, bot=None)`, `mt5_trader.get_trader()`.

## Bridges: MCP, ai-bot, n8n

- **Claude / MCP:** `POST /mcp` (Bearer token), tools `mt5_buy`, `mt5_positions` …; trade tools are two-step.
- **ai-bot:** a separate stack (`valueFrom.service`, the target must be public) or one service with `BRIDGE_MT5_URL=local`.
- **n8n:** events go signed to `WEBHOOKS_OUT_URL`; calling tools needs the open bridge.

Details: [docs/BRIDGES.md](docs/BRIDGES.md) · [docs/COMBINED.md](docs/COMBINED.md) · Komuta: [MCP setup](https://komuta.io/docs/mcp/mcp-setup).

### Opening and closing a trade over MCP

This is where an AI agent becomes your trading desk: connect Claude (or any MCP client) and open, adjust and close
positions in plain language, try a strategy idea on the demo account in minutes instead of writing an EA first, and
iterate as fast as you can think. The safety rails stay on the whole time: every order is previewed, needs a second
confirmed call, carries a stop loss and is checked against your lot and risk limits.

Any MCP client (Claude Code, Claude Desktop, your own script) can open and close trades through `POST /mcp` with
`Authorization: Bearer $BRIDGE_TOKEN`. The token comes straight from the panel: **Account and connection → AI agent (MCP)**
→ *Create token* (shown once), and the same card copies a ready quick-connect prompt for Claude Code; no env editing. Every money-moving tool takes two calls: the first returns only a preview and a
single-use `_confirm_id` (120 s); the second call with the same arguments plus that id executes. Automated callers must
send `sl` (`BRIDGE_REQUIRE_SL`), and `MAX_RISK_PERCENT` / `MAX_LOT` are checked already at the preview.

```bash
U=https://<service-address>
H=(-H "Authorization: Bearer $BRIDGE_TOKEN" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream')
# 1) account and mode (trade_mode must say demo while you test)
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"mt5_account","arguments":{}}}'
# 2) open: the first call is only a preview -> "CONFIRMATION REQUIRED" + _confirm_id
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"mt5_buy","arguments":{"symbol":"XAUUSD","volume":0.01,"sl":3612}}}'
#    execute: the same arguments + the _confirm_id from the preview
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"mt5_buy","arguments":{"symbol":"XAUUSD","volume":0.01,"sl":3612,"_confirm_id":"cf_..."}}}'
# 3) close by ticket (mt5_positions lists the tickets), again preview + _confirm_id
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"mt5_close","arguments":{"ticket":123456789}}}'
```

Other trade tools work the same way: `mt5_sell`, `mt5_modify`, `mt5_cancel`, `mt5_breakeven`, `mt5_close_all`.
Verified on 2026-11-30 against a service on Komuta with an MT5 demo account (open 0.01 lot XAUUSD with SL, then close).
To register the endpoint in Claude: `.claude/skills/add-mcp-client`.

## Good to know

- **EA compile check on first install:** `mt5/KomutaBridgeEA.mq5` is built from TradegramEA's compiled and deployed code
  and is compiled by MetaEditor inside the container (the development machine has no MetaEditor); confirm
  `metaeditor: … Result: 0 errors` in the container log on first install.
- **Docker build:** the root and combined images start from tradegram's working base image; `docker compose up --build`
  builds it locally.
- **How it was tested:** the core is tested with a simulator that imitates the EA and a fake Telegram API; bridge and MCP
  calls were verified with curl against a real uvicorn server. Opening and closing a market order over MCP was verified on
  2026-11-30 against a service on Komuta with an MT5 demo account (EA online, `trade_mode: demo`). Try the Telegram
  commands with your own bot on a demo account before you rely on them.
- **Running on Komuta:** a service built from this repo runs there with an MT5 demo account; the manifests also pass the local validator.
- Algo layer: check the bot template and `ChartApplyTemplate` on a demo account at first install (note above).
- **Back up your MT5 chart layout before a restart:** on Komuta the platform sends `SIGTERM` to every process of the
  container at once (observed in the logs: Xvfb, x11vnc and the Wine processes end within milliseconds), so MT5 has no time
  to write its charts. Charts you add or change while it runs may be lost at the next restart (save them with
  **File → Profiles → Save As…**), and KomutaBridgeEA is attached again at every start (`deploy/mt5/chart-tidy.py` keeps this
  to one blank default chart). The account login stays as it is.
- Runs as a single replica (confirmation ids live in memory). The image uses the Debian + Wine 11.21 base that tradegram later
  moved to, in place of the `gmag11/metatrader5_vnc:1.1` base in the design document (why: top of the [Dockerfile](Dockerfile)).

## FAQ

<details><summary><b>Why did <code>/al 2004</code> not open a market order?</b></summary>

A bare number is a price: a pending order is placed (a limit if below the market, a stop if above). For lot use `lot 0.1` or `0.1x`.
</details>

<details><summary><b>Can it trade my real account by accident?</b></summary>

Not with the default `MODE=demo`: the EA checks the account type, and so does the core. Live needs `MODE=live` + `LIVE_ACK=I-ACCEPT-THE-RISK`.
</details>

<details><summary><b>I cannot find my broker's server.</b></summary>

`BROKER_SERVERS=auto` (the default) finds the broker from the login server and imports its server list once; for a VNC-only login set the broker by name, for example `BROKER_SERVERS=exness`. Log: `… sunucu listesi kopyalandı` (server list copied). See [SETUP §6](docs/SETUP.md#6-broker-server-list).
</details>

<details><summary><b>Can Claude open trades for me?</b></summary>

Yes, once the bridge is open, with a two-step confirmation on every trade; the first call only returns a preview.
</details>

More: [docs/FAQ.md](docs/FAQ.md).

## License

[MIT](LICENSE)
