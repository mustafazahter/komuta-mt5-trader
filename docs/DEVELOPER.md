English · [Türkçe](tr/DEVELOPER.md)

# Developer guide

> Fork, add `plugins/*.py` (tools with `@tool`, Telegram commands with `@command`, risk rules with
> `register_rule`), test with the EA simulator, publish your fork on Komuta. Core API: `mt5_trader.setup(stack, bot)`,
> `mt5_trader.get_trader()`.

## Environment

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q
```

## Code map

| File | Responsibility |
|---|---|
| `src/mt5_trader/__init__.py` | `setup(stack, bot=None)`: tools, commands, the EA listener, (if there is a token) the Telegram bot; `get_trader()` |
| `src/mt5_trader/main.py` | the standalone service: the bridge `HTTP_HOST:HTTP_PORT` (8081) + the EA listener (8080, loopback) |
| `src/mt5_trader/core.py` | `Trader`: EA state, `plan_open`, `submit`, `guard_trading`, `handle_sync` |
| `src/mt5_trader/tools.py` · `commands.py` | the `mt5.*` tools · the Turkish Telegram commands |
| `src/mt5_trader/parser.py` · `sizing.py` · `risk.py` | grammar · lot/risk/limit-stop · risk rules |
| `src/mt5_trader/db.py` | SQLite: `commands`, `events`, `seen_events`, `settings` (`DATA_DIR/mt5-trader.db`) |
| `src/mt5_trader/ea_app.py` | `/ea/sync`, `/ea/status`, `/health` (loopback only) |
| `mt5/KomutaBridgeEA.mq5` | the EA (protocol: [EA-PROTOCOL.md](EA-PROTOCOL.md)) |
| `tests/ea_sim.py` | the EA simulator |

## Write a plugin

Every `*.py` in `plugins/` is loaded at start (files starting with `_` are skipped); if one fails the others run, and the error
is written to `/bridge/manifest` → `plugin_errors`. Examples: `plugins/ornek_arac.py` (`mt5x.spread`),
`plugins/ornek_komut.py` (`/spread`).

```python
import mt5_trader
from stack_kit import ToolError, tool

@tool("mt5x.open_lot", "Total lot of the open positions", scope="read")
def open_lot() -> dict:
    trader = mt5_trader.get_trader()
    return {"lot": round(sum(float(p["volume"]) for p in trader.positions), 2)}
```

If you write your own tool that opens/closes orders use `confirm=True, scope="trade"` and the core's path:

```python
@tool("mt5x.half_close", "Close half of a position", confirm=True, scope="trade")
async def half_close(ticket: int) -> dict:
    trader = mt5_trader.get_trader()
    pos = trader.require_position(ticket)
    trader.guard_trading()                      # MODE guards
    return await trader.submit("CLOSE_PARTIAL", {"ticket": ticket, "volume": round(float(pos["volume"]) / 2, 2)})
```

`trader.submit` puts the command in the queue (in dry mode only records it), waits for the EA's ack and returns the result.

Risk rule: [`add-risk-rule`](../.claude/skills/add-risk-rule/SKILL.md). Telegram command: [`add-mt5-command`](../.claude/skills/add-mt5-command/SKILL.md).

## Seeing the tools with the stack_kit CLI

```bash
.venv/bin/python -m stack_kit tools  --module mt5_trader.kit_module
.venv/bin/python -m stack_kit call mt5.status '{}' --module mt5_trader.kit_module
MODE=dry .venv/bin/python -m stack_kit call mt5.buy '{"volume":0.01}' --confirmed --module mt5_trader.kit_module
# -> only a preview + confirm_id (two steps are mandatory for money tools; the shortcut is off by default)
BRIDGE_ALLOW_ONESTEP_CONFIRM=1 MODE=dry .venv/bin/python -m stack_kit call mt5.buy '{"volume":0.01}' --confirmed --module mt5_trader.kit_module
# -> a local trial: runs in one step (dry: records, does not send). Do not set this in production.
```

(It does not open a server; since no EA is connected, in demo mode the trading tools return `ea_offline`, in dry mode they record.)

## Test

`tests/conftest.py` → `Env`: the core + the EA simulator are wired over ASGI (no sockets).

```python
from conftest import Env, run

def test_example():
    async def go():
        e = Env()                                  # MODE=demo, the simulator reports a DEMO account
        await e.sync()                             # the EA synced once
        r = await e.call("mt5.buy", {"volume": 0.01})   # preview + confirmation, the EA syncs in the background
        assert r["ok"] and len(e.sim.positions) == 1
    run(go())
```

Coverage: grammar, lot/risk, limit/stop, the confirmation flow, MODE guards (both sides), the protocol (ack/opened/closed/error,
a lost response → resend, single execution, event de-duplication, expiry), `/ea/sync` not being on the bridge port,
the manifest, MCP two-step, Telegram buttons, SQLite persistence, plugins, manifest validation.

## Know this before you promise anything about MT5 charts

The platform signals every process of the container at once when it stops the service, so MT5 cannot close and does not
save its chart layout (see the README "Known limits"). Do not build features on the saved layout, and do not tell users
that charts or profiles persist across a redeploy. When your change makes a redeploy necessary, tell the user to back up
first (**File → Profiles → Save As…**, **Template → Save Template…**; `docs/SETUP.md`). `deploy/mt5/chart-tidy.py` may only
delete blank copies of the default EA chart, never a chart with an indicator, an object or the EA.

## Publish your own version

1. Fork → change → `.venv/bin/python -m pytest -q`.
2. `python ../stack-spec/tools/validate_stack.py . --allow-placeholders` (including the secret scan).
3. Publish to Komuta following [SETUP.md](SETUP.md) §1 (skill: `deploy-to-komuta`).

## Kit update

`stack_kit/` is a vendored copy, do not edit here. Update the kit repo and:

```bash
scripts/sync-kit.sh ../stack-kit
```
