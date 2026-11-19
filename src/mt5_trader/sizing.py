"""Lot sizing, risk-based lot calculation and automatic limit/stop selection.

Pure functions (no I/O) so they are easy to test and reuse from plugins.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from stack_kit import ToolError


@dataclass
class SymbolSpec:
    """What the EA reports per symbol (``quotes[]``). Defaults fit most FX/metal symbols."""

    symbol: str
    bid: float = 0.0
    ask: float = 0.0
    digits: int = 2
    point: float = 0.01
    tick_size: float = 0.01
    tick_value: float = 1.0
    tick_value_loss: float = 0.0     # SYMBOL_TRADE_TICK_VALUE_LOSS (optional; 0 = not reported)
    volume_min: float = 0.01
    volume_step: float = 0.01
    volume_max: float = 100.0
    stops_level: int = 0
    trade_mode: str = "full"
    time: float = 0.0

    @classmethod
    def from_quote(cls, q: dict) -> "SymbolSpec":
        fields = cls.__dataclass_fields__
        kwargs = {k: q[k] for k in fields if k in q and q[k] is not None}
        return cls(**kwargs)


def _step_digits(step: float) -> int:
    d = 0
    s = step
    while d < 8 and abs(s - round(s)) > 1e-8:
        s *= 10
        d += 1
    return d


def normalize_lot(volume: float, spec: SymbolSpec) -> float:
    """Round DOWN to ``volume_step`` (risk never grows); error below ``volume_min``."""
    if not math.isfinite(volume) or volume <= 0:
        raise ToolError("lot sıfırdan büyük olmalı / lot must be > 0", code="invalid_lot")
    step = spec.volume_step if spec.volume_step > 0 else 0.01
    lot = math.floor(volume / step + 1e-7) * step
    lot = round(lot, _step_digits(step))
    if lot < spec.volume_min - 1e-9:
        raise ToolError(f"lot {volume:g} en küçük lottan ({spec.volume_min:g}) küçük / below minimum lot",
                        code="lot_too_small")
    if spec.volume_max > 0 and lot > spec.volume_max + 1e-9:
        raise ToolError(f"lot {lot:g} sembolün en büyük lotunu ({spec.volume_max:g}) aşıyor / above symbol max",
                        code="lot_too_large")
    return lot


def risk_lot(balance: float, risk_percent: float, entry: float, sl: float, spec: SymbolSpec) -> float:
    """Lot that loses ``risk_percent`` of ``balance`` if price goes from ``entry`` to ``sl``.

    loss per lot = (|entry - sl| / tick_size) * tick_value
    """
    if risk_percent <= 0:
        raise ToolError("risk yüzdesi sıfırdan büyük olmalı / risk % must be > 0", code="invalid_risk")
    if balance <= 0:
        raise ToolError("bakiye bilinmiyor / account balance unknown (EA bağlı mı?)", code="no_account")
    distance = abs(entry - sl)
    if distance <= 0:
        raise ToolError("SL giriş fiyatına eşit olamaz / SL equals entry", code="invalid_sl")
    tv = loss_tick_value(spec)
    if spec.tick_size <= 0 or tv <= 0:
        raise ToolError(f"{spec.symbol} için tick değeri yok / no tick value", code="no_symbol_info")
    loss_per_lot = distance / spec.tick_size * tv
    raw = balance * risk_percent / 100.0 / loss_per_lot
    return normalize_lot(raw, spec)


def loss_tick_value(spec: SymbolSpec) -> float:
    """Value of one tick for a LOSING move (MT5 SYMBOL_TRADE_TICK_VALUE_LOSS) when the EA reports it,
    else the generic SYMBOL_TRADE_TICK_VALUE (older EAs)."""
    return spec.tick_value_loss if spec.tick_value_loss > 0 else spec.tick_value


def loss_at_sl(volume: float, entry: float, sl: float, spec: SymbolSpec) -> float:
    if spec.tick_size <= 0:
        return 0.0
    return abs(entry - sl) / spec.tick_size * loss_tick_value(spec) * volume


def choose_order_type(side: str, price: float | None, spec: SymbolSpec) -> str:
    """``market`` without a price; with a price: buy below ask -> limit, above -> stop;
    sell above bid -> limit, below -> stop."""
    if price is None:
        return "market"
    if price <= 0:
        raise ToolError("fiyat sıfırdan büyük olmalı / price must be > 0", code="invalid_price")
    if spec.bid <= 0 or spec.ask <= 0:
        raise ToolError(f"{spec.symbol} için güncel fiyat yok, limit/stop seçilemiyor / no live price",
                        code="no_price")
    if side == "buy":
        return "limit" if price < spec.ask else "stop"
    return "limit" if price > spec.bid else "stop"


def check_stops(side: str, entry: float, sl: float | None, tp: float | None) -> None:
    """SL/TP on the correct side of the entry price."""
    if side == "buy":
        if sl is not None and sl > 0 and sl >= entry:
            raise ToolError(f"alışta SL ({sl:g}) giriş fiyatının ({entry:g}) altında olmalı / buy SL must be below entry",
                            code="invalid_sl")
        if tp is not None and tp > 0 and tp <= entry:
            raise ToolError(f"alışta TP ({tp:g}) giriş fiyatının ({entry:g}) üstünde olmalı / buy TP must be above entry",
                            code="invalid_tp")
    else:
        if sl is not None and sl > 0 and sl <= entry:
            raise ToolError(f"satışta SL ({sl:g}) giriş fiyatının ({entry:g}) üstünde olmalı / sell SL must be above entry",
                            code="invalid_sl")
        if tp is not None and tp > 0 and tp >= entry:
            raise ToolError(f"satışta TP ({tp:g}) giriş fiyatının ({entry:g}) altında olmalı / sell TP must be below entry",
                            code="invalid_tp")
