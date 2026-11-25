"""Örnek Python stratejisi: basit hareketli ortalama kesişimi.

!!! YATIRIM TAVSİYESİ DEĞİLDİR. Bu dosya yalnız strateji API'sini göstermek içindir; kârlı olduğu iddia
edilmez. Varsayılan KAPALIDIR: Telegram'da `/strateji ac ornek_ma_cross` + onay düğmesiyle açılır, demo
hesapta dene. Ayrıntı: docs/WRITE-A-STRATEGY.md
"""
from mt5_trader.algo import strategy

FAST, SLOW = 10, 30
SL_LOOKBACK = 10   # SL: son 10 kapanmış barın en düşüğü (alış) / en yükseği (satış). YALNIZ ÖRNEK: kendi kuralını koy.


def sma(values: list[float], n: int) -> float:
    return sum(values[-n:]) / n


@strategy("ornek_ma_cross", symbols=["XAUUSD"], timeframe="H1", bars=60,
          limits={"max_lot": 0.01, "max_positions": 1, "daily_loss_percent": 1},
          description="SMA10/SMA30 kesişimi (örnek, yatırım tavsiyesi değil)")
async def on_bar(ctx, bars):
    closes = [b.close for b in bars]
    if len(closes) < SLOW + 1:
        return
    fast_now, slow_now = sma(closes, FAST), sma(closes, SLOW)
    fast_prev, slow_prev = sma(closes[:-1], FAST), sma(closes[:-1], SLOW)
    crossed_up = fast_prev <= slow_prev and fast_now > slow_now
    crossed_down = fast_prev >= slow_prev and fast_now < slow_now
    if not (crossed_up or crossed_down):
        return
    for p in ctx.positions:                       # ters sinyalde önce mevcut pozisyonu kapat
        if (crossed_up and p["type"] == "sell") or (crossed_down and p["type"] == "buy"):
            await ctx.close(p["ticket"])
    if ctx.positions:
        return
    # Stratejiler SL'siz emir açamaz (BOT_REQUIRE_SL, varsayılan açık): sl=<fiyat> ver.
    recent = bars[-SL_LOOKBACK:]
    if crossed_up:
        await ctx.buy(0.01, sl=min(b.low for b in recent))
        ctx.notify("SMA10 SMA30'u yukarı kesti: alış")
    else:
        await ctx.sell(0.01, sl=max(b.high for b in recent))
        ctx.notify("SMA10 SMA30'u aşağı kesti: satış")
