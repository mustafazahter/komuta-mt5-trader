# plugins/ — developer area

Every `*.py` file in this folder is loaded at startup (files starting with `_` are skipped). Use `@tool` for
bridge/MCP tools, `@command` for Telegram commands, `@hook` for incoming webhooks and
`mt5_trader.risk.register_rule` for risk rules. Anything that moves money must be `confirm=True`.

A broken plugin does not crash the app: the error is written to the log and to the `plugin_errors` field of
`GET /bridge/manifest`.

| File | What it shows |
|---|---|
| `ornek_arac.py` | Read tool `mt5x.spread` — reaching the core with `mt5_trader.get_trader()` |
| `ornek_komut.py` | Telegram command `/spread` — calling a tool with `ctx.run_tool` |

Rules:

- A tool name is `<prefix>.<action>`, lowercase; the `mt5.` prefix is reserved for the core, use your own prefix (`mt5x.`, `mine.`).
- Every tool that moves money / changes an order is `confirm=True, scope="trade"`. If your tool opens orders,
  go through the core's `trader.submit(...)` path; the MODE guards and risk rules live there.
- Risk rule: `from mt5_trader.risk import register_rule` → `@register_rule("name")` (see `.claude/skills/add-risk-rule`).
- Try a plugin:

```bash
.venv/bin/python -m pytest -q tests/test_plugins.py
```
