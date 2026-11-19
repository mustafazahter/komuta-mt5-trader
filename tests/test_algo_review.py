"""Regression tests for the independent review of the algo layer (B1-B13 + attach verification)."""

import asyncio
import threading
import time

import pytest

from conftest import ROOT, Env, run
from mt5_trader.algo import START_TIMEOUT_S, StrategyContext, build_template, check_input_value, load_bots
from test_algo import MAGIC, bars_up_to, bot, confirmed, make_strategy

EA = (ROOT / "mt5" / "KomutaBridgeEA.mq5").read_text()


# ---------------------------------------------------------------- B1 magic collisions / manual positions
def test_b1_strategy_with_bridge_magic_is_rejected_and_manual_positions_survive():
    async def on_bar(ctx, bars):
        pass

    async def go():
        bridge_magic = Env().settings.magic
        e = Env(strategies=make_strategy(on_bar, magic=bridge_magic))
        assert "s1" not in e.algo.strategies
        assert any("EA_MAGIC" in x["error"] for x in e.algo.bot_errors)
        e2 = Env(algo_bots={"a": bot()}, strategies=make_strategy(on_bar, magic=MAGIC))
        assert "s1" not in e2.algo.strategies and "a" in e2.algo.bots
    run(go())


def test_b1_kill_switch_never_sends_magicless_close_all():
    e = Env()
    e.algo._kill_close("x", 0)
    e.algo._kill_close("x", e.settings.magic)
    assert not [c for c in e.trader.store.open_commands() if c["type"] == "CLOSE_ALL"]
    # EA mirror (sim) and EA source refuse magic<=0 and a kill aimed at the bridge magic
    e.sim.handle_response({"mode": "demo", "commands": [
        {"expires_at": 9999999999, "cmd_id": 1, "type": "CLOSE_ALL", "magic": 0},
        {"expires_at": 9999999999, "cmd_id": 2, "type": "CLOSE_ALL", "magic": e.sim.magic, "kill": True}]})
    assert [ev["ok"] for ev in e.sim.events if ev["type"] == "ack"] == [False, False]
    assert "CLOSE_ALL with magic <= 0 refused" in EA and "must not target the bridge/manual magic" in EA


def test_b1_manual_position_untouched_by_strategy_kill():
    async def on_bar(ctx, bars):
        await ctx.buy(0.01)

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        e.sim.bot_open(e.sim.magic, volume=0.01)            # manual/bridge position
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        await e.sync()
        sp = next(p for p in e.sim.positions if p["magic"] == 820001)
        e.sim.set_profit(sp["ticket"], -500)
        await e.sync(3)
        assert e.algo.state["s1"]["state"] == "killed"
        assert [p["magic"] for p in e.sim.positions] == [e.sim.magic]
    run(go())


# ---------------------------------------------------------------- B2 "starting" is guarded; timeout -> detach
def test_b2_unanswered_attach_stays_guarded_and_times_out():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()}, result_wait_s=0.2)
        await e.sync()
        e.sim.attach_silent = True                            # EA attached, but the core hears nothing
        first = await e.stack.call("mt5.bot_start", {"name": "demo-bot"})
        r = await e.run(e.stack.call("mt5.bot_start", {"name": "demo-bot"}, confirm_id=first["confirm_id"]))
        assert e.algo.state["demo-bot"]["state"] == "starting" and e.sim.charts
        p = e.sim.bot_open(MAGIC, volume=0.02)
        e.sim.set_profit(p["ticket"], -900)                   # breach while still "starting"
        await e.sync(3)
        assert e.algo.state["demo-bot"]["state"] == "killed"
        assert not [x for x in e.sim.positions if x["magic"] == MAGIC] and e.sim.charts == []
        assert r is not None
    run(go())


def test_b2_start_timeout_detaches():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()}, result_wait_s=0.2)
        await e.sync()
        e.sim.attach_silent = True
        first = await e.stack.call("mt5.bot_start", {"name": "demo-bot"})
        await e.run(e.stack.call("mt5.bot_start", {"name": "demo-bot"}, confirm_id=first["confirm_id"]))
        e.sim.charts[0]["expert"] = ""                         # the EA never showed up on the chart
        e.algo.state["demo-bot"]["since"] = time.time() - START_TIMEOUT_S - 1
        await e.sync(3)
        assert e.algo.state["demo-bot"]["state"] == "failed" and e.sim.charts == []
    run(go())


