"""EA review (lower half of KomutaBridgeEA.mq5): every finding mirrored in the core / EA simulator.

The EA itself cannot be compiled on this machine; each test also checks that the matching guard exists in the
MQL source so the mirror and the EA do not drift apart silently.
"""

import time
from pathlib import Path

import pytest

from conftest import ROOT, Env, run
from ea_sim import take_instance_lock, template_mismatch
from mt5_trader.algo import BotSpec, build_template, template_problem
from mt5_trader.config import ConfigError, Settings
from test_algo import bot, confirmed

EA = (ROOT / "mt5" / "KomutaBridgeEA.mq5").read_text(encoding="utf-8")
MAGIC = 910001
FUTURE = 9999999999


async def start_bot(e, name="demo-bot"):
    await confirmed(e, "mt5.bot_start", {"name": name})
    await e.sync(2)
    assert e.algo.state[name]["state"] == "running", e.algo.state


# ------------------------------------------------------------------ 1) closing magic / loss attribution
def test_1_kill_close_with_legacy_bridge_magic_still_counts_bot_loss():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        e.sim.legacy_close_magic = True          # old EA: closing deal written with the bridge magic, no position_magic
        await e.sync()
        await start_bot(e)
        p = e.sim.bot_open(MAGIC, volume=0.02)
        await e.sync(2)                          # core sees the bot position (ticket -> magic map)
        e.sim.set_profit(p["ticket"], -900)      # breach -> kill-switch -> CLOSE_ALL magic
        await e.sync(4)
        assert e.algo.state["demo-bot"]["state"] == "killed"
        assert not [x for x in e.sim.positions if x["magic"] == MAGIC]
        closed = e.events("order.closed")
        assert closed and closed[-1]["data"]["magic"] == e.sim.magic        # deal magic is the bridge magic...
        assert e.algo.realized_today(MAGIC) == -900.0                       # ...but the loss is the bot's
        await e.aclose()
    run(go())


def test_1_closed_event_position_magic_attribution():
    e = Env(algo_bots={"demo-bot": bot()})
    e.algo.on_closed({"ticket": 1, "magic": e.settings.magic, "position_magic": MAGIC, "profit": -12.5})
    e.algo.on_closed({"ticket": 2, "magic": 0, "profit": -1.0})               # unknown position: not counted
    assert e.algo.realized_today(MAGIC) == -12.5
    assert "PositionGetInteger(POSITION_MAGIC)" in EA and "position_magic" in EA
    assert "req.magic        = (ulong)PositionGetInteger(POSITION_MAGIC)" in EA


def test_1_new_ea_close_reports_both_magics():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        await start_bot(e)
        p = e.sim.bot_open(MAGIC, volume=0.01)
        e.sim.set_profit(p["ticket"], -3.0)
        await e.sync(2)
        await confirmed(e, "mt5.bot_stop", {"name": "demo-bot", "close_positions": True})
        await e.sync(2)
        ev = e.events("order.closed")[-1]["data"]
        assert ev["magic"] == MAGIC and ev["position_magic"] == MAGIC
        assert e.algo.realized_today(MAGIC) == -3.0
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ 2) instance lock race
def test_2_lock_contender_waits_for_the_owner_write():
    gv = {"flag": 1.0}                                   # winner took the flag, owner not written yet
    winner = 133264412435452046

    def sleep():
        gv["owner"] = winner                             # the winner's WriteLockOwner lands meanwhile

    assert take_instance_lock(gv, me=42, alive=lambda c: c == winner, sleep=sleep) is False
    assert gv["owner"] == winner                         # never overwritten -> no second copy


def test_2_lock_taken_over_from_dead_or_silent_owner():
    gv = {"flag": 1.0, "owner": 7}
    assert take_instance_lock(gv, me=42, alive=lambda c: False, sleep=lambda: None) is True
    gv2 = {"flag": 1.0}                                  # winner died before writing: take over after waiting
    steps = []
    assert take_instance_lock(gv2, me=42, alive=lambda c: True, sleep=lambda: steps.append(1)) is True
    assert len(steps) == 10
    assert "LOCK_OWNER_WAIT_STEPS && owner == 0" in EA


