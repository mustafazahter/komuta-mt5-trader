"""EA sync protocol end to end: core <-> EA simulator (tests/ea_sim.py)."""

import time

from conftest import EA_TOKEN, Env, run


def test_sync_requires_token_and_protocol():
    async def go():
        e = Env()
        body = e.sim.request_body()
        r = await e.ea_client.post("/ea/sync", json=body)
        assert r.status_code == 401
        r = await e.ea_client.post("/ea/sync", json=body, headers={"X-EA-Token": "wrong-token-123"})
        assert r.status_code == 401
        r = await e.ea_client.post("/ea/sync", json={**body, "protocol": 99}, headers={"X-EA-Token": EA_TOKEN})
        assert r.status_code == 400
        r = await e.ea_client.post("/ea/sync", content=b"{not json", headers={"X-EA-Token": EA_TOKEN})
        assert r.status_code == 400
        r = await e.ea_client.post("/ea/sync", json=body, headers={"X-EA-Token": EA_TOKEN})
        assert r.status_code == 200
        data = r.json()
        assert data["protocol"] == 1 and data["mode"] == "demo" and data["commands"] == []
        assert "XAUUSD" in data["watch"]
        assert e.trader.ea_online()
        st = (await e.ea_client.get("/ea/status")).json()
        assert st["ea_online"] is True and st["last_sync_age_s"] is not None
        assert (await e.ea_client.get("/health")).json()["ok"] is True
    run(go())


def test_market_buy_end_to_end():
    async def go():
        e = Env()
        await e.sync()
        r = await e.call("mt5.buy", {"volume": 0.05, "sl": 1990, "tp": 2050})
        assert r["ok"], r
        res = r["result"]
        assert res["status"] == "done" and res["type"] == "OPEN"
        assert res["result"]["kind"] == "market" and res["result"]["ticket"]
        assert len(e.sim.positions) == 1 and e.sim.positions[0]["volume"] == 0.05
        await e.sync()
        assert e.trader.positions[0]["ticket"] == res["result"]["ticket"]
        opened = e.events("order.opened")
        assert len(opened) == 1 and opened[0]["data"]["volume"] == 0.05
    run(go())


def test_pending_limit_then_fill_and_tp_close():
    async def go():
        e = Env()
        await e.sync()
        r = await e.call("mt5.buy", {"price": 1995, "tp": 2005})
        assert r["ok"], r
        assert r["result"]["order"]["order"] == "limit"
        assert e.sim.orders[0]["type"] == "buy_limit"
        assert e.events("order.opened")[0]["data"]["kind"] == "pending"
        e.sim.set_price("XAUUSD", 1994.5, 1994.8)          # fills the limit
        await e.sync()
        filled = e.events("pending.filled")
        assert len(filled) == 1 and filled[0]["data"]["price"] == 1995
        e.sim.set_price("XAUUSD", 2006, 2006.3)            # TP hit
        await e.sync()
        closed = e.events("order.closed")
        assert len(closed) == 1 and closed[0]["data"]["reason"] == "tp"
        assert e.trader.positions == [] and e.trader.orders == []
    run(go())


def test_sell_stop_auto_selected():
    async def go():
        e = Env()
        await e.sync()
        r = await e.call("mt5.sell", {"price": 1980})
        assert r["ok"] and r["result"]["order"]["order"] == "stop"
        assert e.sim.orders[0]["type"] == "sell_stop"
    run(go())


def test_close_partial_modify_breakeven_cancel_close_all():
    async def go():
        e = Env()
        await e.sync()
        await e.call("mt5.buy", {"volume": 0.1})
        await e.call("mt5.buy", {"price": 1990})
        await e.sync()
        ticket = e.trader.positions[0]["ticket"]
        order = e.trader.orders[0]["ticket"]

        r = await e.call("mt5.close", {"ticket": ticket, "percent": 50})
        assert r["ok"] and r["result"]["type"] == "CLOSE_PARTIAL", r
        await e.sync()
        assert e.trader.positions[0]["volume"] == 0.05

        r = await e.call("mt5.modify", {"ticket": ticket, "sl": 1980, "tp": 2100})
        assert r["ok"], r
        await e.sync()
        assert e.trader.positions[0]["sl"] == 1980 and e.trader.positions[0]["tp"] == 2100

        r = await e.call("mt5.breakeven", {"ticket": ticket})
        assert r["ok"], r
        await e.sync()
        assert e.trader.positions[0]["sl"] == e.trader.positions[0]["price_open"]

        r = await e.call("mt5.cancel", {"ticket": order})
        assert r["ok"], r
        await e.sync()
        assert e.trader.orders == []

        r = await e.call("mt5.close_all", {})
        assert r["ok"], r
        await e.sync()
        assert e.trader.positions == []
        assert len(e.events("order.closed")) == 2  # partial + final
    run(go())


