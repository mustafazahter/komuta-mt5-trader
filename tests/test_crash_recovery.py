"""Crash / restart recovery and the automation stop-loss rule (owner's decisions).

* SL matrix: strategies (BOT_REQUIRE_SL) and bridge/MCP/plugin callers (BRIDGE_REQUIRE_SL) need an SL; the panel
  registry and Telegram commands (a person) never do.
* Restart report at the first EA sync: mode, units with open positions (running + stopped, profit + loss, limit
  status), positions closed while down, expired / unknown commands (never executed late), "no downtime activity".
* Stopped units over a limit: high-priority alert + reminder cadence, never auto-closed.
* Reconcile of unknown commands, kill-switch cleanup resumed after a restart, stale commands never delivered late.
"""

import asyncio
import time

import pytest

from conftest import Env, run
from mt5_trader.algo import BotSpec, StrategyDef
from mt5_trader.config import Settings
from mt5_trader.db import Store
from mt5_trader.origin import current_human, human_channel
from test_telegram import FakeTelegram, make, msg, press, wait_buttons
from test_ui import UI

BOT_MAGIC = 930001
STRAT_MAGIC = 930002
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


class Clock:
    def __init__(self, t=2_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def grid_bot(**kw) -> dict:
    d = dict(name="grid", ea_file="GridEA.ex5", symbol="XAUUSD", timeframe="H1", magic=BOT_MAGIC,
             limits={"max_lot": 0.1, "max_positions": 3, "daily_loss_percent": 1}, folder="grid")
    d.update(kw)
    return {d["name"]: BotSpec(**d)}


def trend_strategy(on_bar=None) -> dict:
    async def default(ctx, bars):
        return None
    return {"trend": StrategyDef(name="trend", symbols=["XAUUSD"], timeframe="H1", func=on_bar or default,
                                 magic=STRAT_MAGIC, bars=20,
                                 limits={"max_lot": 0.1, "max_positions": 3, "daily_loss_percent": 1})}


def sl_env(**kw) -> Env:
    """Production defaults for the SL rule (conftest turns it off for the older tests)."""
    kw.setdefault("bot_require_sl", True)
    kw.setdefault("bridge_require_sl", True)
    return Env(**kw)


async def confirmed(e, tool, args):
    first = await e.stack.call(tool, args)
    assert first.get("needs_confirmation"), first
    return await e.run(e.stack.call(tool, args, confirm_id=first["confirm_id"]))


def notes_of(e) -> list:
    notes: list = []
    e.algo.notifier = notes.append
    return notes


# ================================================================== 1. SL rule

def test_settings_defaults_and_env_switches(monkeypatch):
    s = Settings()
    assert s.bot_require_sl is True and s.bridge_require_sl is True and s.limit_breach_reminder_min == 60
    for k in ("BOT_REQUIRE_SL", "BRIDGE_REQUIRE_SL", "LIMIT_BREACH_REMINDER_MIN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EA_TOKEN", "ea-token-12345678")
    s = Settings.from_env()
    assert (s.bot_require_sl, s.bridge_require_sl, s.limit_breach_reminder_min) == (True, True, 60.0)
    monkeypatch.setenv("BOT_REQUIRE_SL", "false")
    monkeypatch.setenv("BRIDGE_REQUIRE_SL", "0")
    monkeypatch.setenv("LIMIT_BREACH_REMINDER_MIN", "0")
    s = Settings.from_env()
    assert (s.bot_require_sl, s.bridge_require_sl, s.limit_breach_reminder_min) == (False, False, 0.0)
    monkeypatch.setenv("LIMIT_BREACH_REMINDER_MIN", "-5")
    with pytest.raises(ValueError):
        Settings.from_env()
    from mt5_trader.runtime_config import NEVER_EDITABLE
    assert {"BOT_REQUIRE_SL", "BRIDGE_REQUIRE_SL", "LIMIT_BREACH_REMINDER_MIN"} <= NEVER_EDITABLE


def test_human_marker_is_scoped_and_only_for_known_channels():
    assert current_human() is None
    with human_channel("panel"):
        assert current_human() == "panel"
        with human_channel("telegram"):
            assert current_human() == "telegram"
        assert current_human() == "panel"
    assert current_human() is None
    with pytest.raises(ValueError):
        with human_channel("bridge"):
            pass


def test_bridge_http_without_sl_refused_with_sl_accepted():
    async def go():
        e = sl_env()
        await e.sync()
        r = (await e.bridge.post("/bridge/call/mt5.buy", json={"args": {"volume": 0.01}})).json()
        assert r["ok"] is False and r["error"]["code"] == "sl_required" and "BRIDGE_REQUIRE_SL" in r["error"]["message"]
        # pending order without SL: refused too
        r = (await e.bridge.post("/bridge/call/mt5.sell", json={"args": {"volume": 0.01, "price": 2050}})).json()
        assert r["error"]["code"] == "sl_required"
        args = {"volume": 0.01, "sl": 1990}
        r = (await e.bridge.post("/bridge/call/mt5.buy", json={"args": args})).json()
        assert r["needs_confirmation"]
        res = (await e.run(e.bridge.post("/bridge/call/mt5.buy", json={"args": args, "confirm_id": r["confirm_id"]}))).json()
        assert res["ok"] and len(e.sim.positions) == 1 and e.sim.positions[0]["sl"] == 1990
        # automation may move the SL but not remove it
        t = e.sim.positions[0]["ticket"]
        r = (await e.bridge.post("/bridge/call/mt5.modify", json={"args": {"ticket": t, "sl": 0}})).json()
        assert r["error"]["code"] == "sl_required"
        r = (await e.bridge.post("/bridge/call/mt5.modify", json={"args": {"ticket": t, "sl": 1995}})).json()
        assert r["needs_confirmation"]
        await e.aclose()
    run(go())


def test_mcp_and_in_process_callers_without_sl_refused():
    async def go():
        e = sl_env()
        await e.sync()
        call = {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "mt5_buy", "arguments": {"volume": 0.02}}}
        res = (await e.bridge.post("/mcp", headers=MCP_HEADERS, json=call)).json()["result"]
        assert res["isError"] is True and "sl_required" in res["content"][0]["text"]
        call["params"]["arguments"] = {"volume": 0.02, "sl": 1990}
        res = (await e.bridge.post("/mcp", headers=MCP_HEADERS, json=call)).json()["result"]
        assert res["isError"] is False and "NOT executed" in res["content"][0]["text"]
        # a plugin / AI bot in the same process calls stack.call without a human marker: automation
        r = await e.stack.call("mt5.buy", {"volume": 0.01})
        assert r["error"]["code"] == "sl_required" and e.sim.positions == []
        # ... also when it skips the preview with the one-step shortcut (the execution path checks too)
        r = await e.run(e.stack.call("mt5.buy", {"volume": 0.01}, confirmed=True, allow_shortcut=True))
        assert r["error"]["code"] == "sl_required" and e.sim.positions == []
        await e.aclose()
    run(go())


