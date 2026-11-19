"""Pen-test regressions: deep JSON on /ea/sync, out-of-range / non-finite numbers from the EA."""

import json

from conftest import EA_TOKEN, Env, run
from mt5_trader.core import check_number

BOT_MAGIC = 910001


async def raw_sync(e):
    """Like EASim.sync, but the body is serialised with NaN/Infinity tokens (what a buggy EA could send)."""
    body = e.sim.request_body(e.trader.watch_list())
    r = await e.ea_client.post("/ea/sync", content=json.dumps(body), headers={"X-EA-Token": EA_TOKEN,
                                                                             "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    del e.sim.events[:len(body["events"])]
    e.sim.handle_response(r.json())


def test_deeply_nested_json_is_a_clean_400():
    async def go():
        e = Env()
        body = "[" * 5000 + "]" * 5000
        r = await e.ea_client.post("/ea/sync", content=body, headers={"X-EA-Token": EA_TOKEN,
                                                                      "Content-Type": "application/json"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"
        await e.aclose()
    run(go())


def test_check_number_bounds():
    assert check_number("profit", 12.5) == (True, 12.5)
    assert check_number("profit", 1e308)[0] is False
    assert check_number("profit", float("nan"))[0] is False
    assert check_number("price", -1)[0] is False
    assert check_number("volume", float("inf"))[0] is False
    assert check_number("volume", True)[0] is False
    assert check_number("ticket", 10**18) == (True, 10**18)  # unknown key: untouched
    assert check_number("sl", 0) == (True, 0)


def test_absurd_closed_profit_does_not_poison_pnl_or_limits():
    async def go():
        from test_ui import bot as make_bot
        e = Env(algo_bots=make_bot())
        await e.sync(1)
        e.sim.events.append({"type": "closed", "ticket": 1, "deal": 9001, "symbol": "XAUUSD", "volume": 0.01,
                             "price": 2000.0, "profit": 1e308, "swap": float("nan"), "commission": 0.0,
                             "reason": "sl", "magic": BOT_MAGIC})
        e.sim.events.append({"type": "closed", "ticket": 2, "deal": 9002, "symbol": "XAUUSD", "volume": 0.01,
                             "price": 2000.0, "profit": -5.0, "swap": 0.0, "commission": 0.0,
                             "reason": "sl", "magic": BOT_MAGIC})
        await raw_sync(e)
        assert e.algo.realized_today(BOT_MAGIC) == -5.0  # the absurd deal counts as 0
        closed = [x for x in e.trader.store.recent_events(50) if x["type"] == "order.closed"]
        assert all(abs(float(c["data"].get("profit") or 0)) < 1e12 for c in closed)
        bad = [x for x in e.trader.store.recent_events(50) if x["type"] == "ea.invalid_value"]
        assert bad and set(bad[-1]["data"]["fields"]) <= {"profit", "swap"}
        assert "1e+308" not in str(bad)
        assert e.algo.breach("demo-bot") is None  # loss 5 < limit, kill-switch not tripped by garbage
        await e.aclose()
    run(go())


def test_invalid_account_and_quote_numbers():
    async def go():
        e = Env()
        await e.sync(1)
        assert e.trader.account["balance"] == 10000.0
        e.sim.balance = float("inf")
        e.sim.quotes["XAUUSD"].bid = float("nan")
        await raw_sync(e)
        assert e.trader.account["balance"] == 10000.0  # last good balance kept (daily loss base)
        e.trader.quotes.clear()
        await raw_sync(e)
        assert "XAUUSD" not in e.trader.quotes  # never trade on a NaN price
        await e.aclose()
    run(go())
