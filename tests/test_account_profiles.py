"""Account profiles (owner's decision): separate MT5 accounts for demo and live, coupled to the mode.

Profiles in the wizard (``MT5_DEMO_*`` / ``MT5_LIVE_*``), the ``mt5-ini`` start-up selection, the switch flow in
``mode_control.py`` (open-position guard, units stopped first, persisted ``account_switch``, the one restart helper
``mt5_control.py``, live applied only for the live account, timeout cancel), reporting and the restart interplay."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import shutil
import socket
import stat
import tempfile
import time

import pytest

from stack_kit import ToolError

from conftest import Env, run
from mt5_trader import mode_state
from mt5_trader import runtime_config as rc
from mt5_trader.mt5_control import TerminalControl, TerminalUnavailable
from test_algo import make_strategy
from test_mode_switch import LIVE_ACK, Clock, modes, online, tbot, tmsg, wait_text
from test_setup_api import Wizard
from test_telegram import FakeTelegram, press, wait_buttons
from test_ui import UI

DEMO_LOGIN, DEMO_SERVER, DEMO_PASS = "1234567", "Sim-Demo", "Demo-Pass-111"   # the simulator's default account
LIVE_LOGIN, LIVE_SERVER, LIVE_PASS = "7654321", "Sim-Live", "Live-Secret-Pass-999"
PROFILE_ENV = [f"MT5_{p}_{k}" for p in ("DEMO", "LIVE") for k in ("LOGIN", "SERVER", "PASSWORD")] + \
              ["MT5_LOGIN", "MT5_SERVER", "MT5_PASSWORD", "MODE", "ACCOUNT_SWITCH_TIMEOUT_MIN"]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in PROFILE_ENV:
        monkeypatch.delenv(name, raising=False)


class FakeTerminal:
    """Stands in for mt5_control.TerminalControl: records restart requests (and what the units looked like then)."""

    def __init__(self, env=None, available=True):
        self.env = env
        self.ok = available
        self.calls = []

    def available(self):
        return (True, None) if self.ok else (False, "not inside the image")

    def restart(self, reason):
        if not self.ok:
            raise TerminalUnavailable("not inside the image")
        units = dict(self.env.algo.state) if self.env is not None else {}
        path = self.env.settings.data_dir + "/mode-state.json" if self.env is not None else None
        self.calls.append({"reason": reason, "unit_states": {n: s.get("state") for n, s in units.items()},
                           "file_at_restart": json.loads(open(path).read()) if path and os.path.exists(path) else None})


def save_profiles(data_dir, demo=True, live=True):
    cfg = rc.RuntimeConfig(data_dir)
    if demo:
        cfg.save("MT5_DEMO_LOGIN", DEMO_LOGIN)
        cfg.save("MT5_DEMO_SERVER", DEMO_SERVER)
        cfg.save("MT5_DEMO_PASSWORD", DEMO_PASS)
    if live:
        cfg.save("MT5_LIVE_LOGIN", LIVE_LOGIN)
        cfg.save("MT5_LIVE_SERVER", LIVE_SERVER)
        cfg.save("MT5_LIVE_PASSWORD", LIVE_PASS)
    return cfg


def penv(tmp, demo=True, live=True, terminal=True, **kw):
    """Env with profiles in DATA_DIR and a fake restart helper."""
    tmp.mkdir(parents=True, exist_ok=True)
    save_profiles(str(tmp), demo, live)
    e = Env(data_dir=str(tmp), **kw)
    modes(e).terminal = FakeTerminal(e, available=terminal)
    return e


def login_as(e, which):
    if which == "live":
        e.sim.login, e.sim.server, e.sim.trade_mode = int(LIVE_LOGIN), LIVE_SERVER, "real"
    elif which == "demo":
        e.sim.login, e.sim.server, e.sim.trade_mode = int(DEMO_LOGIN), DEMO_SERVER, "demo"
    else:
        e.sim.login, e.sim.server, e.sim.trade_mode = 5550001, "Other-Real", "real"


def state(tmp):
    p = tmp / "mode-state.json"
    return json.loads(p.read_text()) if p.exists() else None


def alerts_of(e):
    out = []
    e.trader.alert_hooks.append(out.append)
    return out


# ------------------------------------------------------------------ fingerprint matching / reporting


def test_active_profile_matches_login_and_server(tmp_path):
    async def go():
        e = penv(tmp_path)
        m = modes(e)
        assert m.active_profile() == "unknown"                       # no account yet
        await online(e)
        assert m.active_profile() == "demo"
        login_as(e, "live")
        await e.sync()
        assert m.active_profile() == "live"
        e.sim.server = "Sim-Demo"                                     # same login, other server -> not the profile
        await e.sync()
        assert m.active_profile() == "none"
        login_as(e, "other")
        await e.sync()
        assert m.active_profile() == "none"
        v = m.profiles_view()
        assert v["demo"] == {"configured": True, "login_masked": "…567", "server": DEMO_SERVER, "source": "ui"}
        assert v["live"]["login_masked"] == "…321" and v["configured_any"] is True
        assert v["switching"]["state"] == "idle"
        await e.aclose()
    run(go())


def test_profile_fingerprint_equals_account_fingerprint(tmp_path):
    e = penv(tmp_path)
    m = modes(e)
    key = m._key(create=True)
    assert m._fingerprint(key, m.profiles()["live"]) == m._fingerprint(key, {"login": 7654321, "server": "Sim-Live"})
    assert m._fingerprint(key, m.profiles()["live"]) != m._fingerprint(key, m.profiles()["demo"])
    run(e.aclose())


def test_incomplete_profile_is_not_configured_and_env_source(tmp_path, monkeypatch):
    cfg = rc.RuntimeConfig(tmp_path)
    cfg.save("MT5_LIVE_LOGIN", LIVE_LOGIN)
    cfg.save("MT5_LIVE_SERVER", LIVE_SERVER)
    assert cfg.profile("live")["configured"] is False and cfg.profiles_configured() is False
    monkeypatch.setenv("MT5_LIVE_PASSWORD", LIVE_PASS)
    p = cfg.profile("live")
    assert p["configured"] is True and p["source"] == "ui" and "password" not in p
    monkeypatch.setenv("MT5_DEMO_LOGIN", DEMO_LOGIN)
    monkeypatch.setenv("MT5_DEMO_SERVER", DEMO_SERVER)
    monkeypatch.setenv("MT5_DEMO_PASSWORD", DEMO_PASS)
    assert cfg.profile("demo")["source"] == "env" and cfg.profile("demo", with_password=True)["password"] == DEMO_PASS


# ------------------------------------------------------------------ mt5-ini selection matrix


def write_state(tmp, mode, profile=None, account_switch=None, expires_at=None, live_ack=None, sign=True,
                boot_mode=None):
    tmp.mkdir(parents=True, exist_ok=True)
    kp = tmp / "mode-state.key"
    if not kp.exists():
        kp.write_text(os.urandom(32).hex())
    key = bytes.fromhex(kp.read_text().strip())
    rec = {"version": 1, "mode": mode, "selected_at": time.time(), "actor": "t", "channel": "panel",
           "expires_at": expires_at, "account_fp": "f" * 64,
           "live_ack_by_switch": (mode == "live") if live_ack is None else live_ack,
           "profile": profile, "account_switch": account_switch}
    if boot_mode is not None:          # None = a legacy record written before the env-wins rule
        rec["boot_mode"] = boot_mode
    rec["hmac"] = hmac.new(key, mode_state._canonical(rec), hashlib.sha256).hexdigest()
    if not sign:
        rec["profile"] = "live"
    (tmp / "mode-state.json").write_text(json.dumps(rec))


def ini_login(tmp, env_mode, capsys=None, **kw):
    ini = tmp / "startup.ini"
    ini.write_text("")
    rcode = rc.write_mt5_ini(ini, rc.RuntimeConfig(tmp), env_mode=env_mode, **kw)
    text = ini.read_bytes().decode()
    login = next((ln.split("=", 1)[1] for ln in text.split("\r\n") if ln.startswith("Login=")), None)
    return rcode, login, text


NOW = time.time()
SW_LIVE = {"target": "live", "requested_at": NOW - 60, "from_mode": "demo", "from_profile": "demo"}
SW_LIVE_OLD = {"target": "live", "requested_at": NOW - 3600, "from_mode": "demo", "from_profile": "demo"}


@pytest.mark.parametrize("case,env_mode,saved,expect", [
    ("boot live", "live", None, LIVE_LOGIN),
    ("boot demo", "demo", None, DEMO_LOGIN),
    ("boot dry", "dry", None, DEMO_LOGIN),
    ("saved live selection over boot demo", "demo", dict(mode="live", profile="live"), LIVE_LOGIN),
    ("saved dry keeps the live account", "demo", dict(mode="dry", profile="live"), LIVE_LOGIN),
    ("saved demo over boot live", "live", dict(mode="demo", profile="demo"), DEMO_LOGIN),
    ("pending live switch", "demo", dict(mode="live", profile="live", account_switch=SW_LIVE), LIVE_LOGIN),
    ("timed-out live switch -> previous", "demo", dict(mode="live", profile="live", account_switch=SW_LIVE_OLD),
     DEMO_LOGIN),
    ("tampered selection ignored", "demo", dict(mode="live", profile="demo", sign=False), DEMO_LOGIN),
    ("live without recorded switch ignored", "demo", dict(mode="live", profile="live", live_ack=False), DEMO_LOGIN),
    ("env MODE changed: saved live ignored", "dry", dict(mode="live", profile="live", boot_mode="demo"), DEMO_LOGIN),
    ("env MODE changed: saved demo ignored", "live", dict(mode="demo", profile="demo", boot_mode="dry"), LIVE_LOGIN),
    ("legacy live without boot_mode, env demo", "demo", dict(mode="live", profile="live", boot_mode=False), DEMO_LOGIN),
    ("legacy live without boot_mode, env live", "live", dict(mode="dry", profile="demo", boot_mode=False), DEMO_LOGIN),
])
def test_ini_selection_matrix(tmp_path, capsys, case, env_mode, saved, expect):
    save_profiles(tmp_path)
    if saved:
        saved = dict(saved)
        bm = saved.pop("boot_mode", env_mode)
        write_state(tmp_path, boot_mode=None if bm is False else bm, **saved)
    code, login, text = ini_login(tmp_path, env_mode)
    assert code == 0 and login == expect, case
    out = capsys.readouterr().out
    assert DEMO_PASS not in out and LIVE_PASS not in out and DEMO_LOGIN not in out and LIVE_LOGIN not in out
    assert stat.S_IMODE(os.stat(tmp_path / "startup.ini").st_mode) == 0o600


def test_ini_legacy_and_nothing_configured(tmp_path, monkeypatch, capsys):
    code, login, _ = ini_login(tmp_path, "demo")
    assert code == 3 and login is None                              # nothing configured: MT5 keeps its own login
    monkeypatch.setenv("MT5_LOGIN", "999888")
    monkeypatch.setenv("MT5_SERVER", "Broker-Real")
    monkeypatch.setenv("MT5_PASSWORD", "Legacy-Pass-1")
    code, login, text = ini_login(tmp_path, "live")
    assert code == 0 and login == "999888" and "Password=Legacy-Pass-1" in text   # no profile: legacy unchanged
    cfg = rc.RuntimeConfig(tmp_path)                                 # only a demo profile, boot live: a profile
    cfg.save("MT5_DEMO_LOGIN", DEMO_LOGIN)                           # exists -> exit 5, never the legacy account
    cfg.save("MT5_DEMO_SERVER", DEMO_SERVER)
    cfg.save("MT5_DEMO_PASSWORD", DEMO_PASS)
    code, login, text = ini_login(tmp_path, "live")
    assert code == 5 and login is None and text == ""
    code, login, _ = ini_login(tmp_path, "demo")
    assert code == 0 and login == DEMO_LOGIN
    assert "Legacy-Pass-1" not in capsys.readouterr().out


def test_ini_refuses_hostile_profile_values_without_fallback(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MT5_LIVE_LOGIN", LIVE_LOGIN)
    monkeypatch.setenv("MT5_LIVE_SERVER", LIVE_SERVER)
    monkeypatch.setenv("MT5_LIVE_PASSWORD", "x\r\n[Common]\r\nLogin=1")
    monkeypatch.setenv("MT5_LOGIN", "999888")
    monkeypatch.setenv("MT5_SERVER", "Broker-Real")
    monkeypatch.setenv("MT5_PASSWORD", "Legacy-Pass-1")
    code, login, text = ini_login(tmp_path, "live")
    assert code == 4 and text == "" and login is None                # never falls back to another account
    assert "Login=1" not in capsys.readouterr().out


def test_ini_cli_never_takes_the_password_as_argument(tmp_path, monkeypatch):
    save_profiles(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MODE", "live")
    ini = tmp_path / "s.ini"
    assert rc._main(["mt5-ini", str(ini)]) == 0
    assert f"Login={LIVE_LOGIN}" in ini.read_text()
    assert rc._main(["mt5-ini", str(ini), LIVE_PASS]) == 2          # the only interface: one path argument


# ------------------------------------------------------------------ restart helper


def test_restart_helper_refuses_outside_the_image():
    calls = []
    tc = TerminalControl(runner=calls.append)
    ok, why = tc.available()
    assert ok is False and "image" in why
    with pytest.raises(TerminalUnavailable) as exc:
        tc.restart("test")
    assert exc.value.code == "terminal_restart_unavailable" and calls == []


def test_restart_helper_uses_supervisorctl_restart_mt5():
    d = tempfile.mkdtemp(prefix="kb", dir="/tmp")
    try:
        conf, sock = os.path.join(d, "supervisord.conf"), os.path.join(d, "s.sock")
        open(conf, "w").close()
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(sock)
        calls = []
        tc = TerminalControl(runner=calls.append, conf=conf, sock=sock, which=lambda n: "/usr/bin/" + n)
        assert tc.available() == (True, None)
        tc.restart("account switch demo -> live")
        assert calls == [["/usr/bin/supervisorctl", "-c", conf, "restart", "mt5"]] and tc.requests == 1

        def broken(argv):
            raise FileNotFoundError("supervisorctl")
        with pytest.raises(TerminalUnavailable):
            TerminalControl(runner=broken, conf=conf, sock=sock, which=lambda n: "/x/" + n).restart("t")
        assert TerminalControl(runner=calls.append, conf=conf, sock=sock, which=lambda n: None).available()[0] is False
        srv.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------------ switch flow demo -> live


def test_demo_to_live_applies_only_after_the_live_account_reports(tmp_path, caplog):
    async def go():
        e = penv(tmp_path, mode="demo", mode_override_ttl_h=0)
        await online(e)
        m, term = modes(e), modes(e).terminal
        alerts = alerts_of(e)
        prev = m.preview("live")
        sw = prev["account_switch"]
        assert sw["from"] == "demo" and sw["to"] == "live" and sw["restart"] is True
        assert sw["open_positions"] == {"count": 0, "orders": 0, "units": [], "account_kind": "demo", "known": True,
                                        "ack_required": False}
        assert "ACCOUNT SWITCH" in prev["text"] and LIVE_LOGIN not in prev["text"]
        with caplog.at_level(logging.WARNING, logger="mt5_trader.mode"):
            info = m.apply("live", actor="telegram:987654321@4242424", channel="telegram")
        assert info["pending"] is True and info["value"] == "demo" and e.settings.effective_mode == "demo"
        assert len(term.calls) == 1 and info["account_switch"]["state"] == "restarting"
        rec = state(tmp_path)
        assert rec["mode"] == "live" and rec["profile"] == "live" and rec["account_switch"]["target"] == "live"
        assert rec["account_switch"]["from_profile"] == "demo"
        key = m._key(create=False)
        assert rec["account_fp"] == m._fingerprint(key, {"login": LIVE_LOGIN, "server": LIVE_SERVER})
        assert any("account switch requested" in a for a in alerts)
        # the old (demo) terminal keeps syncing: still demo, still pending
        await e.sync(3)
        assert e.settings.effective_mode == "demo" and m.switch is not None
        # wrong account in between is not enough either
        login_as(e, "other")
        await e.sync()
        assert e.settings.effective_mode == "demo" and m.switch is not None
        # the live account reports -> live applied
        login_as(e, "live")
        with caplog.at_level(logging.WARNING, logger="mt5_trader.mode"):
            data = await e.sync()
        assert e.settings.effective_mode == "live" and data["mode"] == "live" and data["live_ack"] is True
        assert m.switch is None and state(tmp_path)["account_switch"] is None and state(tmp_path)["mode"] == "live"
        assert any("MODE APPLIED" in a for a in alerts)
        logs = "\n".join(r.getMessage() for r in caplog.records)
        assert "MODE APPLIED mode=live" in logs and "ACCOUNT SWITCH requested" in logs
        assert "profile demo -> live" in logs
        for secret in (LIVE_PASS, DEMO_PASS, LIVE_LOGIN, DEMO_LOGIN, "987654321"):
            assert secret not in logs and all(secret not in a for a in alerts)
            assert secret not in (tmp_path / "mode-state.json").read_text()
        await e.aclose()
    run(go())


def test_wrong_account_times_out_cancels_reverts_and_alerts(tmp_path):
    async def go():
        clock = Clock(time.time())
        e = penv(tmp_path, mode="demo", clock=clock, account_switch_timeout_min=10)
        await online(e)
        m = modes(e)
        alerts = alerts_of(e)
        m.apply("live", actor="panel:admin", channel="panel")
        login_as(e, "other")
        await e.sync()
        clock.t += 9 * 60
        m.tick()
        assert m.switch is not None and e.settings.effective_mode == "demo"
        clock.t += 61
        m.tick()
        assert m.switch is None and e.settings.effective_mode == "demo"
        assert state(tmp_path) is None                               # back to boot demo + demo profile: file gone
        assert any("account switch failed, mode unchanged" in a for a in alerts)
        v = m.profiles_view()["switching"]
        assert v["state"] == "failed" and v["target"] == "live" and v["note_key"] == "switch.failed"
        # the live account showing up later changes nothing
        login_as(e, "live")
        await e.sync()
        assert e.settings.effective_mode == "demo"
        await e.aclose()
    run(go())


def test_cancel_reverts_to_previous_runtime_mode_and_profile(tmp_path):
    async def go():
        clock = Clock(time.time())
        e = penv(tmp_path, mode="dry", clock=clock)                 # boot dry; runtime demo; then live requested
        await online(e)
        m = modes(e)
        m.apply("demo", actor="t", channel="panel")
        assert state(tmp_path)["mode"] == "demo" and state(tmp_path)["profile"] == "demo"
        m.apply("live", actor="t", channel="panel")
        clock.t += 601
        m.tick()
        rec = state(tmp_path)
        assert rec["mode"] == "demo" and rec["profile"] == "demo" and rec["account_switch"] is None
        assert e.settings.effective_mode == "demo"
        await e.aclose()
    run(go())


def test_protection_off_blocks_the_live_switch_and_its_completion(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        m = modes(e)
        m.protection_provider = lambda: False
        with pytest.raises(ToolError) as exc:
            m.apply("live", actor="t", channel="telegram")
        assert exc.value.code == "unprotected" and m.terminal.calls == []
        m.protection_provider = lambda: True
        m.apply("live", actor="t", channel="telegram")
        m.protection_provider = lambda: False                         # switched off while waiting
        alerts = alerts_of(e)
        login_as(e, "live")
        await e.sync()
        assert e.settings.effective_mode == "demo" and m.switch is None
        assert any("account switch failed" in a for a in alerts)
        await e.aclose()
    run(go())


def test_live_switch_refused_when_the_terminal_cannot_restart(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo", terminal=False)
        await online(e)
        m = modes(e)
        assert m.targets(channel="panel")["live"]["unavailable_code"] == "terminal_restart_unavailable"
        with pytest.raises(ToolError) as exc:
            m.apply("live", actor="t", channel="panel")
        assert exc.value.code == "terminal_restart_unavailable"
        assert e.settings.effective_mode == "demo" and state(tmp_path) is None
        await e.aclose()
    run(go())


def test_restart_failure_after_persist_puts_the_previous_file_back(tmp_path):
    class Flaky(FakeTerminal):
        def restart(self, reason):
            raise TerminalUnavailable("spawn failed")

    async def go():
        e = penv(tmp_path, mode="dry")
        await online(e)
        m = modes(e)
        m.apply("demo", actor="t", channel="panel")                  # same account: mode only, file written
        before = (tmp_path / "mode-state.json").read_text()
        m.terminal = Flaky(e)
        with pytest.raises(ToolError) as exc:
            m.apply("live", actor="t", channel="panel")
        assert exc.value.code == "terminal_restart_unavailable"
        assert (tmp_path / "mode-state.json").read_text() == before and m.switch is None
        assert e.settings.effective_mode == "demo" and m.selected_profile == "demo"
        await e.aclose()
        e2 = penv(tmp_path / "b", mode="demo")                        # no previous file -> deleted again
        await online(e2)
        modes(e2).terminal = Flaky(e2)
        with pytest.raises(ToolError):
            modes(e2).apply("live", actor="t", channel="panel")
        assert state(tmp_path / "b") is None and e2.settings.effective_mode == "demo"
        await e2.aclose()
    run(go())


def test_units_are_stopped_before_the_restart_request(tmp_path):
    async def go():
        async def on_bar(ctx, bars):
            return None
        e = penv(tmp_path, mode="demo", strategies=make_strategy(on_bar))
        await online(e)
        e.algo.start_strategy("s1")
        assert e.algo.state["s1"]["state"] == "running"
        info = modes(e).apply("live", actor="t", channel="panel")
        call = modes(e).terminal.calls[0]
        assert call["unit_states"]["s1"] == "stopped"                # (a) before (c)
        assert call["file_at_restart"]["account_switch"]["target"] == "live"   # (b) before (c)
        assert info["stopped_units"] == ["s1"]
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ demo target


def test_live_to_demo_switches_now_and_reports_failure_after_timeout(tmp_path):
    async def go():
        clock = Clock(time.time())
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK, account="real", clock=clock)
        login_as(e, "live")
        await online(e)
        m = modes(e)
        alerts = alerts_of(e)
        info = m.apply("demo", actor="t", channel="panel")
        assert e.settings.effective_mode == "demo" and info["pending"] is False and len(m.terminal.calls) == 1
        assert state(tmp_path)["account_switch"]["target"] == "demo"
        clock.t += 601
        m.tick()
        assert e.settings.effective_mode == "demo" and m.switch is None
        assert any("account switch failed, mode stays demo" in a for a in alerts)
        assert m.profiles_view()["switching"]["note_key"] == "switch.failed_demo"
        await e.aclose()
    run(go())


def test_demo_switch_completes_when_the_demo_account_reports(tmp_path):
    async def go():
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK, account="real")
        login_as(e, "live")
        await online(e)
        m = modes(e)
        alerts = alerts_of(e)
        m.apply("demo", actor="t", channel="panel")
        login_as(e, "demo")
        await e.sync()
        assert m.switch is None and any("account switch complete" in a for a in alerts)
        assert state(tmp_path)["account_switch"] is None and state(tmp_path)["profile"] == "demo"
        await e.aclose()
    run(go())


def test_dry_never_switches_the_account(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        login_as(e, "live")
        await online(e)
        m = modes(e)
        prev = m.preview("dry")
        assert prev["account_switch"] is None and prev["account_note"] == "profile.dry_keeps_account"
        m.apply("dry", actor="t", channel="panel")
        assert m.terminal.calls == [] and state(tmp_path)["profile"] == "live"   # next MT5 start keeps this account
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ open-position guard


def live_with_position(tmp_path, **kw):
    e = penv(tmp_path, mode="live", live_ack=LIVE_ACK, account="real", **kw)
    login_as(e, "live")
    return e


def test_leaving_a_real_account_with_positions_needs_the_ack(tmp_path):
    async def go():
        e = live_with_position(tmp_path)
        await online(e)
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        e.sim.orders.append({"ticket": 900001, "symbol": "XAUUSD", "type": "buy_limit", "volume": 0.01,
                             "price": 1900.0, "sl": 0.0, "tp": 0.0, "magic": e.settings.magic})
        await e.sync(2)
        m = modes(e)
        prev = m.preview("demo")
        op = prev["account_switch"]["open_positions"]
        assert op["count"] == 1 and op["orders"] == 1 and op["ack_required"] is True and op["account_kind"] == "real"
        assert op["units"] == [{"name": "manual", "kind": "manual", "magic": e.settings.magic, "positions": 1,
                                "orders": 1}]
        with pytest.raises(ToolError) as exc:
            m.apply("demo", actor="t", channel="panel")
        assert exc.value.code == "open_positions_ack_required"
        assert e.settings.effective_mode == "live" and m.terminal.calls == [] and state(tmp_path) is None
        m.apply("demo", actor="t", channel="panel", ack_open_positions=True)
        assert e.settings.effective_mode == "demo" and len(m.terminal.calls) == 1
        assert len(e.sim.positions) == 1 and len(e.sim.orders) == 1  # nothing closed or cancelled
        await e.aclose()
    run(go())


def test_leaving_a_demo_account_with_positions_needs_no_ack(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        m = modes(e)
        op = m.preview("live")["account_switch"]["open_positions"]
        assert op["count"] == 1 and op["ack_required"] is False
        m.apply("live", actor="t", channel="panel")
        assert len(m.terminal.calls) == 1
        await e.aclose()
    run(go())


def test_panel_ack_param_is_bound_into_the_preview(tmp_path):
    async def go():
        save_profiles(str(tmp_path / "ui"))
        ui = await UI(tmp_path, with_units=False, mode="live", live_ack=LIVE_ACK, account="real").login()
        e = ui.env
        modes(e).terminal = FakeTerminal(e)
        login_as(e, "live")
        await online(e)
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        listed = {a["id"]: a for a in (await ui.client.get("/ui/api/actions")).json()["actions"]}["mode.set"]
        assert [p["name"] for p in listed["params"]] == ["mode", "ack_open_positions"]
        data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "demo"}})).json()
        sw = data["preview"]["mode_change"]["account_switch"]
        assert sw["from"] == "live" and sw["to"] == "demo" and sw["open_positions"]["ack_required"] is True
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"]})
        assert r.status_code == 409 and r.json()["error"]["code"] == "open_positions_ack_required"
        assert e.settings.effective_mode == "live"
        data = (await ui.post("/ui/api/actions/mode.set", {"params": {"mode": "demo"}})).json()
        r = await ui.post("/ui/api/actions/mode.set/confirm",                # ack cannot be added at confirm time
                          {"confirm_id": data["confirm_id"], "params": {"mode": "demo", "ack_open_positions": True}})
        assert r.status_code == 409 and r.json()["error"]["code"] == "confirm_mismatch"
        data = (await ui.post("/ui/api/actions/mode.set",
                              {"params": {"mode": "demo", "ack_open_positions": True}})).json()
        r = await ui.post("/ui/api/actions/mode.set/confirm", {"confirm_id": data["confirm_id"]})
        assert r.status_code == 200, r.text
        assert e.settings.effective_mode == "demo" and len(modes(e).terminal.calls) == 1
        # reporting contract
        conn = (await ui.client.get("/ui/api/connection")).json()
        p = conn["profiles"]
        assert set(p) == {"demo", "live", "active", "configured_any", "switching", "auto_login"}
        assert p["active"] == "live" and conn["account"]["profile"] == "live" and p["configured_any"] is True
        assert set(p["switching"]) == {"state", "target", "since", "timeout_at", "note_key", "note"}
        assert p["switching"]["state"] in ("restarting", "waiting_for_account") and p["switching"]["target"] == "demo"
        ov = (await ui.client.get("/ui/api/overview")).json()
        assert ov["profiles"]["live"]["login_masked"] == "…321" and ov["account"]["profile"] == "live"
        text = json.dumps(conn) + json.dumps(ov)
        assert LIVE_PASS not in text and DEMO_PASS not in text and LIVE_LOGIN not in text
        await ui.aclose()
    run(go())


def test_telegram_ack_word_required_after_the_phrase(tmp_path):
    async def go():
        e = live_with_position(tmp_path)
        await online(e)
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        fake = FakeTelegram()
        bot = tbot(e, fake)
        # without ACIK -> refused
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod demo", uid=1)))
        buttons = await wait_buttons(fake)
        assert "ACCOUNT SWITCH" in fake.texts()[-1]
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "ACIK yazın")
        await bot.process_update(tmsg("evet", uid=2))
        await handler
        assert "open_positions_ack_required" in fake.texts()[-1] and e.settings.effective_mode == "live"
        assert modes(e).terminal.calls == []
        # with ACIK -> switched
        fake.sent.clear()
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod demo", uid=3)))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0], uid=98))
        await wait_text(fake, "ACIK yazın")
        await bot.process_update(tmsg(" acik ", uid=4))
        await handler
        assert e.settings.effective_mode == "demo" and len(modes(e).terminal.calls) == 1
        await bot.aclose()
    run(go())


def test_telegram_live_switch_reports_pending(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        fake = FakeTelegram()
        bot = tbot(e, fake)
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod live")))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0]))
        await wait_text(fake, "60 sn")
        await bot.process_update(tmsg("LIVE I-ACCEPT-THE-RISK", uid=5))
        await handler
        assert fake.texts()[-1].startswith("🔄 Canlı hesap profiline geçiliyor") and e.settings.effective_mode == "demo"
        assert "ACIK" not in " ".join(fake.texts())                  # demo account left: no acknowledgement
        await bot.aclose()
    run(go())


# ------------------------------------------------------------------ no-profile fallback


def test_no_profile_nothing_changes(tmp_path):
    async def go():
        e = Env(data_dir=str(tmp_path), mode="demo")
        term = FakeTerminal(e)
        modes(e).terminal = term
        await online(e)
        m = modes(e)
        prev = m.preview("live")
        assert prev["account_switch"] is None and prev["account_note"] is None
        assert "ACCOUNT SWITCH" not in prev["text"] and "profile" not in prev["text"]
        m.apply("live", actor="t", channel="panel")
        assert e.settings.effective_mode == "live" and term.calls == []
        rec = state(tmp_path)
        assert "profile" not in rec and "account_switch" not in rec   # file format unchanged
        assert m.profiles_view()["configured_any"] is False and m.profiles_view()["active"] == "none"
        await e.aclose()
    run(go())


def test_missing_target_profile_switches_mode_only(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo", live=False)
        await online(e)
        m = modes(e)
        prev = m.preview("live")
        assert prev["account_switch"] is None and prev["account_note"] == "profile.no_profile"
        assert "no profile configured: the account stays as it is" in prev["text"]
        m.apply("live", actor="t", channel="panel")
        assert e.settings.effective_mode == "live" and m.terminal.calls == []
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ restart interplay


def test_persisted_switch_survives_a_restart_and_applies_for_the_live_account(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        await e.aclose()
        # container restart: MT5 starts with the target profile (start-up helper reads the persisted switch)
        code, login, _ = ini_login(tmp_path, "demo")
        assert code == 0 and login == LIVE_LOGIN
        e2 = penv(tmp_path, mode="demo")
        m2 = modes(e2)
        alerts = alerts_of(e2)
        assert e2.settings.effective_mode == "demo" and m2.switch is not None
        assert m2.profiles_view()["switching"]["state"] == "waiting_for_account"
        login_as(e2, "live")
        await e2.sync()
        assert e2.settings.effective_mode == "live" and any("MODE APPLIED" in a for a in alerts)
        await e2.aclose()
    run(go())


def test_persisted_switch_times_out_from_the_original_request(tmp_path):
    async def go():
        clock = Clock(time.time())
        e = penv(tmp_path, mode="demo", clock=clock)
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        await e.aclose()
        clock.t += 11 * 60                                           # down longer than the timeout
        e2 = penv(tmp_path, mode="demo", clock=clock)
        alerts = alerts_of(e2)
        modes(e2).tick()
        assert modes(e2).switch is None and e2.settings.effective_mode == "demo" and state(tmp_path) is None
        assert any("timed out while the service was down" in a for a in alerts)   # cancelled at boot already
        login_as(e2, "live")
        await e2.sync()
        assert e2.settings.effective_mode == "demo"
        await e2.aclose()
    run(go())


def test_restart_during_pending_live_keeps_the_previous_runtime_mode(tmp_path):
    async def go():
        e = penv(tmp_path, mode="dry")
        await online(e)
        modes(e).apply("demo", actor="t", channel="panel")
        modes(e).apply("live", actor="t", channel="panel")
        assert e.settings.effective_mode == "demo"
        await e.aclose()
        e2 = penv(tmp_path, mode="dry")
        assert e2.settings.effective_mode == "demo" and modes(e2).resume_mode() == "demo"
        await e2.aclose()
    run(go())


def test_tampered_account_switch_is_rejected(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        await e.aclose()
        p = tmp_path / "mode-state.json"
        rec = json.loads(p.read_text())
        rec["account_switch"]["requested_at"] += 3600
        p.write_text(json.dumps(rec))
        e2 = penv(tmp_path, mode="demo")
        assert modes(e2).switch is None and not p.exists() and (tmp_path / "mode-state.json.rejected").exists()
        await e2.aclose()
    run(go())


# ------------------------------------------------------------------ wizard: masking, NEVER_EDITABLE


def test_wizard_profile_fields_masked_and_write_only(tmp_path, monkeypatch):
    async def go():
        monkeypatch.setenv("MT5_DEMO_PASSWORD", DEMO_PASS)
        w = await Wizard(tmp_path).login()
        d = (await w.get()).json()
        group = [f for f in d["fields"] if f["group"] == "mt5_accounts"]
        assert [f["name"] for f in group] == ["MT5_AUTO_LOGIN", "MT5_DEMO_LOGIN", "MT5_DEMO_SERVER", "MT5_DEMO_PASSWORD",
                                              "MT5_LIVE_LOGIN", "MT5_LIVE_SERVER", "MT5_LIVE_PASSWORD"]
        assert all(f["restart_required"] is True and f["restart_reason"]["key"] == "restart.mt5_profile"
                   for f in group)
        by = {f["name"]: f for f in group}
        assert by["MT5_DEMO_PASSWORD"]["source"] == "env" and by["MT5_DEMO_PASSWORD"]["preview"] == "…"
        for name, value in (("MT5_LIVE_LOGIN", LIVE_LOGIN), ("MT5_LIVE_SERVER", LIVE_SERVER),
                            ("MT5_LIVE_PASSWORD", LIVE_PASS)):
            r = await w.put(name, value)
            assert r.status_code == 200, r.text
        r = await w.put("MT5_LIVE_LOGIN", "12ab")
        assert r.status_code == 422 and "MT5_LIVE_LOGIN" in r.json()["error"]["message"]
        r = await w.put("MT5_LIVE_PASSWORD", "a\nb")
        assert r.status_code == 422 and "a\nb" not in r.text
        text = (await w.get()).text
        by = {f["name"]: f for f in json.loads(text)["fields"]}
        assert by["MT5_LIVE_LOGIN"]["preview"] == "…321" and by["MT5_LIVE_PASSWORD"]["preview"] == "…"
        assert by["MT5_LIVE_SERVER"]["value"] == LIVE_SERVER and by["MT5_LIVE_LOGIN"]["source"] == "ui"
        assert LIVE_PASS not in text and LIVE_LOGIN not in text and DEMO_PASS not in text
        secrets_file = tmp_path / "ui" / "ui-secrets.json"
        assert stat.S_IMODE(os.stat(secrets_file).st_mode) == 0o600
        assert json.loads(secrets_file.read_text())["MT5_LIVE_PASSWORD"] == LIVE_PASS
        r = await w.delete("MT5_LIVE_PASSWORD")
        assert r.status_code == 200 and "MT5_LIVE_PASSWORD" not in json.loads(secrets_file.read_text())
        for locked in ("ACCOUNT_SWITCH_TIMEOUT_MIN", "MODE", "LIVE_ACK"):
            assert (await w.put(locked, "1")).status_code == 404
        await w.aclose()
    run(go())


def test_never_editable_and_schema_guards():
    assert "ACCOUNT_SWITCH_TIMEOUT_MIN" in rc.NEVER_EDITABLE and not (set(rc.BY_NAME) & rc.NEVER_EDITABLE)
    for name in rc.PROFILE_BASE:
        assert rc.BY_NAME[name].group == "mt5_accounts"
        assert rc.BY_NAME[name].store == ("setting" if name.endswith("SERVER") else "secret")


def test_switch_timeout_env_is_validated(monkeypatch):
    from mt5_trader.config import ConfigError, Settings
    for bad in ("0", "121", "nan"):
        monkeypatch.setenv("ACCOUNT_SWITCH_TIMEOUT_MIN", bad)
        with pytest.raises(ConfigError):
            Settings.from_env()
    monkeypatch.setenv("ACCOUNT_SWITCH_TIMEOUT_MIN", "30")
    assert Settings.from_env().account_switch_timeout_min == 30
    monkeypatch.delenv("ACCOUNT_SWITCH_TIMEOUT_MIN")
    assert Settings.from_env().account_switch_timeout_min == 10


# ------------------------------------------------------------------ MT5_AUTO_LOGIN switch (owner's decision)


def test_auto_login_default_on_and_validation(tmp_path):
    cfg = rc.RuntimeConfig(str(tmp_path))
    assert cfg.auto_login() is True
    cfg.save("MT5_AUTO_LOGIN", False)
    assert cfg.auto_login() is False
    cfg.save("MT5_AUTO_LOGIN", "true")
    assert cfg.auto_login() is True
    for bad in ("maybe", 1, None, ["x"]):
        with pytest.raises(ValueError):
            rc.validate("MT5_AUTO_LOGIN", bad)


def test_auto_login_off_writes_nothing_and_never_falls_back(tmp_path, monkeypatch):
    cfg = save_profiles(str(tmp_path))
    cfg.save("MT5_LOGIN", "1111111")
    cfg.save("MT5_SERVER", "Legacy-Srv")
    cfg.save("MT5_PASSWORD", "legacy-pass")
    ini = tmp_path / "startup.ini"
    assert rc.write_mt5_ini(ini, cfg, env_mode="demo") == 0 and "Login=" in ini.read_text()   # on: unchanged
    ini.unlink()
    cfg.save("MT5_AUTO_LOGIN", False)
    assert rc.write_mt5_ini(ini, cfg, env_mode="demo") == 6 and not ini.exists()
    assert rc.write_mt5_ini(ini, cfg, env_mode="live") == 6 and not ini.exists()
    # the helper crash path honours the environment switch (no legacy env account when auto-login is off)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "nowhere" / "x"))
    monkeypatch.setenv("MT5_AUTO_LOGIN", "false")
    monkeypatch.setattr(rc.RuntimeConfig, "__init__", lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert rc._main(["mt5-ini", str(tmp_path / "other.ini")]) == 6


def test_helper_crash_with_panel_settings_never_falls_back_to_env_account(tmp_path, monkeypatch):
    # the panel stores settings (the auto-login switch may be off) but they cannot be read: no legacy env account
    (tmp_path / "ui-settings.db").write_bytes(b"x")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MT5_AUTO_LOGIN", raising=False)
    monkeypatch.setattr(rc.RuntimeConfig, "__init__", lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert rc._main(["mt5-ini", str(tmp_path / "other.ini")]) == 5
    empty = tmp_path / "fresh"
    empty.mkdir()
    monkeypatch.setenv("DATA_DIR", str(empty))          # nothing stored at all: the old env path still works
    assert rc._main(["mt5-ini", str(tmp_path / "other.ini")]) == 1


def test_start_script_handles_exit_code_6():
    sh = open(os.path.join(os.path.dirname(__file__), "..", "deploy", "mt5", "start-mt5.sh")).read()
    assert 'ini_rc" = "6"' in sh and "MT5_AUTO_LOGIN" in sh


def test_profile_needs_no_password_when_auto_login_is_off(tmp_path):
    cfg = rc.RuntimeConfig(str(tmp_path))
    cfg.save("MT5_LIVE_LOGIN", LIVE_LOGIN)
    cfg.save("MT5_LIVE_SERVER", LIVE_SERVER)
    assert cfg.profile("live")["configured"] is False             # on: the password is required
    cfg.save("MT5_AUTO_LOGIN", False)
    assert cfg.profile("live")["configured"] is True              # off: number + server bind the live account
    assert "password" not in cfg.profile("live")


def test_live_switch_refused_while_a_plain_restart_is_still_starting_mt5(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        save_profiles(str(tmp_path))
        await online(e)
        m = modes(e)
        assert m.switch_plan("live")["restart"] is True
        m.terminal_restart_at = e.settings.clock()
        with pytest.raises(ToolError) as exc:
            m.apply("live", actor="t", channel="panel")
        assert exc.value.code == "restart_in_progress" and m.terminal.calls == []
        await e.aclose()
    run(go())


def test_live_switch_refused_when_auto_login_is_off_unless_already_on_the_live_account(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        rc.RuntimeConfig(str(tmp_path)).save("MT5_AUTO_LOGIN", False)
        await online(e)
        m = modes(e)
        assert m.profiles_view()["auto_login"] is False
        plan = m.switch_plan("live")
        assert plan["restart"] is True and plan["restart_available"] is False
        assert plan["restart_unavailable_reason"] == "auto_login_off"
        with pytest.raises(ToolError) as exc:                       # demo account connected: no automatic switch
            m.apply("live", actor="t", channel="panel")
        assert exc.value.code == "auto_login_off" and "uzak ekran" in str(exc.value)
        assert e.settings.effective_mode == "demo" and m.terminal.calls == []
        # the user logs in to the live account by hand: same account as the live profile, no restart needed
        login_as(e, "live")
        await e.sync()
        assert m.switch_plan("live")["restart"] is False
        await e.aclose()
    run(go())


def test_demo_switch_with_auto_login_off_keeps_the_account_and_never_restarts(tmp_path):
    async def go():
        e = penv(tmp_path, mode="dry")
        rc.RuntimeConfig(str(tmp_path)).save("MT5_AUTO_LOGIN", False)
        login_as(e, "live")                                   # the real account is connected, by hand
        await online(e)
        m = modes(e)
        pv = m.preview("demo")
        assert pv["account_note"] == "profile.auto_login_off" and pv["account_switch"] is None
        assert "Otomatik giriş kapalı" in pv["text"]
        m.apply("demo", actor="t", channel="panel", ack_open_positions=True)
        assert e.settings.effective_mode == "demo" and m.terminal.calls == []   # mode only; MT5 untouched
        await e.aclose()
    run(go())


def test_auto_login_wizard_put_and_notes(tmp_path):
    async def go():
        w = await Wizard(tmp_path).login()
        r = await w.put("MT5_AUTO_LOGIN", False)
        assert r.status_code == 200, r.text
        f = {x["name"]: x for x in (await w.get()).json()["fields"]}["MT5_AUTO_LOGIN"]
        assert f["kind"] == "switch" and f["value"] is False and f["restart_required"] is True
        assert (await w.put("MT5_AUTO_LOGIN", "perhaps")).status_code == 422
        # off: a profile with number + server only is complete (no incomplete-profile note)
        await w.put("MT5_LIVE_LOGIN", LIVE_LOGIN)
        await w.put("MT5_LIVE_SERVER", LIVE_SERVER)
        keys = [n["key"] for n in (await w.get()).json()["notes"]]
        assert "note.mt5_profile_incomplete" not in keys
        await w.put("MT5_AUTO_LOGIN", True)
        keys = [n["key"] for n in (await w.get()).json()["notes"]]
        assert "note.mt5_profile_incomplete" in keys              # on again: the password is missing
    run(go())
