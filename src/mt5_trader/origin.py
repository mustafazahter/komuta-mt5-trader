"""Who placed an order, and the stop-loss rule that depends on it (owner's decision). The ONE place for both.

* HUMAN: the panel action registry (``actions_api.py``) and the Telegram commands (``commands.py``). They mark their
  own ``stack.call`` with :func:`human_channel`. A person may open an order WITHOUT a stop loss and close freely: that
  is their freedom and their responsibility. No SL rule ever applies to them.
* AUTOMATION: everything else that reaches ``mt5.buy`` / ``mt5.sell`` (bridge ``POST /call``, MCP, plugins, an AI bot
  in the same process) plus the Python strategies (``ctx.buy`` / ``ctx.sell``). They must carry an SL, else the order
  is refused with the code ``sl_required``. Switches (environment only): ``BOT_REQUIRE_SL`` (strategies, default
  true) and ``BRIDGE_REQUIRE_SL`` (bridge/MCP/plugin callers, default true).

The marker is a context variable set only by mt5-trader's own human channels. The bridge and MCP live in the vendored
``stack_kit`` and never set it, so an unmarked call is automation: the safe default. EA bots (MQL5) open their own
orders inside MetaTrader and cannot be checked here (the bot start preview says so).
"""

from __future__ import annotations

import contextlib
import contextvars
import math
from typing import Any, Iterator

from stack_kit import ToolError

HUMAN_CHANNELS = ("panel", "telegram")
_human: contextvars.ContextVar[str | None] = contextvars.ContextVar("mt5_trader_human_channel", default=None)

EA_BOT_SL_NOTE = ("EA botları kendi stoplarını yönetir, EA'nızın SL koyduğundan emin olun / "
                  "EA bots manage their own stops: make sure your EA sets an SL")


@contextlib.contextmanager
def human_channel(name: str) -> Iterator[None]:
    """Mark the calls made inside the block as placed by a person through ``name`` (panel / telegram)."""
    if name not in HUMAN_CHANNELS:
        raise ValueError(f"not a human channel: {name!r}")
    token = _human.set(name)
    try:
        yield
    finally:
        _human.reset(token)


def current_human() -> str | None:
    """``"panel"`` / ``"telegram"`` inside a human channel's call, else ``None`` (automation)."""
    return _human.get()


def has_sl(sl: Any) -> bool:
    try:
        return sl is not None and not isinstance(sl, bool) and math.isfinite(float(sl)) and float(sl) > 0
    except (TypeError, ValueError, OverflowError):
        return False


def check_finite(**values: Any) -> None:
    """Every caller, human or automation: a price / SL / TP / lot must be a finite number (nan / inf is a bug)."""
    for name, v in values.items():
        if v is None:
            continue
        try:
            ok = not isinstance(v, bool) and math.isfinite(float(v))
        except (TypeError, ValueError, OverflowError):
            ok = False
        if not ok:
            raise ToolError(f"{name} sonlu bir sayı olmalı / {name} must be a finite number", code="invalid_args")


def open_reference(trader, side: str, symbol: str | None, price: Any) -> float | None:
    """Entry an SL is measured against BEFORE planning (so the band answers before the risk rules): the pending price,
    else the fresh quote (ask for a buy, bid for a sell); None when unknown."""
    if price:
        return float(price)
    try:
        q = trader.quote(trader.resolve_symbol(symbol))
    except Exception:
        return None
    if not q:
        return None
    v = float(q.get("ask") if side == "buy" else q.get("bid") or 0)
    return v if v > 0 else None


def check_sl_band(settings, sl: Any, reference: float | None, *, origin: str) -> None:
    """AUTOMATION only, while its SL rule is on: the SL must lie within ``SL_MAX_DISTANCE_PERCENT`` of the entry /
    current price, else ``sl_invalid`` (``sl=0.01`` on gold is no stop at all). The broker checks the minimal stop
    distance; no reference price (dry mode without a quote) -> not checked. Humans are exempt."""
    if not has_sl(sl) or not reference or reference <= 0 or not _required(settings, origin):
        return
    limit = float(settings.sl_max_distance_percent)
    dist = abs(float(reference) - float(sl)) / float(reference) * 100
    if dist > limit:
        raise ToolError(f"SL {float(sl):g} fiyattan ({float(reference):g}) çok uzak, en çok %{limit:g} olmalı / SL is "
                        f"{dist:.1f}% away from the price, at most {limit:g}% (SL_MAX_DISTANCE_PERCENT)",
                        code="sl_invalid")


def _required(settings, origin: str) -> bool:
    if origin == "strategy":
        return bool(settings.bot_require_sl)
    if origin == "tool":
        return current_human() is None and bool(settings.bridge_require_sl)
    raise ValueError(f"unknown order origin {origin!r}")


def _refuse(origin: str, removal: bool) -> ToolError:
    if origin == "strategy":
        tr = "stratejiler SL'yi kaldıramaz" if removal else "stratejiler SL'siz emir açamaz, sl=<fiyat> verin"
        en = ("strategies may move a stop loss but not remove it (BOT_REQUIRE_SL)" if removal else
              "strategies must pass a stop loss: ctx.buy(..., sl=<price>) (BOT_REQUIRE_SL)")
    else:
        tr = "otomasyon SL'yi kaldıramaz" if removal else "otomasyon SL'siz emir açamaz, sl=<fiyat> verin"
        en = ("automated callers (bridge, MCP, plugin, AI) may move a stop loss but not remove it (BRIDGE_REQUIRE_SL)"
              if removal else "automated callers (bridge, MCP, plugin, AI) must give a stop loss: sl=<price> "
              "(BRIDGE_REQUIRE_SL)")
    return ToolError(f"{tr} / {en}", code="sl_required")


def require_sl(settings, sl: Any, *, origin: str) -> None:
    """Refuse a NEW order without a stop loss when it comes from automation. ``origin``: ``"strategy"`` (ctx.buy /
    ctx.sell) or ``"tool"`` (mt5.buy / mt5.sell; human channels are exempt)."""
    if _required(settings, origin) and not has_sl(sl):
        raise _refuse(origin, removal=False)


def forbid_sl_removal(settings, sl: Any, *, origin: str) -> None:
    """Automation may move a stop loss but not remove it (``sl=0``) while the SL rule is on."""
    if sl is not None and not has_sl(sl) and _required(settings, origin):
        raise _refuse(origin, removal=True)
