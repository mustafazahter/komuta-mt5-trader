---
name: add-risk-rule
description: Add a risk rule to mt5-trader (a check every new order must pass before it is queued for the EA), as a plugin with mt5_trader.risk.register_rule, plus a test. Use when the user wants limits like max positions, trading hours or max daily loss.
---

# Add a risk rule

Every new order (`mt5.buy` / `mt5.sell`, including Telegram `/al` `/sat`) passes all the rules in
`mt5_trader.risk.check(...)` before it enters the queue. Built in: `max_lot`, `max_risk_percent`.

1. `plugins/<name>.py`:
   ```python
   from stack_kit import ToolError
   from mt5_trader.risk import register_rule

   @register_rule("max_positions")
   def max_positions(order, ctx):
       # order: OrderPlan(side, symbol, order, volume, entry, sl, tp, risk_percent, spec)
       # ctx:   RiskContext(settings, account, positions, orders) — the EA's last report
       if len(ctx.positions) >= 3:
           raise ToolError("en fazla 3 açık pozisyon", code="risk_max_positions")
   ```
   - A rule blocks by raising `ToolError`; it returns nothing. The name must be unique.
   - The rule also runs in the preview: the user sees the rejection before seeing the confirm button.
   - Do not make changes that switch off or loosen the rules (MAX_LOT, MAX_RISK_PERCENT, the MODE guards).
2. Test (the `tests/test_persistence_plugins.py::test_risk_rule_plugin_blocks_order` pattern):
   ```python
   from conftest import Env, run
   from stack_kit import ToolError
   from mt5_trader.risk import register_rule

   def test_max_positions():
       @register_rule("max_positions_test")
       def rule(order, ctx):
           if len(ctx.positions) >= 1:
               raise ToolError("dolu", code="risk_full")

       async def go():
           e = Env()
           await e.sync()
           assert (await e.call("mt5.buy", {"volume": 0.01}))["ok"]
           await e.sync()
           r = await e.stack.call("mt5.buy", {"volume": 0.01})
           assert r["error"]["code"] == "risk_full"
       run(go())
   ```
   (Between tests the rule list is reset by the autouse fixture in `conftest.py`.)
3. Run:
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. Active rules: `mt5.status` → `risk_rules`, Telegram `/mod`.
