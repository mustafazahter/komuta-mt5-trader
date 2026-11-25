"""Runtime mode switch (mode_control.py): only the panel action ``mode.set`` and Telegram ``/mod <mode>`` can change
the effective mode, in memory only, with the live phrase, preconditions, TTL, caps, epoch-bound confirmations and
an audit line. No tool / bridge / MCP / plugin path exists."""

import asyncio
import logging
import re
import sqlite3
from pathlib import Path

import httpx
import pytest

from stack_kit import ToolError
from stack_kit.telegram import TelegramBot
from stack_ui import UIUser

from conftest import ROOT, Env, run
from mt5_trader import mode_control
from mt5_trader.config import Settings
from mt5_trader.db import Store
from mt5_trader.mode_control import LIVE_COOLDOWN_S, LIVE_PHRASE
from test_telegram import BOT_TOKEN, CHAT, FakeTelegram, press, wait_buttons
from test_ui import UI

LIVE_ACK = "I-ACCEPT-THE-RISK"
H = 3600.0


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def modes(e):
    return e.stack.mode_control


def with_clock(e) -> Clock:
    c = Clock()
    e.settings.clock = c
    return c


async def online(e, account=None):
    if account:
        e.sim.trade_mode = account
    await e.sync(2)


def opens(e):
    return [c for c in e.trader.store.recent_commands(100) if c["type"] == "OPEN"]


# ------------------------------------------------------------------ transition matrix + LIVE_ACK semantics

BOOTS = [("dry", "", "dry"), ("demo", "", "demo"), ("live", LIVE_ACK, "live"), ("live", "", "locked")]


@pytest.mark.parametrize("boot_mode,boot_ack,boot_eff", BOOTS)
@pytest.mark.parametrize("target", ["dry", "demo", "live"])
def test_transition_matrix(boot_mode, boot_ack, boot_eff, target):
    async def go():
        e = Env(mode=boot_mode, live_ack=boot_ack, account="real")
        await online(e)
        s, m = e.settings, modes(e)
        assert s.effective_mode == boot_eff and s.boot_effective_mode == boot_eff
        if target == boot_eff:
            with pytest.raises(ToolError) as exc:
                m.apply(target, actor="t", channel="panel")
            assert exc.value.code == "mode_unchanged"
            return await e.aclose()
        info = m.apply(target, actor="t", channel="panel")
        assert s.effective_mode == target == info["value"]
        assert info["boot_value"] == boot_eff and (s.mode, s.live_ack) == (boot_mode, boot_ack)  # env untouched
        assert s.live_acknowledged is (target == "live")      # runtime LIVE_ACK only through a live switch
        assert info["override"] is (target != boot_eff)
        data = await e.sync()
        assert data["mode"] == target and data["live_ack"] is (target == "live")
        # back to the boot mode clears the override (risk-reducing for live boots, always allowed)
        if boot_eff != "live" or target != "live":
            back = boot_eff if boot_eff != "locked" else "dry"
            if back != target:
                m.apply(back, actor="t", channel="panel")
                assert s.effective_mode == back
        await e.aclose()
    run(go())


def test_choice_lives_only_in_the_mode_file_not_the_db_or_env(tmp_path):
    async def go():
        db = tmp_path / "t.db"
        e = Env(mode="demo", store=Store(db))
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        assert e.settings.effective_mode == "live"
        await e.aclose()
        # nothing about the override reached the database (journal events are audit only)
        con = sqlite3.connect(db)
        keys = [r[0] for r in con.execute("SELECT key FROM settings")]
        values = " ".join(str(r[0]) for r in con.execute("SELECT value FROM settings"))
        con.close()
        assert not any("mode" in k for k in keys) and "override" not in values
        # persistence is ONLY the HMAC'd mode-state.json in DATA_DIR (tests/test_mode_persistence.py): another
        # DATA_DIR (no file) boots in the environment mode
        e2 = Env(mode="demo", store=Store(db))
        assert e2.settings.effective_mode == "demo" and modes(e2).info()["override"] is False
        assert (Path(e.settings.data_dir) / "mode-state.json").exists()
        await e2.aclose()
        # a fresh Settings object never carries an override, whatever the environment says
        assert Settings().mode_override is None and Settings().active_override() is None
    run(go())


# ------------------------------------------------------------------ TTL

def test_live_override_expires_back_to_boot_mode(caplog):
    async def go():
        e = Env(mode="demo", mode_override_ttl_h=12)
        c = with_clock(e)
        await online(e)
        m = modes(e)
        info = m.apply("live", actor="t", channel="telegram")
        assert info["override_expires_at"] is not None and e.settings.mode_override_ttl_h == 12
        c.t += 12 * H - 1
        assert e.settings.effective_mode == "live"
        c.t += 2
        assert e.settings.effective_mode == "demo"          # the property alone reverts (no tick needed)
        with caplog.at_level(logging.WARNING, logger="mt5_trader.mode"):
            data = await e.sync()                            # the sync hook ticks and logs
        assert data["mode"] == "demo" and data["live_ack"] is False
        assert e.settings.mode_override is None and m.info()["override"] is False
        assert any("channel=ttl live -> demo" in r.getMessage() for r in caplog.records)
        await e.aclose()
    run(go())


def test_ttl_zero_never_expires_and_live_boot_has_nothing_to_revert():
    async def go():
        e = Env(mode="demo", mode_override_ttl_h=0)
        c = with_clock(e)
        await online(e)
        info = modes(e).apply("live", actor="t", channel="panel")
        assert info["override_expires_at"] is None
        c.t += 1000 * H
        assert e.settings.effective_mode == "live"
        await e.aclose()
        e = Env(mode="live", live_ack=LIVE_ACK, account="real")
        c = with_clock(e)
        await online(e)
        modes(e).apply("demo", actor="t", channel="panel")
        assert modes(e).info()["override_expires_at"] is None   # only live overrides expire
        c.t += LIVE_COOLDOWN_S + 1
        info = modes(e).apply("live", actor="t", channel="panel")  # back to the boot mode: no override, no expiry
        assert info["override"] is False and info["override_expires_at"] is None
        c.t += 100 * H
        assert e.settings.effective_mode == "live"
        await e.aclose()
    run(go())


