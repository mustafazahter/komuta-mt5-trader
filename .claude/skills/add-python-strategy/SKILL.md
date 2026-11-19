---
name: add-python-strategy
description: Write a Python trading strategy for mt5-trader (strategies/*.py, @strategy + async on_bar(ctx, bars)) that trades through the core's guards and limits, and test it with the EA simulator. Use when the user wants an automated strategy without writing MQL5.
---

# Python stratejisi ekle

Rehber: `docs/STRATEJI-YAZMA.md`. Örnek: `strategies/ornek_ma_cross.py`.

1. `strategies/<ad>.py`:
   ```python
   from mt5_trader.algo import strategy

   @strategy("benim", symbols=["XAUUSD"], timeframe="H1", bars=60,
             limits={"max_lot": 0.01, "max_positions": 1, "daily_loss_percent": 1})
   async def on_bar(ctx, bars):
       if bars[-1].close > bars[-2].close and not ctx.positions:
           await ctx.buy(0.01, sl=bars[-1].low)
   ```
   - `async def on_bar` (await ctx.buy; asla bloklama) ya da `def on_bar` (iş parçacığında, ctx.buy sonucu döndürür). `bars[-1]` son kapanmış mum. Emirler yalnız `ctx.buy/sell/close/modify` ile.
   - Strateji kodu güvenilir kod olmalı (çekirdekle aynı süreç, sırlara erişir).
   - Yatırım tavsiyesi içermediğini dosyanın başında belirt; strateji varsayılan kapalıdır.
2. Yükleniyor mu:
   ```bash
   .venv/bin/python -c "from mt5_trader.algo import load_strategies; print(load_strategies('strategies'))"
   ```
3. Test: `docs/STRATEJI-YAZMA.md` → "Test" örneğini `tests/test_<ad>.py` olarak kaydet (simülatör mumları `e.sim.bars[...]`):
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. Telegram: `/strateji ac <ad>` → önizleme + Onayla; `/strateji durum`; `/strateji kapat <ad>`.

Asla: `trader.submit`/`ctx` dışından EA'ya komut koyma, sınırları veya kill-switch'i atlama, onaysız açma.
