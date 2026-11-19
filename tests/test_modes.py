"""MODE guards: demo / dry / live (+LIVE_ACK) / locked, on both sides (core and EA)."""

import pytest

from stack_kit import ToolError

from conftest import Env, run
from mt5_trader.config import ConfigError, Settings


def test_demo_refuses_real_account_in_core():
    async def go():
        e = Env(mode="demo", account="real")
        await e.sync()
        r = await e.stack.call("mt5.buy", {"volume": 0.01})
        assert not r["ok"] and r["error"]["code"] == "not_demo_account"
        assert e.sim.positions == []
    run(go())


def test_demo_core_never_sends_to_real_account_even_if_queued():
    async def go():
        e = Env(mode="demo", account="real")
        await e.sync()
        cmd = e.trader.store.add_command("CLOSE_ALL", {"symbol": ""}, ttl_s=30)
        data = await e.sync()
        assert data["commands"] == []
        assert e.trader.store.get_command(cmd["cmd_id"])["status"] == "failed"
    run(go())


def test_ea_side_refuses_demo_mode_on_real_account():
    sim_env = Env(account="real")
    sim_env.sim.handle_response({"mode": "demo", "live_ack": False, "commands": [
        {"expires_at": 9999999999, "cmd_id": 7, "type": "OPEN", "symbol": "XAUUSD", "direction": "buy", "order": "market",
         "volume": 0.01, "price": 0, "sl": 0, "tp": 0}]})
    assert sim_env.sim.positions == []
    assert sim_env.sim.events[-1]["ok"] is False and "refused" in sim_env.sim.events[-1]["message"]


def test_ea_side_refuses_live_without_ack_and_dry():
    e = Env(account="real")
    for mode, ack in (("live", False), ("dry", False), ("locked", False), (None, False)):
        e.sim.events.clear()
        e.sim.handle_response({"mode": mode, "live_ack": ack, "commands": [
            {"expires_at": 9999999999, "cmd_id": hash(str(mode)) & 0xFFFF, "type": "CLOSE_ALL"}]})
        assert e.sim.events[0]["ok"] is False


def test_dry_mode_records_but_never_sends():
    async def go():
        e = Env(mode="dry")
        await e.sync()
        r = await e.call("mt5.buy", {"volume": 0.01})
        assert r["ok"] and r["result"]["status"] == "dry"
        data = await e.sync()
        assert data["commands"] == [] and data["mode"] == "dry"
        assert e.sim.positions == []
        cmd = e.trader.store.recent_commands(1)[0]
        assert cmd["status"] == "dry" and cmd["type"] == "OPEN"
    run(go())


def test_dry_mode_works_without_ea():
    async def go():
        e = Env(mode="dry")
        r = await e.call("mt5.sell", {"volume": 0.02})
        assert r["ok"] and r["result"]["status"] == "dry"
    run(go())


def test_live_without_ack_is_locked():
    async def go():
        e = Env(mode="live", account="real")
        await e.sync()
        assert e.settings.effective_mode == "locked"
        r = await e.stack.call("mt5.buy", {"volume": 0.01})
        assert not r["ok"] and r["error"]["code"] == "live_not_acknowledged"
        data = await e.sync()
        assert data["mode"] == "locked" and data["live_ack"] is False
    run(go())


def test_live_with_wrong_ack_is_locked():
    assert Settings(mode="live", live_ack="yes").effective_mode == "locked"
    assert Settings(mode="live", live_ack="i-accept-the-risk").effective_mode == "locked"


def test_live_with_ack_trades_on_real_account():
    async def go():
        e = Env(mode="live", live_ack="I-ACCEPT-THE-RISK", account="real")
        await e.sync()
        r = await e.call("mt5.buy", {"volume": 0.01})
        assert r["ok"] and r["result"]["status"] == "done"
        assert len(e.sim.positions) == 1
    run(go())


def test_invalid_mode_is_locked():
    async def go():
        e = Env(mode="paper")
        await e.sync()
        r = await e.stack.call("mt5.buy", {"volume": 0.01})
        assert r["error"]["code"] == "mode_invalid"
    run(go())


def test_ea_offline_refuses():
    async def go():
        e = Env()
        r = await e.stack.call("mt5.buy", {"volume": 0.01})
        assert r["error"]["code"] == "ea_offline"
    run(go())


def test_risk_rules_max_lot_and_risk():
    async def go():
        e = Env(max_lot=0.5, max_risk_percent=2)
        await e.sync()
        r = await e.stack.call("mt5.buy", {"volume": 0.6})
        assert r["error"]["code"] == "risk_max_lot"
        r = await e.stack.call("mt5.buy", {"risk_percent": 3, "sl": 1990})
        assert r["error"]["code"] == "risk_max_percent"
        # 0.5 lot with SL 10 away = 500 USD = 5% of 10000 -> blocked
        r = await e.stack.call("mt5.buy", {"volume": 0.5, "sl": 1990})
        assert r["error"]["code"] == "risk_max_percent"
        r = await e.stack.call("mt5.buy", {"risk_percent": 1, "sl": 1990})
        assert r["needs_confirmation"] and "0.09 lot" in r["preview"]  # entry = ask 2000.3, SL 10.3 away
    run(go())


def test_ea_host_must_be_loopback():
    with pytest.raises(ConfigError):
        Settings(ea_host="0.0.0.0").validate()
    Settings(ea_host="127.0.0.1").validate()
    Settings(ea_host="::1").validate()


def test_mode_cannot_be_changed_by_tools():
    e = Env()
    names = {t["name"] for t in e.stack.manifest()["tools"]}
    assert not any("mode" in n for n in names)
    with pytest.raises(ToolError):
        e.trader.resolve_symbol("bad symbol!")
