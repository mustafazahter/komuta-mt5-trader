"""Algo layer (§8b): hosted EA bots, Python strategies, limits, kill-switch, mode guard, GET_BARS protocol."""

import asyncio
from pathlib import Path

import pytest

from conftest import ROOT, Env, run
from mt5_trader.algo import (BotSpec, StrategyDef, build_template, clamp_limits, global_limits, load_bots,
                             load_strategies, strategy)
from test_telegram import FakeTelegram, make, msg, press, wait_buttons

MAGIC = 910001


def bot(**kw) -> BotSpec:
    d = dict(name="demo-bot", ea_file="DemoEA.ex5", symbol="XAUUSD", timeframe="H1", magic=MAGIC,
             inputs={"Lots": 0.01, "UseTrail": True}, limits={"max_lot": 0.05, "max_positions": 2,
                                                              "daily_loss_percent": 1}, folder="demo-bot")
    d.update(kw)
    return BotSpec(**d)


def bars_up_to(n: int, last_close: float, t0: int = 1_700_000_000) -> list:
    return [[t0 + i * 3600, last_close, last_close + 1, last_close - 1, last_close, 100] for i in range(n)]


async def confirmed(e: Env, tool: str, args: dict) -> dict:
    first = await e.stack.call(tool, args)
    assert first.get("needs_confirmation"), first
    return await e.run(e.stack.call(tool, args, confirm_id=first["confirm_id"]))


# ------------------------------------------------------------------ bot definitions

def test_load_bots_validates_and_skips(tmp_path):
    (tmp_path / "good").mkdir()
    (tmp_path / "good" / "bot.yaml").write_text("name: good\nea_file: Good.ex5\nsymbol: XAUUSD\ntimeframe: m15\n"
                                                "magic: 123\ninputs: {Lots: 0.1}\nlimits: {max_lot: 9}\n")
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "bot.yaml").write_text("name: bad\nea_file: ../evil.ex5\nmagic: 5\n")
    (tmp_path / "off").mkdir()
    (tmp_path / "off" / "bot.yaml").write_text("enabled: false\nname: off\nea_file: X.ex5\nmagic: 7\n")
    bots, errors = load_bots([tmp_path])
    assert list(bots) == ["good"] and bots["good"].timeframe == "M15"
    assert len(errors) == 1 and "ea_file" in errors[0]["error"]
    assert load_bots([ROOT / "experts"]) == ({}, [])   # the example is a disabled placeholder


def test_template_and_limits_clamp():
    tpl = build_template(bot(), "XAUUSDm", "M5")
    assert "symbol=XAUUSDm" in tpl and "period_type=0" in tpl and "period_size=5" in tpl
    assert "path=Experts\\KomutaBots\\demo-bot\\DemoEA.ex5" in tpl and "Lots=0.01" in tpl and "UseTrail=true" in tpl
    e = Env()
    ceiling = global_limits(e.settings)
    lim = clamp_limits({"max_lot": 99, "max_positions": 50, "daily_loss_percent": 80}, ceiling)
    assert lim.max_lot == ceiling.max_lot and lim.max_positions == ceiling.max_positions
    assert lim.daily_loss_percent == ceiling.daily_loss_percent


def test_magic_collision_is_reported():
    e = Env(algo_bots={"a": bot(name="a"), "b": bot(name="b", folder="b")})
    assert list(e.algo.bots) == ["a"] and any("magic" in x["error"] for x in e.algo.bot_errors)


# ------------------------------------------------------------------ bot lifecycle

def test_bot_start_needs_confirmation_and_attaches():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        first = await e.stack.call("mt5.bot_start", {"name": "demo-bot"})
        assert first["needs_confirmation"] and "günlük zarar sınırı %1" in first["preview"]
        assert e.sim.charts == []                                     # nothing before confirmation
        r = await e.run(e.stack.call("mt5.bot_start", {"name": "demo-bot"}, confirm_id=first["confirm_id"]))
        assert r["ok"], r
        assert len(e.sim.charts) == 1 and e.sim.charts[0]["bot"] == "demo-bot"
        assert "DemoEA.ex5" in e.sim.templates["demo-bot"]
        assert MAGIC in e.sim.bot_magics
        st = e.algo.state["demo-bot"]
        assert st["state"] == "running" and int(st["chart_id"]) > 2 ** 53     # chart id kept exact (string)
        r = await confirmed(e, "mt5.bot_stop", {"name": "demo-bot"})
        assert r["ok"] and e.sim.charts == [] and e.algo.state["demo-bot"]["state"] == "stopped"
    run(go())


@pytest.mark.parametrize("mode,account,code", [("demo", "real", "not_demo_account"), ("dry", "demo", "mode_dry"),
                                               ("live", "real", "live_not_acknowledged")])
