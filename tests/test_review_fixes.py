"""Regression tests for the independent review findings."""

import pytest

from stack_kit import ToolError

from conftest import ROOT, Env, run
from ea_sim import SimQuote, join_id, split_id
from mt5_trader.parser import parse_open
from mt5_trader.sizing import SymbolSpec, loss_at_sl, risk_lot


def test_chart_id_lock_roundtrip_needs_two_halves():
    cid = 133264412435452046
    assert int(float(cid)) != cid                      # one double loses it (the old bug)
    hi, lo = split_id(cid)
    assert hi < 2 ** 32 and lo < 2 ** 32 and join_id(hi, lo) == cid
    assert join_id(*split_id(-5)) == -5
    src = (ROOT / "mt5" / "KomutaBridgeEA.mq5").read_text()
    assert "GlobalVariableSetOnCondition(name, 1.0, 0.0)" in src
    assert '"_hi"' in src and '"_lo"' in src and "(long)GlobalVariableGet(name)" not in src


def test_suffix_symbols_keep_case_and_match_case_insensitively():
    async def go():
        e = Env()
        e.sim.set_price("XAUUSDm", 2000.0, 2000.3)
        await e.sync()
        p = await e.run(e.stack.call("mt5.price", {"symbol": "xauusdm"}))   # EA reports the broker spelling
        assert p["result"]["symbol"] == "XAUUSDm"
        assert e.trader.resolve_symbol("xauusdm") == "XAUUSDm"
        assert e.trader.resolve_symbol("XAUUSDM") == "XAUUSDm"
        assert e.trader.resolve_symbol("eurusdc") == "eurusdc"      # unknown: as typed, never upper-cased
        r = await e.call("mt5.buy", {"symbol": "xauusdm", "volume": 0.01})
        assert r["ok"] and e.sim.positions[0]["symbol"] == "XAUUSDm"
        await e.sync()
        assert (await e.stack.call("mt5.positions", {"symbol": "xauusdm"}))["result"]["count"] == 1
        r = await e.call("mt5.close_all", {"symbol": "xauusdM"})
        assert r["ok"], r
        await e.sync()
        assert e.trader.positions == []
    run(go())


def test_close_all_unknown_symbol_is_an_error():
    async def go():
        e = Env()
        await e.sync()
        await e.call("mt5.buy", {"volume": 0.01})
        await e.sync()
        r = await e.stack.call("mt5.close_all", {"symbol": "EURUSD"})
        assert r["error"]["code"] == "not_found"
        # EA side mirror: a symbol that matches nothing is not reported as success
        e.sim.handle_response({"mode": "demo", "commands": [{"cmd_id": 5, "type": "CLOSE_ALL", "symbol": "EURUSD"}]})
        assert e.sim.events[-1]["ok"] is False and "no positions for symbol" in e.sim.events[-1]["message"]
        src = (ROOT / "mt5" / "KomutaBridgeEA.mq5").read_text()
        assert '"no positions for symbol "' in src
    run(go())


def test_risk_uses_tick_value_loss_when_reported():
    spec = SymbolSpec("X", tick_size=0.01, tick_value=1.0, tick_value_loss=1.25)
    assert risk_lot(10_000, 1, 2000, 1990, spec) == 0.08      # 100 / (1000 * 1.25)
    assert loss_at_sl(0.1, 2000, 1990, spec) == pytest.approx(125.0)
    old = SymbolSpec("X", tick_size=0.01, tick_value=1.0)       # older EA: no tick_value_loss
    assert risk_lot(10_000, 1, 2000, 1990, old) == 0.1

    async def go():
        e = Env()
        e.sim.quotes["XAUUSD"] = SimQuote("XAUUSD", 2000.0, 2000.3, tick_value_loss=2.0)
        await e.sync()
        r = await e.stack.call("mt5.buy", {"risk_percent": 1, "sl": 1990})
        assert "0.04 lot" in r["preview"]                       # 100 / (1030 ticks * 2.0)
        assert "tick_value_loss" in (ROOT / "mt5" / "KomutaBridgeEA.mq5").read_text()
    run(go())


def test_netting_position_ticket_from_deal():
    src = (ROOT / "mt5" / "KomutaBridgeEA.mq5").read_text()
    assert "HistoryDealGetInteger(dealTicket, DEAL_POSITION_ID)" in src


def test_sent_command_not_failed_by_mode_check_and_late_ack_counts():
    async def go():
        e = Env()
        await e.sync()
        cmd = e.trader.store.add_command("CLOSE_ALL", {"symbol": ""}, ttl_s=30)
        e.sim.drop_next_response = True
        await e.sync()                         # delivered (status sent); EA response lost
        assert e.trader.store.get_command(cmd["cmd_id"])["status"] == "sent"
        e.sim.trade_mode = "real"              # account switched before the ack arrived
        data = await e.sync()
        assert data["commands"] == []          # not resent ...
        assert e.trader.store.get_command(cmd["cmd_id"])["status"] == "sent"   # ... and not marked failed
        assert e.events("order.error") == []
        # the EA's real ack (from its earlier execution) still settles it
        e.sim.events.append({"type": "ack", "cmd_id": cmd["cmd_id"], "ok": True, "message": ""})
        await e.sync()
        assert e.trader.store.get_command(cmd["cmd_id"])["status"] == "done"
    run(go())


@pytest.mark.parametrize("text", ["altin tp inf", "sl 1e309", "lot nan", "risk inf"])
def test_parser_rejects_non_finite(text):
    with pytest.raises(ToolError):
        parse_open(text.split())


def test_idempotency_key_prevents_double_order():
    async def go():
        e = Env()
        await e.sync()
        body = {"args": {"volume": 0.01}, "confirmed": True, "idempotency_key": "tv-alarm-1"}
        r1 = (await e.run(e.bridge.post("/bridge/call/mt5.buy", json=body))).json()
        assert r1["ok"] and r1["result"]["status"] == "done"
        r2 = (await e.run(e.bridge.post("/bridge/call/mt5.buy", json=body))).json()
        assert r2.get("idempotent_replay") is True
        assert len(e.sim.positions) == 1
        other = {**body, "args": {"volume": 0.02}}
        r3 = await e.bridge.post("/bridge/call/mt5.buy", json=other)
        assert r3.status_code == 409 and r3.json()["error"]["code"] == "idempotency_conflict"
    run(go())


def test_open_bridge_example_does_not_publish_vnc():
    import re
    text = re.sub(r"#.*", "", (ROOT / "examples" / "komuta-kopru-acik.yaml").read_text())
    assert "containerPort: 3000" not in text and "containerPort: 8081" in text
    for f in ["komuta.yaml", *[p.relative_to(ROOT).as_posix() for p in (ROOT / "examples").glob("*.yaml")]]:
        t = (ROOT / f).read_text()
        if "storage:" in t:
            assert re.search(r"plan: Small\b", t), f