def test_ttl_env_is_validated(monkeypatch):
    from mt5_trader.config import ConfigError

    monkeypatch.setenv("MODE_OVERRIDE_TTL_HOURS", "-1")
    with pytest.raises(ConfigError):
        Settings.from_env()
    monkeypatch.setenv("MODE_OVERRIDE_TTL_HOURS", "0")
    assert Settings.from_env().mode_override_ttl_h == 0


# ------------------------------------------------------------------ preconditions

def test_live_preconditions_ea_account_cooldown_hourly_cap():
    async def go():
        e = Env(mode="demo")
        c = with_clock(e)
        m = modes(e)
        # EA never synced: live refused, dry/demo always allowed
        assert m.check("live", channel="panel")[0] == "ea_offline"
        m.apply("dry", actor="t", channel="panel")
        assert e.settings.effective_mode == "dry"
        await online(e)
        e.trader.account["trade_mode"] = "contest"
        assert m.check("live", channel="panel")[0] == "account_unknown"
        await online(e)
        assert m.check("live", channel="panel") is None
        assert m.check("staging", channel="panel")[0] == "invalid_mode"
        assert m.check("live", channel="bridge")[0] == "channel_not_allowed"
        assert m.check("dry", channel="panel")[0] == "mode_unchanged"
        # cooldown 10 min after a switch to live
        m.apply("live", actor="t", channel="panel")
        m.apply("demo", actor="t", channel="panel")
        code, _, extra = m.check("live", channel="panel")
        assert code == "live_cooldown" and extra["retry_after_s"] == LIVE_COOLDOWN_S
        c.t += LIVE_COOLDOWN_S - 10
        assert m.check("live", channel="panel")[2]["retry_after_s"] == 10
        with pytest.raises(ToolError) as exc:
            m.apply("live", actor="t", channel="panel")
        assert exc.value.code == "live_cooldown" and e.settings.effective_mode == "demo"
        c.t += 10
        # at most 3 per hour (t0, t0+600, t0+1200)
        for _ in range(2):
            m.apply("live", actor="t", channel="panel")
            m.apply("demo", actor="t", channel="panel")
            c.t += LIVE_COOLDOWN_S
        code, _, extra = m.check("live", channel="panel")
        assert code == "live_hourly_cap" and extra["retry_after_s"] == 3600 - 3 * LIVE_COOLDOWN_S
        c.t += extra["retry_after_s"]
        assert m.check("live", channel="panel") is None
        await e.aclose()
    run(go())


def test_unprotected_panel_refuses_every_mode_change(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        eng = ui.env.bridge_app.state.ui_actions
        for method in ("unprotected", "off"):
            user = UIUser(id="anon", email=None, method=method)
            listed = {a["id"]: a for a in eng.describe(user)["actions"]}["mode.set"]
            assert listed["available"] is False and listed["unavailable_code"] == "unprotected"
            assert all(not t["available"] for t in listed["mode_targets"].values())
            for target in ("dry", "live"):
                status, out = await eng.preview(user, "mode.set", {"mode": target})
                assert status == 409 and out["error"]["code"] == "unprotected"
        # a protected preview cannot be confirmed by an unprotected session either (other user id -> unknown, not burnt)
        r = await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "dry"}})
        cid = r.json()["confirm_id"]
        status, out = await eng.confirm(UIUser(id="anonymous", email=None, method="unprotected"), "mode.set",
                                        {"confirm_id": cid})
        assert status == 409 and out["error"]["code"] == "confirm_unknown"
        assert ui.env.settings.effective_mode == "demo"
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ panel mode.set through the two-step registry

def test_panel_live_switch_phrase_and_preview(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False, mode_override_ttl_h=12).login()
        e = ui.env
        await online(e)
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        listed = {a["id"]: a for a in (await ui.client.get("/ui/api/actions")).json()["actions"]}["mode.set"]
        assert listed["available"] is True and listed["group"] == "system" and listed["risk"] == "money"
        assert listed["params"][0]["choices"] == ["dry", "demo", "live"]
        assert listed["mode"]["value"] == "demo" and listed["mode_targets"]["live"]["phrase_required"] is True
        assert listed["mode_targets"]["demo"]["unavailable_code"] == "mode_unchanged"
        # missing phrase -> refused, id spent
        data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live"}})).json()
        assert data["live_phrase_required"] is True and data["live_phrase"] == LIVE_PHRASE
        mc = data["preview"]["mode_change"]
        assert mc["from"] == "demo" and mc["to"] == "live" and mc["open_positions"] == 1
        assert mc["account"] == {"login_masked": "…567", "server": "Sim-Demo", "kind": "demo"}
        assert "1234567" not in data["preview"]["text"] and "…567" in data["preview"]["text"]
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"]})
        assert r.status_code == 409 and r.json()["error"]["code"] == "phrase_required"
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"], "typed": LIVE_PHRASE})
        assert r.json()["error"]["code"] == "confirm_unknown"
        # wrong phrase -> refused, id spent
        data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live"}})).json()
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"], "typed": "I-ACCEPT-THE-RISK"})
        assert r.json()["error"]["code"] == "phrase_mismatch"
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"], "typed": LIVE_PHRASE})
        assert r.json()["error"]["code"] == "confirm_unknown"
        assert e.settings.effective_mode == "demo"
        # right phrase (case/space-insensitive) -> live
        data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live"}})).json()
        r = await ui.post("/ui/api/actions/mode.set/confirm",
                          {"confirm_id": data["confirm_id"], "typed": "  live   i-accept-the-risk ", "params": {"mode": "live"}})
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["value"] == "live" and res["override"] is True and res["override_expires_at"]
        assert e.settings.effective_mode == "live"
        # reporting: connection / overview / actions show the effective + boot mode
        conn = (await ui.client.get("/ui/api/connection")).json()["mode"]
        assert conn["value"] == "live" and conn["boot_value"] == "demo" and conn["override"] is True
        assert conn["override_expires_at"] == res["override_expires_at"] and conn["can_change_in_panel"] is True
        ov = (await ui.client.get("/ui/api/overview")).json()["mode"]
        assert ov["effective"] == "live" and ov["boot"] == "demo" and ov["override"] is True
        acts = (await ui.client.get("/ui/api/actions")).json()
        assert acts["mode"] == "live" and acts["live"] is True
        live_entry = {a["id"]: a for a in acts["actions"]}["mode.set"]
        assert live_entry["mode_targets"]["live"]["unavailable_code"] == "mode_unchanged"
        # back to dry: risk-reducing, no phrase, works with the EA offline too
        e.trader.last_sync = 1.0
        data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "dry"}})).json()
        assert data["live_phrase_required"] is False
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"]})
        assert r.status_code == 200 and e.settings.effective_mode == "dry"
        # positions were never touched by the switches
        assert len(e.sim.positions) == 1 and [c for c in e.trader.store.recent_commands(50)
                                              if c["type"] in ("CLOSE", "CLOSE_ALL")] == []
        await ui.aclose()
    run(go())


