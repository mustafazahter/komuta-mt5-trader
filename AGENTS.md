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
| `src/mt5_trader/ui_api.py`, `src/mt5_trader/ui/` | admin UI `/ui` (read-mostly; `docs/ADMIN-UI.md`) |
| `stack_kit/`, `stack_ui/` | vendored bridge library and panel package — do not edit |
| `README.md`, `docs/` | English documentation; Turkish translations in `README.tr.md` and `docs/tr/` |

## Skills (`.claude/skills/`)

Shared: `add-tool`, `add-hook`, `add-bridge`, `emit-event`, `add-mcp-client`, `deploy-to-komuta`, `validate-stack`.
mt5-trader: `add-mt5-command`, `add-order-type`, `add-risk-rule`, `ea-protocol-change`, `add-ea-bot`, `add-python-strategy`, `add-ui-page`.

## Never

- Never commit secrets/chat ids/account details.
- Never loosen the `confirm=True` flow, the Telegram confirm button or the MODE guard (demo/dry/live + LIVE_ACK).
- Never expose `/ea/sync` externally (the EA listener is 127.0.0.1 only).
- Never disable the algo safeguards/kill-switch or skip the bot/strategy start confirmation.
- Never add to the UI: opening orders, starting bots, changing the mode or turning off `CONFIRM_TRADES`; never show a secret back (only `…last4`).
- Never edit inside `stack_kit/`; never git commit/push.