def test_attach_verification_failure_marks_failed():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        notes = []
        e.algo.notifier = notes.append
        await e.sync()
        e.sim.verify_fail = True                               # template applied, EA file missing
        await confirmed(e, "mt5.bot_start", {"name": "demo-bot"})
        assert e.algo.state["demo-bot"]["state"] == "failed" and e.sim.charts == []
        assert any("yüklenmedi" in n for n in notes)
        assert "CHART_EXPERT_NAME" in EA and "CheckAttachVerifications();" in EA
    run(go())


# ---------------------------------------------------------------- B3 concurrent buys / pending orders count
def test_b3_gather_cannot_bypass_max_positions():
    results = []

    async def on_bar(ctx, bars):
        results.extend(await asyncio.gather(*[ctx.buy(0.01, sl=1900) for _ in range(4)], return_exceptions=True))

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        await e.sync()
        assert sum(p["magic"] == 820001 for p in e.sim.positions) == 1
        assert sum(isinstance(r, Exception) for r in results) == 3
    run(go())


def test_b3_pending_orders_count_toward_max_positions():
    async def on_bar(ctx, bars):
        await ctx.buy(0.01, price=1990)        # limit order
        await ctx.buy(0.01)                    # must be refused: 1 pending order already

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        await e.sync()
        assert len([o for o in e.sim.orders if o["magic"] == 820001]) == 1
        assert not [p for p in e.sim.positions if p["magic"] == 820001]
    run(go())


# ---------------------------------------------------------------- B4 kill during planning
def test_b4_kill_while_planning_blocks_the_order():
    async def on_bar(ctx, bars):
        await ctx.buy(0.01)

    async def go():
        e = Env(strategies=make_strategy(on_bar, limits={"max_lot": 0.02, "max_positions": 3,
                                                         "daily_loss_percent": 1}))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        orig = e.trader.plan_open

        async def slow(*a, **k):
            res = await orig(*a, **k)
            e.algo.kill("s1", "test kill")
            return res

        e.trader.plan_open = slow
        await e.run(e.algo.run_once())
        await e.sync(2)
        assert e.algo.state["s1"]["state"] == "killed"
        assert not [p for p in e.sim.positions if p["magic"] == 820001]
    run(go())


# ---------------------------------------------------------------- B5 failed kill CLOSE_ALL is retried
def test_b5_kill_close_is_retried_until_flat():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        notes = []
        e.algo.notifier = notes.append
        await e.sync()
        await confirmed(e, "mt5.bot_start", {"name": "demo-bot"})
        p = e.sim.bot_open(MAGIC)
        e.sim.set_profit(p["ticket"], -500)
        e.sim.close_fail_magic = MAGIC                        # broker refuses the close at first
        await e.sync(3)
        assert e.algo.state["demo-bot"]["state"] == "killed" and [x for x in e.sim.positions if x["magic"] == MAGIC]
        e.algo.state["demo-bot"]["close_retry_at"] = 0         # backoff elapsed
        await e.sync(2)
        assert any("yeniden deneniyor" in n for n in notes)
        e.sim.close_fail_magic = 0
        e.algo.state["demo-bot"]["close_retry_at"] = 0
        await e.sync(3)
        assert not [x for x in e.sim.positions if x["magic"] == MAGIC]
        assert "close_attempts" not in e.algo.state["demo-bot"]
    run(go())


# ---------------------------------------------------------------- B6 preset applied
def test_b6_preset_values_reach_the_template(tmp_path):
    d = tmp_path / "pre-bot"
    d.mkdir()
    (d / "bot.yaml").write_text("name: pre-bot\nea_file: Pre.ex5\nmagic: 930001\npreset: p.set\n"
                                "inputs: {Lots: 0.02}\n")
    (d / "p.set").write_bytes(b"\xff\xfe" + "; comment\r\nLots=0.5||0.1||0.1||1||N\r\nRisk=1.5\r\n".encode("utf-16-le"))
    bots, errors = load_bots([tmp_path])
    assert errors == []
    tpl = build_template(bots["pre-bot"], "XAUUSD", "H1")
    assert "Risk=1.5" in tpl and "Lots=0.02" in tpl and "Lots=0.5" not in tpl   # bot.yaml overrides the preset


# ---------------------------------------------------------------- B7 sync / blocking strategies
def test_b7_sync_on_bar_runs_in_thread_and_can_trade():
    seen = {}

    def on_bar(ctx, bars):                                   # plain def: worker thread, blocking ctx calls
        seen["thread"] = threading.current_thread() is not threading.main_thread()
        seen["result"] = ctx.buy(0.01)

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        assert seen["thread"] is True and seen["result"]["status"] == "done"
    run(go())