def test_panel_mode_set_binding_wrong_user_changed_params_expiry_and_cooldown(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        e = ui.env
        c = with_clock(e)
        await online(e)
        eng = e.bridge_app.state.ui_actions
        # other user
        cid = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "dry"}})).json()["confirm_id"]
        status, out = await eng.confirm(UIUser(id="other", email="o@example.com", method="komuta"), "mode.set",
                                        {"confirm_id": cid})
        assert status == 409 and out["error"]["code"] == "confirm_unknown"  # a foreign user neither learns nor burns it
        # changed params
        cid = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "dry"}})).json()["confirm_id"]
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": cid, "params": {"mode": "live"},
                                                                "typed": LIVE_PHRASE})
        assert r.status_code == 409 and r.json()["error"]["code"] == "confirm_mismatch"
        # expired
        now = [5000.0]
        eng.clock = lambda: now[0]
        cid = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "dry"}})).json()["confirm_id"]
        now[0] += 61
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": cid})
        assert r.json()["error"]["code"] in ("confirm_expired", "confirm_unknown")
        # invalid target, unknown field
        r = await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "locked"}})
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_params"
        r = await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live", "LIVE_ACK": LIVE_ACK}})
        assert r.status_code == 422
        assert e.settings.effective_mode == "demo"
        # cooldown is reported with seconds left (listing + preview)
        modes(e).apply("live", actor="t", channel="telegram")
        modes(e).apply("demo", actor="t", channel="telegram")
        c.t += 100
        listed = {a["id"]: a for a in (await ui.client.get("/ui/api/actions")).json()["actions"]}["mode.set"]
        assert listed["mode_targets"]["live"]["unavailable_code"] == "live_cooldown"
        assert listed["mode_targets"]["live"]["retry_after_s"] == LIVE_COOLDOWN_S - 100
        assert listed["mode_targets"]["dry"]["available"] is True
        r = await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live"}})
        assert r.status_code == 409 and r.json()["error"]["code"] == "live_cooldown"
        assert r.json()["error"]["retry_after_s"] == LIVE_COOLDOWN_S - 100
        await ui.aclose()
    run(go())


