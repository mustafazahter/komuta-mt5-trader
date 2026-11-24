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
- Never loosen the MODE guard (DEMO-account requirement in demo, `LIVE_ACK=I-ACCEPT-THE-RISK` in live, nothing sent in dry); never make the mode changeable through Telegram or a tool.
- Never move `/ea/sync` to the bridge port or open `EA_HOST` beyond loopback.
- Never disable or loosen the algo safeguards (limits, the `BOT_*` ceilings, kill-switch, watchdog, magic separation); never skip the bot/strategy start confirmation; never let a strategy put commands to the EA other than through `trader.submit`.
- Never put a real/licensed EA file (`.ex5`) in the repo (`experts/ornek` is only a placeholder).
- Never add to the admin UI: opening orders, starting bots/strategies, changing the mode (`MODE`/`LIVE_ACK`), turning off `CONFIRM_TRADES`, raising limits, or a generic tool-call endpoint; the UI may only offer risk-reducing `confirm=True` tools, in two steps (`two_step`).
- Never show a secret back in the UI/API/error messages (only `…last4`); never bind `/ui` to the EA listener.
- Never edit inside `stack_kit/` or `stack_ui/` (do it in their own repos, then sync); never change `bridge_panel=False` and `allow_protection_off=False` in `mount_ui`.
- Never git commit/push (the user does it).
