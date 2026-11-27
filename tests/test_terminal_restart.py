"""Plain MT5 restart (panel header button, action ``terminal.restart``; owner's decision).

No stack tool exists for it (so no bridge/MCP/plugin/webhook/Telegram path); it needs a protected panel; units are
stopped first and positions are NEVER closed; one per two minutes; refused while an account switch is pending."""

import logging

import pytest

from stack_ui import UIUser

from conftest import run
from mt5_trader.mode_control import RESTART_COOLDOWN_S
from mt5_trader.actions_api import REGISTRY
from test_actions_api import commands, confirm, preview
from test_mode_switch import Clock
from test_ui import UI


class Terminal:
    """Stands in for mt5_control.TerminalControl."""

    def __init__(self, available=True, boom=False):
        self.ok, self.boom = available, boom
        self.requests = 0
        self.reasons = []
        self.last_failure = None

    def available(self):
        return (True, None) if self.ok else (False, "not inside the image")

    def restart(self, reason):
        if self.boom:
            raise OSError("spawn failed")
        self.requests += 1
        self.reasons.append(reason)


def setup(ui, **kw):
    t = Terminal(**kw)
    m = ui.env.stack.mode_control
    m.terminal = t
    clock = Clock()
    ui.env.settings.clock = clock
    return m, t, clock


def test_action_is_registered_without_a_stack_tool_and_has_no_telegram_twin():
    a = REGISTRY["terminal.restart"]
    assert a.tool is None and a.params == () and a.risk == "low" and a.telegram == ()