def test_bridge_switch_off_accepts_orders_without_sl():
    async def go():
        e = sl_env(bridge_require_sl=False)
        await e.sync()
        r = (await e.bridge.post("/bridge/call/mt5.buy", json={"args": {"volume": 0.01}})).json()
        assert r["needs_confirmation"]
        res = await confirmed(e, "mt5.buy", {"volume": 0.01})
        assert res["ok"] and len(e.sim.positions) == 1
        # the strategy switch is separate: still on
        assert e.settings.bot_require_sl is True
        await e.aclose()
    run(go())


def test_panel_registry_orders_without_sl_are_accepted(tmp_path):
    async def go():
        ui = await UI(tmp_path, bot_require_sl=True, bridge_require_sl=True).login()
        await ui.env.sync(2)
        first = await ui.post("/ui/api/actions/order.buy", {"params": {"volume": 0.01}})
        assert first.status_code == 200, first.text
        r = await ui.env.run(ui.post("/ui/api/actions/order.buy/confirm", {"confirm_id": first.json()["confirm_id"]}))
        assert r.status_code == 200 and r.json()["ok"], r.text
        assert len(ui.env.sim.positions) == 1 and not ui.env.sim.positions[0]["sl"]
        # the same call from the bridge is refused (the marker never leaks out of the panel request)
        b = (await ui.env.bridge.post("/bridge/call/mt5.buy", json={"args": {"volume": 0.01}})).json()
        assert b["error"]["code"] == "sl_required"
        await ui.aclose()
    run(go())


def test_telegram_orders_without_sl_are_accepted():
    async def go():
        e = sl_env()
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        handler = asyncio.ensure_future(bot.process_update(msg("/al lot 0.02")))
        buttons = await wait_buttons(fake)
        assert "SL: yok" in fake.texts()[-1]
        await bot.process_update(press(buttons[0]))
        await e.run(handler)
        assert len(e.sim.positions) == 1 and not e.sim.positions[0]["sl"]
        # a person may also remove an SL (/sl <ticket> 0)
        t = e.sim.positions[0]["ticket"]
        e.sim.positions[0]["sl"] = 1990
        await e.sync()
        fake.sent.clear()
        h2 = asyncio.ensure_future(bot.process_update(msg(f"/sl {t} 0", uid=2)))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0], uid=100))
        await e.run(h2)
        assert e.sim.positions[0]["sl"] == 0
        await bot.aclose()
        await e.aclose()
    run(go())


def test_strategy_without_sl_refused_with_sl_accepted_and_switch():
    async def go():
        seen = []

        async def on_bar(ctx, bars):
            try:
                await ctx.buy(0.01)
            except Exception as exc:  # the strategy sees the coded refusal
                seen.append(getattr(exc, "code", None))
            await ctx.buy(0.01, sl=bars[-1].low - 5)

        e = sl_env(strategies=trend_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = [[1_700_000_000 + i * 3600, 2000, 2001, 1999, 2000, 100] for i in range(21)]
        await e.sync()
        prev = await e.stack.call("mt5.strategy_start", {"name": "trend"})
        assert "BOT_REQUIRE_SL" in prev["preview"]
        await confirmed(e, "mt5.strategy_start", {"name": "trend"})
        await e.run(e.algo.run_once())
        await e.sync()
        assert seen == ["sl_required"]
        assert [(p["magic"], p["sl"]) for p in e.sim.positions] == [(STRAT_MAGIC, 1994)]
        # the direct path refuses too
        with pytest.raises(Exception) as exc:
            await e.algo.strategy_open("trend", "XAUUSD", STRAT_MAGIC, "buy", 0.01, None, None, None, None)
        assert exc.value.code == "sl_required"
        await e.aclose()

        e2 = sl_env(bot_require_sl=False, strategies=trend_strategy())
        await e2.sync()
        e2.algo.set_state("trend", "running", mode_at_start="demo")
        r = await e2.run(e2.algo.strategy_open("trend", "XAUUSD", STRAT_MAGIC, "buy", 0.01, None, None, None, None))
        assert r["status"] == "done" and len(e2.sim.positions) == 1
        await e2.aclose()
    run(go())


def test_strategy_modify_cannot_remove_sl():
    async def go():
        e = sl_env(strategies=trend_strategy())
        await e.sync()
        p = e.sim.bot_open(STRAT_MAGIC)
        await e.sync()
        e.algo.set_state("trend", "running", mode_at_start="demo")
        from mt5_trader.algo import StrategyContext
        ctx = StrategyContext(e.algo, e.algo.strategies["trend"], "XAUUSD")
        with pytest.raises(Exception) as exc:
            await ctx.modify(p["ticket"], sl=0)
        assert exc.value.code == "sl_required"
        await e.aclose()
    run(go())


def test_example_strategy_passes_an_sl_under_the_default_rule():
    from conftest import ROOT
    from mt5_trader.algo import _REGISTRY, load_strategies

    load_strategies(ROOT / "strategies")
    sdef = _REGISTRY["ornek_ma_cross"]

    async def go():
        e = sl_env(strategies={"ornek_ma_cross": sdef})
        closes = [2000.0] * 59 + [2100.0] + [2100.0]                         # cross up on the last closed bar
        e.sim.bars[("XAUUSD", "H1")] = [[1_700_000_000 + i * 3600, c, c + 1, c - 1, c, 1] for i, c in enumerate(closes)]
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "ornek_ma_cross"})
        await e.run(e.algo.run_once())
        await e.sync()
        assert [(p["type"], p["sl"]) for p in e.sim.positions] == [("buy", 1999.0)]
        assert e.algo.strategy_errors.get("ornek_ma_cross", 0) == 0
        await e.aclose()
    run(go())