def test_live_switch_preconditions_recheck_at_confirm(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        e = ui.env
        await online(e)
        data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live"}})).json()
        e.trader.last_sync = 1.0          # EA drops between preview and confirm
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"], "typed": LIVE_PHRASE})
        assert r.status_code == 409 and r.json()["error"]["code"] == "ea_offline"
        assert e.settings.effective_mode == "demo"
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ pending confirmations invalidated

def test_mode_change_invalidates_pending_confirmations(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False, mode_override_ttl_h=12).login()
        e = ui.env
        c = with_clock(e)
        await online(e)
        # panel confirm_id issued in demo
        cid = (await ui.post("/ui/api/actions/order.buy", {"params": {"volume": 0.01}})).json()["confirm_id"]
        # stack confirm_id (Telegram / bridge / MCP path) issued in demo
        first = await e.stack.call("mt5.buy", {"volume": 0.01})
        bridge_first = (await e.bridge.post("/bridge/call/mt5.sell", json={"args": {"volume": 0.01}})).json()
        modes(e).apply("dry", actor="t", channel="telegram")
        r = await ui.post("/ui/api/actions/order.buy/confirm", {"confirm_id": cid})
        assert r.status_code == 409 and r.json()["error"]["code"] == "mode_changed"
        res = await e.stack.call("mt5.buy", {"volume": 0.01}, confirm_id=first["confirm_id"])
        assert res["ok"] is False and res["error"]["code"] == "confirm_expired"
        res = (await e.bridge.post("/bridge/call/mt5.sell", json={"args": {"volume": 0.01},
                                                                    "confirm_id": bridge_first["confirm_id"]})).json()
        assert res["ok"] is False and res["error"]["code"] == "confirm_expired"
        # a TTL revert invalidates too (even before any sync ticks it)
        modes(e).apply("live", actor="t", channel="panel")
        first = await e.stack.call("mt5.buy", {"volume": 0.01})
        assert first.get("needs_confirmation")
        c.t += 12 * H + 1
        res = await e.stack.call("mt5.buy", {"volume": 0.01}, confirm_id=first["confirm_id"])
        assert res["ok"] is False and res["error"]["code"] == "confirm_expired"
        assert opens(e) == []
        # an unchanged mode keeps working normally
        assert (await e.call("mt5.buy", {"volume": 0.01}))["ok"]
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ EA gets the mode; bot policy; positions untouched

def test_ea_receives_new_mode_bot_policy_and_positions_untouched():
    async def go():
        e = Env(mode="demo", account="demo")
        await online(e)
        pos = e.sim.bot_open(e.settings.magic, "buy", 0.02)
        e.sim.charts.append({"id": "c1", "symbol": "XAUUSD", "timeframe": "H1", "expert": "x", "bot": "demo-bot"})
        data = await e.sync()
        assert data["mode"] == "demo" and e.sim.charts                 # demo + demo account: bots stay
        modes(e).apply("dry", actor="t", channel="panel")
        data = await e.sync()
        assert data["mode"] == "dry" and data["live_ack"] is False
        assert [c for c in e.sim.charts if c.get("bot")] == []         # existing EA policy: bot charts closed
        await e.sync()
        assert any(ev["type"] == "ea.bots_stopped" for ev in e.trader.store.recent_events(50))
        assert [p["ticket"] for p in e.sim.positions] == [pos["ticket"]]  # never auto-closed
        assert [c for c in e.trader.store.recent_commands(50) if c["type"] in ("CLOSE", "CLOSE_ALL", "CANCEL_PENDING")] == []
        modes(e).apply("live", actor="t", channel="panel")
        data = await e.sync()
        assert data["mode"] == "live" and data["live_ack"] is True
        # live mode really trades through the EA (two-step tool, as before)
        r = await e.call("mt5.buy", {"volume": 0.01})
        assert r["ok"], r
        await e.sync(2)
        assert len(e.sim.positions) == 2
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ audit

def test_audit_lines(tmp_path, caplog):
    async def go():
        ui = await UI(tmp_path, with_units=False, mode_override_ttl_h=12).login()
        e = ui.env
        await online(e)
        with caplog.at_level(logging.INFO):
            data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live"}})).json()
            await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"], "typed": LIVE_PHRASE})
            await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "live"}})  # refused (unchanged)
        lines = [r.getMessage() for r in caplog.records]
        switch = [r for r in caplog.records if r.name == "mt5_trader.mode" and "MODE SWITCH actor=" in r.getMessage()]
        assert len(switch) == 1 and switch[0].levelno == logging.WARNING
        msg = switch[0].getMessage()
        assert "actor=panel:user-" in msg and "admin" not in msg and "channel=panel" in msg and "demo -> live" in msg
        assert re.search(r"expires=\d{4}-\d\d-\d\dT", msg)
        assert any("UI action refused" in x and "mode.set" in x and "mode_unchanged" in x for x in lines)
        joined = "\n".join(lines)
        assert data["confirm_id"] not in joined and "1234567" not in joined
        ev = [x for x in e.trader.store.recent_events(20) if x["type"] == "mode.changed"]
        assert ev and ev[0]["data"]["to"] == "live" and ev[0]["data"]["channel"] == "panel"
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ no tool / bridge / MCP / plugin path

def test_no_tool_bridge_mcp_or_plugin_can_change_the_mode():
    async def go():
        e = Env(mode="demo")
        await online(e)
        # 1) registry: no tool mentions or takes a mode
        for name, tool in e.stack.tools.items():
            assert "mode" not in name.lower(), name
            schema = str(tool.manifest()).lower()
            assert "mode_override" not in schema and "set_mode" not in schema, name
        # 2) bridge manifest + MCP tools/list
        m = (await e.bridge.get("/bridge/manifest")).json()
        assert not [t for t in m["tools"] if "mode" in t["name"].lower()]
        r = await e.bridge.post("/mcp", headers={"Accept": "application/json, text/event-stream"},
                                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [t["name"] for t in r.json()["result"]["tools"]]
        assert names and not [n for n in names if "mode" in n.lower()]
        # 3) every tool called with mode-ish args (bridge, confirmed) leaves the mode alone
        for name in list(e.stack.tools):
            for args in ({"mode": "live"}, {"MODE": "live", "LIVE_ACK": LIVE_ACK}):
                first = (await e.bridge.post(f"/bridge/call/{name}", json={"args": args})).json()
                if first.get("needs_confirmation"):
                    await e.bridge.post(f"/bridge/call/{name}", json={"args": args, "confirm_id": first["confirm_id"]})
        assert e.settings.effective_mode == "demo" and e.settings.mode_override is None
        # 4) only the two human channels touch the override in the source tree (no tool, plugin, bridge code)
        allowed = {"config.py", "mode_control.py", "actions_api.py", "commands.py", "__init__.py", "ui_api.py"}
        pat = re.compile(r"mode_override\b|mode_control|\.apply\(\s*[\"'](?:dry|demo|live)")
        offenders = []
        for path in [*(ROOT / "src" / "mt5_trader").glob("*.py"), *(ROOT / "plugins").glob("*.py"),
                     *(ROOT / "strategies").glob("*.py"), *(ROOT / "stack_kit").glob("*.py")]:
            if path.name in allowed and path.parent.name == "mt5_trader":
                continue
            if path.name == "core.py" and path.parent.name == "mt5_trader":
                # the core only READS the live-account check flag (fail closed), never switches
                text = path.read_text(encoding="utf-8")
                assert "mode_override" not in text and ".apply(" not in text
                assert text.count("mode_control") == 1 and 'getattr(self, "mode_control", None)' in text
                continue
            if path.name == "algo.py" and path.parent.name == "mt5_trader":
                # the algo layer may only apply a pending TTL expiry (tick), never switch
                text = path.read_text(encoding="utf-8")
                assert "mode_override" not in text and ".apply(" not in text and "modes.tick()" in text
                continue
            if pat.search(path.read_text(encoding="utf-8")):
                offenders.append(str(path))
        assert offenders == []
        # 5) ModeControl itself refuses any channel other than panel/telegram
        for ch in ("bridge", "mcp", "tool", "plugin", "ai"):
            with pytest.raises(ToolError) as exc:
                modes(e).apply("live", actor="x", channel=ch)
            assert exc.value.code == "channel_not_allowed"
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ Telegram /mod <mode>

def tmsg(text, uid=1, chat=CHAT, user=CHAT):
    return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": chat}, "from": {"id": user}, "text": text}}


def tbot(e, fake, confirm_timeout=3.0):
    return TelegramBot(BOT_TOKEN, allowed_chat_ids=[CHAT], stack=e.stack, transport=httpx.MockTransport(fake.handler),
                       confirm_timeout=confirm_timeout)


async def wait_text(fake, needle, timeout=3.0):
    for _ in range(int(timeout / 0.02)):
        if any(needle in t for t in fake.texts()):
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"{needle!r} not sent; sent: {fake.texts()}")


