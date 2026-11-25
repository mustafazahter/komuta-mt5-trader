# CLAUDE.md — mt5-trader

A Komuta stack that is MetaTrader 5 + a Telegram command bot (no AI). One service image: Wine + MT5 +
KomutaBridgeEA + the Python core (`mt5_trader`). Bridge/MCP/webhook plumbing is the vendored `stack_kit`.
Design: `../docs/superpowers/specs/2026-11-19-komuta-stack-design.md` §8.

## Map

- `src/mt5_trader/` core
  - `__init__.py` `setup(stack, bot=None)` (public), `get_trader()` · `main.py` standalone service (two listeners)
  - `config.py` environment settings, MODE/LIVE_ACK, EA_HOST loopback enforcement
  - `core.py` `Trader`: EA state, command queue, `/ea/sync` handling, mode guards, order planning
  - `ea_app.py` loopback EA listener (`/ea/sync`, `/ea/status`, `/health`) · `db.py` SQLite
  - `tools.py` bridge/MCP tools (`mt5.*`) · `commands.py` Telegram commands · `parser.py` `/al` grammar
  - `sizing.py` lot/risk/limit-stop · `risk.py` risk rules · `kit_module.py` for the stack_kit CLI
  - `algo.py` algo layer: EA bots (`experts/`), Python strategies (`strategies/`), limits, kill-switch, watchdog · `algo_ui.py` tools + Telegram
  - `ui_api.py` admin UI endpoints (`/ui/api/*`, `mount_admin_ui`) · `ui/` pages (plain HTML/CSS/JS; `docs/ADMIN-UI.md`)
  - `mode_control.py` runtime mode switch (panel `mode.set` + Telegram `/mod <mode>` only): in-memory override, TTL, live preconditions, epoch-bound confirms
  - `actions_api.py` panel action registry (`/ui/api/actions*`): fixed allow-list `REGISTRY` → one `mt5.*` tool each (except the deliberately tool-less `mode.set`), two-step confirm bound to user + action + params, live phrase, rate limit, audit; parity matrix in `docs/ADMIN-UI.md` §2a
  - `setup_api.py` first-run wizard API (`/ui/api/wizard*`) · `runtime_config.py` wizard schema (panel > env > default, `NEVER_EDITABLE`), `TelegramControl` (live bot restart), `mt5-ini` helper for `start-mt5.sh`
  - `vnc_proxy.py` remote screen under `/ui/vnc/` (noVNC reverse proxy to fixed `127.0.0.1:VNC_UPSTREAM_PORT`, single-use WebSocket tickets; off unless `VNC_PROXY_ENABLED=true`)