def test_ea_bot_preview_says_ea_manages_its_own_stops():
    async def go():
        e = sl_env(algo_bots=grid_bot())
        await e.sync()
        r = await e.stack.call("mt5.bot_start", {"name": "grid"})
        assert "make sure your EA sets an SL" in r["preview"]
        await e.aclose()
    run(go())


# ================================================================== 2. restart report

def restart_env(tmp_path, **kw) -> Env:
    return Env(store=Store(tmp_path / "t.db"), data_dir=str(tmp_path / "data"), algo_bots=grid_bot(),
               strategies=trend_strategy(), **kw)


def test_restart_report_profit_loss_running_stopped_closed_and_commands(tmp_path):
    async def go():
        e1 = restart_env(tmp_path)
        await e1.sync()
        await confirmed(e1, "mt5.strategy_start", {"name": "trend"})        # running across the restart
        g = e1.sim.bot_open(BOT_MAGIC, volume=0.02)                          # grid is stopped, its EA position stays
        e1.sim.set_profit(g["ticket"], -150.0)                               # loss over its 1% limit (100)
        s = e1.sim.bot_open(STRAT_MAGIC, volume=0.01)
        e1.sim.set_profit(s["ticket"], 20.0)                                 # profit, within limits
        m = e1.sim.bot_open(e1.sim.magic, volume=0.01)                       # manual position, will hit its SL
        s2 = e1.sim.bot_open(STRAT_MAGIC, volume=0.01)                       # strategy position, will hit TP
        await e1.sync()
        # commands in flight when the process dies: one queued (never delivered), one sent without an ack
        queued = e1.trader.queue_now("OPEN", {"symbol": "XAUUSD", "direction": "buy", "order": "market",
                                              "volume": 0.01, "price": 0, "sl": 1990, "tp": 0, "magic": STRAT_MAGIC},
                                     source="strategy:trend")
        sent = e1.trader.queue_now("CLOSE", {"ticket": g["ticket"]}, source="mt5.close")
        e1.trader.store.mark_sent([sent["cmd_id"]])
        old = time.time() - 600
        db = e1.trader.store._db
        db.execute("UPDATE commands SET created_at=?, expires_at=? WHERE cmd_id IN (?,?)",
                   (old, old + 30, queued["cmd_id"], sent["cmd_id"]))
        await e1.aclose()

        # --- while the core is down the broker closes two positions (events queue in the EA)
        m["profit_override"] = -30.0
        e1.sim._close(m, m["volume"], 1995.0, "sl")
        s2["profit_override"] = 12.5
        e1.sim._close(s2, s2["volume"], 2010.0, "tp")

        e2 = restart_env(tmp_path)
        e2.sim = e1.sim
        notes = notes_of(e2)
        assert e2.stack.recovery.report is None
        data = await e2.sync()
        rep = e2.stack.recovery.report
        assert rep is not None and rep["mode"]["value"] == "demo" and set(rep["mode"]) == {
            "value", "boot_value", "restored", "restore_pending"}
        units = {u["name"]: u for u in rep["units"]}
        assert units["grid"]["state"] == "stopped" and units["grid"]["result"] == "loss"
        assert units["grid"]["floating"] == -150.0 and units["grid"]["high_priority"] is True
        assert units["grid"]["stopped_over_limit"] is True and "günlük zarar" in units["grid"]["breach"]
        assert units["trend"]["state"] == "running" and units["trend"]["result"] == "profit"
        assert units["trend"]["floating"] == 20.0 and units["trend"]["breach"] is None
        assert rep["other_positions"]["positions"] == 0
        cw = rep["closed_while_down"]
        assert {(c["reason"], c["result"], c["unit"]) for c in cw["items"]} == {("sl", -30.0, None),
                                                                              ("tp", 12.5, "trend")}
        assert cw["per_unit"] == {"manual": -30.0, "trend": 12.5} and cw["total"] == -17.5
        cmds = {c["cmd_id"]: c for c in rep["commands_not_executed"]}
        assert cmds[queued["cmd_id"]]["status"] == "expired" and cmds[queued["cmd_id"]]["unit"] == "trend"
        assert cmds[sent["cmd_id"]]["status"] == "unknown" and cmds[sent["cmd_id"]]["age_s"] >= 590
        assert all(c["executed_late"] is False for c in cmds.values())
        # never delivered late: not in the response, never executed by the EA
        assert queued["cmd_id"] not in [c["cmd_id"] for c in data["commands"]]
        assert queued["cmd_id"] not in e2.sim.applied_count and sent["cmd_id"] not in e2.sim.applied_count
        # the unknown CLOSE is reconciled: position still open -> reported once, counted open
        assert any(f"CLOSE #{sent['cmd_id']}" in x and "AÇIK" in x for x in rep["reconciled"])
        assert rep["quiet"] is False and rep["high_priority"] is True
        # exactly ONE consolidated alert with profit AND loss, then nothing again on the next syncs
        reports = [n for n in notes if "Sistem yeniden başladı" in n]
        assert len(reports) == 1
        text = reports[0]
        for part in ("kâr / profit", "zarar / loss", "HIGH PRIORITY", "+20.00", "-150.00", "NOT executed late",
                     "toplam / total -17.50"):
            assert part in text, part
        # stopped grid is never closed automatically (nothing queued for its magic, position still there)
        assert not [c for c in e2.trader.store.recent_commands(50) if c["type"] == "CLOSE_ALL"]
        await e2.sync(3)
        assert [n for n in notes if "Sistem yeniden başladı" in n] == reports
        assert any(p["ticket"] == g["ticket"] for p in e2.sim.positions)
        assert e2.algo.state["trend"]["state"] == "running"                  # nothing auto-restarted / stopped
        await e2.aclose()
    run(go())