# ------------------------------------------------------------------ 3) bot policy (account / mode change)
def test_3_account_change_closes_bot_charts_and_stops_bots():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        notes = []
        e.algo.notifier = notes.append
        await e.sync()
        await start_bot(e)
        e.sim.acct_key = "999|Other-Server|demo"         # EA saw a different account last time
        await e.sync(3)
        assert not [c for c in e.sim.charts if c.get("bot")]
        assert e.algo.state["demo-bot"]["state"] == "stopped"
        assert "hesap/mod" in e.algo.state["demo-bot"]["reason"]
        assert any("bot grafiklerini kapattı" in n for n in notes)
        assert [x for x in e.trader.store.recent_events(50) if x["type"] == "ea.bots_stopped"]
        await e.aclose()
    run(go())


def test_3_mode_not_allowing_trading_closes_bot_charts_on_ea_side():
    e = Env()
    e.sim.charts.append({"id": "1", "symbol": "XAUUSD", "timeframe": "H1", "expert": "X", "bot": "b", "self": False})
    e.sim.charts.append({"id": "2", "symbol": "XAUUSD", "timeframe": "H1", "expert": "", "bot": "", "self": False})
    e.sim.handle_response({"mode": "dry", "commands": []})
    assert [c["id"] for c in e.sim.charts] == ["2"]      # user chart untouched
    assert e.sim.events[-1]["type"] == "bots_stopped" and e.sim.events[-1]["bots"] == ["b"]
    assert 'EnforceBotPolicy("bridge EA (re)started' in EA and "CheckBotPolicy();" in EA


def test_3_killed_bot_stays_killed_after_bots_stopped():
    e = Env(algo_bots={"demo-bot": bot()})
    e.algo.set_state("demo-bot", "killed", reason="limit")
    e.algo.on_event({"type": "bots_stopped", "bots": ["demo-bot"], "reason": "mode"})
    assert e.algo.state["demo-bot"]["state"] == "killed"


# ------------------------------------------------------------------ 4) template validation
def test_4_template_must_load_declared_expert_and_magic():
    b = bot(inputs={"MagicNumber": MAGIC, "Lots": 0.01})
    tpl = build_template(b, "XAUUSD", "H1")
    assert template_problem(tpl, b.expert_name, MAGIC) is None
    assert template_mismatch(tpl, b.expert_name, MAGIC) == ""
    assert "magic" in template_problem(tpl, b.expert_name, 123).lower()
    assert template_problem(tpl, "OtherEA", MAGIC)
    assert template_problem(tpl, "", MAGIC)
    assert template_mismatch(tpl, b.expert_name, 123) and template_mismatch(tpl, "OtherEA", MAGIC)


def test_4_bot_with_mismatched_magic_input_cannot_start():
    async def go():
        e = Env(algo_bots={"demo-bot": bot(inputs={"MagicNumber": 123})})
        await e.sync()
        r = await e.stack.call("mt5.bot_start", {"name": "demo-bot"})
        assert r["error"]["code"] == "invalid_bot"
        await e.aclose()
    run(go())


def test_4_ea_refuses_attach_without_expert():
    e = Env()
    e.sim.bot_magics = {MAGIC}
    e.sim.handle_response({"mode": "demo", "bot_magics": [MAGIC], "commands": [
        {"expires_at": FUTURE, "cmd_id": 1, "type": "ATTACH_EA", "bot": "x", "symbol": "XAUUSD", "timeframe": "H1",
         "magic": MAGIC, "expert": "", "template": "<chart>\nname=X\n</chart>"}]})
    ack = [ev for ev in e.sim.events if ev["type"] == "ack"][-1]
    assert ack["ok"] is False and "expert" in ack["message"]
    assert 'name != "" && g_verExperts[i] != "" && name == g_verExperts[i]' in EA


# ------------------------------------------------------------------ 5) DETACH only our charts
def test_5_detach_refuses_foreign_chart():
    e = Env()
    e.sim.charts.append({"id": "555", "symbol": "XAUUSD", "timeframe": "H1", "expert": "Other", "bot": "", "self": False})
    e.sim.handle_response({"mode": "demo", "commands": [
        {"expires_at": FUTURE, "cmd_id": 1, "type": "DETACH_EA", "bot": "x", "chart_id": "555"}]})
    ack = [ev for ev in e.sim.events if ev["type"] == "ack"][-1]
    assert ack["ok"] is False and "not opened by this EA" in ack["message"]
    assert any(c["id"] == "555" for c in e.sim.charts)
    assert "!IsMappedChart(given)" in EA


