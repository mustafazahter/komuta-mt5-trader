"""Persisted mode choice (owner decision): DATA_DIR/mode-state.json (HMAC, account fingerprint, 600), restored at boot
with guards (tamper/version/expiry, same account + protected panel for live), restart alerts, units resume rule."""

import hashlib
import hmac
import json
import logging
import os
import stat

import pytest

from stack_kit import ToolError

from conftest import Env, run
from mt5_trader import mode_control
from mt5_trader.db import Store
from test_algo import make_strategy
from test_mode_switch import H, LIVE_ACK, Clock, buying_strategy, modes, online, opens
from test_ui import UI


def env(tmp, **kw):
    kw.setdefault("store", Store(tmp / "t.db"))
    return Env(data_dir=str(tmp), **kw)


def state_file(tmp):
    return tmp / "mode-state.json"


def capture_alerts(e):
    out = []
    e.trader.alert_hooks.append(out.append)
    return out


async def switch_and_close(tmp, target, **kw):
    e = env(tmp, **kw)
    await online(e)
    modes(e).apply(target, actor="panel:admin", channel="panel")
    await e.aclose()
    return e


@pytest.mark.parametrize("boot,target", [("demo", "dry"), ("dry", "demo"), ("demo", "live")])
def test_switch_is_restored_by_a_new_app_instance(tmp_path, boot, target):
    async def go():
        await switch_and_close(tmp_path, target, mode=boot)
        assert state_file(tmp_path).exists()
        e = env(tmp_path, mode=boot)
        alerts = capture_alerts(e)
        if target == "live":   # live waits for the first sync's account check; display stays the boot mode
            assert e.settings.effective_mode == boot and modes(e).info()["restore_pending"] is True
        else:
            assert e.settings.effective_mode == target and modes(e).info()["restored"] is True
        data = await e.sync()
        assert data["mode"] == target and data["live_ack"] is (target == "live")   # EA gets the restored mode
        assert e.settings.effective_mode == target and modes(e).info()["restored"] is True
        assert any("mode restored after restart" in a for a in alerts)
        if target == "live":
            assert e.settings.live_ack == "" and e.settings.live_acknowledged is True   # env LIVE_ACK never copied
        await e.aclose()
    run(go())


def test_restore_logs_mode_restored(tmp_path, caplog):
    async def go():
        await switch_and_close(tmp_path, "dry", mode="demo")
        with caplog.at_level(logging.WARNING, logger="mt5_trader.mode"):
            e = env(tmp_path, mode="demo")
        assert any(r.getMessage().startswith("MODE RESTORED mode=dry selected_at=") and f"actor=panel:user-{hashlib.sha256(b'admin').hexdigest()[:8]}" in
                   r.getMessage() for r in caplog.records)
        await e.aclose()
    run(go())