def test_restart_report_quiet_says_no_downtime_activity(tmp_path):
    async def go():
        e1 = restart_env(tmp_path)
        await e1.sync()
        await e1.aclose()
        e2 = restart_env(tmp_path)
        e2.sim = e1.sim
        notes = notes_of(e2)
        await e2.sync()
        rep = e2.stack.recovery.report
        assert rep["quiet"] is True and rep["units"] == [] and rep["commands_not_executed"] == []
        assert len(notes) == 1 and "no downtime activity" in notes[0] and "system is back" in notes[0]
        await e2.aclose()
    run(go())


def test_restart_report_in_ui_overview_and_connection(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        for path in ("/ui/api/overview", "/ui/api/connection"):
            assert (await ui.client.get(path)).json()["restart_report"] is None
        ui.env.sim.bot_open(ui.env.settings.magic)
        await ui.env.sync()
        for path in ("/ui/api/overview", "/ui/api/connection"):
            rep = (await ui.client.get(path)).json()["restart_report"]
            assert rep["quiet"] is True and rep["other_positions"]["positions"] == 1 and "text" in rep
        await ui.aclose()
    run(go())


# ================================================================== 3. stopped units over a limit

def test_stopped_unit_over_limit_alert_reminder_and_no_auto_close(tmp_path):
    async def go():
        e = Env(algo_bots=grid_bot(), limit_breach_reminder_min=60)
        clock = Clock()
        e.stack.recovery.mono = clock
        await e.sync()                                       # first sync: quiet restart report
        notes = notes_of(e)
        g = e.sim.bot_open(BOT_MAGIC, volume=0.02)
        await e.sync()
        assert notes == [] and e.algo.unit_snapshot("grid")["stopped_over_limit"] is False
        e.sim.set_profit(g["ticket"], -150.0)
        await e.sync()
        assert len(notes) == 1 and "HIGH PRIORITY" in notes[0] and "grid" in notes[0]
        assert "limit 100" in notes[0] and "loss 150" in notes[0]
        snap = e.algo.unit_snapshot("grid")
        assert snap["stopped_over_limit"] is True and "günlük zarar" in snap["breach"]
        clock.t += 59 * 60
        await e.sync(3)
        assert len(notes) == 1                               # no reminder before 60 min
        clock.t += 60
        await e.sync()
        assert len(notes) == 2 and "reminder" in notes[1]
        await e.sync(2)
        assert len(notes) == 2
        # never closed automatically; never killed (not guarded)
        assert any(p["ticket"] == g["ticket"] for p in e.sim.positions)
        assert not [c for c in e.trader.store.recent_commands(100) if c["type"] in ("CLOSE", "CLOSE_ALL")]
        assert e.algo.state.get("grid", {}).get("state", "stopped") == "stopped" and not e.events("bot.killed")
        # breach clears -> state reset; a new breach alerts again at once
        e.sim.set_profit(g["ticket"], -10.0)
        await e.sync()
        assert e.stack.recovery._breach == {}
        e.sim.set_profit(g["ticket"], -200.0)
        await e.sync()
        assert len(notes) == 3 and "reminder" not in notes[2]
        await e.aclose()
    run(go())


def test_reminder_zero_means_no_reminder():
    async def go():
        e = Env(algo_bots=grid_bot(), limit_breach_reminder_min=0)
        clock = Clock()
        e.stack.recovery.mono = clock
        await e.sync()
        notes = notes_of(e)
        g = e.sim.bot_open(BOT_MAGIC, volume=0.02)
        e.sim.set_profit(g["ticket"], -150.0)
        await e.sync()
        clock.t += 10 * 3600
        await e.sync(3)
        assert len(notes) == 1
        await e.aclose()
    run(go())


def test_running_unit_keeps_the_kill_switch_and_ui_shows_the_fields(tmp_path):
    async def go():
        ui = await UI(tmp_path, algo_bots=grid_bot(), strategies=trend_strategy()).login()
        e = ui.env
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "trend"})
        p = e.sim.bot_open(STRAT_MAGIC, volume=0.02)
        e.sim.set_profit(p["ticket"], -150.0)
        g = e.sim.bot_open(BOT_MAGIC, volume=0.02)
        e.sim.set_profit(g["ticket"], -150.0)
        await e.sync(3)
        assert e.algo.state["trend"]["state"] == "killed"                   # running: kill-switch as before
        assert not any(x["magic"] == STRAT_MAGIC for x in e.sim.positions)
        assert any(x["magic"] == BOT_MAGIC for x in e.sim.positions)        # stopped: untouched
        units = {u["name"]: u for u in (await ui.client.get("/ui/api/units")).json()["units"]}
        assert units["grid"]["stopped_over_limit"] is True and units["grid"]["breach"]
        assert units["trend"]["stopped_over_limit"] is False
        await ui.aclose()
    run(go())


# ================================================================== 4. reconcile / kill cleanup / stale commands

