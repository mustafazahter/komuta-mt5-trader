"""Örnek araç (plugin). Kopyala, adını ve işini değiştir.

Bu dosya açılışta yüklenir; araç köprüde (/bridge/call/mt5x.spread), MCP'de (mt5x_spread)
ve diğer stack'lerde görünür. Para hareketi yapan araç MUTLAKA confirm=True olmalı.
"""
from stack_kit import ToolError, tool

import mt5_trader


@tool("mt5x.spread", "Sembolün anlık spread'i (point) / live spread in points", scope="read")
async def spread(symbol: str | None = None) -> dict:
    trader = mt5_trader.get_trader()
    if trader is None:
        raise ToolError("mt5-trader çekirdeği hazır değil", code="not_ready")
    sym = trader.resolve_symbol(symbol)
    q = await trader.get_quote(sym)
    if not q:
        raise ToolError(f"{sym} fiyatı yok (EA bağlı mı?)", code="no_price")
    point = float(q.get("point") or 0.01)
    return {"symbol": sym, "spread_points": round((float(q["ask"]) - float(q["bid"])) / point)}
