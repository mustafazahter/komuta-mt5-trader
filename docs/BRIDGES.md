English · [Türkçe](tr/BRIDGES.md)

# Bridges: MCP, other stacks, n8n

> The bridge (HTTP + MCP + hooks) listens on 8081 and is closed by default. To let Claude, ai-bot or
> n8n call tools, publish `examples/komuta-kopru-acik.yaml`: the bridge port becomes public and primary and
> Komuta sign-in is removed (it applies to the whole service and blocks machines). Trade-off below.

## Two listeners

```mermaid
flowchart LR
    EA[KomutaBridgeEA<br/>inside MT5] -- "POST /ea/sync<br/>X-EA-Token" --> L1[EA listener<br/>127.0.0.1:8080]
    subgraph Container
      L1 --> CORE[(mt5_trader core<br/>SQLite)]
      L2[Bridge / MCP / hook<br/>HTTP_HOST:8081] --> CORE
      TG[Telegram bot] --> CORE
    end
    MCP[Claude / MCP client] -. "only if the bridge is open" .-> L2
    AIB[ai-bot] -. "BRIDGE_MT5_URL" .-> L2
    N8N[n8n] -. "/bridge/call, /hook" .-> L2
    CORE -- "WEBHOOKS_OUT (signed)" --> N8N
```

`/ea/sync` is only on the left listener; on the bridge port it returns 404. The bridge endpoints (kit protocol v1):
`GET /health` (open), `GET /bridge/manifest`, `POST /bridge/call/{name}`, `GET /bridge/events`, `POST /hook/{name}`,
`POST /mcp` — all with `Authorization: Bearer <BRIDGE_TOKEN>`.

## Bridge gate (`BridgeGate`)

The kit's core has a gate that opens and closes the `/bridge/*`, `/mcp` and `/hook/*` surfaces separately. A closed surface
returns **404** before any identity check (the same body as an unknown route).

- **mt5-trader default: all three OPEN** (`create_app(gates=None)`, backward compatible). Since the bridge listener is already only inside the container
  (`HTTP_HOST=127.0.0.1`), this is for internal use; in a manifest that opens it to the outside (`examples/komuta-kopru-acik.yaml`)
  close the surfaces you do not use.
- Order of the initial value: env (`BRIDGE_ENABLED`, `MCP_ENABLED`, `HOOKS_ENABLED`) → persistent state
  (`DATA_DIR/bridge-gate.json`, mode 600) → default (open). A change made in another process takes effect without a restart.
- The gate token (`gate rotate`) is valid in addition to `BRIDGE_TOKEN` and is printed only once; only its digest is kept in the file.

CLI (run it with the same `DATA_DIR`; in the image the process uses `DATA_DIR=/config/mt5-trader`):

```bash
DATA_DIR=<data-dir> .venv/bin/python -m stack_kit gate status
DATA_DIR=<data-dir> .venv/bin/python -m stack_kit gate disable mcp      # bridge | mcp | hook | all
DATA_DIR=<data-dir> .venv/bin/python -m stack_kit gate enable all
python -m stack_kit gate rotate                 # a new bridge token (printed once)
python -m stack_kit gate rotate hook-secret
python -m stack_kit gate revoke token           # token | hook-secret
```

