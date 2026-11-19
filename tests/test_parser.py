import pytest

from stack_kit import ToolError

from mt5_trader.parser import parse_open, parse_percent, parse_ticket


def p(text):
    return parse_open(text.split())


def test_bare_number_is_price():
    r = p("2004")
    assert r.price == 2004 and r.symbol is None and r.volume is None


def test_at_price_and_symbol():
    r = p("XAUUSD @2004.5")
    assert (r.symbol, r.price) == ("XAUUSD", 2004.5)
    assert p("altin @ 2004").price == 2004


def test_lot_formats():
    assert p("lot 0.1").volume == 0.1
    assert p("lot=0.2").volume == 0.2
    assert p("lot0.3").volume == 0.3
    assert p("0.4x").volume == 0.4
    assert p("0.5lot").volume == 0.5
    assert p("lot 0,25").volume == 0.25


def test_sl_tp_formats():
    r = p("sl 1990 tp=2050")
    assert (r.sl, r.tp) == (1990, 2050)
    r = p("sl1990 TP2050")
    assert (r.sl, r.tp) == (1990, 2050)


def test_risk_formats():
    assert p("risk 1%").risk_percent == 1
    assert p("risk 1.5").risk_percent == 1.5
    assert p("risk%2").risk_percent == 2
    assert p("%3").risk_percent == 3
    assert p("2%").risk_percent == 2


def test_full_line():
    r = p("altin @2004 lot 0.1 sl 1990 tp 2050")
    assert r.tool_args() == {"symbol": "altin", "price": 2004, "volume": 0.1, "sl": 1990, "tp": 2050}


def test_empty_is_market_default():
    assert p("").tool_args() == {}


@pytest.mark.parametrize("text", [
    "lot", "sl", "lot abc", "sl -5", "XAUUSD EURUSD", "2004 2005", "lot 0.1 lot 0.2", "!!", "risk 0", "@",
])
def test_bad_input(text):
    with pytest.raises(ToolError):
        p(text)


def test_percent_and_ticket():
    assert parse_percent("50%") == 50 and parse_percent("%25") == 25 and parse_percent("100") == 100
    with pytest.raises(ToolError):
        parse_percent("150%")
    assert parse_ticket("#123") == 123
    with pytest.raises(ToolError):
        parse_ticket("12a")
