"""Bridge / MCP tools of mt5-trader (registered on a stack_kit ``Stack``).

Every tool that moves money or changes an order is ``confirm=True, scope="trade"``:
preview first, run only with the one-time ``confirm_id`` (MCP: always two steps).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from stack_kit import Stack, ToolError

from .core import Trader
from .origin import check_sl_band, forbid_sl_removal, open_reference, require_sl
from .sizing import normalize_lot, SymbolSpec

# allow_inf_nan=False: nan / inf are refused for every caller (a human typing inf is a bug too)
Price = Annotated[float, Field(gt=0, allow_inf_nan=False, description="price / fiyat")]
Lot = Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False, description="lot")]
Ticket = Annotated[int, Field(gt=0, description="MT5 ticket")]
Pct = Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)]
Level = Annotated[float, Field(ge=0, allow_inf_nan=False)]   # SL/TP in modify (0 = remove)
OrderType = Literal["auto", "market", "limit", "stop"]

READ_TOOLS = ("mt5.positions", "mt5.orders", "mt5.account", "mt5.price", "mt5.status")
TRADE_TOOLS = ("mt5.buy", "mt5.sell", "mt5.close", "mt5.close_all", "mt5.modify", "mt5.cancel", "mt5.breakeven")


def _close_payloads(trader: Trader, ticket: int | None, symbol: str | None, percent: float) -> list[tuple[str, dict]]:
    if ticket is None and symbol is None:
        raise ToolError("ticket veya symbol ver / give a ticket or a symbol", code="invalid_args")
    if ticket is not None and symbol is not None:
        raise ToolError("ticket ve symbol birlikte verilmez / give only one", code="invalid_args")
    if ticket is not None:
        positions = [trader.require_position(ticket) or {"ticket": ticket}]
    else:
        sym = trader.resolve_symbol(symbol)
        positions = [p for p in trader.positions if trader.same_symbol(p.get("symbol"), sym)]
        if not positions and trader.settings.effective_mode != "dry":
            raise ToolError(f"{sym} için açık pozisyon yok / no open positions", code="not_found")
        if percent >= 100:
            return [("CLOSE_ALL", {"symbol": sym})]
    out: list[tuple[str, dict]] = []
    for p in positions:
        t = int(p["ticket"])
        if percent >= 100 or "volume" not in p:
            if percent < 100:
                raise ToolError("kısmi kapatma için pozisyon hacmi bilinmeli (EA bağlı değil) / volume unknown",
                                code="ea_offline")
            out.append(("CLOSE", {"ticket": t}))
            continue
        q = trader.quote(str(p.get("symbol", "")))
        spec = SymbolSpec.from_quote(q) if q else SymbolSpec(str(p.get("symbol", "")))
        vol = normalize_lot(float(p["volume"]) * percent / 100.0, spec)
        if vol >= float(p["volume"]) - 1e-9:
            out.append(("CLOSE", {"ticket": t}))
        else:
            out.append(("CLOSE_PARTIAL", {"ticket": t, "volume": vol}))
    return out


def _reference(target: dict | None) -> float | None:
    """Price an SL is measured against when modifying: current price of a position, the order price of a pending."""
    if not target:
        return None
    for key in ("price_current", "price", "price_open"):
        try:
            v = float(target.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if v > 0:
            return v
    return None


def register_tools(stack: Stack, trader: Trader) -> None:
    for event in ("order.opened", "order.closed", "order.error", "pending.filled"):
        stack.declare_event(event)

    # ------------------------------------------------------------------ read
    @stack.tool("mt5.status", "Mod, EA bağlantısı, kuyruk / mode, EA link and queue status", scope="read")
    def status() -> dict:
        return trader.status()

    @stack.tool("mt5.account", "Hesap bilgisi (bakiye, varlık, marjin) / account info", scope="read")
    def account() -> dict:
        if not trader.account:
            raise ToolError("hesap bilgisi yok; EA bağlı mı? / no account data yet", code="ea_offline")
        return {**trader.account, "ea_online": trader.ea_online(), "last_sync_age_s": trader.last_sync_age()}

    @stack.tool("mt5.positions", "Bot'un açık pozisyonları / open positions of this bot", scope="read")
    def positions(symbol: str | None = None) -> dict:
        sym = trader.resolve_symbol(symbol) if symbol else None
        items = [p for p in trader.positions if sym is None or trader.same_symbol(p.get("symbol"), sym)]
        return {"positions": items, "count": len(items), "ea_online": trader.ea_online()}

    @stack.tool("mt5.orders", "Bekleyen emirler (limit/stop) / pending orders", scope="read")
    def orders(symbol: str | None = None) -> dict:
        sym = trader.resolve_symbol(symbol) if symbol else None
        items = [o for o in trader.orders if sym is None or trader.same_symbol(o.get("symbol"), sym)]
        return {"orders": items, "count": len(items), "ea_online": trader.ea_online()}

    @stack.tool("mt5.price", "Sembolün anlık alış/satış fiyatı / live bid & ask", scope="read")
    async def price(symbol: str | None = None) -> dict:
        sym = trader.resolve_symbol(symbol)
        q = await trader.get_quote(sym)
        if not q:
            raise ToolError(f"{sym} fiyatı yok (EA bağlı mı, sembol adı doğru mu? ör. XAUUSDm) / no price",
                            code="no_price")
        return {"symbol": q.get("symbol", sym), "bid": q.get("bid"), "ask": q.get("ask"), "time": q.get("time"),
                "digits": q.get("digits"), "spread": round(float(q.get("ask", 0)) - float(q.get("bid", 0)), 10)}

    # ------------------------------------------------------------------ open
    async def _open_preview(side: str, symbol=None, price=None, volume=None, sl=None, tp=None,
                            risk_percent=None, order_type="auto") -> str:
        trader.guard_trading()
        require_sl(trader.settings, sl, origin="tool")  # automation only; panel/Telegram are exempt (origin.py)
        check_sl_band(trader.settings, sl, open_reference(trader, side, symbol, price), origin="tool")
        planned = await trader.plan_open(side, symbol, price, volume, sl, tp, risk_percent, order_type)
        check_sl_band(trader.settings, sl, planned["plan"].entry, origin="tool")
        return planned["text"]

    async def _open(side: str, symbol, price, volume, sl, tp, risk_percent, order_type) -> dict:
        trader.guard_trading()
        require_sl(trader.settings, sl, origin="tool")
        check_sl_band(trader.settings, sl, open_reference(trader, side, symbol, price), origin="tool")
        planned = await trader.plan_open(side, symbol, price, volume, sl, tp, risk_percent, order_type)
        check_sl_band(trader.settings, sl, planned["plan"].entry, origin="tool")
        result = await trader.submit("OPEN", planned["payload"], source=f"mt5.{side}")
        result["order"] = planned["payload"]
        return result

    async def buy_preview(symbol: str | None = None, price: float | None = None, volume: float | None = None,
                          sl: float | None = None, tp: float | None = None, risk_percent: float | None = None,
                          order_type: str = "auto") -> str:
        return await _open_preview("buy", symbol, price, volume, sl, tp, risk_percent, order_type)

    async def sell_preview(symbol: str | None = None, price: float | None = None, volume: float | None = None,
                           sl: float | None = None, tp: float | None = None, risk_percent: float | None = None,
                           order_type: str = "auto") -> str:
        return await _open_preview("sell", symbol, price, volume, sl, tp, risk_percent, order_type)

    @stack.tool("mt5.buy", "Alış emri: fiyatsız piyasa, fiyatla limit/stop (otomatik). Lot veya risk_percent+sl. "
                "/ Buy: market without price, limit/stop with price.", confirm=True, scope="trade",
                preview=buy_preview)
    async def buy(symbol: str | None = None, price: Price | None = None, volume: Lot | None = None,
                  sl: Price | None = None, tp: Price | None = None, risk_percent: Pct | None = None,
                  order_type: OrderType = "auto") -> dict:
        return await _open("buy", symbol, price, volume, sl, tp, risk_percent, order_type)

    @stack.tool("mt5.sell", "Satış emri: fiyatsız piyasa, fiyatla limit/stop (otomatik). Lot veya risk_percent+sl. "
                "/ Sell: market without price, limit/stop with price.", confirm=True, scope="trade",
                preview=sell_preview)
    async def sell(symbol: str | None = None, price: Price | None = None, volume: Lot | None = None,
                   sl: Price | None = None, tp: Price | None = None, risk_percent: Pct | None = None,
                   order_type: OrderType = "auto") -> dict:
        return await _open("sell", symbol, price, volume, sl, tp, risk_percent, order_type)

    # ------------------------------------------------------------------ close
    def close_preview(ticket: int | None = None, symbol: str | None = None, percent: float = 100) -> str:
        trader.guard_trading()
        lines = [f"KAPAT / CLOSE ({trader.settings.effective_mode})"]
        for ctype, p in _close_payloads(trader, ticket, symbol, percent):
            if ctype == "CLOSE_ALL":
                lines.append(f"{p['symbol']}: tüm pozisyonlar / all positions")
            elif ctype == "CLOSE":
                pos = trader.find_position(p["ticket"]) or {}
                lines.append(f"#{p['ticket']} tamamı / full {pos.get('symbol', '')} {pos.get('volume', '')}".rstrip())
            else:
                lines.append(f"#{p['ticket']} kısmi / partial {p['volume']:g} lot (%{percent:g})")
        return "\n".join(lines)

    @stack.tool("mt5.close", "Pozisyon kapat: ticket veya sembol, isteğe bağlı yüzde (kısmi) / close by ticket or "
                "symbol, optional percent", confirm=True, scope="trade", preview=close_preview)
    async def close(ticket: Ticket | None = None, symbol: str | None = None, percent: Pct = 100) -> dict:
        trader.guard_trading()
        results = []
        for ctype, payload in _close_payloads(trader, ticket, symbol, percent):
            results.append(await trader.submit(ctype, payload, source="mt5.close"))
        return results[0] if len(results) == 1 else {"status": "multi", "results": results}

    def _check_close_all_symbol(sym: str | None) -> None:
        if sym and trader.settings.effective_mode != "dry" and \
                not any(trader.same_symbol(p.get("symbol"), sym) for p in trader.positions):
            raise ToolError(f"{sym} için açık pozisyon yok (sembol adı doğru mu?) / no open positions for {sym}",
                            code="not_found")

    def close_all_preview(symbol: str | None = None) -> str:
        trader.guard_trading()
        sym = trader.resolve_symbol(symbol) if symbol else None
        _check_close_all_symbol(sym)
        n = len([p for p in trader.positions if sym is None or trader.same_symbol(p.get("symbol"), sym)])
        return f"TÜMÜNÜ KAPAT / CLOSE ALL {sym or '(tüm semboller / all symbols)'}: {n} pozisyon / position(s)"

    @stack.tool("mt5.close_all", "Bot'un tüm pozisyonlarını kapat (isteğe bağlı sembol) / close all positions",
                confirm=True, scope="trade", preview=close_all_preview)
    async def close_all(symbol: str | None = None) -> dict:
        trader.guard_trading()
        sym = trader.resolve_symbol(symbol) if symbol else ""
        _check_close_all_symbol(sym)
        return await trader.submit("CLOSE_ALL", {"symbol": sym}, source="mt5.close_all")

    # ------------------------------------------------------------------ modify / cancel / breakeven
    def modify_preview(ticket: int, sl: float | None = None, tp: float | None = None) -> str:
        trader.guard_trading()
        if sl is None and tp is None:
            raise ToolError("sl veya tp ver / give sl or tp", code="invalid_args")
        forbid_sl_removal(trader.settings, sl, origin="tool")
        target = trader.find_position(ticket) or trader.find_order(ticket)
        check_sl_band(trader.settings, sl, _reference(target), origin="tool")
        what = f"{target.get('symbol')} {target.get('type')}" if target else ""
        parts = [f"DEĞİŞTİR / MODIFY #{ticket} {what}".rstrip()]
        if sl is not None:
            parts.append(f"SL -> {sl:g}" if sl else "SL -> kaldır / remove")
        if tp is not None:
            parts.append(f"TP -> {tp:g}" if tp else "TP -> kaldır / remove")
        return "\n".join(parts)

    @stack.tool("mt5.modify", "Pozisyon veya bekleyen emrin SL/TP'sini değiştir (0 = kaldır) / change SL/TP "
                "(0 removes)", confirm=True, scope="trade", preview=modify_preview)
    async def modify(ticket: Ticket, sl: Level | None = None, tp: Level | None = None) -> dict:
        trader.guard_trading()
        if sl is None and tp is None:
            raise ToolError("sl veya tp ver / give sl or tp", code="invalid_args")
        forbid_sl_removal(trader.settings, sl, origin="tool")
        check_sl_band(trader.settings, sl, _reference(trader.find_position(ticket) or trader.find_order(ticket)),
                      origin="tool")
        if trader.settings.effective_mode != "dry" and not (trader.find_position(ticket) or trader.find_order(ticket)):
            raise ToolError(f"#{ticket} bulunamadı / not found", code="not_found")
        payload: dict = {"ticket": ticket}
        if sl is not None:
            payload["sl"] = sl
        if tp is not None:
            payload["tp"] = tp
        return await trader.submit("MODIFY", payload, source="mt5.modify")

    def cancel_preview(ticket: int) -> str:
        trader.guard_trading()
        o = trader.find_order(ticket) or {}
        return f"İPTAL / CANCEL bekleyen emir #{ticket} {o.get('symbol', '')} {o.get('type', '')} {o.get('price', '')}".rstrip()

    @stack.tool("mt5.cancel", "Bekleyen emri iptal et / cancel a pending order", confirm=True, scope="trade",
                preview=cancel_preview)
    async def cancel(ticket: Ticket) -> dict:
        trader.guard_trading()
        if trader.settings.effective_mode != "dry" and not trader.find_order(ticket):
            raise ToolError(f"#{ticket} bekleyen emir değil (/bekleyen) / not a pending order", code="not_found")
        return await trader.submit("CANCEL_PENDING", {"ticket": ticket}, source="mt5.cancel")

    def breakeven_preview(ticket: int | None = None, buffer_points: int = 0) -> str:
        trader.guard_trading()
        target = f"#{ticket}" if ticket else "tüm pozisyonlar / all positions"
        return f"BAŞA BAŞ / BREAKEVEN {target}: SL -> giriş fiyatı / entry (+{buffer_points} point)"

    @stack.tool("mt5.breakeven", "SL'yi giriş fiyatına çek (başa baş); ticket yoksa hepsi / move SL to entry",
                confirm=True, scope="trade", preview=breakeven_preview)
    async def breakeven(ticket: Ticket | None = None,
                        buffer_points: Annotated[int, Field(ge=0, le=100000)] = 0) -> dict:
        trader.guard_trading()
        if ticket is not None:
            trader.require_position(ticket)
        return await trader.submit("BREAKEVEN", {"ticket": ticket or 0, "buffer_points": buffer_points},
                                   source="mt5.breakeven")