def test_telegram_status_and_non_live_switch():
    async def go():
        e = Env(mode="demo")
        await online(e)
        fake = FakeTelegram()
        bot = tbot(e, fake)
        await bot.process_update(tmsg("/mod"))
        assert "Açılış modu (MODE): demo · değişiklik yok" in fake.texts()[-1] and "/mod live" in fake.texts()[-1]
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod dry", uid=2)))
        buttons = await wait_buttons(fake)
        assert "demo → dry" in fake.texts()[-1] and e.settings.effective_mode == "demo"
        await bot.process_update(press(buttons[0]))
        await handler
        assert e.settings.effective_mode == "dry" and fake.texts()[-1].startswith("✅ Mod: dry")
        # cancel leaves it alone
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod demo", uid=3)))
        fake.sent.clear()
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[1]))
        await handler
        assert e.settings.effective_mode == "dry" and "İptal" in fake.texts()[-1]
        # bad arguments
        await bot.process_update(tmsg("/mod staging", uid=4))
        assert "Mod değişmedi" in fake.texts()[-1] and e.settings.effective_mode == "dry"
        await bot.aclose()
    run(go())


def test_telegram_live_switch_with_phrase_reply_and_status():
    async def go():
        e = Env(mode="demo", mode_override_ttl_h=12)
        await online(e)
        fake = FakeTelegram()
        bot = tbot(e, fake)
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live")))
        buttons = await wait_buttons(fake)
        assert "…567 @ Sim-Demo" in fake.texts()[-1] and LIVE_PHRASE in fake.texts()[-1]
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "60 sn")
        assert e.settings.effective_mode == "demo"                    # not before the phrase
        await bot.process_update(tmsg("live i-accept-the-risk", uid=5))
        await handler
        assert e.settings.effective_mode == "live" and fake.texts()[-1].startswith("✅ Mod: live")
        assert bot._message_handler is None                           # temporary text handler removed
        await bot.process_update(tmsg("/mod", uid=6))
        assert "Açılış modu (MODE): demo" in fake.texts()[-1] and "UTC" in fake.texts()[-1]
        assert "CANLI" in fake.texts()[-1]
        await bot.aclose()
    run(go())


def test_telegram_live_refusals_foreign_user_foreign_chat_timeout_mismatch(monkeypatch):
    monkeypatch.setattr(mode_control, "PHRASE_TIMEOUT_S", 0.3)

    async def go():
        e = Env(mode="demo")
        await online(e)
        fake = FakeTelegram()
        bot = tbot(e, fake)
        # foreign chat: ignored entirely
        await bot.process_update(tmsg("/mod live", chat=999, user=999))
        assert fake.sent == [] and e.settings.effective_mode == "demo"
        # foreign user cannot press the button; owner cancels
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live", uid=2)))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0], user=777))
        await asyncio.sleep(0.05)
        assert not handler.done()
        await bot.process_update(press(buttons[1]))
        await handler
        assert e.settings.effective_mode == "demo"
        # phrase from another user of the same chat does not count -> timeout
        fake.sent.clear()
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live", uid=3)))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "sn içinde")
        await bot.process_update(tmsg(LIVE_PHRASE, uid=4, user=777))
        await handler
        assert "süresinde yazılmadı" in fake.texts()[-1] and e.settings.effective_mode == "demo"
        assert bot._message_handler is None
        # wrong phrase -> refused (one attempt)
        fake.sent.clear()
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live", uid=5)))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "sn içinde")
        await bot.process_update(tmsg("I-ACCEPT-THE-RISK", uid=6))
        await handler
        assert "eşleşmedi" in fake.texts()[-1] and e.settings.effective_mode == "demo"
        # an existing free-text handler (e.g. ai-bot) keeps receiving other text and is restored afterwards
        seen = []

        async def ai(ctx):
            seen.append(ctx.text)

        bot.on_message(ai)
        fake.sent.clear()
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live", uid=7)))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "sn içinde")
        await bot.process_update(tmsg("hello ai", uid=8, user=777))
        await bot.process_update(tmsg(LIVE_PHRASE, uid=9))
        await handler
        assert seen == ["hello ai"] and e.settings.effective_mode == "live" and bot._message_handler is ai
        await bot.aclose()
    run(go())


def test_telegram_live_preconditions_refused_before_buttons():
    async def go():
        e = Env(mode="demo")                     # EA never synced
        fake = FakeTelegram()
        bot = tbot(e, fake)
        await bot.process_update(tmsg("/mod live"))
        assert fake.last_buttons() is None and "EA" in fake.texts()[-1] and e.settings.effective_mode == "demo"
        await bot.aclose()
    run(go())