def test_no_tool_or_bridge_path_can_restart_mt5(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        names = " ".join(ui.env.stack.tools)
        assert "restart" not in names and "terminal" not in names
        assert "restart" not in " ".join(ui.env.stack.commands)            # not a Telegram command either
        # the generic action path never accepts a tool/function field for it
        m, t, _ = setup(ui)
        r = await ui.post("/ui/api/actions/terminal.restart", {"params": {"tool": "mt5.close_all"}})
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_params" and t.requests == 0
        await ui.aclose()
    run(go())


def test_preview_lists_what_is_interrupted_and_changes_nothing(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        e = ui.env
        await e.sync(2)
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        e.algo.set_state("s1", "running", kind="strategy")
        m, t, _ = setup(ui)
        r = await preview(ui, "terminal.restart")
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["needs_confirmation"] and data["live_phrase_required"] is False and data["expires_in"] == 60
        text = data["preview"]["text"]
        for needle in ("1-3 dk", "Save As", "Durdurulacak birimler", "s1", "açık pozisyon", "KAPANMAZ", "otomatik giriş"):
            assert needle in text, needle
        mc = data["preview"]["mode_change"]
        assert [u["name"] for u in mc["units_to_stop"]] == ["s1"] and mc["open_positions"] == 1
        assert t.requests == 0 and e.algo.state["s1"]["state"] == "running"       # a preview restarts nothing
        await ui.aclose()
    run(go())


def test_confirm_stops_units_never_closes_positions_and_restarts_once(tmp_path, caplog):
    async def go():
        ui = await UI(tmp_path).login()
        e = ui.env
        await e.sync(2)
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        e.algo.set_state("s1", "running", kind="strategy")
        m, t, _ = setup(ui)
        alerts = []
        e.trader.alert_hooks.append(alerts.append)
        before = len(e.trader.positions)
        data = (await preview(ui, "terminal.restart")).json()
        with caplog.at_level(logging.WARNING):
            res = await confirm(ui, "terminal.restart", data["confirm_id"])
        assert res.status_code == 200, res.text
        out = res.json()["result"]
        assert out["restarting"] is True and out["stopped_units"] == ["s1"] and out["positions_closed"] is False
        assert t.requests == 1 and e.algo.state["s1"]["state"] == "stopped"
        assert commands(ui, "CLOSE") == [] and commands(ui, "CLOSE_ALL") == []
        assert len(e.trader.positions) == before                                      # nothing closed
        assert any("MT5 RESTART requested" in r.message for r in caplog.records)
        assert any("MT5 yeniden başlatılıyor" in a for a in alerts)
        again = await confirm(ui, "terminal.restart", data["confirm_id"])
        assert again.status_code == 409 and again.json()["error"]["code"] == "confirm_unknown"
        assert t.requests == 1
        await ui.aclose()
    run(go())


def test_cooldown_blocks_a_second_restart_until_it_passes(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        m, t, clock = setup(ui)
        d1 = (await preview(ui, "terminal.restart")).json()
        assert (await confirm(ui, "terminal.restart", d1["confirm_id"])).status_code == 200
        r = await preview(ui, "terminal.restart")
        assert r.status_code == 409 and r.json()["error"]["code"] == "restart_cooldown"
        listed = {a["id"]: a for a in (await ui.client.get("/ui/api/actions")).json()["actions"]}["terminal.restart"]
        assert listed["available"] is False and listed["unavailable_code"] == "restart_cooldown"
        clock.t += RESTART_COOLDOWN_S + 1
        d2 = (await preview(ui, "terminal.restart")).json()
        assert (await confirm(ui, "terminal.restart", d2["confirm_id"])).status_code == 200
        assert t.requests == 2
        await ui.aclose()
    run(go())


def test_cooldown_is_rechecked_at_confirm(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        m, t, _ = setup(ui)
        a = (await preview(ui, "terminal.restart")).json()
        b = (await preview(ui, "terminal.restart")).json()                   # two open previews
        assert (await confirm(ui, "terminal.restart", a["confirm_id"])).status_code == 200
        r = await confirm(ui, "terminal.restart", b["confirm_id"])
        assert r.status_code == 409 and r.json()["error"]["code"] == "restart_cooldown" and t.requests == 1
        await ui.aclose()
    run(go())


def test_unprotected_panel_is_refused_everywhere(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        m, t, _ = setup(ui)
        eng = ui.env.bridge_app.state.ui_actions
        for method in ("unprotected", "off"):
            user = UIUser(id="anon", email=None, method=method)
            listed = {a["id"]: a for a in eng.describe(user)["actions"]}["terminal.restart"]
            assert listed["available"] is False and listed["unavailable_code"] == "unprotected"
            status, out = await eng.preview(user, "terminal.restart", {})
            assert status == 409 and out["error"]["code"] == "unprotected"
        assert t.requests == 0
        # the engine's own guard refuses any other channel
        assert m.restart_check(channel="telegram", protected=True)[0] == "channel_not_allowed"
        assert m.restart_check(channel="bridge", protected=True)[0] == "channel_not_allowed"
        await ui.aclose()
    run(go())


def test_refused_while_an_account_switch_is_pending(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        m, t, _ = setup(ui)
        m.switch = {"target": "live", "state": "waiting_for_account", "requested_at": 1.0}
        r = await preview(ui, "terminal.restart")
        assert r.status_code == 409 and r.json()["error"]["code"] == "account_switch_pending"
        m.switch = None
        assert (await preview(ui, "terminal.restart")).status_code == 200
        await ui.aclose()
    run(go())


def test_unavailable_outside_the_image_and_failed_start_report_honestly(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        e = ui.env
        await e.sync(2)
        e.algo.set_state("s1", "running", kind="strategy")
        m, t, _ = setup(ui, available=False)
        r = await preview(ui, "terminal.restart")
        assert r.status_code == 409 and r.json()["error"]["code"] == "terminal_restart_unavailable"
        assert e.algo.state["s1"]["state"] == "running"                       # nothing was stopped
        m.terminal = Terminal(boom=True)                                      # available, but the start fails
        d = (await preview(ui, "terminal.restart")).json()
        res = await confirm(ui, "terminal.restart", d["confirm_id"])
        assert res.status_code == 409 and res.json()["error"]["code"] == "terminal_restart_unavailable"
        assert m.terminal_restart_at is None                                  # no cooldown for a failed start
        await ui.aclose()
    run(go())


def test_header_button_and_confirm_dialog_exist_on_every_page():
    from pathlib import Path

    ui_dir = Path(__file__).resolve().parent.parent / "src" / "mt5_trader" / "ui"
    pages = sorted(ui_dir.glob("*.html"))
    assert pages
    for page in pages:
        assert "data-restart-mt5" in page.read_text(encoding="utf-8"), page.name
    js = (ui_dir / "app.js").read_text(encoding="utf-8")
    assert 'terminal.restart' in js and 'data-restart-mt5' in js


def test_account_switch_started_after_the_preview_blocks_the_confirm(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        await ui.env.sync(2)
        m, t, _ = setup(ui)
        d = (await preview(ui, "terminal.restart")).json()
        m.switch = {"target": "live", "state": "restarting", "requested_at": 1.0}
        r = await confirm(ui, "terminal.restart", d["confirm_id"])
        assert r.status_code == 409 and r.json()["error"]["code"] == "account_switch_pending" and t.requests == 0
        await ui.aclose()
    run(go())
