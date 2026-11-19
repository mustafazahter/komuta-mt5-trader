---
name: add-risk-rule
description: Add a risk rule to mt5-trader (a check every new order must pass before it is queued for the EA), as a plugin with mt5_trader.risk.register_rule, plus a test. Use when the user wants limits like max positions, trading hours or max daily loss.
---

# Risk kuralı ekle

Her yeni emir (`mt5.buy` / `mt5.sell`, Telegram `/al` `/sat` dahil) kuyruğa girmeden önce
`mt5_trader.risk.check(...)` içindeki tüm kurallardan geçer. Yerleşik: `max_lot`, `max_risk_percent`.

1. `plugins/<ad>.py`:
   ```python
   from stack_kit import ToolError
   from mt5_trader.risk import register_rule

   @register_rule("max_positions")
   def max_positions(order, ctx):
       # order: OrderPlan(side, symbol, order, volume, entry, sl, tp, risk_percent, spec)
       # ctx:   RiskContext(settings, account, positions, orders) — EA'nın son raporu
       if len(ctx.positions) >= 3:
           raise ToolError("en fazla 3 açık pozisyon", code="risk_max_positions")
   ```
   - Kural engellemek için `ToolError` fırlatır; hiçbir şey döndürmez. Ad benzersiz olmalı.
   - Kural önizlemede de çalışır: kullanıcı onay düğmesini görmeden reddi görür.
   - Kuralları kapatan/gevşeten değişiklik yapma (MAX_LOT, MAX_RISK_PERCENT, MODE korumaları).
2. Test (`tests/test_persistence_plugins.py::test_risk_rule_plugin_blocks_order` kalıbı):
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
   (Testler arasında kural listesi `conftest.py` içindeki otomatik fixture ile sıfırlanır.)
3. Çalıştır:
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. Etkin kurallar: `mt5.status` → `risk_rules`, Telegram `/mod`.