def test_b7_slow_strategy_is_stopped(monkeypatch):
    monkeypatch.setenv("STRATEGY_TIMEOUT_S", "1")

    def on_bar(ctx, bars):
        time.sleep(1.5)                                       # blocks only its worker thread

    async def blocking(ctx, bars):
        time.sleep(1.2)                                       # blocks the loop (bad async code)

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        assert e.algo.state["s1"]["state"] == "stopped" and "süre aşımı" in e.algo.state["s1"]["reason"]
        e2 = Env(strategies=make_strategy(blocking, name="s2", magic=820002))
        e2.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e2.sync()
        await confirmed(e2, "mt5.strategy_start", {"name": "s2"})
        await e2.run(e2.algo.run_once())
        assert e2.algo.state["s2"]["state"] == "stopped" and "blokladı" in e2.algo.state["s2"]["reason"]
    run(go())


# ---------------------------------------------------------------- B8 ctx exposes no core reference
def test_b8_context_has_no_manager_reference():
    assert not hasattr(StrategyContext, "__dict__") or "__slots__" in StrategyContext.__dict__
    captured = {}

    async def on_bar(ctx, bars):
        captured["attrs"] = [a for a in dir(ctx) if not a.startswith("__")]
        captured["m"] = getattr(ctx, "_m", None)

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        assert captured["m"] is None
        assert "trader" not in captured["attrs"] and "_m" not in captured["attrs"]
    run(go())


# ---------------------------------------------------------------- B9 last processed bar persisted
def test_b9_last_bar_survives_restart(tmp_path):
    calls = []

    async def on_bar(ctx, bars):
        calls.append(bars[-1].time)

    async def go():
        from mt5_trader.db import Store
        db = tmp_path / "s.db"
        e = Env(store=Store(db), strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        e.trader.store.close()
        e2 = Env(store=Store(db), strategies=make_strategy(on_bar))
        e2.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e2.sync()
        assert e2.algo.state["s1"]["state"] == "running"       # resumed after restart
        await e2.run(e2.algo.run_once())
        assert len(calls) == 1                                 # same bar not replayed
    run(go())


# ---------------------------------------------------------------- B10 reconcile retries detach; EA detach fix
def test_b10_reconcile_retries_detach_after_timeout():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        e.sim.charts.append({"id": "133264412435452999", "symbol": "XAUUSD", "timeframe": "H1",
                             "expert": "DemoEA", "bot": "demo-bot", "self": False})
        await e.sync()                                          # reconcile queues DETACH
        n1 = len([c for c in e.trader.store.recent_commands(50) if c["type"] == "DETACH_EA"])
        e.sim.charts.append({"id": "133264412435453000", "symbol": "XAUUSD", "timeframe": "H1",
                             "expert": "DemoEA", "bot": "demo-bot", "self": False})   # still open (detach failed)
        await e.sync()
        assert len([c for c in e.trader.store.recent_commands(50) if c["type"] == "DETACH_EA"]) == n1  # within timeout
        e.algo.state["demo-bot"]["detaching"] = 1               # timeout elapsed
        await e.sync(2)
        assert len([c for c in e.trader.store.recent_commands(50) if c["type"] == "DETACH_EA"]) > n1
        assert e.sim.charts == []
    run(go())
    assert "mapped != given" in EA and "RemoveChartAt(idx)" in EA


# ---------------------------------------------------------------- B11 / B12 / B13
@pytest.mark.parametrize("value", ["a\rb", "a\nb", "<x>", [1, 2], {"a": 1}, float("inf")])
def test_b11_input_values_are_scalar_and_clean(value):
    with pytest.raises(ValueError):
        check_input_value("Lots", value)


def test_b12_bad_folder_name_rejected(tmp_path):
    d = tmp_path / "bad name"
    d.mkdir()
    (d / "bot.yaml").write_text("name: ok-name\nea_file: X.ex5\nmagic: 940001\n")
    bots, errors = load_bots([tmp_path])
    assert bots == {} and "folder name" in errors[0]["error"]


def test_b13_malformed_bars_do_not_break_other_strategies():
    calls = []

    async def good(ctx, bars):
        calls.append(len(bars))

    async def go():
        strategies = {**make_strategy(good, name="bad", magic=820003, symbols=["EURUSD"]),
                      **make_strategy(good, name="good", magic=820004)}
        e = Env(strategies=strategies)
        e.sim.set_price("EURUSD", 1.1, 1.1002)
        e.sim.bars[("EURUSD", "H1")] = [["x", "y", None, 1, 2, 3], [1, 2]] + bars_up_to(3, 1.1)
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "bad"})
        await confirmed(e, "mt5.strategy_start", {"name": "good"})
        await e.run(e.algo.run_once())
        assert 49 in calls and e.algo.strategy_errors.get("bad", 0) == 0
    run(go())