# ------------------------------------------------------------------ 6) netting + foreign position
def test_6_netting_refuses_open_over_foreign_position():
    async def go():
        e = Env()
        e.sim.margin_mode = "netting"
        manual = e.sim._new_position("XAUUSD", "sell", 0.10, 2000.0, 0.0, 0.0)
        manual["magic"] = 0                                                    # opened by hand
        await e.sync()
        r = await e.call("mt5.buy", {"volume": 0.01})
        assert r["ok"] is False and "netting_foreign_position" in r["error"]["message"]
        assert [p["magic"] for p in e.sim.positions] == [0]
        assert "netting_foreign_position" in EA
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ 7) partial larger than the position
def test_7_partial_close_larger_than_position_is_an_error():
    e = Env()
    p = e.sim.bot_open(e.sim.magic, volume=0.02)
    e.sim.handle_response({"mode": "demo", "commands": [
        {"expires_at": FUTURE, "cmd_id": 1, "type": "CLOSE_PARTIAL", "ticket": p["ticket"], "volume": 0.05}]})
    assert e.sim.events[-1]["ok"] is False and "exceeds position volume" in e.sim.events[-1]["message"]
    assert len(e.sim.positions) == 1
    assert '"partial volume " + DoubleToString(v, VolDigitsS(sym)) + " exceeds position volume' in EA


# ------------------------------------------------------------------ 8) expires_at mandatory, result before ack
def test_8_command_without_expiry_is_refused_and_core_always_sends_it():
    async def go():
        e = Env()
        e.sim.handle_response({"mode": "demo", "commands": [{"cmd_id": 1, "type": "CLOSE_ALL"}]})
        assert e.sim.events[-1]["message"] == "command without expires_at refused"
        e.trader.store.add_command("CLOSE_ALL", {"symbol": ""}, ttl_s=30)
        resp = e.trader.handle_sync(e.sim.request_body())
        assert resp["commands"] and all(int(c["expires_at"]) > time.time() for c in resp["commands"])
        assert '"command without expires_at refused"' in EA
        await e.aclose()
    run(go())


def test_8_result_event_is_queued_before_the_ack():
    e = Env()
    e.sim.handle_response({"mode": "demo", "commands": [
        {"expires_at": FUTURE, "cmd_id": 9, "type": "OPEN", "symbol": "XAUUSD", "direction": "buy",
         "order": "market", "volume": 0.01, "price": 0, "sl": 0, "tp": 0}]})
    assert [ev["type"] for ev in e.sim.events] == ["opened", "ack"]
    i_extra = EA.index("      PushEvent(extra);\n   RecordCmd(cmdId, ok ? CMD_OK : CMD_FAILED);")
    assert i_extra > 0


# ------------------------------------------------------------------ 9) stop-limit modify refused
def test_9_stop_limit_modify_refused():
    e = Env()
    e.sim.orders.append({"ticket": 7, "symbol": "XAUUSD", "type": "buy_stop_limit", "volume": 0.01, "price": 2010.0,
                         "sl": 0.0, "tp": 0.0, "magic": e.sim.magic, "time": 0})
    e.sim.handle_response({"mode": "demo", "commands": [
        {"expires_at": FUTURE, "cmd_id": 1, "type": "MODIFY", "ticket": 7, "sl": 1990.0}]})
    assert e.sim.events[-1]["ok"] is False and "stop-limit" in e.sim.events[-1]["message"]
    assert "ORDER_TYPE_BUY_STOP_LIMIT || otype == ORDER_TYPE_SELL_STOP_LIMIT" in EA


# ------------------------------------------------------------------ 10) bot chart cap, persistent verification
def test_10_at_most_eight_bots():
    async def go():
        bots = {f"b{i}": bot(name=f"b{i}", folder=f"b{i}", magic=910100 + i) for i in range(9)}
        e = Env(algo_bots=bots)
        await e.sync()
        for i in range(8):
            e.algo.set_state(f"b{i}", "running", kind="bot")
        r = await e.stack.call("mt5.bot_start", {"name": "b8"})
        assert r["error"]["code"] == "too_many_bots"
        await e.aclose()
    run(go())


