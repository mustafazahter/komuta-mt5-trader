import asyncio
import json
import tempfile
from pathlib import Path

import httpx
import pytest

from stack_kit import BridgeConfig, Stack, create_app

from ea_sim import EASim
from mt5_trader import risk, setup
from mt5_trader.config import Settings
from mt5_trader.db import Store
from mt5_trader.ea_app import create_ea_app

ROOT = Path(__file__).resolve().parent.parent
EA_TOKEN = "ea-test-token-0123456789"
BRIDGE_TOKEN = "bridge-test-token-0123456789"


class Env:
    """One core + EA simulator wired together through ASGI (no sockets)."""

    def __init__(self, mode="demo", live_ack="", account="demo", store=None, algo_bots=None, strategies=None,
                 **settings):
        # The automation SL rule (BOT_REQUIRE_SL / BRIDGE_REQUIRE_SL, default ON in production) is off here because
        # the older tests drive mt5.buy through the bridge to test other rules; tests/test_crash_recovery.py runs the
        # SL matrix with the production defaults.
        defaults = dict(result_wait_s=3.0, price_wait_s=0.5, ea_offline_s=10.0, cmd_ttl_s=30,
                        bot_require_sl=False, bridge_require_sl=False)
        defaults.update(settings)
        if "data_dir" not in defaults:  # the saved mode choice (mode-state.json) must never leak between tests
            defaults["data_dir"] = tempfile.mkdtemp(prefix="mt5env-")
        self.settings = Settings(mode=mode, live_ack=live_ack, ea_token=EA_TOKEN, **defaults)
        self.stack = Stack("mt5-trader", "test")
        self.trader = setup(self.stack, settings=self.settings, store=store or Store(":memory:"),
                            serve_ea=False, start_bot=False, run_algo=False,
                            algo_bots=algo_bots if algo_bots is not None else {},
                            strategies=strategies if strategies is not None else {})
        self.algo = self.stack.algo
        self.sim = EASim(token=EA_TOKEN, trade_mode=account)
        self.ea_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_ea_app(self.trader)),
                                           base_url="http://ea")
        self.bridge_app = create_app(self.stack, config=BridgeConfig(token=BRIDGE_TOKEN), load_plugins=False)
        self.bridge = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.bridge_app), base_url="http://bridge",
                                        headers={"Authorization": f"Bearer {BRIDGE_TOKEN}"})

    async def sync(self, n=1):
        data = None
        for _ in range(n):
            data = await self.sim.sync(self.ea_client, self.trader.watch_list())
        return data

    async def run(self, coro, max_syncs=40):
        """Run a tool call while the simulated EA keeps syncing (like the real 1 s timer)."""
        task = asyncio.ensure_future(coro)
        for _ in range(max_syncs):
            await asyncio.sleep(0.02)
            if task.done():
                break
            await self.sim.sync(self.ea_client, self.trader.watch_list())
        return await task

    async def call(self, name, args=None):
        """Two-step confirmed call through the stack, with the EA syncing in the background."""
        first = await self.stack.call(name, args or {})
        if first.get("needs_confirmation"):
            return await self.run(self.stack.call(name, args or {}, confirm_id=first["confirm_id"]))
        return first

    def events(self, name=None):
        return [e for e in self.stack.event_log.since(0, 1000) if name is None or e["event"] == name]

    async def aclose(self):
        await self.ea_client.aclose()
        await self.bridge.aclose()


@pytest.fixture(autouse=True)
def _reset_risk_rules():
    before = list(risk._RULES)
    yield
    risk._RULES[:] = before


def run(coro):
    return asyncio.run(coro)


def dump(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False)
