English · [Türkçe](tr/SECURITY.md)

# Security

> Safe by default: demo-only trading, preview + one-time confirmation for every money-moving action,
> bridge/MCP closed to the outside, the EA endpoint bound to loopback, secrets only as Komuta secrets.

## Defaults

| Topic | Default | Why |
|---|---|---|
| Mode | `MODE=demo` | the EA and the core refuse every trade if the account is **not DEMO** |
| Confirmation | `CONFIRM_TRADES=true` | every money movement in Telegram is a Confirm/Cancel button |
| Bridge/MCP | `HTTP_HOST=127.0.0.1`, no port in the manifest | tools cannot be called from outside |
| EA endpoint | `EA_HOST` loopback only | `/ea/sync` can never be opened to the outside under any condition; it is not on the bridge port (404, tested) |
| Remote screen | Komuta sign-in (`access.signIn: true`) + VNC password | the MT5 screen is open to the internet but double-locked. Only the first 8 characters of the VNC password count: the real lock is Komuta sign-in |
| Secrets | `secrets` (prompt/generate) + `valueFrom.secret` | no value in the manifest, the repo or the log |
| Risk | `MAX_LOT=1`, `MAX_RISK_PERCENT=2`, a 50% free-margin limit in the EA | a wrongly typed lot/risk is blocked |

## Modes

| `MODE` | Behaviour |
|---|---|
| `demo` | Commands are queued only if the MT5 account is DEMO **and** are executed on the EA side only on a DEMO account |
| `dry` | Commands are recorded in SQLite and **never sent** to the EA; the EA also refuses a command that arrives in `dry` mode |
| `live` | Opens only with `LIVE_ACK=I-ACCEPT-THE-RISK` (exactly). Otherwise the mode is **locked**: no trading |

In a locked/unknown mode the EA executes no command (fail closed). The mode cannot be changed through Telegram, the bridge or MCP;
there is no tool for it.

**Going live** (real money — your own responsibility): on Komuta set `MODE=live` and `LIVE_ACK` to
`I-ACCEPT-THE-RISK` in the service environment, and log in to a real account in MT5. First reduce `MAX_LOT` and `MAX_RISK_PERCENT`.

## Confirmation flow

- Every tool that moves money is `confirm=True`: the first call returns only a **preview** + a `confirm_id` (120 s, single-use,
  bound to the tool name + an argument digest; a wrongly tried id is burned).
- **Always two steps over MCP**; the AI cannot confirm on its own, the client is expected to show it to the user.
- Over the HTTP bridge too, money tools **require two steps**: the `"confirmed": true` shortcut is off for `trade`/`admin` tools by the kit
  default. Only for a deliberate automation does `BRIDGE_ALLOW_ONESTEP_CONFIRM=1` turn it on (risk: any caller who has the token
  or a faulty alert opens an order without a preview). `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` closes the shortcut in every
  case (manifests that open the bridge to the outside ship it on).
- In Telegram only the user who wrote the command can press the confirm button, from the same and an allowed chat; an edited message (edited_message) does not run a command.
- Against double orders in automation, `idempotency_key` (see BRIDGES.md).

## EA ↔ core

- A single channel: `POST 127.0.0.1:8080/ea/sync`, `X-EA-Token` (Komuta generates the `ea-token` Secret; the container writes it to the EA's token
  file). Constant-time comparison.
- Commands carry `expires_at`: if MT5 stays closed for a while, an old market order is not opened hours later.
- The EA does not execute the same `cmd_id` twice; a second EA copy with the same magic does not start.
- The EA manages only positions/orders with its own magic number; it does not touch trades you opened by hand.
- **The EA is a fully trusted boundary.** Someone who has `EA_TOKEN` can fabricate events (open/close/profit-loss) and report the account's
  demo/real status falsely; the core cannot verify this. That is why the EA listener is on loopback only
  (127.0.0.1) and token-protected, and the token stays only inside the container. As a defence layer the core bounds the EA's numbers:
  balance/profit-loss absolute value ≤ 1e12, price 0…1e9, volume 0…1e6, NaN/infinity is refused; an invalid monetary
  value counts as 0 (the daily loss and the kill-switch are not corrupted), an invalid balance keeps the last valid value, a quote with an invalid price
  is ignored, and each of these is written to the event log as `ea.invalid_value` (the field name, without the raw value). Excessively
  nested JSON gets 400.

## Secrets

- `bot-token`, `vnc-password`, `allowed-chat-ids` → `prompt`; `bridge-token`, `ea-token` → `generate`.
- The MT5 account password is not in the manifest; you enter it over VNC. If you want automatic login bind `MT5_PASSWORD` **only** as a Secret.
- `.env` is outside git; `scripts/setup.sh` writes the file with mode `600` and does not print secrets on screen.
- The kit masks tokens in the log, error messages, the manifest and `doctor` output. The MT5 startup file (it may contain a password)
  is written to `/tmp`, not the persistent disk, and deleted after 60 s.

## Known limits

- Confirmation ids and the event buffer are in memory: run **a single replica** (no `replicas` in the manifest = 1).
- The EA was not compiled in this repo; check the build log on first install.
- `access` applies to the whole service: if you open the bridge Komuta sign-in goes away; that is why the open-bridge manifest does not publish the remote screen (3000) (see BRIDGES.md).
- This software is not investment advice; automated trading can lose money on a real account.