def test_unknown_open_is_resolved_from_the_position_list():
    async def go():
        e = Env()
        await e.sync()
        notes = notes_of(e)
        cmd = e.trader.queue_now("OPEN", {"symbol": "XAUUSD", "direction": "buy", "order": "market", "volume": 0.01,
                                          "price": 0, "sl": 1990, "tp": 0, "max_deviation": 0.5}, source="mt5.buy")
        await e.sync()                                                      # delivered and executed ...
        e.sim.events = [x for x in e.sim.events if x.get("type") not in ("ack", "opened")]   # ... ack lost
        assert e.trader.store.get_command(cmd["cmd_id"])["status"] == "sent"
        e.trader.store._db.execute("UPDATE commands SET expires_at=? WHERE cmd_id=?",
                                   (time.time() - e.settings.ack_grace_s - 10, cmd["cmd_id"]))
        await e.sync()
        done = e.trader.store.get_command(cmd["cmd_id"])
        assert done["status"] == "done" and "reconciled" in done["message"]
        assert done["result"]["ticket"] == e.sim.positions[0]["ticket"]
        assert len([n for n in notes if f"OPEN #{cmd['cmd_id']}" in n]) == 1
        await e.sync(2)
        assert len([n for n in notes if f"OPEN #{cmd['cmd_id']}" in n]) == 1   # reported once
        assert e.sim.applied_count[cmd["cmd_id"]] == 1                         # never re-executed
        await e.aclose()
    run(go())


def test_unknown_open_not_found_and_unknown_close_reported_once():
    async def go():
        e = Env()
        await e.sync()
        notes = notes_of(e)
        p = e.sim.bot_open(e.sim.magic)
        await e.sync()
        st = e.trader.store
        ghost = st.add_command("OPEN", {"symbol": "XAUUSD", "direction": "buy"}, ttl_s=30, source="mt5.buy")
        close_open = st.add_command("CLOSE", {"ticket": p["ticket"]}, ttl_s=30, source="mt5.close")
        close_gone = st.add_command("CLOSE", {"ticket": 4242}, ttl_s=30, source="mt5.close")
        for c in (ghost, close_open, close_gone):
            st.finish(c["cmd_id"], "unknown", "no ack")
        await e.sync()
        assert st.get_command(ghost["cmd_id"])["status"] == "unknown"
        assert st.get_command(close_open["cmd_id"])["status"] == "unknown"
        assert st.get_command(close_gone["cmd_id"])["status"] == "done"
        assert any(f"OPEN #{ghost['cmd_id']}" in n and "never sent late" in n for n in notes)
        assert any(f"CLOSE #{close_open['cmd_id']}" in n and "counted open" in n for n in notes)
        n = len(notes)
        await e.sync(3)
        assert len(notes) == n
        assert any(x["ticket"] == p["ticket"] for x in e.sim.positions)          # nothing closed or resent
        await e.aclose()
    run(go())


def test_expired_close_alerts_position_still_open():
    async def go():
        e = Env()
        await e.sync()
        notes = notes_of(e)
        p = e.sim.bot_open(e.sim.magic)
        await e.sync()
        c = e.trader.queue_now("CLOSE", {"ticket": p["ticket"]}, source="mt5.close")
        e.trader.store._db.execute("UPDATE commands SET expires_at=? WHERE cmd_id=?", (time.time() - 1, c["cmd_id"]))
        data = await e.sync()
        assert c["cmd_id"] not in [x["cmd_id"] for x in data["commands"]]
        assert e.trader.store.get_command(c["cmd_id"])["status"] == "expired"
        alerts = [n for n in notes if f"CLOSE #{c['cmd_id']}" in n]
        assert len(alerts) == 1 and "still OPEN" in alerts[0]
        assert any(x["ticket"] == p["ticket"] for x in e.trader.positions)       # counted open
        await e.sync(2)
        assert len([n for n in notes if f"CLOSE #{c['cmd_id']}" in n]) == 1
        await e.aclose()
    run(go())


def test_kill_cleanup_state_survives_restart_and_keeps_retrying(tmp_path):
    async def go():
        e1 = restart_env(tmp_path)
        await e1.sync()
        await confirmed(e1, "mt5.strategy_start", {"name": "trend"})
        e1.sim.close_fail_magic = STRAT_MAGIC                                # the broker refuses the close
        p = e1.sim.bot_open(STRAT_MAGIC, volume=0.02)
        e1.sim.set_profit(p["ticket"], -150.0)
        await e1.sync(3)
        st = e1.algo.state["trend"]
        assert st["state"] == "killed" and st["close_attempts"] >= 1
        # a killed unit is the kill-switch's job (retry), not a "stopped unit over a limit" alert
        snap = e1.algo.unit_snapshot("trend")
        assert snap["positions"] == 1 and snap["breach"] and snap["stopped_over_limit"] is False
        await e1.aclose()
        persisted = Store(tmp_path / "t.db").get_setting("algo_state")["trend"]
        assert persisted["state"] == "killed" and persisted["close_retry_at"] > 0
        # restart: the killed unit is restored as killed and the CLOSE_ALL retry continues
        e2 = restart_env(tmp_path)
        e2.sim = e1.sim
        notes = notes_of(e2)
        assert e2.algo.state["trend"]["state"] == "killed"
        e2.algo.state["trend"]["close_retry_at"] = 0                         # backoff already elapsed
        for c in e2.trader.store.open_commands():                            # old attempt finished meanwhile
            e2.trader.store.finish(c["cmd_id"], "failed", "x")
        before = len([c for c in e2.trader.store.recent_commands(200) if c["type"] == "CLOSE_ALL"])
        await e2.sync()
        rep = e2.stack.recovery.report
        u = next(x for x in rep["units"] if x["name"] == "trend")
        assert u["state"] == "killed" and u["kill_cleanup_pending"] is True
        after = [c for c in e2.trader.store.recent_commands(200) if c["type"] == "CLOSE_ALL"]
        assert len(after) == before + 1 and after[0]["payload"]["magic"] == STRAT_MAGIC
        assert any("yeniden deneniyor" in n for n in notes)
        e2.sim.close_fail_magic = 0
        e2.algo.state["trend"]["close_retry_at"] = 0                         # next backoff step elapsed
        await e2.sync(3)
        assert not any(x["magic"] == STRAT_MAGIC for x in e2.sim.positions)
        await e2.aclose()
    run(go())


