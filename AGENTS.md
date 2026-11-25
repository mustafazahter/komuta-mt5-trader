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
| `src/mt5_trader/mode_control.py` | runtime mode switch (panel `mode.set` + Telegram `/mod <mode>` only; memory only, TTL, live preconditions) |
| `stack_kit/`, `stack_ui/` | vendored bridge library and panel package — do not edit |
| `README.md`, `docs/` | English documentation; Turkish translations in `README.tr.md` and `docs/tr/` |

## Skills (`.claude/skills/`)

Shared: `add-tool`, `add-hook`, `add-bridge`, `emit-event`, `add-mcp-client`, `deploy-to-komuta`, `validate-stack`.
mt5-trader: `add-mt5-command`, `add-order-type`, `add-risk-rule`, `ea-protocol-change`, `add-ea-bot`, `add-python-strategy`, `add-ui-page`, `add-channel`.

## Never

- Never commit secrets/chat ids/account details.
- Never loosen the `confirm=True` flow, the Telegram confirm button or the MODE guard (demo/dry/live + LIVE_ACK).
- The mode may be switched at runtime ONLY by the panel action `mode.set` (protected panel) and Telegram `/mod dry|demo|live`, each in two steps; in memory only, never persisted (restart = environment `MODE`), live override expires after `MODE_OVERRIDE_TTL_HOURS` (default 12); live needs the phrase `LIVE I-ACCEPT-THE-RISK` + preconditions (EA connected, account kind known, panel protection ON, 10 min cooldown, max 3/hour). Never from the bridge, MCP, a tool, a plugin or another channel; positions are never auto-closed; a mode change (incl. TTL revert) stops running units without closing positions or tripping the kill-switch; after a restart a unit resumes only if its `mode_at_start` equals the boot mode; pending orders are never auto-cancelled (the preview warns). `CONFIRM_TRADES`, limits/`BOT_*` ceilings, tokens and `UI_*` stay environment-only.
- Never expose `/ea/sync` externally (the EA listener is 127.0.0.1 only).
- Never disable the algo safeguards/kill-switch or skip the bot/strategy start confirmation.
- The UI may do what the Telegram bot does (orders, SL/TP, close, cancel, breakeven, start/stop bots/strategies) ONLY through the fixed `REGISTRY` in `actions_api.py`, in two steps (single-use 60 s `confirm_id` bound to user + action + params; typed phrase in live mode), via the same `stack.call` preview → confirm path as Telegram.
- Never let the UI change the mode other than through `mode.set`, set `MODE`/`LIVE_ACK` in the environment, change `CONFIRM_TRADES`, raise limits or `BOT_*` ceilings, bypass the kill-switch, set tokens or `UI_*`; never add a generic tool-call endpoint, a one-step or GET execution path, or accept a `confirm_id` from another user/action/params; never show a secret back (only `…last4`).
- Never edit inside `stack_kit/`; never git commit/push.
