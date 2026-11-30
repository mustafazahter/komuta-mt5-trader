# AGENTS.md — mt5-trader

This repo is a Komuta stack: MetaTrader 5 + a Telegram command bot (no AI). See `CLAUDE.md` for the detailed map and
rules; this summary is for every coding agent.

## Quick start

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q
```

## Layout

| Path | Contents |
|---|---|
| `src/mt5_trader/` | core: `setup(stack, bot=None)`, tools, Telegram commands, EA sync, SQLite |
| `mt5/KomutaBridgeEA.mq5` | the MT5 EA (compiled in the container with MetaEditor; cannot be compiled here) |
| `deploy/mt5/`, `Dockerfile` | Wine + MT5 image (working fixes taken from tradegram) |
| `deploy/combined/` | mt5-trader + ai-bot single image |
| `plugins/` | developer tools/commands (loaded at startup) |
| `experts/<name>/`, `strategies/` | algo layer: EA bots (`bot.yaml`) and Python strategies (`docs/BOTS.md`) |
| `tests/ea_sim.py` | simulator that imitates the EA (tests and manual trials) |
| `komuta.yaml`, `examples/` | Komuta manifests |
| `src/mt5_trader/ui_api.py`, `src/mt5_trader/ui/` | admin UI `/ui` (optional layer; `docs/ADMIN-UI.md`) |
| `src/mt5_trader/actions_api.py` | panel action registry: Telegram parity through a fixed allow-list + two-step confirm |
| `src/mt5_trader/mode_control.py` | mode switch (panel `mode.set` + Telegram `/mod <mode>` only; persisted with HMAC + account fingerprint, guarded restore, live preconditions, demo/live account profiles) |
| `src/mt5_trader/mt5_control.py` | the one MT5 terminal restart helper (`supervisorctl restart mt5`; refused outside the image) |
| `stack_kit/`, `stack_ui/` | vendored bridge library and panel package — do not edit |
| `README.md`, `docs/` | English documentation; Turkish translations in `README.tr.md` and `docs/tr/` |

## Skills (`.claude/skills/`)

Shared: `add-tool`, `add-hook`, `add-bridge`, `emit-event`, `add-mcp-client`, `deploy-to-komuta`, `validate-stack`.
mt5-trader: `add-mt5-command`, `add-order-type`, `add-risk-rule`, `ea-protocol-change`, `add-ea-bot`, `add-python-strategy`, `add-ui-page`, `add-channel`.

## Docs rule

- Any change to a safety rule, default, env var or guard must update `docs/SAFETY.md` and `docs/tr/SAFETY.md` in the same change (and the rules table); `tests/test_docs_safety.py` checks their structure, env var names and links.
- Manifest placeholders (the Komuta console asks for open values before creating a plan): never put `<...>` in a comment at the end of a value line (use `{name}` or plain words; full comment lines are fine); a placeholder is `<name>` with a letter first and only ASCII letters/digits/space/`_`/`.`/`-` (max 63), never Turkish letters or `/` (the console does not ask for it); the only intended open values are `target.project`, `target.connections.git`/`registry`, the `source.repository` placeholder and deliberate free text.

## Never

- Never commit secrets/chat ids/account details.
- Never loosen the `confirm=True` flow, the Telegram confirm button or the MODE guard (demo/dry/live + LIVE_ACK).
- The mode may be switched at runtime ONLY by the panel action `mode.set` (protected panel) and Telegram `/mod dry|demo|live`, each in two steps; live needs the phrase `LIVE I-ACCEPT-THE-RISK` + preconditions (EA connected, account kind known, panel protection ON, 10 min cooldown, max 3/hour). The choice is persisted in `DATA_DIR/mode-state.json` (600, atomic, HMAC with `mode-state.key`, salted account fingerprint, never the raw login or a secret; a write failure refuses the switch; switching back to env `MODE` deletes it) and restored at boot: bad/tampered/old-version/expired files are ignored with a WARNING + alert; a saved live is restored only at the first EA sync for the same account fingerprint and a protected panel, else boot mode + file deleted + alert; env `LIVE_ACK` is never copied. `MODE_OVERRIDE_TTL_HOURS` default 0 (no expiry). Never from the bridge, MCP, a tool, a plugin, a webhook or another channel; positions are never auto-closed; a mode change (incl. TTL revert and a refused live restore) stops running units without closing positions or tripping the kill-switch; after a restart a unit resumes only if its `mode_at_start` equals the restored/boot mode; pending orders are never auto-cancelled (the preview warns). `CONFIRM_TRADES`, limits/`BOT_*` ceilings, tokens and `UI_*` stay environment-only. Live stays bound to its account on every sync (mismatch: runtime live stopped, env-live boot `locked` with `live_account_mismatch`); no second switch while an account switch is pending (`account_switch_pending`; the current mode cancels it); a saved choice made under another env `MODE` is ignored (core and `mt5-ini` share the check); the `mt5-ini` helper exits 5 and never uses the legacy account when a profile exists but nothing is safe. An expired account switch never applies live (timeout checked first); env live with an incomplete live profile but another profile value is locked (`live_profile_missing`); live is granted to the EA only when the account check completed in the same sync; a legacy single-account env-live setup has NO account binding.
- Account profiles (`MT5_DEMO_*` / `MT5_LIVE_*`, optional; none configured = single account, nothing changes): `demo` → demo account, `live` → live account, `dry` keeps the account. The account switches ONLY inside the two human mode-switch flows (never bridge/MCP/tools/plugins/webhooks): units stopped first, selection persisted with the target fingerprint + `account_switch` (HMAC), MT5 restarted only via `mt5_control.py`. Live applies only when the live profile's account reports (protection ON re-checked), else cancelled after `ACCOUNT_SWITCH_TIMEOUT_MIN` (default 10) and reverted. Leaving a non-demo account with open positions/orders needs the explicit acknowledgement (panel `ack_open_positions`, Telegram `ACIK`); positions are never auto-closed. The pending switch survives restarts.
- Automation must pass a stop loss: Python strategies (`BOT_REQUIRE_SL`, default true) and bridge/MCP/plugin callers of `mt5.buy`/`mt5.sell` (`BRIDGE_REQUIRE_SL`, default true) are refused with `sl_required` without one, may not remove it and must keep it within `SL_MAX_DISTANCE_PERCENT` (default 20) of the price (`sl_invalid`); nan/inf are refused for every caller; human orders (panel registry, Telegram commands) never need one. The distinction lives only in `origin.py` (`human_channel`); EA bots cannot be enforced.
- Crash recovery (`recovery.py`) is read-only: one restart report per boot at the first EA sync (`restart_report` in overview/connection), reconcile of unknown commands (never re-sent), no late delivery (expired commands are never sent, also after a restart), stopped units over a limit only alert (every `LIMIT_BREACH_REMINDER_MIN` min, default 60) and are never auto-closed; only the kill-switch of running units closes positions.
- Never expose `/ea/sync` externally (the EA listener is 127.0.0.1 only).
- Never disable the algo safeguards/kill-switch or skip the bot/strategy start confirmation.
- The UI may do what the Telegram bot does (orders, SL/TP, close, cancel, breakeven, start/stop bots/strategies) ONLY through the fixed `REGISTRY` in `actions_api.py`, in two steps (single-use 60 s `confirm_id` bound to user + action + params; typed phrase in live mode), via the same `stack.call` preview → confirm path as Telegram.
- Never let the UI change the mode other than through `mode.set`, set `MODE`/`LIVE_ACK` in the environment, change `CONFIRM_TRADES`, raise limits or `BOT_*` ceilings, bypass the kill-switch, set tokens or `UI_*`; never add a generic tool-call endpoint, a one-step or GET execution path, or accept a `confirm_id` from another user/action/params; never show a secret back (only `…last4`).
- Never edit inside `stack_kit/`; never git commit/push.
- Auto-login switch (owner's decision): `MT5_AUTO_LOGIN` (default true; wizard + Account and connection page). Off = `mt5-ini` exits 6 and writes NO login line (the start script never uses the legacy/env account then), `mode_control.switch_plan` reports `auto_login_off` so a switch never changes or restarts the account (live is refused with `auto_login_off` unless the live account is already connected; demo only changes the mode), and a profile needs only number + server (live binding). Never let the switch weaken the live account guard or restart MT5 when it is off.
- MT5 chart layout is NOT saved when the platform stops the service (SIGTERM to every process): never promise that charts, indicators or profiles persist across a restart or deploy. Before you redeploy for a user, tell them to back up (File → Profiles → Save As…, Template → Save Template…; `docs/SETUP.md`). `deploy/mt5/chart-tidy.py` may move to `profiles/_tidy-backup/` only blank charts (no indicator, no object, no EA, one window): copies of the EA chart symbol, charts of a symbol the MT5 journal shows it could not open, and bare-named charts (`EURUSD`) on an account whose symbols carry a suffix (`XAUUSDm`); never a chart with an indicator, an object or the EA, and never delete.
- Broker-specific values (server-name prefixes, symbol names, MT5 installers) live only in `deploy/mt5/broker-symbols.json`; never hard-code a broker in scripts, the panel or docs as the only option. `BROKER_SERVERS` (`auto` | broker key | `0`) picks whose server list `start-mt5.sh` imports; an `installer` must be an https MetaQuotes CDN link (`download.mql5.com/cdn/web/...`) that answered HTTP 200, with a source; otherwise leave it empty. The old `EXNESS_SERVERS` keeps working while `BROKER_SERVERS` is empty.
- MT5 plain restart (owner's decision): panel action `terminal.restart` (header button), NO stack tool, never from the bridge, MCP, a tool, a plugin, a webhook or Telegram. `mode_control.restart_terminal` needs a protected panel, stops the units first (positions are NEVER closed, no kill-switch), uses the ONE restart helper (`mt5_control.TerminalControl`), allows one restart per `RESTART_COOLDOWN_S` (180 s; a live account switch is refused with `restart_in_progress` inside that window) and is refused while an account switch is pending. The confirm dialog must keep listing what a restart interrupts. Never add a tool, a Telegram command or a request field that restarts MT5. The only other restart is the in-container EA watchdog (`deploy/mt5/ea-once.sh`, `supervisorctl restart mt5` when the EA has been silent for ~3 min, at most once per 15 min, never before MT5 has been up 5 min): it does not go through the core on purpose (a silent EA often means the core cannot reach MT5), so it does not stop units and has no confirm; keep it documented as that single exception and never widen it.