def test_ea_rejection_becomes_tool_error_and_event():
    async def go():
        e = Env()
        await e.sync()
        e.sim.quotes["XAUUSD"].volume_max = 100
        # close a ticket that the core believes exists but the EA does not have
        e.trader.positions = [{"ticket": 999, "symbol": "XAUUSD", "type": "buy", "volume": 0.1}]
        r = await e.call("mt5.close", {"ticket": 999})
        assert not r["ok"] and r["error"]["code"] == "ea_rejected"
        assert e.events("order.error")[0]["data"]["reason"] == "rejected"
    run(go())


def test_lost_response_is_resent_and_applied_once():
    async def go():
        e = Env()
        await e.sync()
        first = await e.stack.call("mt5.buy", {"volume": 0.02})
        e.sim.drop_next_response = True   # EA never sees the response with the command
        r = await e.run(e.stack.call("mt5.buy", {"volume": 0.02}, confirm_id=first["confirm_id"]))
        assert r["ok"] and r["result"]["status"] == "done"
        assert len(e.sim.positions) == 1
        assert list(e.sim.applied_count.values()) == [1]
    run(go())


def test_lost_ack_is_reacked_not_reexecuted():
    async def go():
        e = Env()
        await e.sync()
        cmd = e.trader.store.add_command("OPEN", {"symbol": "XAUUSD", "direction": "buy", "order": "market",
                                                  "volume": 0.01, "price": 0, "sl": 0, "tp": 0,
                                                  "max_deviation": 2.0}, ttl_s=30)
        await e.sync()                      # EA executes, ack queued
        assert e.sim.applied_count == {cmd["cmd_id"]: 1}
        e.sim.events.clear()                # ack lost (e.g. EA restarted with an empty event file)
        await e.sync(2)                     # core resends (status sent), EA re-acks from its cmd store
        assert e.trader.store.get_command(cmd["cmd_id"])["status"] == "done"
        assert e.sim.applied_count == {cmd["cmd_id"]: 1}
    run(go())


def test_events_resent_after_failed_sync_are_emitted_once():
    async def go():
        e = Env()
        await e.sync()
        await e.call("mt5.buy", {"volume": 0.01})
        e.sim.set_price("XAUUSD", 1900, 1900.3)
        e.sim.positions[0]["sl"] = 0
        e.sim._close(e.sim.positions[0], 0.01, 1900, "manual")
        e.sim.drop_next_response = True
        await e.sync()                      # core sees the closed event, EA keeps it queued
        await e.sync()                      # sent again
        assert len(e.events("order.closed")) == 1
    run(go())


def test_queued_command_expires_when_ea_is_away():
    async def go():
        e = Env()
        await e.sync()
        cmd = e.trader.store.add_command("CLOSE_ALL", {"symbol": ""}, ttl_s=30)
        e.trader.store._db.execute("UPDATE commands SET expires_at=? WHERE cmd_id=?", (time.time() - 1, cmd["cmd_id"]))
        data = await e.sync()
        assert data["commands"] == []
        assert e.trader.store.get_command(cmd["cmd_id"])["status"] == "expired"
        assert e.events("order.error")[-1]["data"]["reason"] == "expired"
    run(go())


def test_ea_refuses_expired_command():
    async def go():
        e = Env()
        await e.sync()
        e.sim.handle_response({"mode": "demo", "commands": [{"cmd_id": 1, "type": "CLOSE_ALL",
                                                             "expires_at": int(time.time()) - 5}]})
        assert e.sim.events[-1] == {"type": "ack", "cmd_id": 1, "ok": False, "message": "command expired"}
    run(go())


def test_price_tool_uses_watch_list():
    async def go():
        e = Env()
        e.sim.set_price("EURUSD", 1.1, 1.1002)
        await e.sync()
        r = await e.run(e.stack.call("mt5.price", {"symbol": "eurusd"}))
        assert r["ok"] and r["result"]["symbol"] == "EURUSD" and r["result"]["bid"] == 1.1
        assert "EURUSD" in e.trader.watch_list()
    run(go())