def test_switch_back_to_boot_mode_deletes_the_file(tmp_path):
    async def go():
        e = env(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("dry", actor="t", channel="panel")
        assert state_file(tmp_path).exists()
        modes(e).apply("demo", actor="t", channel="panel")
        assert not state_file(tmp_path).exists()
        await e.aclose()
        e2 = env(tmp_path, mode="demo")
        assert e2.settings.effective_mode == "demo" and modes(e2).info()["restored"] is False
        await e2.aclose()
    run(go())


def test_file_format_permissions_and_no_raw_login(tmp_path):
    async def go():
        e = env(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("live", actor="telegram:987654321@4242424", channel="telegram")
        await e.aclose()
        for name in ("mode-state.json", "mode-state.key"):
            assert stat.S_IMODE(os.stat(tmp_path / name).st_mode) == 0o600, name
        text = state_file(tmp_path).read_text()
        rec = json.loads(text)
        assert set(rec) == {"version", "mode", "selected_at", "actor", "channel", "expires_at", "account_fp",
                            "live_ack_by_switch", "boot_mode", "hmac"}
        assert rec["boot_mode"] == "demo" and "admin" not in text
        assert rec["mode"] == "live" and rec["live_ack_by_switch"] is True and rec["expires_at"] is None
        assert "1234567" not in text and "Sim-Demo" not in text and len(rec["account_fp"]) == 64
        assert "987654321" not in text and "4242424" not in text and rec["actor"] == "telegram:…321@…424"
        assert LIVE_ACK not in text
    run(go())


@pytest.mark.parametrize("damage", ["tampered", "corrupt", "old_version", "key_missing"])
def test_bad_file_is_ignored_with_alert(tmp_path, damage):
    async def go():
        await switch_and_close(tmp_path, "dry", mode="demo")
        p = state_file(tmp_path)
        if damage == "tampered":
            rec = json.loads(p.read_text())
            rec["mode"] = "live"
            rec["live_ack_by_switch"] = True
            p.write_text(json.dumps(rec))
        elif damage == "corrupt":
            p.write_text("{not json")
        elif damage == "old_version":   # validly signed, but another schema version
            rec = json.loads(p.read_text())
            rec["version"] = 0
            key = bytes.fromhex((tmp_path / "mode-state.key").read_text().strip())
            rec["hmac"] = hmac.new(key, mode_control._canonical(rec), hashlib.sha256).hexdigest()
            p.write_text(json.dumps(rec))
        else:
            (tmp_path / "mode-state.key").unlink()
        e = env(tmp_path, mode="demo")
        alerts = capture_alerts(e)
        assert e.settings.effective_mode == "demo" and modes(e).pending_restore is None
        await online(e)
        assert e.settings.effective_mode == "demo"
        assert any("saved mode file ignored" in a for a in alerts)
        assert not p.exists() and (tmp_path / "mode-state.json.rejected").exists()
        await e.aclose()
    run(go())


def test_expired_file_is_ignored_and_ttl_is_absolute_across_restart(tmp_path):
    async def go():
        c = Clock()
        e = env(tmp_path, mode="demo", mode_override_ttl_h=12, clock=c)
        await online(e)
        info = modes(e).apply("live", actor="t", channel="panel")
        exp = info["override_expires_at"]
        await e.aclose()
        c2 = Clock(c.t + 11 * H)                      # restart within the TTL: same absolute expiry
        e2 = env(tmp_path, mode="demo", mode_override_ttl_h=12, clock=c2)
        await online(e2)
        assert e2.settings.effective_mode == "live" and modes(e2).info()["override_expires_at"] == exp
        c2.t += H + 1
        await e2.sync()
        assert e2.settings.effective_mode == "demo" and not state_file(tmp_path).exists()
        await e2.aclose()
        # a file whose expiry passed while the service was down is ignored
        e3 = env(tmp_path, mode="demo", mode_override_ttl_h=12, clock=Clock(c.t + 20 * H))
        await online(e3)
        modes(e3).apply("live", actor="t", channel="panel")
        await e3.aclose()
        e4 = env(tmp_path, mode="demo", mode_override_ttl_h=12, clock=Clock(c.t + 40 * H))
        alerts = capture_alerts(e4)
        await online(e4)
        assert e4.settings.effective_mode == "demo" and any("expired" in a for a in alerts)
        assert (tmp_path / "mode-state.json.rejected").exists()   # rejected at load, not at the first sync
        await e4.aclose()
    run(go())


def _patch_account(e, **changes):
    orig = e.sim.request_body

    def body(watch=None):
        b = orig(watch)
        b["account"] = {**b["account"], **changes}
        for k, v in changes.items():
            if v is None:
                b["account"].pop(k)
        return b

    e.sim.request_body = body


@pytest.mark.parametrize("account", [{"login": 7654321}, {"server": "Other-Live"}, {"login": None}])
def test_live_not_restored_for_another_or_unknown_account(tmp_path, account):
    async def go():
        e = env(tmp_path, mode="demo", strategies=buying_strategy())
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        e.algo.start_strategy("s1")
        await e.aclose()
        e2 = env(tmp_path, mode="demo", strategies=buying_strategy())
        assert e2.algo.state["s1"]["state"] == "running"         # resumes provisionally under the pending live
        alerts = capture_alerts(e2)
        _patch_account(e2, **account)
        data = await e2.sync()
        assert data["mode"] == "demo" and data["live_ack"] is False
        assert e2.settings.effective_mode == "demo" and not state_file(tmp_path).exists()
        assert e2.algo.state["s1"]["state"] == "stopped"          # never runs under the boot mode
        assert any("live not restored" in a and "switch again" in a for a in alerts)
        await e2.run(e2.algo.run_once())
        assert opens(e2) == []
        await e2.aclose()
    run(go())


def test_live_not_restored_when_panel_is_unprotected_at_first_sync(tmp_path):
    async def go():
        await switch_and_close(tmp_path / "d", "live", mode="demo")
        ui = UI(tmp_path, with_units=False, mode="demo", data_dir=str(tmp_path / "d"))
        await ui.login()
        ui.env.bridge_app.state.ui.config.auth = "off"
        alerts = capture_alerts(ui.env)
        await online(ui.env)
        assert ui.env.settings.effective_mode == "demo" and not state_file(tmp_path / "d").exists()
        assert any("panel protection is off" in a for a in alerts)
        await ui.aclose()
    run(go())


def test_write_failure_refuses_the_switch(tmp_path, monkeypatch):
    async def go():
        e = env(tmp_path, mode="demo")
        await online(e)

        def boom(*a, **k):
            raise OSError("read-only file system")

        monkeypatch.setattr(mode_control.os, "replace", boom)
        with pytest.raises(ToolError) as exc:
            modes(e).apply("live", actor="t", channel="panel")
        assert exc.value.code == "mode_persist_failed"
        assert e.settings.effective_mode == "demo" and e.settings.mode_override is None
        assert not state_file(tmp_path).exists() and not list(tmp_path.glob("mode-state.json.tmp*"))
        await e.aclose()
    run(go())


def test_units_resume_only_under_the_restored_mode(tmp_path):
    async def go():
        e = env(tmp_path, mode="dry", strategies=make_strategy(lambda ctx, bars: None))
        await online(e)
        modes(e).apply("demo", actor="t", channel="panel")
        e.algo.start_strategy("s1")                               # started under demo
        await e.aclose()
        e2 = env(tmp_path, mode="dry", strategies=make_strategy(lambda ctx, bars: None))
        assert e2.settings.effective_mode == "demo" and e2.algo.state["s1"]["state"] == "running"
        modes(e2).apply("dry", actor="t", channel="panel")      # back to boot: unit stopped, file deleted
        e2.algo.set_state("s1", "running", kind="strategy", mode_at_start="demo")   # stale row
        await e2.aclose()
        e3 = env(tmp_path, mode="dry", strategies=make_strategy(lambda ctx, bars: None))
        assert e3.settings.effective_mode == "dry" and e3.algo.state["s1"]["state"] == "stopped"
        await e3.aclose()
    run(go())


def test_connection_reports_restored(tmp_path):
    async def go():
        await switch_and_close(tmp_path / "d", "dry", mode="demo")
        ui = await UI(tmp_path, with_units=False, mode="demo", data_dir=str(tmp_path / "d")).login()
        m = (await ui.client.get("/ui/api/connection")).json()["mode"]
        assert m["value"] == "dry" and m["restored"] is True and m["restored_at"]
        assert m["restored_note"] == "Yeniden başlatma sonrası geri yüklendi"
        ov = (await ui.client.get("/ui/api/overview")).json()["mode"]
        assert ov["restored"] is True
        await ui.aclose()
    run(go())


def test_live_expiring_between_boot_and_first_sync_is_not_restored(tmp_path):
    async def go():
        c = Clock()
        e = env(tmp_path, mode="demo", mode_override_ttl_h=1, clock=c)
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        await e.aclose()
        c2 = Clock(c.t + 0.5 * H)
        e2 = env(tmp_path, mode="demo", mode_override_ttl_h=1, clock=c2)
        assert modes(e2).pending_restore is not None
        alerts = capture_alerts(e2)
        c2.t += H                                      # expires before the EA's first sync
        await online(e2)
        assert e2.settings.effective_mode == "demo" and not state_file(tmp_path).exists()
        assert any("live not restored: expired" in a for a in alerts)
        assert not any("mode restored after restart" in a for a in alerts)
        await e2.aclose()
    run(go())


def test_signed_live_file_without_the_two_step_flag_is_rejected(tmp_path):
    async def go():
        await switch_and_close(tmp_path, "live", mode="demo")
        p = state_file(tmp_path)
        rec = json.loads(p.read_text())
        rec["live_ack_by_switch"] = False
        key = bytes.fromhex((tmp_path / "mode-state.key").read_text().strip())
        rec["hmac"] = hmac.new(key, mode_control._canonical(rec), hashlib.sha256).hexdigest()
        p.write_text(json.dumps(rec))
        e = env(tmp_path, mode="demo")
        await online(e)
        assert e.settings.effective_mode == "demo" and modes(e).pending_restore is None
        assert (tmp_path / "mode-state.json.rejected").exists()
        await e.aclose()
    run(go())
