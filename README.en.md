<div align="center">

<img src="assets/komuta-stack-banner.svg" alt="Komuta Stack" width="100%">

# 📈 mt5-trader

**Drive MetaTrader 5 from Telegram. One-click on Komuta.**
Turkish commands, button confirmations, demo-first safety; connects to other stacks over the bridge, MCP and webhooks. No AI.

[![Komuta Stack v1](https://img.shields.io/badge/Komuta-Stack%20v1-0A7EA4)](komuta.yaml)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![MetaTrader 5](https://img.shields.io/badge/MetaTrader-5-1F6FEB)](mt5/KomutaBridgeEA.mq5)
[![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP-6E56CF)](docs/KOPRULER.md)
[![Tests](https://img.shields.io/badge/tests-pytest-success)](tests/)
[![Default: DEMO](https://img.shields.io/badge/default-DEMO-brightgreen)](docs/GUVENLIK.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Türkçe](README.md) · [Install (TR)](docs/KURULUM.md) · [Commands (TR)](docs/KOMUTLAR.md) · [Security (TR)](docs/GUVENLIK.md) · [Bridges (TR)](docs/KOPRULER.md) · [EA protocol (TR)](docs/EA-PROTOKOLU.md)

</div>

---

> ⚠️ **Risk warning.** Not investment advice. The default install trades **DEMO accounts only**; going live takes two
> deliberate settings and is entirely your responsibility.

## Contents

- [What is it?](#what-is-it)
- [Architecture](#architecture)
- [Install in 5 minutes](#install-in-5-minutes)
- [What it looks like in Telegram](#what-it-looks-like-in-telegram)
- [Algo trading](#algo-trading)
- [Options](#options)
- [Admin UI](#admin-ui)
- [Security](#security)
- [Developer area](#developer-area)
- [Bridges: MCP, ai-bot, n8n](#bridges-mcp-ai-bot-n8n)
- [Known limits](#known-limits)
- [FAQ](#faq)
- [License](#license)

## What is it?

One Komuta service containing **MetaTrader 5** on Wine, the **KomutaBridgeEA** expert advisor and a Python **core**.
Type `/al altin lot 0.02 sl 1990` in Telegram; the bot shows a preview with **Confirm / Cancel** buttons, the EA places
the order in MT5 and the bot reports the result. The same actions are tools for the HTTP bridge, MCP (Claude) and other
stacks (`mt5.buy`, `mt5.close`, …).

| Feature | In short |
|---|---|
| 💬 Turkish commands | `/al` (buy), `/sat` (sell), `/kapat 50%` (close), `/sl`, `/tp`, `/be` (breakeven), `/iptal` (cancel), `/pozisyonlar`, `/bakiye`, `/fiyat`, `/risk`, `/mod` |
| 🎯 Smart orders | a bare number is a price; limit/stop picked automatically; lot or `risk 1%` + SL sizing; aliases (`altin`) |
| ✅ Confirmation | every money-moving action: preview + one-time confirmation (Telegram buttons, MCP two steps) |
| 🛡️ Mode guards | `demo` (DEMO accounts only), `dry` (nothing sent), `live` (only with `LIVE_ACK`) — enforced by the core **and** the EA |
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
        VNC[noVNC :3000<br/>Komuta sign-in + password] --- MT5
    end
    MT5 <--> BRK[(Broker<br/>e.g. Exness)]
    CORE -- "signed webhook" --> N8N[n8n / other systems]
    CL[Claude / ai-bot] -. "if the bridge is open" .-> BR
```

## Install in 5 minutes

### A) On Komuta (recommended)

1. **Fork** this repo; fill `<proje-adi>` (project), `<git-baglantin>` (git connection) and the repository URL in `komuta.yaml`.
2. `console.komuta.io/stacks/new` → **Source** → **komuta.yaml** → paste the file → **Review plan**.
3. Enter the secrets: `bot-token` (BotFather), `vnc-password`, `allowed-chat-ids` (send `/id` to the bot to learn yours).
4. **Publish.** The first start installs MT5 (a few minutes).
5. Open the service URL (remote screen) → log in to your **demo** account in MT5 → send `/mod` in Telegram: `EA: bağlı` (connected).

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
      SL: 1990   TP: 2050   Mod / mode: demo
      [ ✅ Onayla / Confirm ]  [ ❌ İptal / Cancel ]
You:  (Confirm)
Bot:  ✅ Açıldı (pozisyon) #100001 XAUUSD 0.02 lot @ 2000.3
```

Grammar: `/al [symbol] [@price|price] [lot 0.1|0.1x] [sl N] [tp N] [risk 1%]` — full reference in [docs/KOMUTLAR.md](docs/KOMUTLAR.md).

## Algo trading

Run MT5's algo trading from Telegram, in two layers behind one guard:

| | EA bot | Python strategy |
|---|---|---|
| Where | `experts/<name>/` (`.ex5`/`.mq5` + `bot.yaml`) | `strategies/*.py` (`@strategy` + `async def on_bar`) |
| Start | `/botbaslat <name> [symbol] [tf]` | `/strateji ac <name>` |
| How | the bridge EA opens a chart and loads your EA from a template | the core fetches bars (`GET_BARS`); orders use the same queue |

- **Starting always needs a confirm button** and shows the limits; demo-only in `MODE=demo`, `LIVE_ACK` for live.
- Per-unit **magic**; limits: max lot, max open positions, daily loss (`BOT_*`; `bot.yaml` cannot exceed them).
- **Kill-switch:** on breach the unit stops, its positions are closed, `bot.killed` + a Telegram alert. A silent EA means bots are considered stopped.
- Examples: `experts/ornek/` (placeholder, no EA file), `strategies/ornek_ma_cross.py` (off by default; **not investment advice**).
- Guides (TR): [BOTLAR.md](docs/BOTLAR.md), [EA-EKLEME.md](docs/EA-EKLEME.md), [STRATEJI-YAZMA.md](docs/STRATEJI-YAZMA.md).

> **Not verified:** the chart template (`.tpl`) format and `ChartApplyTemplate` behaviour were not tested on a live
> terminal; follow the first-start check in EA-EKLEME.md.

## Options

| Variable | Default | Meaning |
|---|---|---|
| `MODE` | `demo` | `demo` / `dry` / `live` |
| `LIVE_ACK` | — | exactly `I-ACCEPT-THE-RISK` to unlock live |
| `CONFIRM_TRADES` | `true` | Telegram confirm buttons |
| `DEFAULT_SYMBOL` | `XAUUSD` | Exness usually `XAUUSDm` |
| `SYMBOL_ALIASES` | `altin=XAUUSD,gold=XAUUSD` | aliases |
| `DEFAULT_LOT` / `MAX_LOT` | `0.01` / `1` | default and maximum lot |
| `MAX_RISK_PERCENT` | `2` | max % of balance lost at SL |
| `HTTP_HOST` / `HTTP_PORT` | `127.0.0.1` / `8081` | bridge + MCP |
| `EA_PORT` | `8080` | EA listener (always 127.0.0.1) |
| `EXNESS_SERVERS` | `1` | import Exness's server list once |
| `WEBHOOKS_OUT_URL` / `_SECRET` | — | event webhook |

Optional manifests in [`examples/`](examples/): open bridge, n8n, ai-bot side. Combined single service with ai-bot:
[`deploy/combined/Dockerfile`](deploy/combined/Dockerfile) ([BIRLESIK.md](docs/BIRLESIK.md)). No PostgreSQL needed (SQLite on `/config`).

## Admin UI

A small, read-mostly panel at `/ui` on the bridge port: a large mode badge, account and EA link, live position/order
tables (owner label from the magic number), bots with usage bars, the command queue, settings, a setup guide and the
log. Light/dark theme, mobile friendly, no build step and no external requests.

- **Can:** close a position, cancel a pending order, stop a bot/strategy (each with a preview + single-use
  confirmation, through the core's mode/account/kill-switch guards) and edit only `DEFAULT_SYMBOL`, `DEFAULT_LOT`,
  `SYMBOL_ALIASES`.
- **Never:** open orders, start bots, change the mode, turn `CONFIRM_TRADES` off, or show a secret (only `…last4`).
- **Auth:** default `UI_AUTH=komuta` (Komuta sign-in + identity forwarding; otherwise the UI is closed); self-hosters
  use `UI_AUTH=password` (first-time setup with the setup code from the log, or `UI_PASSWORD`; set `UI_FORCE_PROTECTION=1`).
- **Reach:** the default manifest keeps the bridge private, so the UI is not reachable from outside. To publish it use
  [`examples/komuta-arayuz.yaml`](examples/komuta-arayuz.yaml) (the remote screen is then not published).

```bash
MODE=dry UI_AUTH=password UI_PASSWORD=<8+ chars> EA_TOKEN=<8+ chars> DATA_DIR=/tmp/mt5-ui .venv/bin/python -m mt5_trader.main
# browser: http://127.0.0.1:8081/ui/
```

Screens, security model and trade-offs (Turkish): [docs/ARAYUZ.md](docs/ARAYUZ.md).

## Security

- **Demo first:** with `MODE=demo` a real account → every trade refused (core and EA). `live` only with `LIVE_ACK`; `dry` never sends to the EA.
- **No unconfirmed money movement:** Telegram buttons, mandatory two-step MCP, single-use `confirm_id` bound to the arguments.
- **Closed doors:** bridge/MCP only inside the container by default; `/ea/sync` only on 127.0.0.1 (404 on the bridge port, tested).
- **Remote screen:** Komuta sign-in + VNC password. Classic VNC passwords only use the **first 8 characters**, so the
  open-bridge manifest does not publish the remote screen at all (log in to MT5 with the default manifest first).
- **Secrets** only as Komuta secrets; nothing in the repo, manifest or logs.
- Opening the bridge removes Komuta sign-in (it applies to the whole service and blocks machines); see [docs/KOPRULER.md](docs/KOPRULER.md).

## Developer area

`plugins/*.py` load at startup: `@tool` (bridge/MCP tool), `@command` (Telegram), `register_rule` (risk rule).
Public API for combined services: `mt5_trader.setup(stack, bot=None)`, `mt5_trader.get_trader()`.

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m stack_kit tools --module mt5_trader.kit_module
```

Claude Code skills in `.claude/skills/`: `add-mt5-command`, `add-order-type`, `add-risk-rule`, `ea-protocol-change`, `add-ea-bot`, `add-python-strategy` plus
the shared kit skills. Guide (TR): [docs/GELISTIRICI.md](docs/GELISTIRICI.md).

## Bridges: MCP, ai-bot, n8n

- **Claude / MCP:** `POST /mcp` with a Bearer token; trade tools are two-step.
- **ai-bot:** separate stack (`valueFrom.service`, the target must be public) or one service with `BRIDGE_MT5_URL=local`.
- **n8n:** events to `WEBHOOKS_OUT_URL` (signed); calling tools needs the open bridge.

## Known limits

- **The EA was not compiled** here (no MetaEditor on the dev machine). It is built from TradegramEA's compiled and
  deployed transport/sync/order code; check the container log for `metaeditor: … Result: 0 errors` on first install.
- **Docker images were not built** in this repo (base = tradegram's working image).
- **Not tested against live MT5 or Telegram:** the core is tested end to end with an EA simulator and a fake Telegram API;
  bridge and MCP calls were verified with curl against a real uvicorn server.
- **Not applied on Komuta yet;** manifests pass the local validator. Single replica only.
- Algo layer: the bot template and `ChartApplyTemplate` were not tried on a live terminal.

## FAQ

<details><summary><b>Why did <code>/al 2004</code> not open a market order?</b></summary>

A bare number is a price: a pending order is placed (limit below the market, stop above). For lot use `lot 0.1` or `0.1x`.
</details>

<details><summary><b>Can it trade my real account by accident?</b></summary>

Not with the default `MODE=demo`: both the EA and the core check the account type.
</details>

More (TR): [docs/SSS.md](docs/SSS.md).

## License

[MIT](LICENSE)
