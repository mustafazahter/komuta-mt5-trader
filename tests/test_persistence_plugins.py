"""SQLite persistence, setup() contract and the example plugins."""

import asyncio

from stack_kit import Stack, load_plugins

from conftest import ROOT, Env, run
from mt5_trader import get_trader, setup
from mt5_trader.config import Settings
from mt5_trader.db import Store


def test_commands_and_snapshot_survive_restart(tmp_path):
    async def go():
        db = tmp_path / "mt5.db"
        e = Env(store=Store(db))
        await e.sync()
        r = await e.call("mt5.buy", {"volume": 0.01})
        assert r["ok"]
        e.trader._snapshot_saved = 0
        await e.sync()                        # forces a snapshot save
        cmd_id = r["result"]["cmd_id"]
        e.trader.store.close()

        store2 = Store(db)
        assert store2.get_command(cmd_id)["status"] == "done"
        assert store2.get_command(cmd_id)["result"]["kind"] == "market"
        types = [ev["type"] for ev in store2.recent_events(20)]
        assert "order.opened" in types and "ack" in types
        new = store2.add_command("CLOSE_ALL", {"symbol": ""}, ttl_s=30)
        assert new["cmd_id"] > cmd_id         # ids keep growing across restarts
        trader2 = setup(Stack("mt5-trader", "t"), settings=Settings(ea_token="x" * 12), store=store2,
                        serve_ea=False, start_bot=False)
        assert len(trader2.positions) == 1    # last known positions restored (marked offline)
        assert trader2.ea_online() is False
        assert store2.seen(f"ack:{cmd_id}") is True   # dedupe keys persisted
    run(go())


def test_settings_roundtrip(tmp_path):
    s = Store(tmp_path / "x.db")
    s.set_setting("a", {"b": 1})
    assert s.get_setting("a") == {"b": 1} and s.get_setting("missing", 5) == 5


def test_setup_registers_on_given_stack_and_bot_is_optional():
    stack = Stack("combined", "1")
    trader = setup(stack, settings=Settings(ea_token="y" * 12), store=Store(":memory:"), serve_ea=False,
                   start_bot=False)
    assert get_trader() is trader and stack.trader is trader
    assert "mt5.buy" in stack.tools and "al" in stack.commands


def test_example_plugins_load_and_work():
    async def go():
        e = Env()
        loaded = load_plugins(e.stack, ROOT / "plugins")
        assert e.stack.plugin_errors == [] and set(loaded) >= {"ornek_arac", "ornek_komut"}
        assert "mt5x.spread" in e.stack.tools and "spread" in e.stack.commands
        await e.sync()
        r = await e.stack.call("mt5x.spread", {})
        assert r["ok"] and r["result"]["spread_points"] == 30
    run(go())


def test_risk_rule_plugin_blocks_order():
    from stack_kit import ToolError

    from mt5_trader.risk import register_rule

    @register_rule("one_position_max")
    def one_position(order, ctx):
        if ctx.positions:
            raise ToolError("zaten açık pozisyon var", code="risk_one_position")

    async def go():
        e = Env()
        await e.sync()
        assert (await e.call("mt5.buy", {"volume": 0.01}))["ok"]
        await e.sync()
        r = await e.stack.call("mt5.buy", {"volume": 0.01})
        assert r["error"]["code"] == "risk_one_position"
    run(go())
