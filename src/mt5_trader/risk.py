"""Risk rules: checks every new order must pass before it is queued for the EA.

A rule is ``rule(order: OrderPlan, ctx: RiskContext) -> None`` and raises
``ToolError`` to block the order. Built-in rules: maximum lot, maximum risk per trade.
Plugins add their own with :func:`register_rule` (see ``.claude/skills/add-risk-rule``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from stack_kit import ToolError

from .sizing import SymbolSpec, loss_at_sl


@dataclass
class OrderPlan:
    side: str               # buy | sell
    symbol: str
    order: str              # market | limit | stop
    volume: float
    entry: float            # price used for checks (ask/bid for market, pending price otherwise)
    sl: float | None = None
    tp: float | None = None
    risk_percent: float | None = None
    spec: SymbolSpec | None = None


@dataclass
class RiskContext:
    settings: object
    account: dict = field(default_factory=dict)
    positions: list = field(default_factory=list)
    orders: list = field(default_factory=list)


Rule = Callable[[OrderPlan, RiskContext], None]
_RULES: list[tuple[str, Rule]] = []


def register_rule(name: str) -> Callable[[Rule], Rule]:
    """Decorator: ``@register_rule("max_positions")``. Names must be unique."""

    def deco(func: Rule) -> Rule:
        if any(n == name for n, _ in _RULES):
            raise ValueError(f"risk rule {name!r} is already registered")
        _RULES.append((name, func))
        return func

    return deco


def unregister_rule(name: str) -> None:
    _RULES[:] = [(n, f) for n, f in _RULES if n != name]


def rules() -> list[str]:
    return [n for n, _ in _RULES]


def check(order: OrderPlan, ctx: RiskContext) -> None:
    for _name, rule in list(_RULES):
        rule(order, ctx)


@register_rule("max_lot")
def _max_lot(order: OrderPlan, ctx: RiskContext) -> None:
    max_lot = getattr(ctx.settings, "max_lot", 0) or 0
    if max_lot and order.volume > max_lot + 1e-9:
        raise ToolError(f"lot {order.volume:g} MAX_LOT sınırını ({max_lot:g}) aşıyor / exceeds MAX_LOT",
                        code="risk_max_lot")


@register_rule("max_risk_percent")
def _max_risk(order: OrderPlan, ctx: RiskContext) -> None:
    limit = getattr(ctx.settings, "max_risk_percent", 0) or 0
    if not limit:
        return
    if order.risk_percent is not None and order.risk_percent > limit + 1e-9:
        raise ToolError(f"risk %{order.risk_percent:g} MAX_RISK_PERCENT sınırını (%{limit:g}) aşıyor / exceeds limit",
                        code="risk_max_percent")
    balance = float(ctx.account.get("balance") or 0)
    if order.sl and order.spec and balance > 0:
        pct = loss_at_sl(order.volume, order.entry, order.sl, order.spec) / balance * 100
        if pct > limit + 1e-6:
            raise ToolError(f"bu işlem SL'de bakiyenin %{pct:.2f}'ini kaybettirir; sınır %{limit:g} / "
                            f"loss at SL exceeds MAX_RISK_PERCENT", code="risk_max_percent")
