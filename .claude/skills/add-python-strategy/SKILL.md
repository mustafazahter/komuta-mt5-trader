---
name: add-python-strategy
description: Write a Python trading strategy for mt5-trader (strategies/*.py, @strategy + async on_bar(ctx, bars)) that trades through the core's guards and limits, and test it with the EA simulator. Use when the user wants an automated strategy without writing MQL5.
---

# Add a Python strategy

Guide: `docs/WRITE-A-STRATEGY.md`. Example: `strategies/ornek_ma_cross.py`.

1. `strategies/<name>.py`:
   ```python
   from mt5_trader.algo import strategy

   @strategy("mine", symbols=["XAUUSD"], timeframe="H1", bars=60,
             limits={"max_lot": 0.01, "max_positions": 1, "daily_loss_percent": 1})
   async def on_bar(ctx, bars):
       if bars[-1].close > bars[-2].close and not ctx.positions:
           await ctx.buy(0.01, sl=bars[-1].low)
   ```
   - Every order needs a stop loss: `ctx.buy(volume, sl=<price>)` / `ctx.sell(volume, sl=<price>)` (`BOT_REQUIRE_SL`, default true; without it the order is refused with `sl_required`). Compute it from recent bars (e.g. the lowest low of the last 10 bars for a buy) or a fixed distance; the example rule is only an example. `ctx.modify` may move the SL but not remove it (`sl=0`).
   - `async def on_bar` (await ctx.buy; never block) or `def on_bar` (runs in a thread, ctx.buy returns the result). `bars[-1]` is the last closed bar. Orders only through `ctx.buy/sell/close/modify`.
   - Strategy code must be trusted code (same process as the core, has access to secrets).
   - State at the top of the file that it is not investment advice; a strategy is off by default.
2. Does it load:
   ```bash
   .venv/bin/python -c "from mt5_trader.algo import load_strategies; print(load_strategies('strategies'))"
   ```
3. Test: save the "Test" example from `docs/WRITE-A-STRATEGY.md` as `tests/test_<name>.py` (simulator bars are `e.sim.bars[...]`):
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. Telegram: `/strateji ac <name>` → preview + Confirm; `/strateji durum`; `/strateji kapat <name>`.

Never: put commands to the EA from anywhere other than `trader.submit`/`ctx`, bypass the limits or the kill-switch, start without confirmation.