def test_stale_command_is_never_delivered_late_after_restart(tmp_path):
    async def go():
        e1 = restart_env(tmp_path, cmd_ttl_s=5)
        await e1.sync()
        cmd = e1.trader.queue_now("OPEN", {"symbol": "XAUUSD", "direction": "buy", "order": "market", "volume": 0.01,
                                           "price": 0, "sl": 1990, "tp": 0, "max_deviation": 0.5}, source="mt5.buy")
        await e1.aclose()                                                   # crash before delivery
        e1.trader.store._db.execute("UPDATE commands SET expires_at=? WHERE cmd_id=?",
                                    (time.time() - 1, cmd["cmd_id"]))      # the restart took longer than the TTL
        e2 = restart_env(tmp_path, cmd_ttl_s=5)
        e2.sim = e1.sim
        notes = notes_of(e2)
        data = await e2.sync()
        assert data["commands"] == [] and e2.sim.positions == [] and cmd["cmd_id"] not in e2.sim.executed
        assert e2.trader.store.get_command(cmd["cmd_id"])["status"] == "expired"
        assert any(c["cmd_id"] == cmd["cmd_id"] for c in e2.stack.recovery.report["commands_not_executed"])
        assert "NOT executed late" in notes[0]
        # control: a command still inside its TTL after a quick restart is delivered normally (not late)
        fresh_after_restart = e2.trader.queue_now("OPEN", {**cmd["payload"]}, source="mt5.buy")
        await e2.sync(2)
        assert e2.trader.store.get_command(fresh_after_restart["cmd_id"])["status"] == "done"
        await e2.aclose()
    run(go())


def test_every_queued_command_carries_expires_at():
    async def go():
        e = Env()
        await e.sync()
        e.trader.queue_now("CLOSE_ALL", {"symbol": "", "magic": 5}, source="x")
        await e.trader.submit_control("LIST_CHARTS", {}, wait=False)
        data = await e.sync()
        assert data["commands"] and all(int(c["expires_at"]) > 0 for c in data["commands"])
        assert all(c["expires_at"] > c["created_at"] for c in e.trader.store.recent_commands(10))
        await e.aclose()
    run(go())


def test_report_file_is_not_a_secret_leak():
    # the report carries no account login / token (it is shown in the panel and sent to Telegram)
    async def go():
        e = Env()
        await e.sync()
        text = str(e.stack.recovery.report)
        assert "1234567" not in text and e.settings.ea_token not in text
        await e.aclose()
    run(go())



# ================================================================== 5. English for the new server texts

def _panel_english(text: str) -> str:
    """Python mirror of actions.js ``previewText``: MT5_PREVIEW_RULES (i18n-en.js) then the generic
    "Türkçe / English" split, per line."""
    import json
    import re
    from conftest import ROOT

    js = (ROOT / "src/mt5_trader/ui/i18n-en.js").read_text(encoding="utf-8")
    block = js.split("window.MT5_PREVIEW_RULES = [", 1)[1].rsplit("];", 1)[0]
    block = "\n".join(ln for ln in block.split("\n") if not ln.strip().startswith("//"))
    rules = json.loads("[" + re.sub(r",\s*$", "", block.strip()) + "]")
    generic = re.compile(r"(^|: |· |— |\()([^:·—()/]*?) / ")
    out = []
    for line in text.split("\n"):
        for pat, repl in rules:
            line = re.sub(pat, re.sub(r"\$(\d)", r"\\\1", repl), line)
        out.append(generic.sub(r"\1", line))
    return "\n".join(out)


TURKISH = "çğıöşüÇĞİÖŞÜâ"


def test_report_and_alert_texts_have_english_in_the_panel(tmp_path):
    async def go():
        e1 = restart_env(tmp_path)
        await e1.sync()
        await confirmed(e1, "mt5.strategy_start", {"name": "trend"})
        g = e1.sim.bot_open(BOT_MAGIC, volume=0.02)
        e1.sim.set_profit(g["ticket"], -150.0)
        s = e1.sim.bot_open(STRAT_MAGIC, volume=0.01)
        e1.sim.set_profit(s["ticket"], 20.0)
        m = e1.sim.bot_open(e1.sim.magic, volume=0.01)
        await e1.sync()
        q = e1.trader.queue_now("CLOSE", {"ticket": m["ticket"]}, source="mt5.close")
        st = e1.trader.store
        ghost = st.add_command("OPEN", {"symbol": "XAUUSD"}, ttl_s=30, source="mt5.buy")
        st.finish(ghost["cmd_id"], "unknown", "no ack")
        st._db.execute("UPDATE commands SET expires_at=? WHERE cmd_id=?", (time.time() - 1, q["cmd_id"]))
        await e1.aclose()
        m2 = e1.sim.bot_open(e1.sim.magic, volume=0.01)
        m2["profit_override"] = -3.0
        e1.sim._close(m2, m2["volume"], 1999.0, "stopout")
        e2 = restart_env(tmp_path, limit_breach_reminder_min=1)
        e2.sim = e1.sim
        notes = notes_of(e2)
        clock = Clock()
        e2.stack.recovery.mono = clock
        await e2.sync()
        clock.t += 120
        await e2.sync()                                                      # reminder for the stopped grid
        texts = list(notes)
        from mt5_trader.origin import _refuse
        texts += [_refuse(o, removal=r).message for o in ("strategy", "tool") for r in (False, True)]
        texts += [e2.algo.preview_strategy_start("trend").split("\n")[-1],
                  e2.algo.preview_bot_start("grid", None, None).split("\n")[-1]]
        assert any("reminder" in t for t in texts) and any("CLOSE #" in t for t in texts)
        for t in texts:
            en = _panel_english(t)
            bad = [ln for ln in en.split("\n") if any(ch in ln for ch in TURKISH) or "GÖNDER" in ln]
            assert bad == [], (t, en)
        await e2.aclose()
    run(go())