- `mt5/KomutaBridgeEA.mq5` the EA (CANNOT be compiled on this machine)
- `deploy/mt5/` image scripts (tradegram's working solutions) · `deploy/combined/` mt5 + ai-bot single image
- `plugins/` developer area · `experts/<name>/` EA bots (`bot.yaml`) · `strategies/*.py` Python strategies
- `tests/` pytest + `ea_sim.py` (EA simulator; includes bot/strategy commands)
- `komuta.yaml` default manifest · `examples/` optional manifests · `docs/` documentation (English in `docs/`, Turkish in `docs/tr/`)
- `stack_kit/` VENDORED (do not edit; `scripts/sync-kit.sh`) · `stack_ui/` panel VENDORED (do not edit; `../stack-ui/scripts/sync-ui.sh`) · `.claude/skills/` skills

## Commands (all verified)

- Install: `uv venv --python 3.12 && uv pip install --python .venv/bin/python -e ".[dev]"`
- Test: `.venv/bin/python -m pytest -q`
- Core (without MT5): `MODE=dry .venv/bin/python -m mt5_trader.main` (bridge 127.0.0.1:8081, EA 127.0.0.1:8080)
- UI: `MODE=dry UI_AUTH=password EA_TOKEN=<8+> DATA_DIR=/tmp/mt5-ui .venv/bin/python -m mt5_trader.main` → `http://127.0.0.1:8081/ui/setup` (setup code in the log; or `UI_PASSWORD=<8+>`)
- EA simulator: `.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token <EA_TOKEN>`
- Tools: `.venv/bin/python -m stack_kit tools --module mt5_trader.kit_module`
- Manifest: `python ../stack-spec/tools/validate_stack.py komuta.yaml --allow-placeholders --strict`
- Update kit + panel: `scripts/sync-kit.sh` (`../stack-kit` and `../stack-ui`) · `.env`: `scripts/setup.sh`
- Bridge gate: `DATA_DIR=<data> .venv/bin/python -m stack_kit gate status|enable|disable ...`

## Rules

- Python 3.12+, identifiers in English, user-facing text in Turkish (+ English). Every change comes with tests.
- Docs language: English primary (`README.md`, `docs/`), Turkish translation in `README.tr.md` and `docs/tr/`. Agent files (`CLAUDE.md`, `AGENTS.md`, `SKILL.md`) are English only. When you change a doc, update both languages.
- If the EA protocol changes, update the core + the EA + `tests/ea_sim.py` + `docs/EA-PROTOCOL.md` together (skill: `ea-protocol-change`).
- Write only commands you have run and verified into READMEs, skills and docs.

## Never do

- Never commit secrets, tokens, chat ids, account numbers or passwords (`.env` is ignored, `.env.example` is empty).
- Never remove `confirm=True`; never add a path that skips the confirm button in Telegram; never add a single-step confirmation to MCP.
- Never loosen the MODE guard (DEMO-account requirement in demo, `LIVE_ACK=I-ACCEPT-THE-RISK` or a runtime live switch in live, nothing sent in dry).
- Mode (`dry`/`demo`/`live`) rule (owner's decision): the boot mode is the environment `MODE`/`LIVE_ACK`. At runtime the mode may be switched ONLY by the two human channels through their two-step flows: the panel action `mode.set` (`actions_api.py`; protected panel only) and Telegram `/mod dry|demo|live` (confirm button bound to the asking chat + user). Implementation: `mode_control.py`. The switch is in memory only, never persisted (a restart returns to the boot mode) and a live override expires after `MODE_OVERRIDE_TTL_HOURS` (default 12). A switch to live needs the typed phrase `LIVE I-ACCEPT-THE-RISK` plus every precondition (EA connected, account kind known and shown, panel protection ON, 10 min cooldown, max 3 per hour). Never make the mode switchable from the bridge, MCP, any tool, a plugin, a webhook or another channel; never persist it; never skip the phrase or a precondition; never auto-close positions on a switch. Every effective-mode change (either direction, and a live TTL revert) stops every running/starting unit (EA bots + strategies) without closing positions and without the kill-switch (`ModeControl.stop_units`, the single place); units are restarted with the normal confirmation. A restart is a mode change too: a persisted running/starting unit resumes only if its `mode_at_start` equals the boot mode (missing/different → stopped, bot chart detached, WARNING + alert). Never auto-cancel pending orders on a switch (the preview lists them per unit and warns). Panel protection ON is a system property (a mounted panel that is unprotected or `UI_AUTH=off` blocks live on Telegram too). `CONFIRM_TRADES`, `MAX_LOT`/`MAX_RISK_PERCENT`/`BOT_*` ceilings, tokens and `UI_*` stay environment-only.
- Never move `/ea/sync` to the bridge port or open `EA_HOST` beyond loopback.
- Never disable or loosen the algo safeguards (limits, the `BOT_*` ceilings, kill-switch, watchdog, magic separation); never skip the bot/strategy start confirmation; never let a strategy put commands to the EA other than through `trader.submit`.
- Never put a real/licensed EA file (`.ex5`) in the repo (`experts/ornek` is only a placeholder).
- Admin UI write surface (owner's decision: the MT5 + remote-screen image is the core; panel, bot and bridge are optional, and everything the bot can do must also be doable in the panel). The panel MAY open orders (market/limit/stop), modify SL/TP, close / partially close / close all, cancel pending orders, breakeven, start/stop EA bots and Python strategies, read a price and compute a lot from risk, ONLY through the fixed `REGISTRY` in `actions_api.py` (each entry = one registered `confirm=True` tool with a typed, bounded param schema; the only exception is `mode.set`, which has no tool on purpose and calls `mode_control.py`) and ONLY in two steps: preview → `POST /ui/api/actions/{id}/confirm` with a random, single-use, 60 s `confirm_id` bound to the signed-in user, the action id and the params hash; in live mode money actions also need the typed server phrase (`SYMBOL SIDE LOT` / the action word). Execution must go through the same `stack.call` preview → confirm path as Telegram (never `confirmed=True`, never re-implemented trading logic). The older per-route risk-reducing endpoints use the same engine (`two_step` → `ActionEngine.legacy`).
- Never let the admin UI: change the mode other than through `mode.set` (above), set `MODE`/`LIVE_ACK` in the environment, change `CONFIRM_TRADES`, raise `MAX_LOT`/`MAX_RISK_PERCENT`/`BOT_*` or any limit, bypass the kill-switch, set `EA_TOKEN`/`BRIDGE_TOKEN` or any `UI_*`; never add a generic tool-call endpoint or a request field that names a tool/function; never skip the second step, execute anything on GET, or accept a `confirm_id` issued to another user, another action or other params; never weaken the rate limit, the audit line or the live phrase. A new panel action = a new `REGISTRY` entry + the parity matrix (both languages) + `tests/test_actions_api.py`.
- Never show a secret back in the UI/API/error messages (only `…last4`); never bind `/ui` to the EA listener.
- Never edit inside `stack_kit/` or `stack_ui/` (do it in their own repos, then sync); never change `bridge_panel=False` and `allow_protection_off=False` in `mount_ui`.
- Never git commit/push (the user does it).