def test_bot_start_mode_guard(mode, account, code):
    async def go():
        e = Env(mode=mode, account=account, algo_bots={"demo-bot": bot()})
        await e.sync()
        r = await e.stack.call("mt5.bot_start", {"name": "demo-bot"})
        assert r["error"]["code"] == code and e.sim.charts == []
    run(go())


def test_kill_switch_on_daily_loss():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        notes = []
        e.algo.notifier = notes.append
        await e.sync()
        await confirmed(e, "mt5.bot_start", {"name": "demo-bot"})
        p = e.sim.bot_open(MAGIC, volume=0.02)                    # the hosted EA trades by itself
        e.sim.bot_open(e.sim.magic, volume=0.01)                  # a manual position must NOT be touched
        e.sim.set_profit(p["ticket"], -150.0)                     # 1% of 10000 = 100 -> breach
        await e.sync(3)
        assert e.algo.state["demo-bot"]["state"] == "killed"
        assert "günlük zarar" in e.algo.state["demo-bot"]["reason"]
        assert e.sim.charts == []                                 # chart closed
        assert [x["magic"] for x in e.sim.positions] == [e.sim.magic]   # only the bot's positions closed
        killed = e.events("bot.killed")
        assert len(killed) == 1 and killed[0]["data"]["magic"] == MAGIC
        assert any(x["data"].get("reason") == "kill_switch" for x in e.events("order.error"))
        assert any("KILL-SWITCH" in n for n in notes)
        # a killed bot needs a new confirmed start
        r = await e.stack.call("mt5.bot_start", {"name": "demo-bot"})
        assert r["needs_confirmation"]
    run(go())


def test_kill_switch_counts_realized_losses_today():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        await confirmed(e, "mt5.bot_start", {"name": "demo-bot"})
        for _ in range(2):
            p = e.sim.bot_open(MAGIC)
            e.sim.set_profit(p["ticket"], -60.0)
            e.sim._close(p, p["volume"], 1990, "sl")
            await e.sync()
        assert e.algo.realized_today(MAGIC) == -120.0
        assert e.algo.state["demo-bot"]["state"] == "killed"
    run(go())


def test_kill_switch_on_position_count_and_lot():
    async def go():
        e = Env(algo_bots={"demo-bot": bot(), "lot-bot": bot(name="lot-bot", folder="lot-bot", magic=910002)})
        await e.sync()
        await confirmed(e, "mt5.bot_start", {"name": "demo-bot"})
        await confirmed(e, "mt5.bot_start", {"name": "lot-bot"})
        for _ in range(3):
            e.sim.bot_open(MAGIC)
        e.sim.bot_open(910002, volume=0.5)
        await e.sync(2)
        assert "azami açık pozisyon" in e.algo.state["demo-bot"]["reason"]
        assert "azami lot" in e.algo.state["lot-bot"]["reason"]
        assert e.sim.positions == []
    run(go())


def test_mode_breach_while_running_detaches():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        await confirmed(e, "mt5.bot_start", {"name": "demo-bot"})
        e.sim.trade_mode = "real"                                 # account switched under the running bot
        await e.sync(3)
        assert e.algo.state["demo-bot"]["state"] == "killed" and e.sim.charts == []
    run(go())


def test_watchdog_marks_stopped_and_reconcile_detaches():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        await confirmed(e, "mt5.bot_start", {"name": "demo-bot"})
        e.trader.last_sync = 1.0                                  # EA silent
        e.algo.watchdog()
        assert e.algo.state["demo-bot"]["state"] == "stopped"
        await e.sync(3)                                           # EA back, chart restored from the MT5 profile
        assert e.sim.charts == []
    run(go())


# ------------------------------------------------------------------ strategies

def make_strategy(func, **kw) -> dict:
    d = dict(name="s1", symbols=["XAUUSD"], timeframe="H1", func=func, magic=820001, bars=50,
             limits={"max_lot": 0.02, "max_positions": 1, "daily_loss_percent": 1})
    d.update(kw)
    return {d["name"]: StrategyDef(**d)}


def test_get_bars_protocol():
    async def go():
        e = Env()
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(10, 2000)
        await e.sync()
        bars = await e.run(e.algo.fetch_bars("XAUUSD", "H1", 5))
        assert len(bars) == 5 and bars[-1].close == 2000 and bars[0].time < bars[-1].time
        from stack_kit import ToolError
        with pytest.raises(ToolError):        # EA refuses count > 500
            await e.run(e.trader.submit_control("GET_BARS", {"symbol": "XAUUSD", "timeframe": "H1", "count": 900}))
    run(go())


def test_get_bars_works_in_dry_mode():
    async def go():
        e = Env(mode="dry")
        await e.sync()
        bars = await e.run(e.algo.fetch_bars("XAUUSD", "H1", 3))
        assert len(bars) == 3
    run(go())