def test_mod_from_a_non_telegram_channel_context_cannot_switch():
    """ai-bot runs stack commands on other channels with its own context object: /mod <mode> refuses there."""
    async def go():
        e = Env(mode="demo")
        await online(e)

        class OtherCtx:
            chat_id, user_id, command, args, text, bot = 1, 1, "mod", ["dry"], "/mod dry", None

            async def confirm(self, *a, **k):
                return True

            async def reply(self, *a, **k):
                return None

        out = await e.stack.commands["mod"].func(OtherCtx())
        assert "yalnız Telegram" in out and e.settings.effective_mode == "demo"
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ review fixes: units stop on every mode change

from test_algo import bars_up_to, bot as make_bot, confirmed, make_strategy  # noqa: E402


def buying_strategy():
    async def on_bar(ctx, bars):
        await ctx.buy(0.01)
    return make_strategy(on_bar)


def closes(e):
    return [c for c in e.trader.store.recent_commands(200) if c["type"] in ("CLOSE", "CLOSE_ALL", "CANCEL_PENDING")]


def test_strategy_started_in_dry_is_stopped_by_switch_to_live_and_sends_nothing():
    async def go():
        e = Env(mode="dry", strategies=buying_strategy())
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await online(e)
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        assert e.algo.state["s1"]["state"] == "running"
        prev = modes(e).preview("live")
        assert prev["units_to_stop"] == [{"name": "s1", "kind": "strategy", "pending_orders": 0}]
        assert "units to stop: s1" in prev["text"] and prev["pending_orders_warning"] is None
        info = modes(e).apply("live", actor="t", channel="panel")
        assert info["stopped_units"] == ["s1"]
        assert e.algo.state["s1"]["state"] == "stopped" and "mode changed" in e.algo.state["s1"]["reason"]
        await e.run(e.algo.run_once())
        await e.sync(2)
        assert opens(e) == [] and e.sim.positions == []          # no real order without a new confirmation
        await e.aclose()
    run(go())


def test_live_to_demo_with_real_account_stops_units_no_kill_no_close_and_warns():
    async def go():
        e = Env(mode="demo", account="real", strategies=buying_strategy(), algo_bots={"demo-bot": make_bot()}, mode_override_ttl_h=12)
        c = with_clock(e)
        await online(e)
        m = modes(e)
        m.apply("live", actor="t", channel="panel")
        e.algo.start_strategy("s1")
        e.algo.set_state("demo-bot", "running", kind="bot", chart_id="c9")
        e.sim.charts.append({"id": "c9", "symbol": "XAUUSD", "timeframe": "H1", "expert": "x", "bot": "demo-bot"})
        e.sim.bot_open(820001, "buy", 0.01)
        await e.sync(2)
        prev = m.preview("demo")
        assert [u["name"] for u in prev["units_to_stop"]] == ["demo-bot", "s1"]
        assert prev["real_account_warning"] and "REAL ACCOUNT: this mode will refuse trading incl. closing" in prev["text"]
        assert m.preview("dry")["real_account_warning"] and m.preview("live")["real_account_warning"] is None
        m.apply("demo", actor="t", channel="panel")
        await e.sync(4)
        st = {n: e.algo.state[n]["state"] for n in ("s1", "demo-bot")}
        assert st == {"s1": "stopped", "demo-bot": "stopped"}          # stopped, never killed
        assert closes(e) == [] and len(e.sim.positions) == 1           # no auto-close, nothing queued forever
        assert any(c_["type"] == "DETACH_EA" for c_ in e.trader.store.recent_commands(50))
        assert [ch for ch in e.sim.charts if ch.get("bot")] == []
        assert not [x for x in e.trader.store.recent_events(100) if x["type"] == "bot.killed"]
        # TTL expiry path: same stop, no kill, WARNING + alert
        c.t += LIVE_COOLDOWN_S + 1
        m.apply("live", actor="t", channel="panel")
        e.algo.start_strategy("s1")
        alerts = []
        e.trader.alert_hooks.append(alerts.append)
        c.t += 12 * H + 1
        await e.sync(3)
        assert e.settings.effective_mode == "demo" and e.algo.state["s1"]["state"] == "stopped"
        assert closes(e) == [] and len(e.sim.positions) == 1
        assert not [x for x in e.trader.store.recent_events(100) if x["type"] == "bot.killed"]
        assert alerts and "REAL ACCOUNT" in alerts[0] and "s1" in alerts[0]
        await e.aclose()
    run(go())


def test_ttl_expiry_before_sync_stops_a_strategy_before_its_next_order():
    async def go():
        e = Env(mode="demo", strategies=buying_strategy(), mode_override_ttl_h=12)
        c = with_clock(e)
        e.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        e.algo.start_strategy("s1")
        c.t += 12 * H + 1                                   # expired, no sync yet
        await e.run(e.algo.run_once())
        assert e.algo.state["s1"]["state"] == "stopped" and opens(e) == []
        await e.aclose()
    run(go())


def test_ttl_expiry_warning_log_with_real_account(caplog):
    async def go():
        e = Env(mode="demo", account="real", mode_override_ttl_h=12)
        c = with_clock(e)
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        c.t += 12 * H + 1
        with caplog.at_level(logging.WARNING, logger="mt5_trader.mode"):
            modes(e).tick()
        assert any("REAL account" in r.getMessage() and "remote screen" in r.getMessage() for r in caplog.records)
        await e.aclose()
    run(go())


