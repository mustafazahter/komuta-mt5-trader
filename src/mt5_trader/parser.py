"""Telegram command grammar (no AI).

``/al [sembol] [@fiyat|fiyat] [lot 0.1|0.1x] [sl N] [tp N] [risk 1%]``

* A bare number is a PRICE (pending order; limit/stop is chosen automatically).
* Lot: ``lot 0.1``, ``lot=0.1``, ``lot0.1``, ``0.1lot`` or the ``x`` suffix ``0.1x``.
* ``sl``/``tp`` take an absolute price: ``sl 1990``, ``sl=1990``, ``sl1990``.
* Risk: ``risk 1%``, ``risk 1``, ``risk%1``, ``%1`` (lot from the SL distance).
* The first word that is not a number or keyword is the symbol (aliases from SYMBOL_ALIASES).
* Decimal comma is accepted (``0,1``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from stack_kit import ToolError

NUM = r"\d+(?:[.,]\d+)?"
_KEYWORDS = ("lot", "sl", "tp", "risk")


@dataclass
class OpenRequest:
    symbol: str | None = None
    price: float | None = None
    volume: float | None = None
    sl: float | None = None
    tp: float | None = None
    risk_percent: float | None = None

    def tool_args(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def to_float(text: str, what: str) -> float:
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        raise ToolError(f"{what} sayı olmalı: {text[:20]!r} / {what} must be a number", code="parse_error") from None
    if not math.isfinite(value):
        raise ToolError(f"{what} sonlu bir sayı olmalı / {what} must be finite", code="parse_error")
    if value <= 0:
        raise ToolError(f"{what} sıfırdan büyük olmalı / {what} must be > 0", code="parse_error")
    return value


def _tokens(args: list[str]) -> list[str]:
    """Split ``sl=1990`` / ``lot:0.1`` into two tokens and lower-case keywords."""
    out: list[str] = []
    for raw in args:
        for part in re.split(r"[=:]", raw.strip()):
            if part:
                out.append(part)
    return out


def parse_open(args: list[str]) -> OpenRequest:
    req = OpenRequest()
    toks = _tokens(args)
    i = 0

    def take_value(key: str) -> str:
        nonlocal i
        if i + 1 >= len(toks):
            raise ToolError(f"'{key}' değer bekliyor (ör. {key} 1990) / '{key}' needs a value", code="parse_error")
        i += 1
        return toks[i]

    def set_once(attr: str, value: float, label: str) -> None:
        if getattr(req, attr) is not None:
            raise ToolError(f"{label} iki kez verildi / {label} given twice", code="parse_error")
        setattr(req, attr, value)

    while i < len(toks):
        tok = toks[i]
        low = tok.lower()
        m_kw_glued = re.fullmatch(rf"(lot|sl|tp|risk)%?({NUM})%?", low)
        if low in _KEYWORDS:
            value = take_value(low)
            if low == "risk":
                value = value.rstrip("%").lstrip("%")
                set_once("risk_percent", to_float(value, "risk"), "risk")
            elif low == "lot":
                set_once("volume", to_float(value, "lot"), "lot")
            else:
                set_once(low, to_float(value, low.upper()), low.upper())
        elif m_kw_glued:
            key, value = m_kw_glued.group(1), m_kw_glued.group(2)
            attr = {"lot": "volume", "sl": "sl", "tp": "tp", "risk": "risk_percent"}[key]
            set_once(attr, to_float(value, key), key)
        elif re.fullmatch(rf"%({NUM})|({NUM})%", low):
            set_once("risk_percent", to_float(low.strip("%"), "risk"), "risk")
        elif re.fullmatch(rf"({NUM})(x|lot)", low):
            set_once("volume", to_float(re.match(NUM, low).group(0), "lot"), "lot")
        elif re.fullmatch(rf"@({NUM})", low):
            set_once("price", to_float(low[1:], "fiyat"), "fiyat")
        elif low == "@":
            set_once("price", to_float(take_value("@"), "fiyat"), "fiyat")
        elif re.fullmatch(NUM, low):
            set_once("price", to_float(low, "fiyat"), "fiyat")
        elif re.fullmatch(r"[A-Za-z][A-Za-z0-9._#-]{0,31}", tok):
            if req.symbol is not None:
                raise ToolError(f"anlaşılmayan kelime: {tok[:20]!r} (sembol zaten {req.symbol}) / unknown word",
                                code="parse_error")
            req.symbol = tok
        else:
            raise ToolError(f"anlaşılmayan kelime: {tok[:20]!r} / unknown word. Örnek: /al altin @2004 lot 0.1 sl 1990",
                            code="parse_error")
        i += 1
    return req


def parse_percent(text: str) -> float:
    """``50%`` / ``%50`` / ``50`` -> 50.0, must be in (0, 100]."""
    value = to_float(text.strip().strip("%"), "yüzde")
    if value > 100:
        raise ToolError("yüzde 100'den büyük olamaz / percent must be <= 100", code="parse_error")
    return value


def parse_ticket(text: str) -> int:
    t = text.strip().lstrip("#")
    if not t.isdigit() or len(t) > 20:
        raise ToolError(f"ticket bir sayı olmalı: {text[:20]!r} / ticket must be a number", code="parse_error")
    return int(t)
