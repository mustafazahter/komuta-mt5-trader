English · [Türkçe](tr/ADMIN-UI.md)

# Admin UI (`/ui`)

The core of mt5-trader is the MetaTrader 5 image with its remote screen; the panel, the Telegram bot and the bridge are
optional layers on top. The admin panel shows mode, account, EA link, positions, bots, command queue, settings, a setup
guide and the log, and it can do **everything a Telegram command can do** (open orders, SL/TP, close, cancel, breakeven,
start/stop bots and strategies) through a fixed action registry with a two-step confirmation
([§2a](#2a-action-registry-telegram-parity)). It is plain HTML/CSS/JS (no build, no external CDN/fonts),
built on `stack_ui` (the vendored, optional komuta-stack-ui package; updated with `stack-ui/scripts/sync-ui.sh`) and runs under `/ui` on the **bridge port** (`HTTP_PORT`, default 8081).

Contents

1. [Screens](#1-screens)
2. [What the panel does and never does](#2-what-the-panel-does-and-never-does)
   - [2a. Action registry (Telegram parity)](#2a-action-registry-telegram-parity)
3. [Setup](#3-setup)
   - [e) First-run setup wizard](#e-first-run-setup-wizard)
4. [Security model](#4-security-model)
5. [Trade-offs](#5-trade-offs)
6. [Environment variables](#6-environment-variables)
7. [Developer notes](#7-developer-notes)
8. [Verification status](#8-verification-status)

## 1. Screens

| Page | What it shows | Action |
|---|---|---|
| **Overview** (`/ui/`) | A large mode badge (DRY / DEMO / LIVE / LOCKED), the account (equity, balance, free/used margin, leverage, account type demo/real, account number only the last 3 digits), the EA link (last sync, version; a silent-EA warning), bridge/MCP (local or open, tool count, Telegram), kill-switch, today's P/L (realised + open), the first 8 positions, recent events; `GET /ui/api/overview` `mode`: `{configured, effective, live_acknowledged, confirm_trades, boot, override, override_expires_at}` | **Quick actions**: buy / sell (order ticket in the confirm dialog), live price, close all |
| **Positions and orders** | An order ticket (buy/sell, symbol, lot or risk %, order type, price, SL/TP; built from the registry's `params` schema, live price button) and live tables (3 s); the owner label comes from the magic: manual / bridge (`EA_MAGIC`), bot name, strategy name | **Open** an order, **close** / **partially close** a position, **change SL/TP**, **breakeven**, **cancel** a pending order, **close a symbol**, **close all** (all through the action registry, preview + confirmation) |
| **Bots and strategies** | The `BOT_*` ceilings; for each unit the state, symbol/timeframe/magic, positions, open P/L, realised today, usage bars (daily loss, open positions, largest lot), the kill-switch reason | **Start** (bots: optional symbol / timeframe), **Stop**, and for bots **Stop + close positions** (`bot.start`, `bot.stop`, `strategy.start`, `strategy.stop`, [§2a](#2a-action-registry-telegram-parity)); a disabled button shows why (`unavailable_reason`) |
| **Account & connection** (`baglanti.html`) | Effective vs boot mode, a countdown while a temporary mode is active, the mode's meaning; the account (masked login, server, demo/real badge, leverage, currency); the EA link; the remote screen state; auto-login presence; the 4-step checklist from `GET /ui/api/connection` | **Change mode** (`mode.set`, [§2b](#2b-mode-switch-modeset); each target gated by `mode_targets`), **Connect with remote screen**, open the setup wizard |
| **Commands and events** | Command queue states: waiting (`queued`), sent (`sent`), acknowledged (`done`), failed (`failed`/`expired`/`unknown`), `dry`; the event log | State filter |
| **Settings** | Locked safeguards (MODE, LIVE_ACK, CONFIRM_TRADES, MAX_LOT, MAX_RISK_PERCENT, …), bot ceilings, aliases, panel access, the change log | Only `DEFAULT_SYMBOL`, `DEFAULT_LOT` (≤ `MAX_LOT`), `SYMBOL_ALIASES` can be edited / reset |
| **Setup guide** | A 4-step live checklist: Telegram (is there a token, is the bot running, the number of allowed chats), the steps to log in to the MT5 account over VNC, the EA build checklist (`install-ea.sh` paths, `Result: 0 errors`), the broker step (server list via `BROKER_SERVERS`, symbol suffix); the state of secret values (`…last4`) | — |
| **Log** | `order.error`, kill-switch and strategy errors; WARNING+ application records of this process (secrets `***`, no tracebacks) | Refresh |

Light and dark theme (`prefers-color-scheme`, selectable with the button in the top bar), a bottom menu under 860 px
(Overview, Trades, Bots, Account, History, Settings; Setup and Log are sub-tabs of Settings), and under 640 px tables switch to a
card view.

**Top bar on every page:** the mode pill, the EA pill, a **TR | EN** language switch (one 44 px toggle on phones) and the
**VNC aç / Open VNC** button. The button calls `POST /ui/api/vnc/ticket` and opens the returned `url` in a new tab (the tab
is opened in the click itself, detached from the panel, and pointed at the ticket url when it arrives, so popup blockers
allow it). While `connection.vnc.available` is false it is inactive (still focusable) and its tooltip / a toast says why:
turned off (`VNC_PROXY_ENABLED=false`) or unreachable. `/connection` is polled every 15 s, paused on a hidden tab.

**Language (TR / EN).** Turkish is the source language; `ui/i18n-en.js` is the English dictionary (static markup, runtime
strings, error-code messages, the API's `label_key` / `help_key` / step and mode keys, and the core's bilingual preview lines).
The choice is stored in the browser (`kui-lang`) and on the server (`PUT /ui/api/wizard/UI_LANGUAGE`); a first visit uses the
language saved on the server, else the browser language. `<html lang>`, `<title>`, tooltips and aria labels follow it;
numbers, dates and money use the active locale (`Intl`). Switching reloads the page.

**Restart report (overview).** When `/overview` has a `restart_report`, a card at the top shows the mode after the
restart (restored / live restore pending), every unit with open positions (state chip, P/L with sign, arrow and the word
profit/loss, breach), collapsible lists for positions closed while down (with the total) and commands not executed
(expired / unknown outcome), the notification text, and a HIGH-PRIORITY callout when a unit is over its limit. The quiet
variant says the system is back and nothing happened. **Dismiss** is remembered per report (`at`) in the browser.

**Stopped but over limit.** A unit with `stopped_over_limit` (units page, restart report) shows a danger block with the
breach reason and **Close positions**: one position goes straight to the `position.close` confirm, several open a list with
one confirm per ticket. Nothing is closed automatically.

**Mode restored, account profiles.** The mode card shows "restored after restart", the pending-live state ("live is waiting
for the account check") and "no expiry" when the override has no TTL. The Account & connection page lists the demo and live
profiles (masked login, server, source, ACTIVE matched by fingerprint), `account.profile` on the account card, and while
`profiles.switching.state` is not `idle` a progress panel (restarting MT5 → waiting for the account → active / failed) with a
countdown to `timeout_at` (the page polls `/connection` every 5 s, paused on a hidden tab). Wizard step 4 "MT5 accounts" has
a demo and a live profile card (the `mt5_accounts` fields, write-only passwords, environment badge / override / reset) and
the single-account fields only while no profile field is set.

**Mode switch with an account switch.** The `mode.set` dialog shows `mode_change.account_switch` (from → to, MT5 restarts,
units stopped first, ~1-3 min, timeout) and `account_note`. When `open_positions.ack_required` it shows a MANDATORY box
("positions on the account I am leaving stay open and unmanaged at the broker", with counts and units); ticking it requests
a new preview with `ack_open_positions: true` (the flag is part of the preview params hash, a new confirm id and countdown),
and only then Confirm unlocks. A pending-live result says live applies when the live account reports and is cancelled
automatically after the timeout. In the order ticket the SL is optional (strategies and bridge callers must set one;
`sl_required`).

**Optional panel password (wizard step 2).** With `UI_AUTH=auto` or `password` and no password yet, the step asks
"Set a panel password? (optional)": **Set password** (new + repeat) or **Skip for now** (only for this run). With a stored
password it offers **Change password** (current + new + repeat). It posts only to the kit's CSRF-protected
`POST /ui/api/auth/password` (`{new}` plus `current` when a stored password exists), clears the inputs after every submit
and stores nothing; the server's `weak_password` / `invalid_password` / `password_managed_by_env` messages appear inline;
on success the other sessions are signed out. With `UI_AUTH=komuta` it only explains that password sign-in is off and is
enabled with `UI_AUTH=auto` in the environment (not editable in the panel); with `UI_PASSWORD` it says the password comes
from the environment; in an unprotected session it is read-only.

**First-run setup wizard.** While `GET /ui/api/wizard` says `done: false` the overview opens a 5-step wizard: language, panel
access (how you signed in; the setup code in the service log when no password is set yet), Telegram (token with **Test**,
allowed chat ids; optional), MT5 account (auto-login fields with the restart note, and **Connect with remote screen** as the
alternative; optional) and a summary with **Finish setup** (`POST /wizard/complete`). Every step can be skipped; **Later**
closes it for this tab session. It can be reopened from the **Setup wizard** menu item, the connection page and the setup
guide. Each field saves on its own (`PUT /wizard/{name}`, inline errors from the API); values from the environment show as
filled with a masked preview, a **from environment** badge and an **override** action; secrets are write-only and the input
is cleared after a save.

**The confirm dialog.** Every write goes through one accessible dialog (focus trap, Esc, bottom sheet on phones): step 1
shows the core's own preview, the parameters, MONEY / LIVE badges and a 60 s countdown ring; for `live_phrase_required` it
shows the exact phrase and the confirm button unlocks only when the typed text matches (case and repeated spaces ignored; the
server still decides). The confirm is sent once (double-submit protection). Every error code has a clear message; a 504
`outcome_unknown` says not to retry blindly and to check positions first. The data is refreshed after any outcome.

Loading and motion: every data region shows a skeleton until its first answer (a failed first load shows a retry button); refreshes update values in place and briefly highlight only values that changed. Polling pauses while the tab is hidden and refreshes at once when it is visible again. Page-to-page navigation uses cross-document view transitions (the shell stays, the content fades; plain navigation where unsupported) and menu targets are prefetched on hover/focus. All motion is off under `prefers-reduced-motion`. The `UI_ALLOWED_HOSTS` hint banner has a **Tekrar gösterme** button that hides it for good in that browser (`localStorage`).

## 2. What the panel does and never does

It does (all behind sign-in, all CSRF-protected):

- **Every Telegram action**, through the fixed action registry and a two-step confirmation ([§2a](#2a-action-registry-telegram-parity)):
  open market/limit/stop orders, change SL/TP, close (full or partial, by ticket or symbol), close all, cancel a pending
  order, breakeven, start/stop EA bots and Python strategies, read a live price and compute a lot from risk. The server
  calls the **same** `confirm=True` tool that Telegram and MCP use, with no shortcut (`allow_shortcut=False`, never
  `confirmed=True`): the tool's own preview is shown, then a second call executes. So all of the core's safeguards apply:
  in `MODE=demo` a real account is refused (`not_demo_account`), `live` without `LIVE_ACK` is locked
  (`live_not_acknowledged`), in `dry` orders are only recorded (EA bots cannot start: `mode_dry`), an offline EA gives
  `ea_offline`, and limits, risk rules, the `BOT_*` ceilings, the kill-switch and magic separation stay in force.
- The older per-route risk-reducing endpoints (`POST /positions/{ticket}/close`, `/positions/close-all`,
  `/orders/{ticket}/cancel`, `/units/{name}/stop`) keep their request/response shape and run on the same engine
  (user/params binding, single use, rate limit, audit).
- **Safe settings:** `DEFAULT_SYMBOL`, `DEFAULT_LOT` (never above `MAX_LOT`), `SYMBOL_ALIASES`. The value is written to
  `DATA_DIR/ui-settings.db` (mode 600), overrides the environment variable, survives a restart;
  each change is recorded as who/when/old/new. "Reset" returns to the environment value.

It never does (the tests verify it, `tests/test_ui.py::test_write_surface_is_known_and_money_only_through_the_registry`,
`tests/test_actions_api.py`):

- changing the mode in any way other than the `mode.set` action (§2b: two steps, protected panel, live phrase +
  preconditions, saved in the HMAC-signed mode file), writing `MODE`/`LIVE_ACK` to the environment, turning off
  `CONFIRM_TRADES`, raising limits such as `MAX_LOT`, `MAX_RISK_PERCENT` or the `BOT_*` ceilings, bypassing the
  kill-switch, setting `EA_TOKEN`/`BRIDGE_TOKEN` or any `UI_*` value through an action (these stay environment-only; the
  Telegram bot cannot do them either);
- any generic endpoint that calls an arbitrary tool: an action id is looked up in a hard-coded dict, no request field
  names a tool or a function, unknown parameter names are refused;
- running an action in one step, on `GET`, or with a `confirm_id` issued to another user, another action or other params;
- showing a secret back: `TELEGRAM_BOT_TOKEN`, `BRIDGE_TOKEN`, `EA_TOKEN`, `HOOK_SECRET`, `PASSWORD` appear only as
  "defined/undefined" and `…last4`;
- switching off sign-in protection: with `mount_ui(allow_protection_off=False)` this flow does not exist in mt5-trader (protection is always on even if
  `UI_FORCE_PROTECTION` is not given).

### 2a. Action registry (Telegram parity)

Code: `src/mt5_trader/actions_api.py` (`REGISTRY`, `ActionEngine`). Endpoints under `/ui/api` (sign-in + CSRF/Origin like
every panel route):

| Method + path | Body | Result |
|---|---|---|
| `GET /actions` | — | `{ok, mode, live, limits: {confirm_ttl_s, rate_per_min, max_pending}, actions: [...]}` |
| `POST /actions/{id}` | `{"params": {...}}` | money/low action: `{ok, action, needs_confirmation: true, confirm_id, expires_in: 60, live_phrase_required, live_phrase, preview: {title, text, params, mode, risk}}`; read action: `{ok, action, result}` (runs at once, nothing changes) |
| `POST /actions/{id}/confirm` | `{"confirm_id": "...", "typed"?: "...", "params"?: {...}}` | `{ok, action, result}` (the tool's own result, e.g. `status: done / pending / dry`) |

Each entry of `actions`: `{id, group, label, label_key, risk: read|low|money, needs_confirm, live_phrase_required,
available, unavailable_code, unavailable_reason, params: [{name, type: int|float|str|bool|choice, label, required, min,
max, choices, default}]}`. `label` and `unavailable_reason` are Turkish text; `label_key` (`action.<id>`) is stable.
`available` is computed from the mode, the EA link, the account type, the kill-switch and whether bots/strategies exist,
using the core's own guards; the same check refuses a preview.

**The confirm id** is `uc_` + 24 random bytes, single use (every attempt consumes it, also a refused one), valid 60 s,
bound to the signed-in user, the action id and a SHA-256 of the exact validated params. If `params` is sent with the
confirm it must hash to the same value. The core's own stack confirm id stays on the server. At most 5 open
confirmations and 30 action calls per minute per user (previews, confirms, reads and the per-route endpoints share the
budget). All of this is in memory with TTL purge (single replica).

**Live mode phrase.** When the effective mode is `live` (`MODE=live` + `LIVE_ACK`, or a runtime switch, §2b), every `money` action also needs
`typed` equal to the phrase returned in the preview (`live_phrase`). Orders: `SYMBOL SIDE LOT` with the broker symbol and
the planned lot, e.g. `XAUUSD BUY 0.01`. Other money actions: the action word, `DEGISTIR` (SL/TP), `BASABAS`
(breakeven), `BASLAT` (bot/strategy start). Comparison ignores case and repeated spaces. A wrong or missing phrase is
refused (`phrase_mismatch` / `phrase_required`), nothing runs, and the confirm id is spent. Risk-reducing actions (`low`)
need no phrase. In `demo` and `dry` the explicit second step is enough. With a risk-based order the lot in the phrase is
the lot planned at preview time.

**Bounds** (422 `invalid_params`): lot 0.01 … `MAX_LOT`; `risk_percent` up to `MAX_RISK_PERCENT`; ticket 1 … 2^63-1;
symbol `[A-Za-z0-9._#-]{1,32}`; prices/SL/TP finite, ≥ 0, and within ±50 % of a fresh mid price (typo guard; the quote
is requested from the EA first, and if a price/SL/TP is given but no fresh quote can be obtained the action is refused
with 409 `no_quote`, never left unchecked; a market order without price/SL/TP needs no quote); percent 1 … 100; `buffer_points` 0 … 100000; bot/strategy names only from the loaded units; timeframe from
the fixed list; booleans must be JSON booleans; volume and `risk_percent` are exclusive; SL/TP change needs SL or TP.

**Error codes** (body `{ok: false, error: {code, message}}`): 400 `bad_request`, `not_confirmable` (read action);
404 `unknown_action`; 422 `invalid_params`; 429 `rate_limited`, `too_many_pending`; 409 `confirm_unknown`,
`confirm_expired`, `confirm_mismatch` (other action/params; a `confirm_id` presented by another user answers
`confirm_unknown` and stays valid for its owner), `no_quote`, `phrase_required`, `phrase_mismatch`, `mode_changed`,
`ea_offline`, `not_demo_account`, `live_not_acknowledged`, `mode_invalid`, `mode_dry`, `kill_switch`, mode switch codes (§2b: `unprotected`, `mode_unchanged`, `account_unknown`, `live_cooldown`, `live_hourly_cap`), `unavailable`
(no bots/strategies) and any core tool error (`not_found`, `no_price`, `invalid_price`, `already_running`, risk rule
codes ...); 504 with `error.outcome_unknown: true` when the tool timed out and the outcome is unknown (check the state
before retrying).

**Kill-switch.** New orders are refused (`kill_switch`) while a killed unit still has open positions (cleanup in
progress), also when the switch fires between preview and confirm. Starting a unit is refused while its limit is still
breached or its kill-switch cleanup is running. Risk-reducing actions stay available.

**Confirmation channel.** The panel confirmation is its own human confirmation: an empty `ALLOWED_CHAT_IDS` (or no
Telegram bot at all) does not block panel actions. Then the panel is the only confirmation channel, so keep sign-in
protection on (it cannot be switched off in mt5-trader) and keep `UI_ALLOWED_EMAILS` tight. The panel always uses two
steps, also when `CONFIRM_TRADES=false` (which only removes the Telegram button).

**Parity matrix** (`tests/test_actions_api.py` fails if a Telegram command or a trade tool is added without an entry here
or an explicit exclusion):

| Telegram command | Tool | Panel action id | Risk | Confirm |
|---|---|---|---|---|
| `/al` | `mt5.buy` | `order.buy` | money | 2 steps + live phrase `SYMBOL BUY LOT` |
| `/sat` | `mt5.sell` | `order.sell` | money | 2 steps + live phrase `SYMBOL SELL LOT` |
| `/kapat <ticket> [50%]` | `mt5.close` | `position.close` (`ticket`, `percent`) | low | 2 steps |
| `/kapat <symbol> [50%]` | `mt5.close` | `positions.close_symbol` (`symbol`, `percent`) | low | 2 steps |
| `/hepsinikapat [symbol]` | `mt5.close_all` | `positions.close_all` | low | 2 steps |
| `/sl`, `/tp` | `mt5.modify` | `position.modify` (`ticket`, `sl`, `tp`; 0 removes) | money | 2 steps + live phrase `DEGISTIR` |
| `/be <ticket\|hepsi> [point]` | `mt5.breakeven` | `position.breakeven` | money | 2 steps + live phrase `BASABAS` |
| `/iptal` | `mt5.cancel` | `order.cancel` | low | 2 steps |
| `/botbaslat` | `mt5.bot_start` | `bot.start` (`name`, `symbol`, `timeframe`) | money | 2 steps + live phrase `BASLAT` |
| `/botdurdur [kapat]` | `mt5.bot_stop` | `bot.stop` (`name`, `close_positions`) | low | 2 steps |
| `/strateji ac` | `mt5.strategy_start` | `strategy.start` | money | 2 steps + live phrase `BASLAT` |
| `/strateji kapat` | `mt5.strategy_stop` | `strategy.stop` | low | 2 steps |
| `/fiyat` | `mt5.price` | `market.price` | read | none |
| `/risk` | — (shared `commands.risk_plan`) | `risk.calc` | read | none (opens nothing) |
| `/pozisyonlar`, `/bekleyen` | `mt5.positions`, `mt5.orders` | page: `GET /ui/api/trading` | read | — |
| `/bakiye` | `mt5.account` | page: `GET /ui/api/overview`, `GET /ui/api/connection` | read | — |
| `/mod` | `mt5.status` | page: `GET /ui/api/overview`, `GET /ui/api/connection` (mode status) | read | — |
| `/mod dry\|demo\|live` | — (no tool on purpose, `mode_control.py`) | `mode.set` (`mode`: `dry`/`demo`/`live`, optional bool `ack_open_positions`, group `system`) | money | 2 steps; target live: phrase `LIVE I-ACCEPT-THE-RISK` + preconditions (§2b); account profiles: open-position acknowledgement = Telegram `ACIK` (§2b-1) |
| — (panel only) | — (no tool on purpose, `mode_control.py`) | `terminal.restart` (no params, group `system`) | low | 2 steps; header button "Restart MT5"; the preview lists what is interrupted (EA offline 1-3 min, units stopped, open positions/orders stay at the broker, unsaved MT5 charts); protected panel only; 3 min cooldown (a live account switch is also refused while MT5 is still starting after it, `restart_in_progress`); refused while an account switch is pending; never from the bridge, MCP, a tool, a plugin, a webhook or Telegram |
| `/botlar`, `/botdurum`, `/strateji liste\|durum` | `mt5.bots`, `mt5.bot_status`, `mt5.strategies` | page: `GET /ui/api/units` | read | — |
| `/otoislem` | `mt5.autotrading` | page: `GET /ui/api/overview` (`account.terminal_trade_allowed`) | read | — |

Intentionally excluded: `/yardim` and the built-in `/help` (the panel lists its actions itself), `/id` (Telegram chat id,
meaningless in the panel), `/start` (Telegram greeting). Commands that plugins add at startup (`plugins/`) are a developer
area and are not part of the registry. Out of scope for both the bot and the panel: writing `MODE`/`LIVE_ACK` to the
environment (only the runtime switch of §2b exists), `CONFIRM_TRADES`, raising `MAX_LOT`/`MAX_RISK_PERCENT`/`BOT_*`, a
kill-switch bypass, `EA_TOKEN`/`BRIDGE_TOKEN`, any `UI_*`.

### 2b. Mode switch (`mode.set`)

Owner's decision: the mode can be switched from the panel and from Telegram (`/mod dry|demo|live`), including to live,
with double confirmation. Code: `src/mt5_trader/mode_control.py`; the registry entry `mode.set` has **no stack tool**
(`tool=None`), so no bridge, MCP, plugin or AI agent path can reach it (`tests/test_mode_switch.py` scans the tool
registry, the bridge manifest and MCP `tools/list`).

- **Saved across restarts.** The boot mode is the environment `MODE` (+ `LIVE_ACK`). A switch changes the effective
  mode and saves the choice in `DATA_DIR/mode-state.json` (600, atomic, HMAC-signed with `DATA_DIR/mode-state.key`;
  fields `version, mode, selected_at, actor (ids masked), channel, expires_at, account_fp, live_ack_by_switch, hmac`;
  `account_fp` is a salted hash of login+server, never the raw login). The write happens in the same step as the
  memory change; if it fails the switch is refused (`mode_persist_failed`). Switching back to the boot mode deletes
  the file. The env is never written. A switch to live is the runtime LIVE_ACK, granted only by that switch.
- **Restore at boot.** A bad file (missing key, unreadable, tampered, other version, expired) is ignored with a WARNING
  and a Telegram alert and renamed `*.rejected`. dry/demo are restored at once. A saved live is restored at the first
  EA sync only when the account fingerprint matches and panel protection is not off; until then the display shows
  the boot mode (`restore_pending: true`); otherwise boot mode, file deleted, alert "live not restored". A restore logs
  `MODE RESTORED mode=… selected_at=… actor=…` and alerts the allowed chats; `connection.mode.restored` /
  `restored_at` / `restored_note` show it in the panel. Units resume after a restart only if their `mode_at_start`
  equals the restored (or pending) mode.
- **Expiry (optional).** `MODE_OVERRIDE_TTL_HOURS` (default `0` = never): a live choice reverts to the boot mode after
  that many hours (absolute, kept across restarts).
- **Two steps.** `POST /actions/mode.set` `{"params": {"mode": "live"}}` → preview (`preview.mode_change`: `from`, `to`,
  `boot_value`, `account: {login_masked, server, kind: demo|real|unknown}`, `ea_online`, `open_positions`,
  `pending_orders`, `units_to_stop` (`[{name, kind, pending_orders}]`), `pending_orders_warning` (text or null), `real_account_warning` (text or null), `expires_at`, `phrase_required`,
  `phrase`) → `POST /actions/mode.set/confirm` with the `confirm_id`
  (same binding: user + action + params, single use, 60 s). Target `live`: `typed` must be `LIVE I-ACCEPT-THE-RISK`
  (case and repeated spaces ignored); a wrong or missing phrase is refused and spends the id. Target `dry`/`demo`: the
  explicit second step is enough. Result: `{ok, action, result: {value, boot_value, boot_env, override,
  override_expires_at, ttl_hours, stopped_units}}`.
- **Preconditions** (checked at preview and again at confirm; code in `error.code`, seconds in `error.retry_after_s`):
  the panel session is protected (`komuta`/`password` sign-in; an unprotected panel refuses every mode change,
  `unprotected`); target differs from the current mode (`mode_unchanged`). For live only: EA connected (`ea_offline`),
  account kind known (`account_unknown`), panel protection effectively ON as a system property (`unprotected`; the
  same check blocks Telegram `/mod live`), no switch to live in the last 10 minutes (`live_cooldown`), at most 3
  switches to live per rolling hour per process (`live_hourly_cap`). Switching to dry/demo is always allowed (EA offline too).
- **Side effects.** Every change of the effective mode (switch or expiry) invalidates the confirmations issued before
  it: panel `confirm_id` → `mode_changed`; the stack's own confirm ids (Telegram button, bridge, MCP) →
  `confirm_expired`. Every running/starting EA bot and strategy is stopped (bots also get a `DETACH_EA`) without
  closing positions and without the kill-switch; restart them with the normal confirmation. The EA gets the effective
  mode on its next `/ea/sync`. Open positions and orders are never closed. With a REAL account and target demo/dry the
  preview warns that this mode refuses trading including closes (positions stay open and unmanaged; use the remote
  screen or switch back); a live TTL revert into that state logs a WARNING and alerts the allowed Telegram chats.
  Pending orders of stopped units are not cancelled (no auto-cancel) and may still fill: the preview counts them per
  unit and warns to cancel them first (cancel action) or use the remote screen. After a restart a unit resumes only if
  it was started under the boot mode (`mode_at_start`); otherwise it is stopped with reason `restart: mode differs /
  unknown`.
- **Listing.** In `GET /actions` the `mode.set` entry also has `mode` (current `value`, `boot_value`, `override`,
  `override_expires_at`) and `mode_targets: {dry|demo|live: {available, unavailable_code, unavailable_reason,
  retry_after_s, phrase_required}}`. `available` is `false` only when no switch is possible (unprotected panel);
  per-target availability (e.g. live during the cooldown) is in `mode_targets`.
- **Audit.** Every switch: a WARNING line `MODE SWITCH actor=<panel:user|telegram:user@chat> channel=<panel|telegram>
  <from> -> <to> expires=<iso|never>` (logger `mt5_trader.mode`), refusals and TTL reverts too, plus a `mode.changed`
  journal event (audit only, never read back as state) and the usual `UI action …` lines.

### 2b-1. Account profiles (separate demo and live MT5 accounts)

**Guards added by the final review** (apply with and without profiles where stated):

- **Live bound to its account (every sync).** While the mode is live, the account the EA reports must match the
  fingerprint live was applied for (saved `account_fp`; for an env-live boot with a live profile: that profile's
  fingerprint; with neither: no binding, the single-account behaviour). Mismatch or no account: units stopped, WARNING
  + alert; a runtime live falls back to the boot mode (saved choice reverted); an env-live boot is held in
  `locked` (`Settings.account_lock`, memory only): the EA gets `mode: locked`, `live_ack: false`, new trade commands
  are refused and queued ones finished with `live_account_mismatch`, until the account matches again. Env `MODE=live`
  with any profile value but an incomplete live profile is locked as `live_profile_missing`. A runtime live needs an
  account with login + server (`account_unknown`). A sync without an `account` block counts as no account. The live
  grant to the EA is given only when the account check completed in that very sync (fail closed). A legacy
  single-account env-live setup (no profile value at all) has NO binding. `connection.mode.account_lock` reports
  `live_account_mismatch` / `live_profile_missing` / `null`.
- **Pending switch.** The timeout is checked before the account match (an expired switch never applies live, also
  right after a restart). While `account_switch` is in flight every switch is refused (`account_switch_pending`), except
  the current mode (while `locked`: `dry` or `demo`, which cancels and then switches there), which cancels it (two steps, no phrase; `preview.mode_change.cancel_pending: true`,
  `account_note: "switch.cancel"`): the saved choice is reverted; MT5 may still log into the other account and the
  account guard keeps trading blocked until the account matches the mode.
- **Env wins.** The saved record carries `boot_mode` (env `MODE` at switch time, inside the HMAC). A different env
  `MODE` at boot: file renamed `*.rejected`, alert "saved mode file ignored: MODE in the environment changed"; the
  `mt5-ini` helper uses the same function (`mode_state._record_problem(..., env_mode=...)`). Legacy files without
  `boot_mode`: a saved live is honoured only while `MODE=live`.
- **Acknowledgement** is also required when the positions or the account kind of the account left are unknown.
- **Restart helper result.** `supervisorctl restart` is waited for at most 120 s in its worker thread; a non-zero exit
  or a timeout cancels (live) / fails (demo) the pending switch at once. After a core restart with a pending switch
  and another account reported at the first sync, the restart is requested once more (or an alert says it could not).
- **Start-up helper exit 5:** a profile exists (panel or env) but no account can be chosen safely (also when the helper
  crashes): no login line is written, the legacy single account is never used, MT5 keeps its own saved login and the
  live account guard decides.
- Mode file permissions are repaired to 600 at boot; a panel actor is stored as `panel:user-<8 hex>` (never the e-mail).

Owner's decision: the demo and the live mode can use two different MT5 accounts. Code: `mode_control.py` (switch),
`mt5_control.py` (the one restart helper), `runtime_config.py` (`mt5-ini` start-up selection), `mode_state.py`
(read-only check of the saved file). With **no complete profile** nothing below applies (single account, §2b as is).

- **Profiles.** Wizard group `mt5_accounts` (§3e): `MT5_DEMO_LOGIN/SERVER/PASSWORD`, `MT5_LIVE_LOGIN/SERVER/PASSWORD`.
  **Auto-login switch** `MT5_AUTO_LOGIN` (default on; wizard step 4 and the Account and connection page, same API
  `PUT /wizard/MT5_AUTO_LOGIN`): on, MT5 logs in by itself at every start with the account of the selected mode and a
  mode switch restarts MT5 with the target account. Off, `mt5-ini` exits 6 and writes no login line (the start script
  uses no account and never falls back to the environment), a mode switch never changes or restarts the account
  (`switch_plan` reports `auto_login_off`; a switch to `live` is refused with `auto_login_off` unless the live account is
  already connected, a switch to `demo` only changes the mode), and a profile needs just the account number and server
  (they bind live mode to the account; no password is stored or asked). The panel shows at most two accounts (demo, live);
  the single-account fields (`MT5_LOGIN`...) stay as an advanced block, only while auto-login is on.
  A profile counts only when all three values are set (panel > env). The server must be written exactly as MT5 shows
  it: the account is matched by login + server.
- **Mode → profile.** `demo` selects the demo profile, `live` the live profile, `dry` never changes the account. When
  the target profile is missing the switch works as in §2b and the preview says "no profile configured: the account
  stays as it is" (`preview.mode_change.account_note: "profile.no_profile"`).
- **Switch flow** (panel `mode.set`, Telegram `/mod`, after the normal confirmations) when the target profile's account
  differs from the account the EA reports: (a) running units are stopped (`stop_units`); (b) the selection is saved
  in `mode-state.json` with the TARGET profile's fingerprint plus `profile` and `account_switch: {target, requested_at,
  from_mode, from_profile}` (covered by the HMAC); (c) MT5 is restarted through `mt5_control.TerminalControl`:
  `supervisorctl -c /komuta/supervisord.conf restart mt5`, so `start-mt5.sh` closes the terminal gracefully (chart
  layout saved) and starts again, and its `mt5-ini` helper logs in with the selected profile. Outside the image (no
  supervisord config/socket/`supervisorctl`) a live switch is refused with `terminal_restart_unavailable`; a demo
  switch then changes only the mode (note `profile.restart_unavailable`).
- **Live target.** The effective mode stays what it was until an EA sync reports the account whose fingerprint matches
  the live profile; then panel protection, EA link, account kind and the TTL are checked again and live is applied
  (`MODE APPLIED` WARNING + alert). Without that account within `ACCOUNT_SWITCH_TIMEOUT_MIN` (default 10, 1-120) the
  switch is cancelled: the saved selection goes back to the previous mode/profile, alert "account switch failed, mode
  unchanged". The terminal is not restarted again automatically (check it on the remote screen).
- **Demo target.** The mode changes at once (demo refuses a real account anyway) and MT5 restarts with the demo profile;
  when no demo account reports in time the same failure alert is sent.
- **Open-position guard.** Logging out of an account closes nothing: its positions and pending orders stay at the
  broker, unmanaged by this system. The preview lists them (`account_switch.open_positions: {count, orders, units:
  [{name, kind: bot|strategy|manual|other, magic, positions, orders}], account_kind, known, ack_required}`; only the
  bridge and unit magics the EA reports are visible). Leaving a non-demo account with any of them needs
  `ack_open_positions: true` in the PREVIEW params (bound into the params hash; the confirm dialog shows a checkbox and
  previews again); otherwise the confirm is refused with `open_positions_ack_required`. Leaving a demo account shows
  the counts only.
- **Preview / result.** `preview.mode_change.account_switch`: `null` or `{from, to, restart: true, open_positions,
  timeout_min}`; `account_note`: `null` or `profile.no_profile` / `profile.same_account` /
  `profile.restart_unavailable` / `profile.dry_keeps_account`. A pending live returns `result.pending: true` and
  `result.account_switch` (the `switching` object below) while `result.value` is still the old mode.
- **Reporting.** `GET /ui/api/connection` and `GET /ui/api/overview` carry `profiles: {demo: {configured,
  login_masked, server, source: ui|env|null}, live: {…}, active: demo|live|none|unknown, configured_any, switching:
  {state: idle|restarting|waiting_for_account|failed, target, since, timeout_at, note_key, note}}` and
  `account.profile` (= `active`). `active` is `none` for an account that matches no complete profile and `unknown`
  without an account.
- **Restart interplay.** The saved `account_switch` is the source of truth: after a process or container restart MT5
  starts with the target profile, a pending live applies when that account reports, and the timeout still counts from
  the original `requested_at` (a timed-out live switch makes the start-up helper use the previous profile).
- **Start-up selection** (`mt5-ini`, every MT5 start): a valid saved selection's pending `account_switch` → its target,
  else its `profile`, else the boot `MODE` (`live` → live profile, `demo`/`dry` → demo profile), else the legacy single
  account. Exit code 4 = the selected profile has unsafe characters (nothing written, no fallback).
- **Audit.** WARNING lines `ACCOUNT SWITCH requested actor=… channel=… profile <from> -> <to> mode …`, `MODE APPLIED
  mode=live profile=live …`, `ACCOUNT SWITCH cancelled|failed|complete …`; logins only masked, never a password.

### 2c. Restart report and stopped units over a limit (read-only)

- `GET /ui/api/overview` and `GET /ui/api/connection` carry `restart_report`: `null` until the first EA sync after the
  process started, then the once-per-boot report built by `recovery.py` (the same content as the Telegram alert):
  `{boot_at, at, mode: {value, boot_value, restored, restore_pending}` (same names as the mode block)`, units: [{name,
  kind, state, positions, floating, result: profit|loss|flat, loss_today, loss_limit, breach (reason|null),
  high_priority, stopped_over_limit, kill_cleanup_pending}], other_positions: {positions, floating},
  closed_while_down: {items: [{ticket, symbol, volume, price, reason (as the EA reports: sl, tp, stopout, manual,
  command, unknown), result, unit|null}], per_unit: {<unit>|manual: result}, total}, commands_not_executed: [{cmd_id,
  type, source, unit, status: expired|unknown, age_s, executed_late: false}], reconciled: [text],
  units_stopped_by_restart: [name], quiet, high_priority, text}`. Profit and loss are both listed, running and stopped
  units alike.
- `text` lines are "Türkçe / English" pairs: in English render them with the preview split (`MT5_PREVIEW_RULES` in
  `i18n-en.js` + the generic split of `actions.js`).
- `GET /ui/api/units`: each unit carries `breach` (the limit reason or `null`, evaluated read-only) and
  `stopped_over_limit` (a stopped / failed / never-started unit whose open positions exceed a limit). Such positions are
  never closed automatically: close them (panel/Telegram) or restart the unit. Running units keep the kill-switch.
- The overview card for the report (§1) reads `restart_report.high_priority`, `.at`, `.quiet`,
  `.mode.value` / `.mode.restored`, `.units[]` (name, state, positions, floating, result, breach, high_priority,
  stopped_over_limit, kill_cleanup_pending), `.closed_while_down.total` / `.per_unit` / `.items[]` and
  `.commands_not_executed[]` (type, unit, age_s, status).

## 3. Setup

### a) Komuta, default manifest (`komuta.yaml`)

The bridge port stays inside the container (`HTTP_HOST=127.0.0.1`) and the remote screen (noVNC, 3000) is the published
port. The UI runs **privately**: the bridge port is reachable only from inside, so the UI stays closed to the outside.
This is the right mode for the first setup (logging in to MT5 over VNC).

### b) Komuta, UI open (`examples/komuta-arayuz.yaml`)

1. First install with the default manifest and log in to the MT5 account from the remote screen (the session stays on the `/config` disk).
2. Apply `examples/komuta-arayuz.yaml` as a revision with the same Stack name. Differences: the bridge/UI port 8081 is
   primary, `HTTP_HOST=0.0.0.0`, `access.signIn: true`, `UI_AUTH=auto`, `UI_ALLOWED_HOSTS=<service-host>`,
   `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true`, `VNC_PROXY_ENABLED=true`; noVNC's own port is not published, the remote
   screen is reached through the panel at `/ui/vnc/` instead (see [Remote screen through the panel](#remote-screen-through-the-panel-uivnc)).
3. Set these in the Komuta console or Komuta MCP (console settings, outside the manifest):
   - turn **forward the visitor identity to the app** on (`x-komuta-identity`, an ES256 JWT);
   - the machine paths are **exempt** from sign-in: `/health`, `/bridge/`, `/mcp`, `/hook/` (their own token/HMAC protections continue);
   - if you wish, only certain emails: `UI_ALLOWED_EMAILS`.
4. Put the service's public host in `UI_ALLOWED_HOSTS` (e.g. `mt5-trader-xxxx.komuta.app`). The host is assigned at the
   first deploy: if the console asks for `servis-host` while you install the manifest, leave it empty and fill
   `UI_ALLOWED_HOSTS` in the service settings after the first deploy.
5. Open `https://<service-host>/ui/`. If identity forwarding is off, the "Erişim yok" (no access) page appears (403): the safe
   default, the UI opens only with an identity.

Verification: `python ../stack-spec/tools/validate_stack.py examples/komuta-arayuz.yaml --allow-placeholders --strict`.

### Remote screen through the panel (`/ui/vnc/`)

With `VNC_PROXY_ENABLED=true` (set in `examples/komuta-arayuz.yaml`; off by default in code and in `komuta.yaml`, whose
layout publishes noVNC itself) the panel serves the noVNC page and relays its WebSocket under `/ui/vnc/`, so logging in
to the trade account (MT5: File → Login to Trade Account) works with only the panel port published.

- **Open:** the "VNC aç" button calls `POST /ui/api/vnc/ticket` and opens the returned `url` in a new tab
  (`/ui/vnc/vnc.html?autoconnect=1&resize=scale&reconnect=0&path=websockify%3Fticket%3D…`). noVNC then
  asks for the VNC password (`PASSWORD` secret) as before. Opening `/ui/vnc/` directly shows a short help page:
  without a ticket there is no connection.
- **Upstream:** always `127.0.0.1:<VNC_UPSTREAM_PORT>` (default 3000, websockify inside the container). Nothing in the
  request chooses the host or port.
- **Account linking page API:** `GET /ui/api/connection` (read-only) returns the mode block `{value (effective),
  boot_value, override, override_expires_at, title, meaning, can_change_in_panel: true, live_requires, how_to_change:
  [panel, Telegram, live preconditions, expiry, environment for the boot mode, positions untouched]}`, the masked
  account, the EA state, `vnc.available` (proxy on + upstream answers; probe cached ~5 s), whether
  auto-login variables are present (never the password) and a 4-step checklist (`vnc`, `login`, `algo`, `ea`).
- **Auto-login instead:** `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` (all three) are written to MT5's start file by
  `deploy/mt5/start-mt5.sh`; see [SETUP](SETUP.md#2-logging-in-to-the-mt5-account-vnc).

### c) Self-hosted / docker compose (`UI_AUTH=password`)

Without `UI_AUTH` the code default is `auto` (see e) below); `.env.example` and the default manifests now use `UI_AUTH=auto` too (identity when forwarded, otherwise the panel password). For a password-only panel set:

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

### e) First-run setup wizard

Like km-ai (ai-bot), the panel opens a setup wizard on first sign-in instead of asking you to edit environment variables.
The back end is `src/mt5_trader/setup_api.py` (routes) + `src/mt5_trader/runtime_config.py` (schema, stores, live apply).
MT5 + the remote screen are the product; the Telegram bot, the panel and the bridge are optional, so every wizard field
is optional.

**Sign-in first (the panel password).** `mount_admin_ui` uses `default_auth="auto"`: a Komuta identity forwarded by the edge
(`x-komuta-identity`) signs you in; without one the panel password is required. On the first start with no password the
kit writes a one-time setup code to the log (`Kurulum kodu / setup code`), `/ui/setup` asks for it and a new password;
**Forgot my password** (`/ui/reset`) writes a fresh 15-minute code to the log. `UI_AUTH` still wins (`komuta` = identity only,
`password` = password only); `UI_PASSWORD` skips the setup code. "The password is optional" means only this: when the
Komuta identity is forwarded no password is asked. Protection itself can **never** be switched off in mt5-trader
(`allow_protection_off=False`, `UI_FORCE_PROTECTION` semantics unchanged) and there is no other bypass.
Note: `komuta.yaml`, `examples/komuta-arayuz.yaml` and `.env.example` set `UI_AUTH=auto` explicitly; `examples/komuta-kopru-acik.yaml` keeps `UI_AUTH=komuta` on purpose (its bridge port is public without edge sign-in, so the panel must stay closed without an identity).

**Precedence:** value saved in the panel > environment variable > built-in default. On start-up nothing from the
environment is copied into the panel stores; an env value is only reported as `source: "env"`, `filled: true` with a
masked preview. Saving in the panel overrides it; `DELETE` drops the panel value and the env value applies again.

**Endpoints** (under `/ui/api`, sign-in + CSRF like every panel route):

| Method + path | Body | Result |
|---|---|---|
| `GET /wizard` | — | `{ok, done, completed_at, step_hint, language, can_edit, auth, fields, bot, notes, never_editable}` |
| `PUT /wizard/{name}` | `{"value": ...}` | `{ok, field, applied: {live, restart_required, reason, notes}, restart_required}`; 404 `not_found` for a name not in the schema, 422 `invalid_value` |
| `DELETE /wizard/{name}` | — | same shape; the field falls back to env, then default |
| `POST /wizard/test-bot` | `{"token"?: "..."}` (default: the token in use) | `{ok, username, saved}`; 422 `missing` / `invalid_value` / `telegram_rejected`, 424 `telegram_unreachable` / `telegram_error` |
| `POST /wizard/complete` | — | marks the wizard done (persisted in `DATA_DIR/ui-setup.json`); returns the `GET` shape |
| `POST /wizard/reopen` | — | opens it again |

- Writes need an identified user (Komuta identity or panel password, same rule as `mode.set`): with `UI_AUTH=off` or an
  `unprotected` user every `PUT`/`DELETE`/`POST` answers 403 `unprotected`; `GET` then returns `can_edit: false` (top level and
  on every field) and the note `note.unprotected_read_only`.
- `auth`: `{mode, protection, password_set, password_source, setup_required, signed_in_with, protection_can_be_off}`.
- `bot`: `{configured, running, username, allowed_chats, live_apply}` (`username` only from a successful `test-bot` of the token in use).
- `step_hint`: `language` → `telegram` → `chat_ids` → `summary`, or `done`.
- Each field: `{name, can_edit, kind, group, label_key, label, help_key, help, filled, source, preview, restart_required, restart_reason, overridden, env_set}`
  plus `value` for non-secret plain values, `choices` for a choice, `count` for the chat id list. `kind` is `text`,
  `secret`, `list`, `choice` or `number`; `source` is `ui`, `env` or `default`.
- User-visible strings come as `{key, text}` with a Turkish default `text`; the keys are stable (`field.<NAME>`,
  `field.<NAME>.help`, `restart.mt5_start_script`, `restart.telegram_not_owned`, `applied.telegram_started`,
  `applied.telegram_restarted`, `applied.telegram_stopped`, `applied.allowlist_updated`, `applied.pref_updated`,
  `applied.saved`, `note.allowlist_empty`, `note.bot_optional`, `note.mt5_autologin_incomplete`, `note.never_editable`,
  `note.password_optional`). Source of truth: `runtime_config.TEXT`.

**Fields:**

| Name | Kind | Stored in | Preview | Applies |
|---|---|---|---|---|
| `UI_LANGUAGE` | choice `tr`/`en` | `ui-settings.db` | value | at once (display preference) |
| `TELEGRAM_BOT_TOKEN` | secret, write-only | `ui-secrets.json` | `…last4` | live (standalone service) |
| `ALLOWED_CHAT_IDS` | list of integers (negative = group; no 0) | `ui-secrets.json` | `…last4` per id + count | live (standalone service) |
| `MT5_LOGIN` | text (digits) | `ui-secrets.json` | `…last3` | restart |
| `MT5_SERVER` | text | `ui-settings.db` | value | restart |
| `MT5_PASSWORD` | secret, write-only | `ui-secrets.json` | `…` only (no characters) | restart |
| `MT5_AUTO_LOGIN` (group `mt5_accounts`) | switch (true/false) | `ui-settings.db` | the value | next MT5 start (`restart.mt5_profile`) |
| `MT5_DEMO_LOGIN`, `MT5_LIVE_LOGIN` (group `mt5_accounts`) | text (digits) | `ui-secrets.json` | `…last3` | next MT5 start (`restart.mt5_profile`) |
| `MT5_DEMO_SERVER`, `MT5_LIVE_SERVER` | text | `ui-settings.db` | value | next MT5 start |
| `MT5_DEMO_PASSWORD`, `MT5_LIVE_PASSWORD` | secret, write-only | `ui-secrets.json` | `…` only (no characters) | next MT5 start |
| `DEFAULT_SYMBOL`, `DEFAULT_LOT` (≤ `MAX_LOT`), `SYMBOL_ALIASES` | text / number | `ui-settings.db` (the existing prefs) | value | at once |

`ui-secrets.json` (mode 600) also keeps the chat ids and the login out of the `ui-settings.db` audit table that the settings
page lists. A secret is never in a response, a log line or an error message; the getMe test sends the token to
`api.telegram.org` only and never echoes it.

**Live apply and `restart_required`.**

- Telegram (standalone service): `main.py` owns the bot through `TelegramControl`. A new token stops the old bot first
  (its handler tasks and every pending confirmation are cancelled, so an old button can never run a tool), then starts a
  new one; an allow-list change is applied to the running bot as a whole set. With an empty allow-list the bot answers only
  `/id` and `/start`, so money-moving commands stay unreachable exactly as before.
- `restart_required: true` with `restart.telegram_not_owned` when the bot is not the panel's: the combined service
  (`AI_BOT_ENABLED=true`, ai-bot attached its chat handler), a bot supplied by a caller of `setup(stack, bot)`, or a bot
  replaced by a plugin. In the combined service ai-bot also reads `ALLOWED_CHAT_IDS` from the environment only, so set the
  Telegram values there.
- `MT5_LOGIN`/`MT5_PASSWORD`/`MT5_SERVER`: always `restart.mt5_start_script`. `deploy/mt5/start-mt5.sh` runs
  `python -m mt5_trader.runtime_config mt5-ini <startup.ini>` when MetaTrader starts; it writes the three values
  (panel > env, all three required) into the temporary start file (mode 600, removed after 60 s) and prints only the masked
  login. If the helper fails, the script falls back to the environment variables as before (not when a
  `MT5_DEMO_LOGIN`/`MT5_LIVE_LOGIN` env value exists). With account profiles the helper picks the profile (§2b-1).
- Profile fields: `restart.mt5_profile` (read at the next MT5 start: a mode switch that changes the account, or a
  service restart); notes `note.mt5_profiles`, `note.mt5_profile_incomplete`.

**Never editable from the panel** as a stored setting (not in the schema, `PUT`/`DELETE` answer 404; the mode switch of §2b lives in its own HMAC-signed `mode-state.json`): `MODE`, `LIVE_ACK`, `CONFIRM_TRADES`,
`MAX_LOT`, `MAX_RISK_PERCENT`, `MAX_DEVIATION_POINTS`, `CMD_TTL_S`, the `BOT_*` ceilings, `EA_TOKEN`, `EA_HOST`/`EA_PORT`/`EA_MAGIC`,
`BRIDGE_TOKEN`, `HOOK_SECRET`, `PASSWORD` (VNC), `HTTP_HOST`/`HTTP_PORT`, `DATA_DIR`, `VNC_*`, `AI_BOT_ENABLED` and every
`UI_*` auth/session variable (`UI_LANGUAGE` is the one display preference). The list is `runtime_config.NEVER_EDITABLE`
(asserted at import and in `tests/test_setup_api.py`).

## 4. Security model

| Topic | Protection |
|---|---|
| Public files | `/ui/brand/logo.svg` and `/ui/brand/logo.png` (the app logo, favicon and iOS home-screen icon requests carry no cookie) are the only panel files served without sign-in; `mount_brand` serves exactly those two names (tested). The kit's `/ui/_kit/` is public as before. |
| Place | `/ui` is attached only to the bridge app; the EA listener (127.0.0.1:8080, `/ea/sync`) has no `/ui` and the bridge has no `/ea` (tested). |
| Identity, `komuta` (default) | Only the `x-komuta-identity` JWT: ES256, a `kid` in the published key set, `iss=komuta-access`, `aud` = `UI_ALLOWED_HOSTS` (otherwise the request host), `exp`/`nbf`/`sid`/`sub`. The `x-komuta-user-id`/`-email` headers are ignored. With no identity, 403 + a redirect page. The `cryptography` package is required (it is in the dependencies). |
| Identity, `auto` (code default) | A valid forwarded `x-komuta-identity` signs in as above; without one (or with an invalid one) the `password` rules below apply. |
| Identity, `password` | The first-time setup code (in the log, single-use) + a scrypt password, or `UI_PASSWORD` (≥ 8); a signed HttpOnly + SameSite=Strict cookie (Secure on HTTPS), 5 failures per IP in 5 min → 429, sessions drop when the password changes. Protection cannot be switched off (`allow_protection_off=False`, tested). |
| Bridge gate | `bridge_panel=True` (owner's decision, 2026-12-01): **Account and connection → AI agent (MCP)** switches MCP on/off, creates / rotates / revokes the bridge + MCP token (shown once, digest stored) and offers the quick-connect prompt (`/ui/api/bridge`, sign-in + CSRF, tested). A panel token keeps every MCP money tool two-step and cannot switch the mode ([BRIDGES.md](BRIDGES.md)). The CLI (`stack_kit gate`) still works. |
| Misconfiguration | An unknown `UI_AUTH`, a missing password, `off` without `UI_ALLOW_INSECURE` → the UI is closed (403). |
| CSRF | All write endpoints (`POST/PUT/DELETE /ui/api/...`) require `X-CSRF-Token` = the `skui_csrf` cookie and a same-host `Origin`/`Referer` (tested). |
| Core safeguards | Every action calls the registered tool itself through its preview → confirm path: the mode, demo account, LIVE_ACK, EA offline, limits, `BOT_*` ceilings, risk rules and kill-switch checks cannot be bypassed. Only the fixed registry is reachable (no generic tool call, unknown params refused); the panel confirm id is single use, 60 s, bound to user + action + params; live mode also needs the typed phrase (tested). |
| Mode switch | Only `mode.set` (no stack tool; bridge/MCP/plugins cannot reach it), protected panel only, two steps bound to user + params, phrase `LIVE I-ACCEPT-THE-RISK` for live, EA connected + account kind known + 10 min cooldown + 3 per hour for live, saved in the HMAC-signed `mode-state.json` and restored after a restart (live only for the same account fingerprint and a protected panel; tampered/expired files ignored with an alert), optional live timer `MODE_OVERRIDE_TTL_HOURS` (default 0), earlier confirmations invalidated, running bots/strategies stopped without closing positions or the kill-switch, real-account warning, WARNING audit line (tested, `tests/test_mode_switch.py`). |
| Account profiles | Separate demo/live accounts (§2b-1): passwords write-only in `ui-secrets.json` (600); a switch that changes the account only through the same two human flows, units stopped first, restart only through `mt5_control.py`, live applied only when the live profile's account fingerprint reports (protection ON re-checked), timeout cancel, open-position acknowledgement for non-demo accounts (tested, `tests/test_account_profiles.py`). |
| Secret leakage | The API and pages contain no secret values (tested: all GET endpoints + pages are scanned). Error texts and the log are masked with `redact`. The account number is only the last 3 digits. |
| Headers | A strict CSP (no inline script/style, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `nosniff`, `/ui/api` `no-store`. Only `/ui/vnc/` gets its own CSP: the same rules plus `connect-src ws://<host> wss://<host>` (the request host, validated), `img-src data: blob:`, `frame-ancestors 'self'`; still no `unsafe-eval`/`unsafe-inline`; with `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` (tested: other pages keep the strict CSP). noVNC's `vnc.html` has an inline module script; the proxy cuts it out into `vnc-inline-N.js` (same origin) so the CSP never needs `unsafe-inline`. |
| Remote screen `/ui/vnc/` | Off unless `VNC_PROXY_ENABLED=true` (then 404 everywhere). Static files: the same panel sign-in as `/ui`, an allow-list of file types inside the noVNC tree, `..`/encoded separators/directory listings refused, no request header forwarded (no cookie, no identity), only `Content-Type`/`Last-Modified` come back, size cap and timeout. WebSocket: a ticket from `POST /ui/api/vnc/ticket` (sign-in + CSRF): HMAC-signed with a random per-process key, valid 30 s, single use (a refused attempt also burns it), bound to the user and to the panel host; the handshake also needs an `Origin` of that host, else close 1008. At most 2 sessions, 4 MiB message cap, 15 min idle timeout. Upstream fixed to `127.0.0.1` (no SSRF). Logs: open/close with user id and duration; `ticket=` is masked in uvicorn's lines. The VNC password is still asked by noVNC. |
| Audit | Setting changes are in the `ui-settings.db` audit table; every action preview, confirm and refusal writes a `UI action <stage> user=… action=… params=… -> <outcome>` log line (logger `mt5_trader.ui.actions`; confirms and refusals at WARNING so they also appear on the Log page; no secrets, no confirm ids). |
| Rate limit | 30 action calls per minute and 5 open confirmations per user (429). |

## 5. Trade-offs

- **Exposing it = opening the bridge.** The UI is on the bridge port; publishing the UI also publishes `/bridge`, `/mcp`, `/hook`.
  These are protected by token/HMAC and `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` closes the confirmation shortcut over MCP/HTTP;
  still, the attack surface grows.
- **The remote screen moves behind the panel.** Komuta publishes a single primary port; the UI manifest relays noVNC at `/ui/vnc/` in place
  of its own port (`VNC_PROXY_ENABLED=true`). The remote screen is a full desktop of the container: anyone who passes Komuta
  sign-in, the panel and the VNC password can use MT5 directly, so keep `UI_ALLOWED_EMAILS` tight.
- **Komuta sign-in covers machines too.** `access.signIn` applies to the whole service; give the exemption for `/health`, `/bridge/`,
  `/mcp`, `/hook/` from the console/MCP so ai-bot, n8n and MCP clients reach the bridge.
- **If `UI_ALLOWED_HOSTS` is empty** `aud` is checked against the request host; since the host header can be
  changed by the client, fill it in to guard against carrying over an identity issued to another Komuta service.
  The hint banner is advisory. Clear it for good by setting `UI_ALLOWED_HOSTS` to the public host(s),
  comma-separated (a plain runtime env change); **Tekrar gösterme** only hides it in that browser
  (`localStorage` key `mt5ui.hide.config-banner`).
- **The panel can move money.** Since the owner's decision that everything the bot can do must also be doable in the panel,
  someone who takes over a signed-in panel session can open orders and start bots (within `MAX_LOT`, the risk rules, the
  `BOT_*` ceilings and the kill-switch, with the second step and, in live mode, the typed phrase). The mode can be
  switched (`mode.set` with the phrase and the preconditions; the choice is saved and restored after a restart, live
  only for the same account); `CONFIRM_TRADES` and the limits still cannot be changed from the panel. Keep sign-in tight (`UI_ALLOWED_EMAILS`) and
  prefer `demo` until you trust the setup.
- **Single replica.** Confirmation ids and session revocations are in memory.

## 6. Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `UI_ENABLED` | `true` | `false` → `/ui` is not attached at all |
| `UI_AUTH` | `auto` in code (`komuta.yaml`, `examples/komuta-arayuz.yaml` and `.env.example` also set `auto`; only `examples/komuta-kopru-acik.yaml` sets `komuta`) | `auto` (Komuta identity if forwarded, else panel password), `komuta`, `password`, `off` (only with `UI_ALLOW_INSECURE=1`; not recommended) |
| `UI_ALLOWED_HOSTS` | — | hosts accepted for the identity token's `aud` (fill it in when the UI is published) |
| `UI_ALLOWED_EMAILS` | — | allowed emails (if empty, everyone Komuta lets in) |
| `UI_PASSWORD` | — | password mode (≥ 8 characters); if empty, first-time setup |
| `UI_SETUP_CODE` | random (in the log) | the first-time setup code |
| `UI_FORCE_PROTECTION` | `1` in the manifests | forbids switching protection off; mt5-trader already forbids it in code |
| `UI_SESSION_SECRET` | random | the session signing key (for persistent sessions) |
| `MODE_OVERRIDE_TTL_HOURS` | `0` | a saved switch to live (§2b) reverts to the boot mode after this many hours; `0` = never (0 … 720) |
| `ACCOUNT_SWITCH_TIMEOUT_MIN` | `10` | an account-changing switch (§2b-1) is cancelled (live) or reported failed (demo) when the target account has not synced within this many minutes (1 … 120); environment only |
| `BOT_REQUIRE_SL` | `true` | strategy orders (`ctx.buy` / `ctx.sell`) must carry a stop loss (`sl_required`); environment only |
| `BRIDGE_REQUIRE_SL` | `true` | bridge / MCP / plugin orders (`mt5.buy` / `mt5.sell`) must carry a stop loss; panel and Telegram orders never need one; environment only |
| `LIMIT_BREACH_REMINDER_MIN` | `60` | reminder interval for a stopped unit whose positions exceed a limit (§2c); `0` = no reminder (0 … 10080) |
| `UI_SESSION_TTL` | `43200` | session lifetime (s) |
| `UI_COOKIE_SECURE` | `auto` | `auto`, `true`, `false` |
| `DATA_DIR` | `data` (`/config/mt5-trader` in the image) | `ui-settings.db`, `ui-secrets.json`, `ui-setup.json` (wizard state) |
| `VNC_PROXY_ENABLED` | `false` (`true` in `examples/komuta-arayuz.yaml`) | remote screen under `/ui/vnc/` |
| `VNC_UPSTREAM_PORT` | `3000` | websockify port inside the container (host is always `127.0.0.1`) |
| `VNC_MAX_SESSIONS` | `2` | concurrent remote-screen sessions (1-2) |
| `VNC_IDLE_TIMEOUT_S` | `900` | an idle remote-screen session is closed (≥ 30) |

## 7. Developer notes

- Code: `src/mt5_trader/ui_api.py` (endpoints, `mount_admin_ui`), pages in `src/mt5_trader/ui/` (`app.js` shared
  helpers and the two-step action, one `.js` per page, `app.css` on top of the kit's tokens). Wiring:
  `main.build_app()` → `create_app` + `mount_admin_ui`.
- A new page: the `add-ui-page` skill. Do not write inline script/style (CSP); add text with `KUI.el`/`textContent`.
- A new panel action is a new `REGISTRY` entry in `actions_api.py` that maps to ONE registered `confirm=True` tool with a
  typed, bounded param schema (and the Telegram command it mirrors in `telegram=`); add it to the parity matrix above (both
  languages) and to `tests/test_actions_api.py`. Never add a generic tool endpoint or a one-step path. The write route list
  is asserted in `tests/test_ui.py::test_write_surface_is_known_and_money_only_through_the_registry`.
- Setup wizard: `setup_api.py` (routes) + `runtime_config.py` (`FIELDS`, `NEVER_EDITABLE`, `TelegramControl`); a new wizard
  field goes into `FIELDS` + `TEXT` and must never be a money/security lock.
- Tests: `.venv/bin/python -m pytest -q tests/test_ui.py tests/test_setup_api.py tests/test_actions_api.py`.

## 8. Verification status

Verified (on this machine): pytest (`tests/test_ui.py`: 401/403 without identity, CSRF rejection, secret scan, data schema,
core safeguards, the absence of forbidden endpoints, locks); a real server was run with `MODE=dry` and `MODE=demo` + `UI_AUTH=password`,
live data was streamed with the EA simulator and all pages were browsed in the browser at 1440 px and 375 px, in light and dark
theme; the close, cancel, bot-stop and settings-save flows were tried from the browser; with the default
`UI_AUTH=komuta` the "Erişim yok" page was seen for a request without identity.

Remote screen (`/ui/vnc/`, `tests/test_vnc_proxy.py`): verified against a local fake upstream only (a small file tree +
a WebSocket echo server standing in for websockify) and once under a real uvicorn on 127.0.0.1 (static file, ticket,
echo, ticket reuse refused, `ticket=***` in the log). Still to verify on a live setup: the real noVNC page under `/ui/vnc/` with the scoped
CSP, a real x11vnc/websockify session, WebSocket passing through Komuta's edge with sign-in on.

Action registry (`tests/test_actions_api.py`): every action in `demo` and `dry` against the EA simulator (preview does not
execute, confirm runs exactly once and the EA applies the command once, second confirm refused), the user/action/params/TTL
binding, the live phrase, locked live mode, EA offline, real account in demo, kill-switch, bounds, rate limit and the
audit lines. Browser (Chromium, `MODE=dry` → `demo` → `live` through `mode.set` against the EA simulator): the order ticket
(preview → confirm, the simulator opened the position), SL change, close, strategy start/stop, the live phrase
(`XAUUSD BUY 0.01`, `BASLAT`, `LIVE I-ACCEPT-THE-RISK`), the countdown expiry, `phrase_mismatch` and 504 `outcome_unknown`
(the last two with faked responses), the wizard with an environment-provided token, TR/EN at 320/375/768/1440 px.
Still to verify on a live setup: a real MT5/EA, `bot.start` with a real bot (the trial ran without a loaded bot), Firefox/Safari.

Still to verify on Komuta: sign-in with a real Komuta identity token (this needs the panel published on Komuta), Komuta path rules and the identity
forwarding setting, actions with a real MT5/EA, the EA build status lines inside the image (`ea_build_status`).