def test_10_ea_side_cap_and_persistent_verification():
    e = Env()
    for i in range(8):
        e.sim.charts.append({"id": str(i), "symbol": "XAUUSD", "timeframe": "H1", "expert": "X", "bot": f"b{i}",
                             "self": False})
    e.sim.bot_magics = {MAGIC}
    tpl = build_template(bot(), "XAUUSD", "H1")
    e.sim.handle_response({"mode": "demo", "bot_magics": [MAGIC], "commands": [
        {"expires_at": FUTURE, "cmd_id": 1, "type": "ATTACH_EA", "bot": "new", "symbol": "XAUUSD", "timeframe": "H1",
         "magic": MAGIC, "expert": bot().expert_name, "template": tpl}]})
    ack = [ev for ev in e.sim.events if ev["type"] == "ack"][-1]
    assert ack["ok"] is False and "max 8" in ack["message"]
    assert "#define MAX_BOT_CHARTS        8" in EA and "LoadVerifications();" in EA and "SaveVerifications();" in EA


# ------------------------------------------------------------------ 11) stale verification after DETACH
def test_11_attach_failed_after_stop_does_not_change_state():
    e = Env(algo_bots={"demo-bot": bot()})
    e.algo.set_state("demo-bot", "stopped", reason="kullanıcı durdurdu")
    e.algo.on_event({"type": "ea_attach_failed", "bot": "demo-bot", "chart_id": "1", "reason": "chart closed"})
    assert e.algo.state["demo-bot"]["state"] == "stopped"
    detach = EA[EA.index("bool ExecDetach("):EA.index("void CheckAttachVerifications()")]
    assert "RemoveVerFor(bot, given);" in detach


# ------------------------------------------------------------------ 12) breakeven only the explicit magic
def test_12_breakeven_only_touches_the_bridge_magic_by_default():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        mine = e.sim.bot_open(e.sim.magic, volume=0.01)
        theirs = e.sim.bot_open(MAGIC, volume=0.01)
        e.sim.set_price("XAUUSD", 2010.0, 2010.3)
        await e.sync()
        r = await e.call("mt5.breakeven", {})
        assert r["ok"], r
        assert next(p for p in e.sim.positions if p["ticket"] == mine["ticket"])["sl"] > 0
        assert next(p for p in e.sim.positions if p["ticket"] == theirs["ticket"])["sl"] == 0.0
        r = await e.call("mt5.breakeven", {"ticket": theirs["ticket"]})
        assert r["ok"] is False and "not of magic" in r["error"]["message"]
        assert "CollectMagicPositions(tickets, \"\", beMagic)" in EA
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ 13) max_deviation bound
def test_13_max_deviation_bounded():
    with pytest.raises(ConfigError):
        Settings(max_deviation_points=300).validate()
    Settings(max_deviation_points=200).validate()
    e = Env()
    e.sim.handle_response({"mode": "demo", "commands": [
        {"expires_at": FUTURE, "cmd_id": 1, "type": "OPEN", "symbol": "XAUUSD", "direction": "buy", "order": "market",
         "volume": 0.01, "price": 0, "sl": 0, "tp": 0, "max_deviation": 3.0}]})   # 300 points at point 0.01
    assert e.sim.events[-1]["ok"] is False and "200 points" in e.sim.events[-1]["message"]
    assert "MAX_OPEN_DEVIATION_PTS 200" in EA


# ------------------------------------------------------------------ 14) dropped events are reported
def test_14_dropped_events_reported_and_alerted():
    async def go():
        e = Env()
        notes = []
        e.algo.notifier = notes.append
        e.sim.max_events = 3
        for i in range(5):
            e.sim.push({"type": "error", "cmd_id": 0, "message": f"m{i}", "time": i})
        assert e.sim.events_dropped == 2
        await e.sync()
        assert e.sim.events_dropped == 0
        assert [x for x in e.trader.store.recent_events(20) if x["type"] == "ea.events_dropped"][0]["data"]["count"] == 2
        assert any("2 olay kayboldu" in n for n in notes)
        assert '"\\"events_dropped\\":" + JsonInt(g_eventsDropped)' in EA or "events_dropped" in EA
        await e.aclose()
    run(go())