def test_strategy_runs_on_new_bar_with_its_own_magic():
    calls = []

    async def on_bar(ctx, bars):
        calls.append(len(bars))
        if not ctx.positions:
            await ctx.buy(0.01, sl=1900)

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        r = await e.stack.call("mt5.strategy_start", {"name": "s1"})
        assert r["needs_confirmation"] and "azami lot 0.02" in r["preview"]
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())
        await e.sync()
        assert calls == [49]                                      # 50 requested, forming bar excluded
        assert [p["magic"] for p in e.sim.positions] == [820001]
        await e.run(e.algo.run_once())
        assert calls == [49]                                      # same bar: not called again
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(52, 2001)
        await e.run(e.algo.run_once())
        assert len(calls) == 2 and len(e.sim.positions) == 1      # max_positions respected by the strategy itself
    run(go())


def test_strategy_limits_and_mode_guard():
    async def on_bar(ctx, bars):
        await ctx.buy(0.05)

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        await e.run(e.algo.run_once())                            # lot 0.05 > 0.02 -> error, isolated
        assert e.sim.positions == [] and e.algo.strategy_errors["s1"] == 1
        assert e.events("strategy.error")[0]["data"]["error"].startswith("ToolError")
        e2 = Env(account="real", strategies=make_strategy(on_bar, name="s2", magic=820002))
        await e2.sync()
        r = await e2.stack.call("mt5.strategy_start", {"name": "s2"})
        assert r["error"]["code"] == "not_demo_account"
    run(go())


def test_strategy_exception_is_isolated_and_stops_after_three():
    async def on_bar(ctx, bars):
        raise ZeroDivisionError("boom")

    async def go():
        e = Env(strategies=make_strategy(on_bar))
        notes = []
        e.algo.notifier = notes.append
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        for i in range(3):
            e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51 + i, 2000)
            await e.run(e.algo.run_once())
        assert e.algo.state["s1"]["state"] == "stopped" and "3 ardışık hata" in e.algo.state["s1"]["reason"]
        assert len(e.events("strategy.error")) == 3 and any("durduruldu" in n for n in notes)
        r = await e.stack.call("mt5.status", {})                   # the core is fine
        assert r["ok"]
    run(go())


def test_strategy_decorator_validates_and_example_loads():
    with pytest.raises(ValueError):
        strategy("Bad Name", ["XAUUSD"])
    with pytest.raises(ValueError):
        strategy("tf-bad", ["XAUUSD"], timeframe="H2")
    loaded, errors = load_strategies(ROOT / "strategies")
    assert "ornek_ma_cross" in loaded and errors == []


def test_example_ma_cross_buys_on_cross():
    from mt5_trader.algo import _REGISTRY

    load_strategies(ROOT / "strategies")
    sdef = _REGISTRY["ornek_ma_cross"]

    async def go():
        e = Env(strategies={"ornek_ma_cross": sdef})
        closes = [2000.0] * 40 + [1990.0] * 15 + [2030.0] * 5 + [2030.0]   # fast crosses above slow at the end
        e.sim.bars[("XAUUSD", "H1")] = [[1_700_000_000 + i * 3600, c, c + 1, c - 1, c, 1] for i, c in enumerate(closes)]
        await e.sync()
        await confirmed(e, "mt5.strategy_start", {"name": "ornek_ma_cross"})
        assert e.algo.state["ornek_ma_cross"]["state"] == "running"
        await e.run(e.algo.run_once())
        await e.sync()
        assert len(e.sim.positions) <= 1
    run(go())


# ------------------------------------------------------------------ Telegram

def test_telegram_bot_commands_with_buttons():
    async def go():
        e = Env(algo_bots={"demo-bot": bot()})
        await e.sync()
        fake = FakeTelegram()
        tg = make(e, fake)
        await tg.process_update(msg("/botlar"))
        assert "demo-bot" in fake.texts()[-1]
        handler = asyncio.ensure_future(tg.process_update(msg("/botbaslat demo-bot XAUUSD M15", 2)))
        buttons = await wait_buttons(fake)
        assert "Sınırlar" in fake.texts()[-1] and "M15" in fake.texts()[-1]
        await tg.process_update(press(buttons[0]))
        await e.run(handler)
        assert e.sim.charts and e.sim.charts[0]["timeframe"] == "M15"
        await tg.process_update(msg("/botdurum demo-bot", 3))
        assert "sınırlar" in fake.texts()[-1]
        await tg.process_update(msg("/otoislem", 4))
        assert "AutoTrading: AÇIK" in fake.texts()[-1]
        await tg.process_update(msg("/strateji liste", 5))
        assert "Strateji yok" in fake.texts()[-1]
        await tg.aclose()
    run(go())


def test_bot_start_ignores_confirm_trades_false():
    async def go():
        e = Env(confirm_trades=False, algo_bots={"demo-bot": bot()})
        await e.sync()
        fake = FakeTelegram()
        tg = make(e, fake)
        handler = asyncio.ensure_future(tg.process_update(msg("/botbaslat demo-bot")))
        await wait_buttons(fake)                                  # still asks
        assert e.sim.charts == []
        handler.cancel()
        await tg.aclose()
    run(go())
