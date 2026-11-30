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

In a locked/unknown mode the EA executes no command (fail closed). The table above is the **boot mode** (environment).

### Runtime mode switch (panel + Telegram only)

Owner's decision: the mode can be switched at runtime from exactly two human channels, each with its own two-step flow:
the panel action `mode.set` ([ADMIN-UI §2b](ADMIN-UI.md#2b-mode-switch-modeset)) and Telegram `/mod dry|demo|live`
([COMMANDS](COMMANDS.md)). Code: `src/mt5_trader/mode_control.py`.

| Rule | Why |
|---|---|
| **No tool.** There is no stack tool, bridge route, MCP tool or plugin hook that changes the mode; `ModeControl` refuses any channel other than `panel`/`telegram`, and Telegram contexts of other channels (ai-bot's WhatsApp/Teams/Slack/e-mail) are refused | an unattended AI agent or a leaked bridge token must never be able to move the system to live (`tests/test_mode_switch.py` scans the registry, the bridge manifest and MCP `tools/list`) |
| **Saved, guarded restore.** The last runtime choice (dry, demo or live) is saved in `DATA_DIR/mode-state.json` (600, atomic temp+rename, HMAC with the key in `DATA_DIR/mode-state.key`, a salted fingerprint of the MT5 login+server, never the raw login or a secret) and restored at boot; switching back to the environment `MODE` deletes it. A missing/unreadable/tampered/wrong-version/expired file is ignored (WARNING + Telegram alert, file renamed `*.rejected`). A saved **live** is applied only at the first EA sync and only if the account fingerprint matches and panel protection is not off; otherwise the boot mode stays, the file is deleted and an alert says "live not restored, switch again". The env `LIVE_ACK` is never copied: a restored live relies on the recorded two-step switch. A write failure refuses the switch | the owner's choice survives a redeploy, but never onto another account or through a tampered file |
| **Live account binding; env wins; one switch at a time.** Binding exists when live was switched or restored (saved account fingerprint) or, for an env-live boot, the live profile is complete: every sync must report that account, else live is stopped (runtime) or trading blocked (`live_account_mismatch`); env live with any profile value but an incomplete live profile is locked (`live_profile_missing`); a runtime live needs an account with login + server (`account_unknown`). A legacy single-account env-live setup (no profile value) has NO binding. A saved choice made under another env `MODE` is ignored (core and `mt5-ini` share the check). While an account switch is pending every other switch is refused (`account_switch_pending`); the current mode (or `dry`/`demo` while `locked`) cancels it | where a binding exists, live never trades on another account; a deliberate env change is never overridden by a file; two switches cannot race |
| **Optional live timer.** `MODE_OVERRIDE_TTL_HOURS` (default `0` = no expiry, 0 … 720) makes a live choice revert to the boot mode after that many hours; the expiry is absolute and saved, so it also holds across restarts | off by default so a live user never silently ends up in demo/dry; available as a safety timer |
| **Live phrase + preconditions.** Target live needs `LIVE I-ACCEPT-THE-RISK` typed (panel: in the confirm step; Telegram: as a message in the same chat by the same user within 60 s after the confirm button), EA connected, account kind (demo/real) known and shown with the masked login and server, panel protection ON, no live switch in the last 10 minutes, at most 3 live switches per hour per process | the human sees which account goes live and cannot flip it by a stray click or in a loop |
| **Binding.** Panel: `confirm_id` bound to user + action + params (single use, 60 s); an unprotected panel refuses every mode change. Telegram: the confirm button and the phrase are bound to the asking chat AND user; foreign chats are ignored | the same binding as every money action |
| **Protection is a system property.** When a panel is mounted, "panel protection ON" (signed-in, not `unprotected`, not `UI_AUTH=off`) is required for live on BOTH channels: an unprotected panel also blocks `/mod live` in Telegram. Every Telegram `/mod` (any target, with or without a panel) works only from a chat in a non-empty `ALLOWED_CHAT_IDS` (the bot answers no one else); live also needs the phrase and the other preconditions | a weakly protected panel must not be the hole that a Telegram switch walks through |
| **Risk-reducing is easy.** Switching to dry/demo needs only the explicit second step and works with the EA offline | getting out of live must never be blocked |
| **Side effects.** Every effective-mode change (switch in either direction, and a live TTL revert) stops every running/starting EA bot and Python strategy (bots also get a DETACH_EA) WITHOUT closing positions and WITHOUT the kill-switch; the preview lists them (`units_to_stop`); restart them with the normal confirmation. Confirmations issued before the change (panel, Telegram buttons, bridge, MCP) are refused afterwards; the EA receives the new mode on its next sync; open positions/orders are never closed | nothing approved under one mode runs under another: a strategy started in dry can never start trading live by itself |
| **Real account + demo/dry.** Both refuse every trade command including closes. The preview warns: "this mode will refuse trading incl. closing; positions stay open and are not managed by this system; use the remote screen to manage them or switch back". A live TTL revert into demo/dry/locked with a real account logs that as a WARNING and sends it to the allowed Telegram chats. Nothing is auto-closed | the owner always knows when open real positions are left unmanaged |
| **Pending orders and restarts.** Pending (limit/stop) orders of stopped units are NOT cancelled and may still fill under the new mode; with a real account in demo/dry the core can no longer cancel them. The preview lists each unit's pending-order count and warns: cancel them first with the panel/Telegram cancel action, or use the remote screen. A restart is a mode change too: a persisted running/starting unit resumes only if it was started under the boot mode (`mode_at_start`); otherwise (or for older rows without it) it is stopped, its bot chart detached, a WARNING logged and the allowed Telegram chats alerted | no auto-cancel surprises; a unit confirmed in dry never trades live after a redeploy |
| **Audit.** WARNING line `MODE SWITCH actor=… channel=… <from> -> <to> expires=…` (logger `mt5_trader.mode`) for every switch, refusal and TTL revert, plus a `mode.changed` journal event | who switched, from where, until when |

`CONFIRM_TRADES`, `MAX_LOT`/`MAX_RISK_PERCENT`/`BOT_*` ceilings, `EA_TOKEN`/`BRIDGE_TOKEN` and `UI_*` stay
environment-only.

### Account profiles (separate demo and live accounts)

- **Storage of the live password.** `MT5_LIVE_PASSWORD` (and `MT5_DEMO_PASSWORD`) entered in the panel wizard is kept
  write-only in `DATA_DIR/ui-secrets.json` (mode 600, registered for log redaction, never in a response, a log line, an
  audit event or a process argument; the login only as `…last3`). It is not encrypted at rest: anyone with the
  container's persistent disk can read it, exactly like the saved MT5 login. Prefer a Komuta `sensitive` secret
  (`valueFrom.secret`) if you do not want it on the disk. At every MT5 start the `mt5-ini` helper writes the selected
  profile into the temporary start file (mode 600 in a private dir under `/tmp`, deleted after 60 s); values with
  control characters are refused and nothing falls back to another account.
- **Who can switch the account.** Only the two human mode-switch flows (panel `mode.set` on a protected panel, Telegram
  `/mod` with the confirm button bound to chat + user, plus the phrase for live). Never the bridge, MCP, a tool, a plugin
  or a webhook. The terminal restart is done in ONE place (`mt5_control.py`: `supervisorctl restart mt5` inside the image;
  refused elsewhere). Running units are stopped before the restart.
- **Pending-live account check.** A switch to live does not make live effective: the mode stays as it was until the EA
  reports the account whose salted fingerprint (login + server) matches the live profile, and panel protection is still
  ON; otherwise the switch is cancelled after `ACCOUNT_SWITCH_TIMEOUT_MIN` (default 10) and the saved choice reverted,
  with an alert. The pending switch is saved with the HMAC (tampering → file rejected) and honoured after a restart.
- **Open-position guard.** Logging out of an account closes nothing; its positions and pending orders stay open at the
  broker and are unmanaged until you switch back. Leaving a non-demo account with any of them is refused
  (`open_positions_ack_required`) unless the human explicitly acknowledges it (panel checkbox, Telegram `ACIK`). Only
  positions the EA reports (bridge and unit magics) are counted; trades opened by hand in the terminal are not visible.

**Going live** (real money — your own responsibility): either switch at runtime (above; saved and restored after a restart
for the same account), or make live the boot mode: on Komuta set `MODE=live` and `LIVE_ACK` to `I-ACCEPT-THE-RISK` in the service
environment, and log in to a real account in MT5. First reduce `MAX_LOT` and `MAX_RISK_PERCENT`.

## Confirmation flow

- Every tool that moves money is `confirm=True`: the first call returns only a **preview** + a `confirm_id` (120 s, single-use,
  bound to the tool name + an argument digest; a wrongly tried id is burned).
- **Always two steps over MCP**; the AI cannot confirm on its own, the client is expected to show it to the user.
- Over the HTTP bridge too, money tools **require two steps**: the `"confirmed": true` shortcut is off for `trade`/`admin` tools by the kit
  default. Only for a deliberate automation does `BRIDGE_ALLOW_ONESTEP_CONFIRM=1` turn it on (risk: any caller who has the token
  or a faulty alert opens an order without a preview). `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` closes the shortcut in every
  case (manifests that open the bridge to the outside ship it on).
- In Telegram only the user who wrote the command can press the confirm button, from the same and an allowed chat; an edited message (edited_message) does not run a command.
- **Panel-only protections.** The live phrase for money actions, the 50% typo guard (`no_quote` without a fresh
  quote), the rate limits and "no new orders during a kill-switch cleanup" exist only in the panel. Telegram has only
  its confirm button, and with `CONFIRM_TRADES=false` Telegram trade commands run in one step (`/mod` and bot/strategy
  start keep their button). Full list: [SAFETY.md](SAFETY.md).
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
- Panel setup wizard (`/ui/api/wizard*`, ADMIN-UI.md → e): the Telegram token, the chat ids, the MT5 login and password are
  kept in `DATA_DIR/ui-secrets.json` (mode 600), registered for log redaction and never sent back (token `…last4`, chat ids
  `…last4` each, login `…last3`, password nothing). Env values are only reported, never copied into the panel store. The getMe
  test sends the token to `api.telegram.org` only. `MODE`, `LIVE_ACK`, `CONFIRM_TRADES`, the limits, `BOT_*`, `EA_TOKEN`,
  `BRIDGE_TOKEN`, `HOOK_SECRET`, the VNC `PASSWORD` and the `UI_*` auth variables are not in the wizard schema (404).
- Panel sign-in: code default `auto` (forwarded Komuta identity, otherwise the panel password with the one-time setup code /
  `/ui/reset` code in the log; `UI_AUTH` wins). Protection can never be switched off (`allow_protection_off=False`).

## Panel actions (write surface)

By the owner's decision everything the Telegram bot can do is also possible in the panel, so the panel can now open
orders, change SL/TP, close, cancel, breakeven and start/stop bots and strategies (`POST /ui/api/actions/{id}` +
`/confirm`, ADMIN-UI.md → 2a). Protections:

- **Fixed registry, no generic tool call:** the action id is looked up in a hard-coded dict in `actions_api.py`; each entry
  maps to one registered `confirm=True` tool with a typed, bounded schema (lot ≤ `MAX_LOT`, risk ≤ `MAX_RISK_PERCENT`,
  ticket ints, symbol charset, prices within ±50 % of the market). Unknown ids → 404, unknown params → 422.
- **Two steps, always:** preview → a random `confirm_id`, single use, 60 s, bound to the signed-in user, the action and a
  hash of the exact params. Also when `CONFIRM_TRADES=false`. In `live` mode money actions also need a typed phrase
  (`SYMBOL SIDE LOT`, e.g. `XAUUSD BUY 0.01`, or the action word). Nothing runs on `GET`.
- **Same core path:** execution is `stack.call(tool, args)` → the tool's own preview → `stack.call(..., confirm_id)`, exactly
  like a Telegram button. MODE guards, the DEMO-account requirement, limits, `BOT_*` ceilings, risk rules, kill-switch, magic
  separation and `outcome_unknown` apply unchanged; `confirmed=True` is never used. The bridge's
  `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP` is untouched (the panel uses its own two-step).
- **Envelope:** sign-in, CSRF + same-host `Origin`, 30 action calls/min and 5 open confirmations per user, an audit log line
  for every preview/confirm/refusal (user, action, bounded params, outcome; no secrets, no confirm ids). New orders are
  refused while a kill-switch cleanup is running.
- **Still impossible from the panel** (and from the bot): `MODE`, `LIVE_ACK`, `CONFIRM_TRADES`, raising `MAX_LOT` /
  `MAX_RISK_PERCENT` / `BOT_*`, a kill-switch bypass, `EA_TOKEN`/`BRIDGE_TOKEN`, any `UI_*`.
- **Empty `ALLOWED_CHAT_IDS`** does not block panel actions: the panel confirmation is its own human confirmation. The panel is
  then the only confirmation channel, so keep sign-in protection on (it cannot be switched off) and `UI_ALLOWED_EMAILS` tight.
  Someone who takes over a signed-in panel session can move money within the limits above.

## Stop loss rule and crash recovery

- **SL for automation only (owner's decision).** Orders opened by Python strategies (`ctx.buy` / `ctx.sell`; switch
  `BOT_REQUIRE_SL`, default `true`) and by bridge / MCP / plugin / AI callers of `mt5.buy` / `mt5.sell` (switch
  `BRIDGE_REQUIRE_SL`, default `true`) must carry an SL, otherwise they are refused with the code `sl_required`.
  Automation may move an SL but not remove it (`sl=0`), and its SL must lie within `SL_MAX_DISTANCE_PERCENT`
  (default 20) of the entry / current price, else `sl_invalid` (`sl=0.01` on gold is no stop; the minimal stop
  distance stays the broker's check). nan / inf as a price, SL, TP or lot is refused for every caller, humans
  included. Orders a person places through the panel action registry or the
  Telegram commands need no SL and can be closed freely: that is the person's freedom and responsibility. The
  distinction lives in one place (`origin.py`): the two human channels mark their own calls, anything unmarked is
  automation (the safe default). `BRIDGE_REQUIRE_SL=false` means whoever wires their own system takes the
  responsibility. Both switches are environment-only (not editable in the panel).
- **EA bots cannot be enforced:** a hosted MQL5 EA opens its own orders inside MT5. The bot start preview says so
  ("EA bots manage their own stops: make sure your EA sets an SL").
- **Restart report:** once per boot, at the first EA sync, one consolidated alert (Telegram + `restart_report` in the
  panel): the restored mode, every unit with open positions (running and stopped, profit and loss, limit status, a
  high-priority marker when over a limit), positions closed while the core was down (broker SL/TP/stop-out, with the
  result per unit and in total) and the commands that expired or ended without an ack. "No downtime activity" when
  nothing happened, so the owner still knows the system is back.
- **No late delivery:** every command carries `expires_at`. A queued command past it is finished as `expired` and is
  never sent, also after a restart (the EA refuses an expired command too). A delivered command without an ack becomes
  `unknown` after the grace and is reconciled against the EA's lists on every sync (every such command, page by
  page, never cut off at a fixed count) (OPEN by its `kb:<cmd_id>` comment,
  CLOSE by ticket, CLOSE_ALL by magic): resolved, or reported once, never re-sent. A close that expired before reaching
  the EA leaves the position counted open and raises an alert.
- **Stopped units are never closed automatically.** Units stopped by a mode change, the restart rule or the user are
  not watched by the kill-switch; their limits are evaluated read-only on every sync and a unit over a limit raises a
  high-priority alert, repeated every `LIMIT_BREACH_REMINDER_MIN` minutes (default 60, `0` = no reminder) while it
  lasts. Nothing in the recovery code opens, closes or restarts anything; only the kill-switch of running units closes
  positions, and its retry state (`close_attempts`, `close_retry_at`) is persisted in the database and resumes after a
  restart.

## Good to know

- Confirmation ids and the event buffer are in memory: run **a single replica** (no `replicas` in the manifest = 1).
- The EA is compiled by MetaEditor in the container on first install; confirm `metaeditor: … Result: 0 errors` in the build log.
- Remote screen behind the panel (`/ui/vnc/`, only with `VNC_PROXY_ENABLED=true`, set in `examples/komuta-arayuz.yaml`): a new surface
  on the panel port. Protected by Komuta sign-in at the edge + panel sign-in for the page + a 30 s, single-use, HMAC-signed ticket
  (bound to the user and the panel host, from a CSRF-protected POST) plus a same-host `Origin` for the WebSocket + the VNC password
  inside noVNC. The upstream is fixed to `127.0.0.1:3000`, only noVNC files are served, at most 2 sessions, idle sessions close
  after 15 min. Whoever passes all of these controls the MT5 desktop (like the default manifest's noVNC). Details: ADMIN-UI.md.
- `access` applies to the whole service: if you open the bridge Komuta sign-in goes away; that is why the open-bridge manifest does not publish the remote screen (3000) (see BRIDGES.md).
- This software is not investment advice; automated trading can lose money on a real account.
