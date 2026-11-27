"""Panel action registry (/ui/api/actions, actions_api.py): Telegram parity through a fixed allow-list and a
two-step confirm bound to user + action + params, live phrase, the core guards, rate limit and audit."""

import logging
import re

import pytest

from conftest import BRIDGE_TOKEN, EA_TOKEN, ROOT, run
from mt5_trader.actions_api import (EXCLUDED_COMMANDS, FORBIDDEN_NAMES, READ_PAGE_EQUIVALENTS, READ_TOOL_EQUIVALENTS,
                                    REGISTRY)
from stack_ui import UIUser
from test_ui import BOT_MAGIC, PASSWORD, UI

LIVE_ACK = "I-ACCEPT-THE-RISK"


def engine(ui):
    return ui.env.bridge_app.state.ui_actions


async def preview(ui, action, params=None):
    return await ui.post(f"/ui/api/actions/{action}", {"params": params or {}})


async def confirm(ui, action, confirm_id, **extra):
    return await ui.env.run(ui.post(f"/ui/api/actions/{action}/confirm", {"confirm_id": confirm_id, **extra}))


def commands(ui, ctype):
    return [c for c in ui.env.trader.store.recent_commands(100) if c["type"] == ctype]


# ------------------------------------------------------------------ registry contract

def test_registry_lists_every_action_with_schema_and_availability(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        r = await ui.client.get("/ui/api/actions")
        assert r.status_code == 200
        data = r.json()
        assert data["mode"] == "demo" and data["live"] is False
        assert data["limits"] == {"confirm_ttl_s": 60, "rate_per_min": 30, "max_pending": 5}
        ids = [a["id"] for a in data["actions"]]
        assert ids == list(REGISTRY)
        for a in data["actions"]:
            assert set(a) >= {"id", "group", "label", "label_key", "params", "risk", "needs_confirm", "available",
                              "unavailable_reason", "live_phrase_required"}
            assert a["risk"] in ("read", "low", "money") and a["label_key"].startswith("action.")
            assert a["needs_confirm"] == (a["risk"] != "read")
            for p in a["params"]:
                assert set(p) >= {"name", "type", "required", "min", "max", "choices"}
        by_id = {a["id"]: a for a in data["actions"]}
        # EA never synced -> money actions unavailable with a Turkish reason
        assert by_id["order.buy"]["available"] is False and "EA" in by_id["order.buy"]["unavailable_reason"]
        assert by_id["bot.start"]["params"][0]["choices"] == ["demo-bot"]
        lot = next(p for p in by_id["order.buy"]["params"] if p["name"] == "volume")
        assert lot["max"] == ui.env.settings.max_lot
        await ui.env.sync(2)
        by_id = {a["id"]: a for a in (await ui.client.get("/ui/api/actions")).json()["actions"]}
        assert by_id["order.buy"]["available"] is True and by_id["order.buy"]["unavailable_reason"] is None
        assert by_id["bot.stop"]["available"] is True
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ every action, dry and demo

async def _arrange(ui, action, mode):
    """Returns (params, expected EA command type or None, check after confirm)."""
    e = ui.env
    if mode == "demo":
        await e.sync(2)
    if action in ("order.buy", "order.sell"):
        if mode == "dry":  # no EA, no quote: an SL could not be checked (no_quote), so a plain market order
            return {"volume": 0.01}, "OPEN"
        return {"volume": 0.01, "sl": 1990 if action == "order.buy" else 2010}, "OPEN"
    if action in ("position.close", "position.modify", "position.breakeven"):
        ticket = 777001
        if mode == "demo":
            ticket = e.sim.bot_open(e.settings.magic, "buy", 0.02)["ticket"]
            e.sim.set_price("XAUUSD", 2010.0, 2010.3)
            await e.sync(2)
        params = {"ticket": ticket}
        if action == "position.modify":
            params["sl"] = 1995.0
        ctype = {"position.close": "CLOSE", "position.modify": "MODIFY", "position.breakeven": "BREAKEVEN"}[action]
        return params, ctype
    if action == "positions.close_symbol":
        if mode == "demo":
            e.sim.bot_open(e.settings.magic, "buy", 0.02)
            await e.sync(2)
        return {"symbol": "XAUUSD"}, "CLOSE_ALL"
    if action == "positions.close_all":
        return {}, "CLOSE_ALL"
    if action == "order.cancel":
        ticket = 700001
        if mode == "demo":
            r = await e.call("mt5.buy", {"price": 1990.0, "volume": 0.01})
            assert r["ok"], r
            await e.sync(2)
            ticket = e.sim.orders[0]["ticket"]
        return {"ticket": ticket}, "CANCEL_PENDING"
    if action == "bot.start":
        return {"name": "demo-bot"}, "ATTACH_EA"
    if action == "bot.stop":
        return {"name": "demo-bot"}, "DETACH_EA"
    if action == "strategy.start":
        return {"name": "s1"}, None
    if action == "strategy.stop":
        e.algo.set_state("s1", "running", kind="strategy")
        return {"name": "s1"}, None
    if action == "market.price":
        return {}, None
    if action == "risk.calc":
        return {"sl": 1990.0, "risk_percent": 1.0}, None
    if action == "mode.set":  # risk-reducing / sideways switch; live switches: tests/test_mode_switch.py
        return {"mode": "dry" if mode == "demo" else "demo"}, None
    if action == "terminal.restart":  # no stack tool; full coverage in tests/test_terminal_restart.py
        class _Terminal:
            requests = 0
            last_failure = None

            def available(self):
                return True, None

            def restart(self, reason):
                self.requests += 1

        e.stack.mode_control.terminal = _Terminal()
        return {}, None
    raise AssertionError(action)


@pytest.mark.parametrize("mode", ["demo", "dry"])
@pytest.mark.parametrize("action", list(REGISTRY))
def test_every_action_previews_without_executing_then_runs_exactly_once(tmp_path, action, mode):
    async def go():
        ui = await UI(tmp_path, mode=mode).login()
        e = ui.env
        params, ctype = await _arrange(ui, action, mode)
        spec = REGISTRY[action]
        before = len(commands(ui, ctype)) if ctype else 0
        if mode == "dry" and spec.risk == "read":
            r = await preview(ui, action, params)  # prices come from the EA: refused while it is offline
            assert r.status_code == 409 and r.json()["error"]["code"] == "ea_offline"
            return await ui.aclose()
        r = await ui.env.run(preview(ui, action, params))
        if mode == "dry" and action == "position.modify":
            assert r.status_code == 409 and r.json()["error"]["code"] == "no_quote"  # fail safe: SL not checkable
            return await ui.aclose()
        if mode == "dry" and action == "bot.start":
            assert r.status_code == 409 and r.json()["error"]["code"] == "mode_dry"  # EA bots never in dry
            return await ui.aclose()
        assert r.status_code == 200, r.text
        data = r.json()
        if spec.risk == "read":
            assert data["ok"] and data["result"]
            if action == "risk.calc":
                assert data["result"]["lot"] > 0 and data["result"]["side"] == "buy"
            assert commands(ui, "OPEN") == []
            return await ui.aclose()
        assert data["needs_confirmation"] and data["confirm_id"].startswith("uc_") and data["expires_in"] == 60
        assert data["live_phrase_required"] is False and data["live_phrase"] is None
        assert data["preview"]["text"] and data["preview"]["title"] == spec.label
        if mode == "demo":
            await e.sync(2)
        if ctype:
            assert len(commands(ui, ctype)) == before, "preview must not execute"
        if action == "strategy.start":
            assert e.algo.state.get("s1", {}).get("state") != "running"
        res = await confirm(ui, action, data["confirm_id"], params=params)
        assert res.status_code == 200, res.text
        if ctype:
            new = commands(ui, ctype)[: len(commands(ui, ctype)) - before]
            assert len(new) == 1, new
            if mode == "dry" and ctype != "DETACH_EA":  # DETACH_EA is a control command: it reaches the EA in dry too
                assert new[0]["status"] == "dry"
            else:
                await e.sync(2)
                assert e.sim.applied_count.get(new[0]["cmd_id"]) == 1  # the EA got and applied it exactly once
        if action == "strategy.start":
            assert e.algo.state["s1"]["state"] == "running"
        if action == "strategy.stop":
            assert e.algo.state["s1"]["state"] == "stopped"
        again = await confirm(ui, action, data["confirm_id"], params=params)
        assert again.status_code == 409 and again.json()["error"]["code"] == "confirm_unknown"
        if ctype:
            assert len(commands(ui, ctype)) == before + 1
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ confirm_id binding

def test_confirm_id_bound_to_user_action_params_and_ttl(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        eng = engine(ui)
        p = {"volume": 0.01}
        # changed params -> refused, and the id is gone
        cid = (await preview(ui, "order.buy", p)).json()["confirm_id"]
        r = await confirm(ui, "order.buy", cid, params={"volume": 0.02})
        assert r.status_code == 409 and r.json()["error"]["code"] == "confirm_mismatch"
        r = await confirm(ui, "order.buy", cid, params=p)
        assert r.json()["error"]["code"] == "confirm_unknown"
        # wrong action id
        cid = (await preview(ui, "order.buy", p)).json()["confirm_id"]
        r = await confirm(ui, "order.sell", cid)
        assert r.status_code == 409 and r.json()["error"]["code"] == "confirm_mismatch"
        # another signed-in user
        cid = (await preview(ui, "order.buy", p)).json()["confirm_id"]
        other = UIUser(id="someone-else", email="x@example.com", method="komuta")
        status, out = await eng.confirm(other, "order.buy", {"confirm_id": cid})
        assert status == 409 and out["error"]["code"] == "confirm_unknown"   # learns nothing ...
        assert cid in eng.pending                                            # ... and burns nothing
        r = await confirm(ui, "order.buy", cid, params=p)                    # the owner can still use it
        assert r.status_code == 200, r.text
        assert len(commands(ui, "OPEN")) == 1
        # a wrong action id from the owner does not burn it either; a params change from the owner does
        cid = (await preview(ui, "order.buy", p)).json()["confirm_id"]
        r = await confirm(ui, "order.sell", cid)
        assert r.json()["error"]["code"] == "confirm_mismatch" and cid in eng.pending
        r = await confirm(ui, "order.buy", cid, params={"volume": 0.03})
        assert r.json()["error"]["code"] == "confirm_mismatch" and cid not in eng.pending
        # expired
        now = [1000.0]
        eng.clock = lambda: now[0]
        cid = (await preview(ui, "order.buy", p)).json()["confirm_id"]
        now[0] += 61
        r = await confirm(ui, "order.buy", cid)
        assert r.status_code == 409 and r.json()["error"]["code"] in ("confirm_expired", "confirm_unknown")
        assert len(commands(ui, "OPEN")) == 1
        # unknown action -> 404 on both steps
        for path in ("/ui/api/actions/nope", "/ui/api/actions/nope/confirm", "/ui/api/actions/mt5.buy"):
            r = await ui.post(path, {"params": {}, "confirm_id": "x"})
            assert r.status_code == 404 and r.json()["error"]["code"] == "unknown_action", path
        # read actions have no confirm step
        r = await ui.post("/ui/api/actions/market.price/confirm", {"confirm_id": "uc_x"})
        assert r.status_code == 400
        await ui.aclose()
    run(go())


def test_action_routes_need_csrf_and_origin(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        for path in ("/ui/api/actions/order.buy", "/ui/api/actions/order.buy/confirm"):
            r = await ui.client.post(path, json={"params": {"volume": 0.01}})
            assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
            r = await ui.client.post(path, json={"params": {}}, headers={**ui.csrf(), "Origin": "https://evil.example"})
            assert r.status_code == 403
        r = await ui.client.get("/ui/api/actions")
        assert r.status_code == 200
        ui.client.cookies.clear()
        r = await ui.client.get("/ui/api/actions")
        assert r.status_code == 401
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ validation / bounds

@pytest.mark.parametrize("action,params", [
    ("order.buy", {"volume": 5.0}),                 # above MAX_LOT (1.0)
    ("order.buy", {"volume": True}),                # bool is not a number
    ("order.buy", {"volume": "nan"}),
    ("order.buy", {"symbol": "../etc"}),
    ("order.buy", {"price": 5000.0}),               # far from the market (2000)
    ("order.buy", {"risk_percent": 50, "sl": 1990}),  # above MAX_RISK_PERCENT
    ("order.buy", {"volume": 0.01, "risk_percent": 1, "sl": 1990}),
    ("order.buy", {"order_type": "fill_or_kill"}),
    ("position.close", {"ticket": 0}),
    ("position.close", {"ticket": 5, "percent": 150}),
    ("position.modify", {"ticket": 5}),             # neither SL nor TP
    ("bot.start", {"name": "not-a-bot"}),
    ("bot.start", {"name": "demo-bot", "timeframe": "Y1"}),
    ("order.buy", {"tool": "mt5.buy"}),
    ("order.buy", {"confirmed": True}),
])
def test_params_are_typed_and_bounded(tmp_path, action, params):
    async def go():
        ui = await UI(tmp_path).login()
        await ui.env.sync(2)
        r = await ui.env.run(preview(ui, action, params))
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_params", r.text
        assert ui.env.trader.store.recent_commands(5) == []
        await ui.aclose()
    run(go())


def test_out_of_scope_names_are_rejected_everywhere(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        engine(ui).rate_per_min = 10_000
        for name in FORBIDDEN_NAMES:
            assert all(name not in [p.name for p in a.params] for a in REGISTRY.values()), name
            assert name not in REGISTRY
            for action in REGISTRY:
                r = await ui.post(f"/ui/api/actions/{action}", {"params": {name: "live"}})
                assert r.status_code == 422, (name, action)
            r = await ui.post(f"/ui/api/actions/{name}", {"params": {}})
            assert r.status_code == 404
        s = ui.env.trader.settings
        assert (s.mode, s.live_ack, s.confirm_trades, s.max_lot) == ("demo", "", True, 1.0)
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ live mode phrase

def test_live_mode_requires_the_typed_phrase(tmp_path):
    async def go():
        ui = await UI(tmp_path, mode="live", live_ack=LIVE_ACK, account="real").login()
        e = ui.env
        await e.sync(2)
        listed = {a["id"]: a for a in (await ui.client.get("/ui/api/actions")).json()["actions"]}
        assert listed["order.buy"]["live_phrase_required"] is True
        assert listed["position.close"]["live_phrase_required"] is False
        data = (await preview(ui, "order.buy", {"volume": 0.01})).json()
        assert data["live_phrase_required"] is True and data["live_phrase"] == "XAUUSD BUY 0.01"
        r = await confirm(ui, "order.buy", data["confirm_id"])
        assert r.status_code == 409 and r.json()["error"]["code"] == "phrase_required"
        data = (await preview(ui, "order.buy", {"volume": 0.01})).json()
        r = await confirm(ui, "order.buy", data["confirm_id"], typed="XAUUSD SELL 0.01")
        assert r.status_code == 409 and r.json()["error"]["code"] == "phrase_mismatch"
        r = await confirm(ui, "order.buy", data["confirm_id"], typed="XAUUSD BUY 0.01")  # consumed by the miss
        assert r.json()["error"]["code"] == "confirm_unknown"
        await e.sync(2)
        assert commands(ui, "OPEN") == [] and e.sim.positions == []
        data = (await preview(ui, "order.buy", {"volume": 0.01})).json()
        r = await confirm(ui, "order.buy", data["confirm_id"], typed="  xauusd   buy 0.01 ")
        assert r.status_code == 200, r.text
        await e.sync(2)
        assert len(commands(ui, "OPEN")) == 1 and len(e.sim.positions) == 1
        # other money action: the action word; risk-reducing close: no phrase
        ticket = e.sim.positions[0]["ticket"]
        data = (await preview(ui, "position.modify", {"ticket": ticket, "sl": 1990})).json()
        assert data["live_phrase"] == "DEGISTIR"
        r = await confirm(ui, "position.modify", data["confirm_id"], typed="BASLAT")
        assert r.json()["error"]["code"] == "phrase_mismatch" and commands(ui, "MODIFY") == []
        data = (await preview(ui, "position.close", {"ticket": ticket})).json()
        assert data["live_phrase_required"] is False
        r = await confirm(ui, "position.close", data["confirm_id"])
        assert r.status_code == 200, r.text
        await e.sync(2)
        assert e.sim.positions == []
        await ui.aclose()
    run(go())


def test_locked_live_mode_refuses_every_money_action(tmp_path):
    async def go():
        ui = await UI(tmp_path, mode="live", account="real").login()  # no LIVE_ACK
        await ui.env.sync(2)
        for action, params in (("order.buy", {"volume": 0.01}), ("bot.start", {"name": "demo-bot"}),
                               ("strategy.start", {"name": "s1"}), ("position.modify", {"ticket": 1, "sl": 1990})):
            r = await ui.env.run(preview(ui, action, params))
            assert r.status_code == 409 and r.json()["error"]["code"] == "live_not_acknowledged", action
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ guards: EA, account, kill-switch

def test_disconnected_ea_and_real_account_in_demo_are_refused(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        r = await preview(ui, "order.buy", {"volume": 0.01})  # never synced
        assert r.status_code == 409 and r.json()["error"]["code"] == "ea_offline"
        assert "EA bağlı değil" in r.json()["error"]["message"]
        await ui.aclose()
        ui = await UI(tmp_path / "b", account="real").login()
        await ui.env.sync(2)
        r = await preview(ui, "order.sell", {"volume": 0.01})
        assert r.status_code == 409 and r.json()["error"]["code"] == "not_demo_account"
        assert ui.env.trader.store.recent_commands(5) == []
        await ui.aclose()
    run(go())


def test_kill_switch_blocks_new_orders_and_restarting_a_breached_unit(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        e = ui.env
        for _ in range(3):  # 3 positions > max_positions 2 of demo-bot
            e.sim.bot_open(BOT_MAGIC, "buy", 0.01)
        await e.sync(2)
        r = await preview(ui, "bot.start", {"name": "demo-bot"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "kill_switch", r.text
        e.algo.set_state("demo-bot", "killed", kind="bot", reason="test")
        r = await preview(ui, "order.buy", {"volume": 0.01})
        assert r.status_code == 409 and r.json()["error"]["code"] == "kill_switch"
        listed = {a["id"]: a for a in (await ui.client.get("/ui/api/actions")).json()["actions"]}
        assert listed["order.buy"]["available"] is False and listed["order.buy"]["unavailable_code"] == "kill_switch"
        # risk-reducing actions still work during the cleanup
        listed_close = listed["positions.close_all"]
        assert listed_close["available"] is True
        assert commands(ui, "OPEN") == [] and commands(ui, "ATTACH_EA") == []
        await ui.aclose()
    run(go())


def test_kill_switch_between_preview_and_confirm_blocks_the_order(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        e = ui.env
        await e.sync(2)
        cid = (await preview(ui, "order.buy", {"volume": 0.01})).json()["confirm_id"]
        e.sim.bot_open(BOT_MAGIC, "buy", 0.01)
        await e.sync(2)
        e.algo.set_state("demo-bot", "killed", kind="bot", reason="test")
        r = await confirm(ui, "order.buy", cid)
        assert r.status_code == 409 and r.json()["error"]["code"] == "kill_switch"
        assert commands(ui, "OPEN") == []
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ safety envelope

def test_rate_limit_and_pending_cap(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        eng = engine(ui)
        for i in range(5):
            r = await preview(ui, "order.buy", {"volume": 0.01})
            assert r.status_code == 200, (i, r.text)
        r = await preview(ui, "order.buy", {"volume": 0.01})
        assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_pending"
        eng.pending.clear()
        eng.calls.clear()
        eng.rate_per_min = 3
        for _ in range(3):
            await preview(ui, "positions.close_all")
        r = await preview(ui, "positions.close_all")
        assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
        r = await ui.post("/ui/api/positions/close-all")  # the per-route endpoints share the same budget
        assert r.status_code == 429
        assert commands(ui, "OPEN") == []
        await ui.aclose()
    run(go())


def test_audit_lines_for_preview_confirm_refusal_without_secrets(tmp_path, caplog):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        with caplog.at_level(logging.INFO, logger="mt5_trader.ui.actions"):
            data = (await preview(ui, "order.buy", {"volume": 0.01})).json()
            await confirm(ui, "order.buy", data["confirm_id"])
            await confirm(ui, "order.buy", data["confirm_id"])            # refused (used)
            await preview(ui, "order.buy", {"volume": 99})                 # refused (bounds)
        lines = [r.getMessage() for r in caplog.records if r.name == "mt5_trader.ui.actions"]
        joined = "\n".join(lines)
        assert any("preview" in x and "order.buy" in x and "-> ok" in x for x in lines)
        assert any("confirm" in x and "-> ok" in x for x in lines)
        assert any("refused" in x and "confirm_unknown" in x for x in lines)
        assert any("refused" in x and "invalid_params" in x for x in lines)
        assert "user=admin" in joined
        for secret in (EA_TOKEN, BRIDGE_TOKEN, PASSWORD, data["confirm_id"]):
            assert secret not in joined
        assert not re.search(r"(uc|cf)_[A-Za-z0-9_-]{10,}", joined)
        await ui.aclose()
    run(go())


def test_empty_telegram_allow_list_does_not_block_panel_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("ALLOWED_CHAT_IDS", "")

    async def go():
        ui = await UI(tmp_path, mode="dry", with_units=False).login()
        assert getattr(ui.env.stack, "telegram_bot", None) is None
        data = (await preview(ui, "order.sell", {"volume": 0.01})).json()
        r = await confirm(ui, "order.sell", data["confirm_id"])
        assert r.status_code == 200 and r.json()["result"]["status"] == "dry"
        await ui.aclose()
    run(go())


def test_confirm_trades_false_still_two_steps_in_the_panel(tmp_path):
    async def go():
        ui = await UI(tmp_path, mode="dry", with_units=False, confirm_trades=False).login()
        r = await preview(ui, "order.buy", {"volume": 0.01})
        assert r.json()["needs_confirmation"] is True and commands(ui, "OPEN") == []
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ parity with Telegram + bridge tools

def test_parity_every_telegram_command_and_tool_has_a_panel_equivalent_or_exclusion(tmp_path):
    ui = UI(tmp_path)
    covered = {c for a in REGISTRY.values() for c in a.telegram}
    for name in ui.env.stack.commands:
        assert name in covered or name in READ_PAGE_EQUIVALENTS or name in EXCLUDED_COMMANDS, (
            f"Telegram command /{name} has no panel action: add it to actions_api.REGISTRY or list it as excluded")
    tools = {a.tool for a in REGISTRY.values() if a.tool}
    for name, tool in ui.env.stack.tools.items():
        if tool.scope != "read":
            assert name in tools, f"trade tool {name} has no registry entry"
        else:
            assert name in tools or name in READ_TOOL_EQUIVALENTS, f"read tool {name} has no panel equivalent"
    # the matrix in the docs names every action, every command and every tool (English and Turkish)
    for doc in (ROOT / "docs" / "ADMIN-UI.md", ROOT / "docs" / "tr" / "ADMIN-UI.md"):
        text = doc.read_text(encoding="utf-8")
        for action in REGISTRY:
            assert f"`{action}`" in text, (doc, action)
        for name in ui.env.stack.commands:
            assert f"/{name}" in text, (doc, name)
        for name in ui.env.stack.tools:
            assert f"`{name}`" in text, (doc, name)


# ------------------------------------------------------------------ price typo guard is fail safe

def test_typo_guard_uses_a_fresh_quote_and_refuses_without_one(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        e = ui.env
        p = e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        for q in e.trader.quotes.values():
            q["_received"] = 0  # quiet period: the cached quote is stale
        # no EA sync while waiting -> no fresh quote -> refused, never skipped
        for action, params in (("order.buy", {"volume": 0.01, "price": 1990.0}),
                               ("order.sell", {"volume": 0.01, "sl": 20100.0}),
                               ("position.modify", {"ticket": p["ticket"], "sl": 19900.0})):
            r = await preview(ui, action, params)
            assert r.status_code == 409 and r.json()["error"]["code"] == "no_quote", (action, r.text)
            assert "güncel fiyat alınamadı" in r.json()["error"]["message"]
        # with the EA syncing, the guard fetches a fresh quote and catches the typo (previously skipped)
        for q in e.trader.quotes.values():
            q["_received"] = 0
        r = await e.run(preview(ui, "position.modify", {"ticket": p["ticket"], "sl": 19900.0}))
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_params", r.text
        for q in e.trader.quotes.values():
            q["_received"] = 0
        r = await e.run(preview(ui, "order.buy", {"volume": 0.01, "sl": 199.0}))
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_params", r.text
        # a market order without price/SL/TP needs no typo check
        r = await e.run(preview(ui, "order.buy", {"volume": 0.01}))
        assert r.status_code == 200, r.text
        assert commands(ui, "OPEN") == [] and commands(ui, "MODIFY") == []
        await ui.aclose()
    run(go())


def test_typo_guard_is_rechecked_at_confirm_on_the_stored_params(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        e = ui.env
        eng = engine(ui)
        p = e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        # 1) the quote vanishes between preview and confirm -> no_quote, nothing reaches the EA, the id is spent
        for action, params, ctype in (("order.buy", {"volume": 0.01, "sl": 1990.0}, "OPEN"),
                                      ("position.modify", {"ticket": p["ticket"], "sl": 1990.0}, "MODIFY")):
            await e.sync(1)
            r = await e.run(preview(ui, action, params))
            assert r.status_code == 200, r.text
            cid = r.json()["confirm_id"]
            for q in e.trader.quotes.values():
                q["_received"] = 0
            r = await ui.post(f"/ui/api/actions/{action}/confirm", {"confirm_id": cid})  # no EA sync: no fresh quote
            assert r.status_code == 409 and r.json()["error"]["code"] == "no_quote", (action, r.text)
            assert cid not in eng.pending  # strict single use, also on a temporary quote gap
            await e.sync(2)
            assert commands(ui, ctype) == []
        # 2) the price moves > 50 % between preview and confirm -> the stored SL is refused against the fresh quote
        await e.sync(1)
        cid = (await e.run(preview(ui, "order.buy", {"volume": 0.01, "sl": 1990.0}))).json()["confirm_id"]
        e.sim.set_price("XAUUSD", 4500.0, 4500.3)
        # the client cannot swap the checked values: params must hash to the stored ones
        r = await confirm(ui, "order.buy", cid, params={"volume": 0.01, "sl": 4400.0})
        assert r.json()["error"]["code"] == "confirm_mismatch"
        e.sim.set_price("XAUUSD", 2000.0, 2000.3)
        await e.sync(2)
        cid = (await e.run(preview(ui, "order.buy", {"volume": 0.01, "sl": 1990.0}))).json()["confirm_id"]
        e.sim.set_price("XAUUSD", 4500.0, 4500.3)
        await e.sync(1)  # the EA reports the moved market
        r = await confirm(ui, "order.buy", cid)
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_params", r.text
        await e.sync(2)
        assert commands(ui, "OPEN") == [] and len(e.sim.positions) == 1  # only the pre-existing position
        await ui.aclose()
    run(go())