# ================================================================== 6. review fixes: reconcile paging, SL sanity, monotonic cadence

def test_reconcile_is_never_truncated_by_thousands_of_old_rows():
    async def go():
        e = Env()
        await e.sync()
        notes = notes_of(e)
        st = e.trader.store
        p = e.sim.bot_open(e.sim.magic)
        await e.sync()
        now = time.time()
        rows = [(int(now * 1000) - 100000 + i, now - 60, now - 30, t, "{}", "strategy", s)
                for i, (t, s) in enumerate([("GET_BARS", "expired")] * 2500 + [("LIST_CHARTS", "unknown")] * 2500)]
        st._db.executemany("INSERT INTO commands(cmd_id, created_at, expires_at, type, payload, source, status) "
                           "VALUES(?,?,?,?,?,?,?)", rows)
        # 450 money-relevant rows behind them: more than two pages
        closes = []
        for _ in range(450):
            c = st.add_command("CLOSE", {"ticket": p["ticket"]}, ttl_s=30, source="mt5.close")
            st.finish(c["cmd_id"], "expired", "x")
            closes.append(c["cmd_id"])
        ghost = st.add_command("OPEN", {"symbol": "XAUUSD"}, ttl_s=30, source="mt5.buy")
        st.finish(ghost["cmd_id"], "unknown", "no ack")
        await e.sync()
        for cid in (closes[0], closes[250], closes[-1]):
            assert len([n for n in notes if f"CLOSE #{cid} " in n]) == 1, cid
        assert len([n for n in notes if f"OPEN #{ghost['cmd_id']}" in n]) == 1
        n = len(notes)
        # steady state: nothing left to look at (indexed empty pages), nothing reported twice
        for status, types in ((("unknown",), ("OPEN", "CLOSE")), (("expired",), ("CLOSE",))):
            assert st.unreconciled(0, status, types) == []
        await e.sync(2)
        assert len(notes) == n
        await e.aclose()
    run(go())


def test_reviewer_repro_expired_close_behind_201_older_rows():
    async def go():
        e = Env()
        await e.sync()
        notes = notes_of(e)
        st = e.trader.store
        for _ in range(201):
            c = st.add_command("GET_BARS", {"symbol": "XAUUSD"}, ttl_s=30, source="strategy")
            st.finish(c["cmd_id"], "expired", "x")
        p = e.sim.bot_open(e.sim.magic)
        await e.sync()
        c = e.trader.queue_now("CLOSE", {"ticket": p["ticket"]}, source="mt5.close")
        st._db.execute("UPDATE commands SET expires_at=? WHERE cmd_id=?", (time.time() - 1, c["cmd_id"]))
        await e.sync(2)
        assert len([n for n in notes if f"CLOSE #{c['cmd_id']}" in n]) == 1
        await e.aclose()
    run(go())


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_non_finite_numbers_refused_for_everyone(bad):
    async def go():
        e = sl_env()
        await e.sync()
        p = e.sim.bot_open(e.sim.magic)
        await e.sync()
        for args in ({"volume": 0.01, "sl": bad}, {"volume": 0.01, "sl": 1990, "tp": bad},
                     {"volume": bad, "sl": 1990}, {"volume": 0.01, "sl": 1990, "price": bad}):
            r = await e.stack.call("mt5.buy", args)
            assert r["error"]["code"] == "invalid_args", (args, r)
            with human_channel("telegram"):                                 # a person typing inf is a bug too
                r = await e.stack.call("mt5.buy", args, confirmed=True, allow_shortcut=True)
            assert r["error"]["code"] == "invalid_args", (args, r)
        for args in ({"ticket": p["ticket"], "sl": bad}, {"ticket": p["ticket"], "tp": bad}):
            with human_channel("panel"):
                r = await e.stack.call("mt5.modify", args)
            assert r["error"]["code"] == "invalid_args", (args, r)
        await e.aclose()
    run(go())


@pytest.mark.parametrize("bad", [float("inf"), float("nan")])
def test_strategy_non_finite_refused(bad):
    async def go():
        e = sl_env(strategies=trend_strategy())
        await e.sync()
        p = e.sim.bot_open(STRAT_MAGIC)
        await e.sync()
        e.algo.set_state("trend", "running", mode_at_start="demo")
        for args in ((0.01, bad, None), (0.01, 1990, bad), (bad, 1990, None)):
            with pytest.raises(Exception) as exc:
                await e.algo.strategy_open("trend", "XAUUSD", STRAT_MAGIC, "buy", args[0], args[1], args[2], None, None)
            assert exc.value.code in ("invalid_args", "sl_required"), args
        from mt5_trader.algo import StrategyContext
        ctx = StrategyContext(e.algo, e.algo.strategies["trend"], "XAUUSD")
        with pytest.raises(Exception) as exc:
            await ctx.modify(p["ticket"], sl=bad)
        assert exc.value.code == "invalid_args"
        assert e.sim.positions == [p]
        await e.aclose()
    run(go())