`status`, `disable` and `enable all` were run in this repo with a temporary `DATA_DIR`; they were not tried inside the container
(`docker exec ... env DATA_DIR=/config/mt5-trader /opt/mt5-trader/bin/python -m stack_kit gate status`).
**Token from the panel (owner's decision, 2026-12-01):** `mount_ui(bridge_panel=True)`. On **Account and connection → AI agent (MCP)** a signed-in panel user switches the MCP surface on/off, creates, rotates or revokes the bridge + MCP token (shown once; only its digest is kept in `DATA_DIR/bridge-gate.json`) and copies a ready quick-connect prompt for Claude Code and other clients (`/ui/api/bridge`, `/ui/api/bridge/quickstart`). No env editing or restart is needed. A panel token has exactly the powers of an env `BRIDGE_TOKEN`: MCP money tools are always two-step, the bridge one-step shortcut stays off, automation needs an SL, the lot / risk ceilings apply, and the mode can never be switched with it. The env `BRIDGE_TOKEN`, if set, keeps working next to it.

## Trade-off: opening the bridge to the outside

| | Default `komuta.yaml` | `examples/komuta-kopru-acik.yaml` |
|---|---|---|
| Port open to the outside | 3000 (noVNC) | **only the 8081 bridge (primary)** — the remote screen is not published |
| Komuta sign-in (`access.signIn`) | on | **none** |
| Bridge protection | not reachable from outside | `BRIDGE_TOKEN` (Bearer, constant-time, rate-limited) |
| Remote screen | Komuta sign-in + VNC password | **none** (the port is not published) |
| One-step HTTP confirmation (`confirmed:true`) | off for money tools (the kit default; `BRIDGE_ALLOW_ONESTEP_CONFIRM=1` turns it on) | **off**, in every case (`BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true`) |
| Surfaces reachable from outside | none | `/health` (open), `/bridge/*`, `/mcp`, `/hook/*` (token/HMAC), `/ui` (closed without a Komuta identity) — close the unused ones with the gate |

Why `signIn` goes away: Komuta's required sign-in needs a browser session, it also blocks machines (ai-bot, n8n, an MCP client),
and `access` applies only to the **whole service**, not per port. Why the remote screen is off: without Komuta sign-in
only the classic VNC password would protect noVNC, and **only the first 8 characters** of that password count — weak
for an MT5 screen open to the internet. Money movement still always requires a preview + a single-use confirmation; the MODE guards apply unchanged.

### Flow

1. Install with the default `komuta.yaml` (Komuta sign-in + VNC on).
2. Log in to the MT5 account from the remote screen and see the EA connect (`/mod`). The session and settings stay on the `/config` disk.
3. Apply `examples/komuta-kopru-acik.yaml` as a revision **with the same Stack name** (the disk is kept): the bridge opens, the remote screen closes.
4. If you need VNC again (changing the account, logging in to MT5 again) go back to the default `komuta.yaml`, and switch back to the bridge when done.

## Claude / MCP client

When the bridge is open (or locally at `http://127.0.0.1:8081/mcp`) the MCP Streamable HTTP server:

```bash
curl -s -X POST http://127.0.0.1:8081/mcp \
  -H "Authorization: Bearer $BRIDGE_TOKEN" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

Tools appear as `mt5_buy`, `mt5_close`, `mt5_positions` … For `confirm=True` tools the first `tools/call`
returns "CONFIRMATION REQUIRED - the tool was NOT executed" + `_confirm_id`; the second call has the same arguments + `_confirm_id`.
Recipe for adding a client: `.claude/skills/add-mcp-client`.

## ai-bot (a separate stack)

1. Publish mt5-trader with `examples/komuta-kopru-acik.yaml` (Stack and service name `mt5-trader`).
2. Publish ai-bot with `examples/komuta-ai-bot-ile-kopru.yaml` (or the equivalent in the ai-bot repo):
   `BRIDGE_MT5_URL` → `valueFrom.service {stack: mt5-trader, name: mt5-trader, property: url}`,
   `BRIDGE_MT5_TOKEN` → mt5-trader's `bridge-token` value (a prompt Secret). The kit joins the two parts.
3. **The target service must be `network.public: true`**; otherwise the plan gives `SERVICE_REFERENCE_NOT_PUBLIC`. `property: url`
   points to the primary port; that is why the bridge is primary in the open-bridge manifest.

When ai-bot's AI calls `mt5.buy`, `needs_confirmation` comes back; ai-bot shows the preview with a button in Telegram.
Single service (no bridge, `BRIDGE_MT5_URL=local`): [COMBINED.md](COMBINED.md).

## n8n

- **Receiving events** (without opening the bridge): `examples/komuta-n8n-ile.yaml` → `WEBHOOKS_OUT_URL` (the n8n webhook address) +
  `WEBHOOKS_OUT_SECRET`. Headers: `X-Stack-Event`, `X-Stack-Timestamp`,
  `X-Stack-Signature: sha256=<hmac(secret, timestamp + "." + body)>`. 5 attempts, exponential backoff.
- **Calling tools**: the bridge must be open. HTTP Request node: `POST https://<service>/bridge/call/mt5.buy`, header
  `Authorization: Bearer <BRIDGE_TOKEN>`, body `{"args": {...}, "idempotency_key": "<event id>"}` →
  `needs_confirmation` + `confirm_id`; after confirmation `{"args": {...the same}, "confirm_id": "cf_…", "idempotency_key": "<the same>"}`.
  Even if n8n retries, no double order is opened (below). Flow: the 1st node calls, the 2nd node sends the same
  body again with the `confirm_id` from the response. The `"confirmed": true` one-step shortcut is **off** for money tools (the kit default); only for
  a deliberate automation does `BRIDGE_ALLOW_ONESTEP_CONFIRM=1` turn it on — risk: any caller who knows the token, or a faulty/repeated
  alert, opens an order without a preview. In manifests exposed to the outside `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` closes the shortcut in every case.
- **Incoming webhook** (e.g. TradingView): in a plugin `@hook("tv", body_secret_field="secret")` (skill: `add-hook`); if it will open
  a trade, call the tool through the `confirm` flow again.

## Stop loss for automated orders: `BRIDGE_REQUIRE_SL`

`mt5.buy` / `mt5.sell` called through the HTTP bridge, MCP, a plugin or an AI bot must carry `sl` (default
`BRIDGE_REQUIRE_SL=true`), market and pending orders alike; otherwise the call answers
`{"ok": false, "error": {"code": "sl_required", ...}}` already at the preview step, and nothing is queued.
`mt5.modify` with `sl: 0` (removing the SL) is refused the same way; moving it is allowed. The SL must lie within
`SL_MAX_DISTANCE_PERCENT` (default 20) of the entry / current price, else `sl_invalid` (the minimal stop distance
is the broker's check). nan / inf are refused for every caller (`invalid_args`). Telegram commands and panel
actions are a person's own orders and are exempt. If you wire your own system and want orders without an SL, set
`BRIDGE_REQUIRE_SL=false` (environment only; you take the responsibility). Python strategies have their own switch,
`BOT_REQUIRE_SL` ([WRITE-A-STRATEGY](WRITE-A-STRATEGY.md)).

## Preventing double orders in automation: `idempotency_key`

n8n, a TradingView webhook or a script may send the same request **twice** (a retry on timeout, a network drop,
a repeated alert). Give the trading tools (`mt5.buy`, `mt5.sell`, `mt5.close`, `mt5.close_all`, `mt5.modify`, `mt5.cancel`,
`mt5.breakeven`) a top-level `idempotency_key` (1–200 characters, e.g. an alert/event id): if the same key + the same tool +
the same arguments arrive again within **10 minutes**, the order is not opened again.

```bash
# n8n / script: the preview (needs_confirmation) ...
curl -s -X POST https://<service>/bridge/call/mt5.buy -H "Authorization: Bearer $BRIDGE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"args":{"symbol":"XAUUSD","volume":0.01,"sl":1990},"idempotency_key":"tv-alarm-20261119-0915"}'
# ... then the confirmation: the same arguments + confirm_id + the SAME key
curl -s -X POST https://<service>/bridge/call/mt5.buy -H "Authorization: Bearer $BRIDGE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"args":{"symbol":"XAUUSD","volume":0.01,"sl":1990},"confirm_id":"cf_…","idempotency_key":"tv-alarm-20261119-0915"}'
```

| Response | Meaning | What to do |
|---|---|---|
| `{"ok":true, …}` | the order was processed | — |
| `… "idempotent_replay": true` | the same request was processed before; the **previous** result was returned, no new order | retrying is safe |
| `409 in_progress` (`outcome_unknown: true`) | a request with the same key is still running | wait, then ask again with the same key |
| `409 idempotency_conflict` | the key was used with different arguments | a new key for every different order |
| `504 timeout` (`outcome_unknown: true`) | the result is unknown; the order may have been opened | **do not blindly retry with a new key**; ask again with the same key, or `mt5.positions` / `GET /bridge/events` |

From another stack: `await Bridges.from_env().call("mt5.buy", args, confirm_id=…, idempotency_key="…")`. For read
tools the key is ignored. In a plugin that handles an incoming webhook (TradingView) use the alert id as the key
(`stack.call("mt5.buy", args, ..., idempotency_key=alarm_id)`). Note: on the EA side the same `cmd_id` is also never executed twice;
`idempotency_key` is a layer above that, against repeated **requests**.

## Verified calls (local, real uvicorn + EA simulator)

```bash
curl -s 127.0.0.1:8081/health
curl -s 127.0.0.1:8081/bridge/manifest -H "Authorization: Bearer $BRIDGE_TOKEN"
curl -s -X POST 127.0.0.1:8081/bridge/call/mt5.buy -H "Authorization: Bearer $BRIDGE_TOKEN" \
  -H 'Content-Type: application/json' -d '{"args":{"volume":0.02,"sl":1990}}'      # -> needs_confirmation
curl -s -X POST 127.0.0.1:8081/ea/sync -o /dev/null -w '%{http_code}\n'               # -> 404
```