def test_telegram_live_refused_when_panel_is_unprotected_or_auth_off(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        e = ui.env
        await online(e)
        rt = e.bridge_app.state.ui
        assert modes(e).check("live", channel="telegram") is None
        fake = FakeTelegram()
        bot = tbot(e, fake)
        rt.config.auth = "off"
        await bot.process_update(tmsg("/mod live"))
        assert fake.last_buttons() is None and "panel koruması kapalı" in fake.texts()[-1]
        rt.config.auth = "password"
        rt.config.force_protection = False
        rt.store.set_protection(False, actor="test")
        await bot.process_update(tmsg("/mod live", uid=2))
        assert fake.last_buttons() is None and "panel koruması kapalı" in fake.texts()[-1]
        assert e.settings.effective_mode == "demo"
        # dry/demo stay possible from Telegram (risk-reducing)
        assert modes(e).check("dry", channel="telegram") is None
        await bot.aclose()
        await ui.aclose()
        # headless (no panel mounted): no provider, the allow-list decides
        h = Env(mode="demo")
        await online(h)
        assert modes(h).protection_on() is None and modes(h).check("live", channel="telegram") is None
        await h.aclose()
    run(go())


def test_wait_text_keeps_a_handler_registered_during_the_wait(monkeypatch):
    monkeypatch.setattr(mode_control, "PHRASE_TIMEOUT_S", 0.3)

    async def go():
        e = Env(mode="demo")
        await online(e)
        fake = FakeTelegram()
        bot = tbot(e, fake)
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live")))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "sn içinde")

        async def other(ctx):
            return None

        bot.on_message(other)                     # e.g. ai-bot attaches its handler meanwhile
        await handler
        assert bot._message_handler is other and e.settings.effective_mode == "demo"
        await bot.aclose()
    run(go())


# ------------------------------------------------------------------ second review: restart, pending orders, races

from stack_kit.telegram import CommandContext  # noqa: E402


def test_restart_stops_unit_started_under_another_mode_boot_live(tmp_path, caplog):
    """Boot live (real account) -> runtime dry -> strategy started "to test" -> restart (boot live again): the unit
    must NOT resume trading real money without a new confirmation."""
    async def go():
        db = tmp_path / "t.db"
        e = Env(mode="live", live_ack=LIVE_ACK, account="real", store=Store(db), strategies=buying_strategy())
        await online(e)
        modes(e).apply("dry", actor="t", channel="panel")
        await confirmed(e, "mt5.strategy_start", {"name": "s1"})
        assert e.algo.state["s1"]["mode_at_start"] == "dry"
        await e.aclose()
        with caplog.at_level(logging.WARNING, logger="mt5_trader"):
            e2 = Env(mode="live", live_ack=LIVE_ACK, account="real", store=Store(db), strategies=buying_strategy())
        alerts = []
        e2.trader.alert_hooks.append(alerts.append)
        e2.algo.notifier = alerts.append
        e2.sim.bars[("XAUUSD", "H1")] = bars_up_to(51, 2000)
        await online(e2)
        st = e2.algo.state["s1"]
        assert st["state"] == "stopped" and "restart: mode differs / unknown" in st["reason"]
        assert any("restart: unit s1" in r.getMessage() for r in caplog.records)
        assert any("s1" in a and "Yeniden başlatma" in a for a in alerts)
        await e2.run(e2.algo.run_once())
        await e2.sync(3)
        assert [c for c in opens(e2) if c["status"] != "dry"] == []
        await e2.aclose()
    run(go())


def test_restart_after_live_override_real_account_no_kill_no_close(tmp_path):
    async def go():
        db = tmp_path / "t.db"
        e = Env(mode="demo", account="real", store=Store(db), strategies=buying_strategy(),
                algo_bots={"demo-bot": make_bot()})
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        e.algo.start_strategy("s1")
        e.algo.set_state("demo-bot", "running", kind="bot", chart_id="c9", mode_at_start="live")
        e.sim.bot_open(820001, "buy", 0.01)
        await e.sync(2)
        await e.aclose()
        e2 = Env(mode="demo", account="real", store=Store(db), strategies=buying_strategy(),
                 algo_bots={"demo-bot": make_bot()})
        e2.sim.positions = list(e.sim.positions)
        e2.sim.charts.append({"id": "c9", "symbol": "XAUUSD", "timeframe": "H1", "expert": "x", "bot": "demo-bot"})
        await online(e2)
        await e2.sync(3)
        assert {n: e2.algo.state[n]["state"] for n in ("s1", "demo-bot")} == {"s1": "stopped", "demo-bot": "stopped"}
        assert not [x for x in e2.trader.store.recent_events(100) if x["type"] == "bot.killed"]
        assert closes(e2) == [] and len(e2.sim.positions) == 1
        assert [ch for ch in e2.sim.charts if ch.get("bot")] == []          # reconcile detached the restored chart
        await e2.aclose()
    run(go())


def test_restart_resumes_unit_started_under_the_boot_mode_and_legacy_rows_stop(tmp_path):
    async def go():
        db = tmp_path / "t.db"
        e = Env(mode="demo", store=Store(db), strategies=buying_strategy())
        await online(e)
        e.algo.start_strategy("s1")
        await e.aclose()
        e2 = Env(mode="demo", store=Store(db), strategies=buying_strategy())
        assert e2.algo.state["s1"]["state"] == "running"                   # crash/redeploy continuity kept
        await e2.aclose()
        st = Store(db)
        state = st.get_setting("algo_state")
        state["s1"].pop("mode_at_start")                                     # row written by an older version
        st.set_setting("algo_state", state)
        e3 = Env(mode="demo", store=Store(db), strategies=buying_strategy())
        assert e3.algo.state["s1"]["state"] == "stopped" and "?" in e3.algo.state["s1"]["reason"]
        await e3.aclose()
    run(go())


def test_preview_lists_pending_orders_of_units_to_stop_and_warns():
    async def go():
        e = Env(mode="demo", strategies=buying_strategy())
        await online(e)
        e.algo.start_strategy("s1")
        e.sim.orders.append({"ticket": 5001, "symbol": "XAUUSD", "type": "buy_limit", "volume": 0.01, "price": 1990.0,
                             "sl": 0.0, "tp": 0.0, "magic": 820001, "time": 0})
        await e.sync()
        prev = modes(e).preview("dry")
        assert prev["units_to_stop"] == [{"name": "s1", "kind": "strategy", "pending_orders": 1}]
        assert prev["pending_orders_warning"] and "NOT cancelled and may still fill" in prev["text"]
        assert "s1 (bekleyen emir/pending orders: 1)" in prev["text"]
        modes(e).apply("dry", actor="t", channel="panel")
        assert not [c for c in e.trader.store.recent_commands(50) if c["type"] == "CANCEL_PENDING"]  # no auto-cancel
        await e.aclose()
    run(go())


def test_strategy_start_refused_when_mode_changes_between_guard_and_state(monkeypatch):
    async def go():
        e = Env(mode="dry", strategies=buying_strategy())
        await online(e)
        original = e.algo.preview_strategy_start

        def interleaved(name):
            out = original(name)
            modes(e).apply("live", actor="t", channel="panel")   # the loop switches while the tool thread runs
            return out

        monkeypatch.setattr(e.algo, "preview_strategy_start", interleaved)
        with pytest.raises(ToolError) as exc:
            e.algo.start_strategy("s1")
        assert exc.value.code == "mode_changed" and e.algo.state.get("s1", {}).get("state") != "running"
        await e.aclose()
    run(go())


def test_ttl_expiry_is_applied_before_a_strategy_order_without_any_sync():
    async def go():
        e = Env(mode="demo", strategies=buying_strategy(), result_wait_s=0.3, mode_override_ttl_h=12)
        c = with_clock(e)
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        e.algo.start_strategy("s1")
        epoch = modes(e).epoch
        c.t += 12 * H + 1
        with pytest.raises(ToolError) as exc:
            await e.algo.strategy_open("s1", "XAUUSD", 820001, "buy", 0.01, None, None, None, None)
        assert exc.value.code == "not_running"
        assert e.algo.state["s1"]["state"] == "stopped" and "mode changed" in e.algo.state["s1"]["reason"]
        assert modes(e).epoch == epoch + 1 and opens(e) == []
        await e.aclose()
    run(go())


def test_telegram_mod_refused_with_empty_or_changed_allow_list(monkeypatch):
    monkeypatch.setattr(mode_control, "PHRASE_TIMEOUT_S", 2.0)

    async def go():
        e = Env(mode="demo")
        await online(e)
        fake = FakeTelegram()
        empty = TelegramBot(BOT_TOKEN, allowed_chat_ids=set(), stack=e.stack,
                            transport=httpx.MockTransport(fake.handler))
        await empty.process_update(tmsg("/mod demo"))           # the kit ignores the chat entirely
        await empty.process_update(tmsg("/mod dry", uid=2))
        out = await e.stack.commands["mod"].func(CommandContext(empty, CHAT, CHAT, "/mod dry", "mod", ["dry"]))
        assert "ALLOWED_CHAT_IDS" in out and e.settings.effective_mode == "demo"
        await empty.aclose()
        # allow-list emptied during the phrase wait -> refused at apply
        bot = tbot(e, fake)
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live", uid=3)))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "sn içinde")
        await bot.process_update(tmsg(LIVE_PHRASE, uid=4))
        bot.allowed_chat_ids = set()
        await handler
        assert "artık izinli değil" in fake.texts()[-1] and e.settings.effective_mode == "demo"
        await bot.aclose()
    run(go())


def test_panel_confirm_refused_after_ttl_revert_applied_by_tick(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False, mode_override_ttl_h=12).login()
        e = ui.env
        c = with_clock(e)
        await online(e)
        ticket = e.sim.bot_open(e.settings.magic, "buy", 0.01)["ticket"]
        await e.sync(2)
        modes(e).apply("live", actor="t", channel="panel")
        data = (await ui.post("/ui/api/actions/position.close", {"params": {"ticket": ticket}})).json()
        cid = data["confirm_id"]
        c.t += 12 * H + 1
        modes(e).tick()
        r = await ui.post("/ui/api/actions/position.close/confirm", {"confirm_id": cid})
        assert r.status_code == 409 and r.json()["error"]["code"] in ("mode_changed", "confirm_expired")
        await e.sync(2)
        assert len(e.sim.positions) == 1
        # the stack confirm path too
        first = await e.stack.call("mt5.close_all", {})
        c.t += LIVE_COOLDOWN_S + 1
        modes(e).apply("live", actor="t", channel="panel")
        res = await e.stack.call("mt5.close_all", {}, confirm_id=first["confirm_id"])
        assert res["ok"] is False and res["error"]["code"] == "confirm_expired"
        await ui.aclose()
    run(go())


def test_stop_units_itself_detaches_a_starting_bot_whose_chart_is_not_reported_yet():
    async def go():
        e = Env(mode="demo", algo_bots={"demo-bot": make_bot()})
        await online(e)
        e.algo.set_state("demo-bot", "starting", kind="bot", chart_id="", mode_at_start="demo")
        assert e.trader.charts == []                              # the reconcile would have nothing to detach
        modes(e).apply("dry", actor="t", channel="panel")
        det = [c for c in e.trader.store.recent_commands(20) if c["type"] == "DETACH_EA"]
        assert len(det) == 1 and det[0]["source"] == "mode-change" and det[0]["payload"]["bot"] == "demo-bot"
        await e.sync(2)
        assert len([c for c in e.trader.store.recent_commands(20) if c["type"] == "DETACH_EA"]) == 1  # no duplicate
        await e.aclose()
    run(go())