def test_automation_sl_must_be_within_the_distance_band():
    async def go():
        e = sl_env(strategies=trend_strategy())
        e.sim.balance = 1_000_000                                            # MAX_RISK_PERCENT stays out of the way
        await e.sync()
        r = await e.stack.call("mt5.buy", {"volume": 0.01, "sl": 0.01})          # "SL" that is no stop at all
        assert r["error"]["code"] == "sl_invalid" and "SL_MAX_DISTANCE_PERCENT" in r["error"]["message"]
        r = await e.run(e.stack.call("mt5.buy", {"volume": 0.01, "sl": 0.01}, confirmed=True, allow_shortcut=True))
        assert r["error"]["code"] == "sl_invalid" and e.sim.positions == []
        assert (await e.stack.call("mt5.buy", {"volume": 0.01, "sl": 1601}))["needs_confirmation"]   # 19.97 %
        assert (await e.stack.call("mt5.buy", {"volume": 0.01, "sl": 1599}))["error"]["code"] == "sl_invalid"
        # strategy: same band
        e.algo.set_state("trend", "running", mode_at_start="demo")
        with pytest.raises(Exception) as exc:
            await e.algo.strategy_open("trend", "XAUUSD", STRAT_MAGIC, "buy", 0.01, 0.01, None, None, None)
        assert exc.value.code == "sl_invalid"
        # modify by automation: band against the position's current price; humans exempt
        p = e.sim.bot_open(e.sim.magic)
        await e.sync()
        r = await e.stack.call("mt5.modify", {"ticket": p["ticket"], "sl": 1.0})
        assert r["error"]["code"] == "sl_invalid"
        r = await e.run(e.stack.call("mt5.modify", {"ticket": p["ticket"], "sl": 1.0}, confirmed=True,
                                     allow_shortcut=True))                   # the execution path checks too
        assert r["error"]["code"] == "sl_invalid"
        with human_channel("telegram"):
            r = await e.stack.call("mt5.modify", {"ticket": p["ticket"], "sl": 1.0})
        assert r["needs_confirmation"]
        with human_channel("telegram"):
            r = await e.stack.call("mt5.buy", {"volume": 0.01, "sl": 1.0})
        assert r["needs_confirmation"]
        await e.aclose()
    run(go())


def test_sl_band_is_configurable_and_follows_the_rule_switch():
    async def go():
        e = sl_env(sl_max_distance_percent=0.1)
        await e.sync()
        assert (await e.stack.call("mt5.buy", {"volume": 0.01, "sl": 1990}))["error"]["code"] == "sl_invalid"
        assert (await e.stack.call("mt5.buy", {"volume": 0.01, "sl": 1999}))["needs_confirmation"]
        await e.aclose()
        e2 = sl_env(bridge_require_sl=False)                                 # owner took the responsibility
        e2.sim.balance = 1_000_000
        await e2.sync()
        assert (await e2.stack.call("mt5.buy", {"volume": 0.01, "sl": 0.01}))["needs_confirmation"]
        await e2.aclose()
    run(go())


def test_sl_max_distance_env(monkeypatch):
    monkeypatch.setenv("EA_TOKEN", "ea-token-12345678")
    monkeypatch.delenv("SL_MAX_DISTANCE_PERCENT", raising=False)
    assert Settings.from_env().sl_max_distance_percent == 20.0
    monkeypatch.setenv("SL_MAX_DISTANCE_PERCENT", "5")
    assert Settings.from_env().sl_max_distance_percent == 5.0
    for bad in ("0", "101", "nan"):
        monkeypatch.setenv("SL_MAX_DISTANCE_PERCENT", bad)
        with pytest.raises(ValueError):
            Settings.from_env()


def test_in_process_one_step_modify_cannot_remove_the_sl():
    async def go():
        e = sl_env()
        await e.sync()
        p = e.sim.bot_open(e.sim.magic)
        p["sl"] = 1990
        await e.sync()
        r = await e.run(e.stack.call("mt5.modify", {"ticket": p["ticket"], "sl": 0}, confirmed=True,
                                     allow_shortcut=True))
        assert r["error"]["code"] == "sl_required" and e.sim.positions[0]["sl"] == 1990
        await e.aclose()
    run(go())


def test_reminder_cadence_ignores_wall_clock_jumps():
    async def go():
        e = Env(algo_bots=grid_bot(), limit_breach_reminder_min=60)
        wall, mono = Clock(), Clock(100.0)
        e.settings.clock = wall
        e.stack.recovery.mono = mono
        await e.sync()
        notes = notes_of(e)
        g = e.sim.bot_open(BOT_MAGIC, volume=0.02)
        e.sim.set_profit(g["ticket"], -150.0)
        await e.sync()
        assert len(notes) == 1
        wall.t += 10 * 3600                                                  # wall clock jumps forward
        await e.sync(2)
        assert len(notes) == 1
        wall.t -= 20 * 3600                                                  # ... and back
        mono.t += 3600
        await e.sync()
        assert len(notes) == 2 and "reminder" in notes[1]
        await e.aclose()
    run(go())


def test_sl_helpers_and_tool_types_reject_non_finite():
    from pydantic import TypeAdapter, ValidationError
    from mt5_trader import tools
    from mt5_trader.origin import check_finite, has_sl
    for bad in (float("inf"), float("-inf"), float("nan")):
        assert has_sl(bad) is False
        with pytest.raises(Exception) as exc:
            check_finite(sl=bad)
        assert exc.value.code == "invalid_args"
        for t in (tools.Price, tools.Lot, tools.Pct, tools.Level):
            with pytest.raises(ValidationError):
                TypeAdapter(t).validate_python(bad)
    assert has_sl(1990.0) and not has_sl(0) and not has_sl(None) and not has_sl(True)


def test_strategy_band_answers_before_the_risk_rules():
    async def go():
        e = sl_env(strategies=trend_strategy())                              # 10 000 balance: risk rule would fire
        await e.sync()
        e.algo.set_state("trend", "running", mode_at_start="demo")
        with pytest.raises(Exception) as exc:
            await e.algo.strategy_open("trend", "XAUUSD", STRAT_MAGIC, "buy", 0.01, 0.01, None, None, None)
        assert exc.value.code == "sl_invalid"
        await e.aclose()
    run(go())
