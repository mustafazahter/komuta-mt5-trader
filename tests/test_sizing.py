import pytest

from stack_kit import ToolError

from mt5_trader.sizing import SymbolSpec, check_stops, choose_order_type, normalize_lot, risk_lot

GOLD = SymbolSpec("XAUUSD", bid=2000.0, ask=2000.3, tick_size=0.01, tick_value=1.0, volume_min=0.01,
                  volume_step=0.01, volume_max=50)


def test_normalize_rounds_down():
    assert normalize_lot(0.129, GOLD) == 0.12
    assert normalize_lot(1, GOLD) == 1.0
    with pytest.raises(ToolError):
        normalize_lot(0.004, GOLD)
    with pytest.raises(ToolError):
        normalize_lot(60, GOLD)


def test_risk_lot():
    # 1% of 10000 = 100 USD; SL 10.00 away = 1000 ticks * 1 USD = 1000 USD per lot -> 0.1 lot
    assert risk_lot(10_000, 1, 2000.0, 1990.0, GOLD) == 0.1
    # rounds down, never up
    assert risk_lot(10_000, 1, 2000.0, 1993.0, GOLD) == 0.14
    with pytest.raises(ToolError):
        risk_lot(0, 1, 2000, 1990, GOLD)
    with pytest.raises(ToolError):
        risk_lot(10_000, 1, 2000, 2000, GOLD)


def test_limit_stop_selection():
    assert choose_order_type("buy", None, GOLD) == "market"
    assert choose_order_type("buy", 1990, GOLD) == "limit"
    assert choose_order_type("buy", 2010, GOLD) == "stop"
    assert choose_order_type("sell", 2010, GOLD) == "limit"
    assert choose_order_type("sell", 1990, GOLD) == "stop"
    with pytest.raises(ToolError):
        choose_order_type("buy", 1990, SymbolSpec("XAUUSD"))  # no live price


def test_stop_sides():
    check_stops("buy", 2000, 1990, 2010)
    check_stops("sell", 2000, 2010, 1990)
    for args in (("buy", 2000, 2001, None), ("buy", 2000, None, 1999), ("sell", 2000, 1999, None),
                 ("sell", 2000, None, 2001)):
        with pytest.raises(ToolError):
            check_stops(*args)
