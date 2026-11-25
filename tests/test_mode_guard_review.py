"""Final review of mode persistence + account profiles: live bound to its account on every sync, no second switch
while an account switch is pending (explicit cancel instead), env MODE wins over the saved file (core and mt5-ini
agree), acknowledgement when positions are unknown, restart helper result, re-request after a core restart,
helper exit 5, file permission repair, masked panel actor, and the reviewer's mutation survivors."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import stat
import sys
import threading
import time

import pytest

from stack_kit import ToolError

from conftest import Env, run
from mt5_trader import mode_state
from mt5_trader import mt5_control
from mt5_trader import runtime_config as rc
from mt5_trader.mt5_control import TerminalControl
from test_account_profiles import (DEMO_LOGIN, DEMO_SERVER, LIVE_LOGIN, LIVE_SERVER, FakeTerminal, _clean_env,  # noqa
                                   alerts_of, login_as, penv, state, write_state)
from test_mode_switch import LIVE_ACK, Clock, buying_strategy, modes, online, opens, tbot, tmsg, wait_text
from test_telegram import FakeTelegram, press, wait_buttons


def buys_refused(e):
    return [c for c in e.trader.store.recent_commands(50) if c["type"] == "OPEN"]


async def live_on_live_account(tmp, **kw):
    e = penv(tmp, mode="demo", **kw)
    await online(e)
    modes(e).apply("live", actor="t", channel="panel")
    login_as(e, "live")
    await e.sync()
    assert e.settings.effective_mode == "live"
    return e


# ------------------------------------------------------------------ 1. live bound to the account (every sync)

@pytest.mark.parametrize("other", ["other", "unknown"])
def test_runtime_live_falls_back_when_the_account_changes(tmp_path, other):
    async def go():
        e = await live_on_live_account(tmp_path, strategies=buying_strategy())
        e.algo.start_strategy("s1")
        alerts = alerts_of(e)
        if other == "unknown":
            orig = e.sim.request_body

            def body(watch=None):
                b = orig(watch)
                b["account"].pop("login")
                return b

            e.sim.request_body = body
        else:
            login_as(e, "other")
        data = await e.sync()
        assert data["mode"] == "demo" and data["live_ack"] is False      # the EA is never granted live again
        assert e.settings.effective_mode == "demo" and modes(e).live_fp is None
        assert (state(tmp_path) or {}).get("mode") != "live"             # saved choice reverted
        assert e.algo.state["s1"]["state"] == "stopped"
        assert any("live account mismatch" in a for a in alerts)
        with pytest.raises(ToolError):
            e.trader.guard_trading()                                     # demo guard: the account is real
        await e.aclose()
    run(go())


def test_env_live_boot_is_blocked_until_the_live_profile_account_matches(tmp_path):
    async def go():
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK)
        login_as(e, "other")
        alerts = alerts_of(e)
        data = await e.sync()
        assert data["mode"] == "locked" and data["live_ack"] is False
        assert e.settings.account_lock == "live_account_mismatch"
        with pytest.raises(ToolError) as exc:
            e.trader.guard_trading()
        assert exc.value.code == "live_account_mismatch"
        r = await e.stack.call("mt5.buy", {"volume": 0.01, "sl": 1990})
        assert r["ok"] is False and r["error"]["code"] == "live_account_mismatch"
        # a command queued before the lock is refused at delivery with the coded reason
        e.settings.account_lock = None
        e.trader.queue_now("OPEN", {"symbol": "XAUUSD", "direction": "buy", "order": "market", "volume": 0.01,
                                    "price": 0, "sl": 1990.0, "tp": 0, "max_deviation": 2.0}, source="t")
        await e.sync()
        failed = [c for c in e.trader.store.recent_commands(10) if c["type"] == "OPEN"][0]
        assert failed["status"] == "failed" and "live account mismatch" in failed["message"]
        assert any("trading blocked" in a for a in alerts)
        login_as(e, "live")
        data = await e.sync()
        assert data["mode"] == "live" and data["live_ack"] is True and e.settings.account_lock is None
        await e.aclose()
    run(go())


def test_live_without_profiles_is_bound_to_the_account_it_was_switched_on():
    async def go():
        e = Env(mode="demo", account="real")
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        assert modes(e).live_fp
        e.sim.login = 9990001
        data = await e.sync()
        assert data["mode"] == "demo" and e.settings.effective_mode == "demo"
        await e.aclose()
    run(go())


def test_env_live_without_any_profile_keeps_todays_behaviour():
    async def go():
        e = Env(mode="live", live_ack=LIVE_ACK, account="real")
        await online(e)
        e.sim.login = 9990001
        data = await e.sync()
        assert data["mode"] == "live" and e.settings.account_lock is None
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ 2. no second switch while one is pending

def test_second_switch_refused_while_an_account_switch_is_pending(tmp_path):
    async def go():
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK)
        login_as(e, "live")
        await e.sync()
        m = modes(e)
        m.apply("demo", actor="t", channel="panel")          # restart to the demo profile in flight
        await e.sync()
        assert m.switch is not None
        for target in ("live", "dry"):
            assert m.check(target, channel="panel")[0] == "account_switch_pending"
            with pytest.raises(ToolError) as exc:
                m.apply(target, actor="t", channel="telegram")
            assert exc.value.code == "account_switch_pending"
        assert m.switch is not None and e.settings.effective_mode == "demo"
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ 6. explicit cancel

def test_cancel_a_pending_live_switch_with_the_current_mode(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        m = modes(e)
        m.apply("live", actor="t", channel="panel")
        assert m.switch is not None and e.settings.effective_mode == "demo"
        assert m.check("demo", channel="panel") is None
        prev = m.preview("demo")
        assert prev["cancel_pending"] is True and prev["phrase_required"] is False
        assert "MT5 may still log into the other account" in prev["text"]
        alerts = alerts_of(e)
        out = m.apply("demo", actor="t", channel="panel")
        assert out["cancelled"] is True and m.switch is None and e.settings.effective_mode == "demo"
        rec = state(tmp_path)
        assert rec is None or (rec["mode"] == "demo" and rec.get("account_switch") is None)
        assert any("MT5 may still log into the other account" in a for a in alerts)
        assert m.check("live", channel="panel") is None or m.check("live", channel="panel")[0] != \
            "account_switch_pending"
        await e.aclose()
    run(go())


def test_cancel_a_pending_demo_switch_and_telegram_cancel(tmp_path):
    async def go():
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK)
        login_as(e, "live")
        await e.sync()
        m = modes(e)
        m.apply("demo", actor="t", channel="panel")
        fake = FakeTelegram()
        bot = tbot(e, fake)
        handler = asyncio.ensure_future(bot.process_update(tmsg("/mod demo")))
        buttons = await wait_buttons(fake)
        assert "CANCEL PENDING ACCOUNT SWITCH" in fake.texts()[-1]
        await bot.process_update(press(buttons[0]))
        await handler
        assert m.switch is None and e.settings.effective_mode == "demo"
        assert (state(tmp_path) or {}).get("account_switch") is None
        await bot.aclose()
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ 3. env MODE wins over the saved file

def test_env_mode_change_ignores_the_saved_file_and_mt5_ini_agrees(tmp_path):
    async def go():
        e = await live_on_live_account(tmp_path, mode_override_ttl_h=0)
        assert state(tmp_path)["boot_mode"] == "demo"
        await e.aclose()
        assert rc.choose_profile(rc.RuntimeConfig(tmp_path), env_mode="dry")[0] == "demo"   # helper: same check
        assert rc.choose_profile(rc.RuntimeConfig(tmp_path), env_mode="demo")[0] == "live"
        e2 = penv(tmp_path, mode="dry")
        alerts = alerts_of(e2)
        login_as(e2, "live")
        data = await e2.sync()
        assert e2.settings.effective_mode == "dry" and data["mode"] == "dry"
        assert (tmp_path / "mode-state.json.rejected").exists() and not (tmp_path / "mode-state.json").exists()
        assert any("MODE in the environment changed" in a for a in alerts)
        await e2.aclose()
    run(go())


def test_legacy_record_without_boot_mode(tmp_path):
    key = os.urandom(32)
    rec = {"version": 1, "mode": "live", "live_ack_by_switch": True, "expires_at": None, "account_fp": "f" * 64}
    rec["hmac"] = hmac.new(key, mode_state._canonical(rec), hashlib.sha256).hexdigest()
    assert mode_state._record_problem(rec, key, time.time(), env_mode="demo") == mode_state.ENV_CHANGED
    assert mode_state._record_problem(rec, key, time.time(), env_mode="live") is None
    rec2 = {**rec, "mode": "dry"}
    rec2["hmac"] = hmac.new(key, mode_state._canonical(rec2), hashlib.sha256).hexdigest()
    assert mode_state._record_problem(rec2, key, time.time(), env_mode="demo") is None


# ------------------------------------------------------------------ 4. acknowledgement when positions are unknown

def test_ack_required_when_positions_are_unknown(tmp_path):
    async def go():
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK)
        login_as(e, "live")                                   # EA never synced: positions unknown
        m = modes(e)
        op = m.switch_plan("demo")["open_positions"]
        assert op["known"] is False and op["count"] == 0 and op["ack_required"] is True
        assert "positions of the account being left are unknown" in m.preview("demo")["text"]
        with pytest.raises(ToolError) as exc:
            m.apply("demo", actor="t", channel="panel")
        assert exc.value.code == "open_positions_ack_required"
        await e.aclose()
    run(go())


def test_unknown_account_kind_with_a_position_needs_the_ack(tmp_path):   # mutation M6
    async def go():
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK)
        login_as(e, "live")
        await e.sync()
        e.sim.bot_open(e.sim.magic)
        await e.sync()
        e.trader.account["trade_mode"] = "contest"
        m = modes(e)
        positions = e.trader.positions
        e.trader.positions = []                                    # no position, kind unknown: still acknowledged
        assert m.switch_plan("demo")["open_positions"]["ack_required"] is True
        e.trader.positions = positions
        with pytest.raises(ToolError) as exc:
            m.apply("demo", actor="t", channel="panel")
        assert exc.value.code == "open_positions_ack_required"
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ 7. restart helper result

class InImageTerminal(TerminalControl):
    def available(self):
        return True, None


def test_restart_failure_cancels_the_pending_switch_early(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        term = InImageTerminal(runner=lambda argv, on_done: on_done(1), which=lambda _n: "/usr/bin/supervisorctl")
        modes(e).terminal = term
        alerts = alerts_of(e)
        modes(e).apply("live", actor="t", channel="panel")     # the runner reports exit 1 at once
        assert term.requests == 1
        await e.sync()
        m = modes(e)
        assert m.switch is None and "terminal restart failed" in m.switch_failed["note"]
        assert e.settings.effective_mode == "demo" and any("account switch failed" in a for a in alerts)
        await e.aclose()
    run(go())


def test_default_runner_reports_exit_code_and_timeout_without_leaking_threads():
    got = []
    done = threading.Event()

    def cb(code):
        got.append(code)
        done.set()

    mt5_control._default_runner([sys.executable, "-c", "raise SystemExit(3)"], cb)
    assert done.wait(10) and got == [3]
    done.clear()
    mt5_control._default_runner([sys.executable, "-c", "import time; time.sleep(30)"], cb, wait_s=0.5)
    assert done.wait(10) and got == [3, None]
    time.sleep(0.2)
    assert not [t for t in threading.enumerate() if t.name == "mt5-restart-wait"]


# ------------------------------------------------------------------ 8. re-request after a core restart

@pytest.mark.parametrize("available", [True, False])
def test_restored_switch_re_requests_the_restart_once(tmp_path, available):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")     # the core "dies" before MT5 restarted
        await e.aclose()
        e2 = penv(tmp_path, mode="demo", terminal=available)
        alerts = alerts_of(e2)
        await e2.sync(3)                                        # MT5 still on the demo account
        term = modes(e2).terminal
        if available:
            assert len(term.calls) == 1 and "re-requested" in term.calls[0]["reason"]
        else:
            assert any("could not be requested again" in a for a in alerts)
        assert modes(e2).switch is not None                     # still pending, timeout from requested_at
        await e2.aclose()
    run(go())


# ------------------------------------------------------------------ 9. helper exit 5

def test_mt5_ini_exit_5_when_a_profile_exists_but_nothing_is_safe(tmp_path, monkeypatch):
    cfg = rc.RuntimeConfig(tmp_path)
    cfg.save("MT5_LIVE_LOGIN", LIVE_LOGIN)                       # incomplete live profile only
    monkeypatch.setenv("MT5_LOGIN", "999888")
    monkeypatch.setenv("MT5_SERVER", "Broker-Real")
    monkeypatch.setenv("MT5_PASSWORD", "Legacy-Pass-1")
    ini = tmp_path / "s.ini"
    ini.write_text("")
    assert rc.write_mt5_ini(ini, cfg, env_mode="live") == 5 and ini.read_text() == ""
    # helper crash with a profile in the environment -> 5, never the legacy account
    monkeypatch.setenv("MT5_DEMO_LOGIN", DEMO_LOGIN)
    monkeypatch.setattr(rc, "write_mt5_ini", lambda _p: (_ for _ in ()).throw(RuntimeError("boom")))
    assert rc._main(["mt5-ini", str(ini)]) == 5
    monkeypatch.delenv("MT5_DEMO_LOGIN")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "empty"))
    assert rc._main(["mt5-ini", str(ini)]) == 1
    script = (rc.Path(rc.__file__).resolve().parents[2] / "deploy" / "mt5" / "start-mt5.sh").read_text()
    assert '[ "$ini_rc" = "4" ] || [ "$ini_rc" = "5" ]' in script


# ------------------------------------------------------------------ 11. permissions + masked panel actor

def test_mode_file_permissions_repaired_and_panel_actor_masked(tmp_path, caplog):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("dry", actor="panel:owner@example.com", channel="panel")
        assert "owner@example.com" not in (tmp_path / "mode-state.json").read_text()
        assert state(tmp_path)["actor"].startswith("panel:user-")
        await e.aclose()
        os.chmod(tmp_path / "mode-state.json", 0o644)
        with caplog.at_level(logging.WARNING, logger="mt5_trader.mode"):
            e2 = penv(tmp_path, mode="demo")
        assert stat.S_IMODE(os.stat(tmp_path / "mode-state.json").st_mode) == 0o600
        assert any("repaired to 600" in r.getMessage() for r in caplog.records)
        assert e2.settings.effective_mode == "dry"
        await e2.aclose()
    run(go())


# ------------------------------------------------------------------ mutation survivors M4, M11, M14, M20

def test_switch_needs_a_real_sync_not_the_snapshot(tmp_path):     # M4
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        m = modes(e)
        m.apply("live", actor="t", channel="panel")
        e.trader.account = {"login": int(LIVE_LOGIN), "server": LIVE_SERVER, "trade_mode": "real"}
        e.trader.last_sync = 0                                   # snapshot only, no sync since boot
        m.tick()
        assert m.switch is not None and e.settings.effective_mode == "demo"
        await e.aclose()
    run(go())


def test_mt5_ini_does_not_keep_live_after_a_timed_out_switch_without_previous_profile(tmp_path):   # M11
    from test_account_profiles import save_profiles

    save_profiles(tmp_path)
    old = {"target": "live", "requested_at": time.time() - 3600, "from_mode": "demo", "from_profile": None}
    write_state(tmp_path, mode="live", profile="live", account_switch=old, boot_mode="demo")
    name, why = rc.choose_profile(rc.RuntimeConfig(tmp_path), env_mode="demo")
    assert name == "demo" and "boot" in why


def test_account_switch_target_must_equal_the_mode(tmp_path):    # M14
    key = os.urandom(32)
    rec = {"version": 1, "mode": "demo", "expires_at": None, "account_fp": "f" * 64, "profile": "demo",
           "account_switch": {"target": "live", "requested_at": time.time(), "from_mode": "demo",
                              "from_profile": "demo"}}
    rec["hmac"] = hmac.new(key, mode_state._canonical(rec), hashlib.sha256).hexdigest()
    assert mode_state._record_problem(rec, key, time.time()) == "invalid account switch"


def test_confirm_issued_before_an_account_switch_is_refused(tmp_path):   # M20
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        first = await e.stack.call("mt5.close_all", {})
        assert first.get("needs_confirmation")
        modes(e).apply("live", actor="t", channel="panel")      # the effective mode does not change while pending
        assert e.settings.effective_mode == "demo"
        res = await e.stack.call("mt5.close_all", {}, confirm_id=first["confirm_id"])
        assert res["ok"] is False and res["error"]["code"] == "confirm_expired"
        await e.aclose()
    run(go())


# ------------------------------------------------------------------ re-review (rv2)

from conftest import EA_TOKEN  # noqa: E402
from mt5_trader.db import Store  # noqa: E402


def test_expired_restored_switch_never_grants_live_on_the_first_sync(tmp_path):   # rv2 A, no manual tick
    async def go():
        clock = Clock(time.time())
        e = penv(tmp_path, mode="demo", clock=clock)
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        await e.aclose()
        clock.t += 3 * 3600
        e2 = penv(tmp_path, mode="demo", clock=clock)
        login_as(e2, "live")
        data = await e2.sync()
        assert data["mode"] != "live" and data["live_ack"] is False
        assert modes(e2).switch is None and e2.settings.effective_mode == "demo"
        await e2.aclose()
    run(go())


def test_runtime_timeout_wins_over_a_late_matching_account(tmp_path):
    async def go():
        clock = Clock(time.time())
        e = penv(tmp_path, mode="demo", clock=clock)
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        clock.t += 11 * 60                                       # timeout passed, no watch tick happened
        login_as(e, "live")
        data = await e.sync()
        assert data["mode"] == "demo" and data["live_ack"] is False and modes(e).switch is None
        await e.aclose()
    run(go())


@pytest.mark.parametrize("which", ["demo_only", "live_incomplete"])
def test_env_live_with_a_missing_live_profile_is_locked(tmp_path, which):   # rv2 envlive
    async def go():
        if which == "demo_only":
            e = penv(tmp_path, mode="live", live_ack=LIVE_ACK, live=False)
        else:
            e = penv(tmp_path, mode="live", live_ack=LIVE_ACK, live=False)
            rc.RuntimeConfig(str(tmp_path)).save("MT5_LIVE_LOGIN", LIVE_LOGIN)
        login_as(e, "other")
        alerts = alerts_of(e)
        data = await e.sync(2)
        assert data["mode"] == "locked" and data["live_ack"] is False
        assert e.settings.account_lock == "live_profile_missing"
        with pytest.raises(ToolError) as exc:
            e.trader.guard_trading()
        assert exc.value.code == "live_profile_missing"
        assert any("live profile missing" in a for a in alerts)
        await e.aclose()
    run(go())


def test_runtime_live_refused_without_login_and_fails_closed_without_binding():   # rv2 D
    async def go():
        e = Env(mode="demo")
        e.sim.server = ""
        await online(e, "real")
        assert modes(e).check("live", channel="panel")[0] == "account_unknown"
        with pytest.raises(ToolError) as exc:
            modes(e).apply("live", actor="t", channel="panel")
        assert exc.value.code == "account_unknown"
        e.sim.server = "Sim-Demo"
        await e.sync()
        modes(e).apply("live", actor="t", channel="panel")
        modes(e).live_fp = None                                  # a live without a bound account
        data = await e.sync()
        assert data["mode"] == "demo" and e.settings.effective_mode == "demo"
        await e.aclose()
    run(go())


def test_sync_without_account_block_is_no_account(tmp_path):   # rv2 B
    async def go():
        db = str(tmp_path / "db.sqlite")
        e = Env(mode="demo", data_dir=str(tmp_path), store=Store(db))
        await online(e, "real")
        e.trader._snapshot_saved = 0
        await e.sync()
        modes(e).apply("live", actor="t", channel="panel")
        await e.aclose()
        e2 = Env(mode="demo", data_dir=str(tmp_path), store=Store(db))
        body = e2.sim.request_body()
        body.pop("account")
        data = (await e2.ea_client.post("/ea/sync", json=body, headers={"X-EA-Token": EA_TOKEN})).json()
        assert data["mode"] != "live" and e2.trader.account == {}
        await e2.aclose()
    run(go())


@pytest.mark.parametrize("broken", ["_check_account_switch", "_check_live_account"])
def test_a_failing_tick_step_never_lets_live_out(broken):   # rv2 E
    async def go():
        e = Env(mode="demo")
        await online(e, "real")
        m = modes(e)
        m.apply("live", actor="t", channel="panel")
        assert (await e.sync())["mode"] == "live"

        def boom():
            raise RuntimeError("x")

        setattr(m, broken, boom)
        e.sim.login = 999
        data = await e.sync()
        assert data["mode"] != "live" and data["live_ack"] is False
        await e.aclose()
    run(go())


def test_restart_not_re_requested_while_the_account_is_unknown(tmp_path):   # rv2 C
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("live", actor="t", channel="panel")
        await e.aclose()
        e2 = penv(tmp_path, mode="demo")
        e2.sim.login, e2.sim.server = 0, ""
        await e2.sync()
        assert modes(e2).terminal.calls == []
        await e2.aclose()
    run(go())


def test_locked_with_a_pending_switch_has_a_way_out(tmp_path):   # rv2 locked
    async def go():
        e = penv(tmp_path, mode="live", live_ack=LIVE_ACK)
        login_as(e, "other")
        await online(e)
        m = modes(e)
        assert e.settings.effective_mode == "locked"
        m.apply("live", actor="t", channel="panel", ack_open_positions=True)
        assert m.switch is not None
        assert m.check("dry", channel="panel") is None and m.check("demo", channel="panel") is None
        assert m.check("live", channel="panel")[0] == "account_switch_pending"
        assert "then switches to dry" in m.preview("dry")["text"]
        m.apply("dry", actor="t", channel="panel")
        assert m.switch is None and e.settings.effective_mode == "dry"
        await e.aclose()
    run(go())


def test_telegram_mod_status_says_the_choice_survives_restarts():
    async def go():
        e = Env(mode="demo")
        await online(e)
        fake = FakeTelegram()
        bot = tbot(e, fake)
        await bot.process_update(tmsg("/mod"))
        assert "survives restarts" in fake.texts()[-1] and "Yalnız bellekte" not in fake.texts()[-1]
        await bot.aclose()
    run(go())


def test_key_file_permission_repaired_and_journal_actor_masked(tmp_path):
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        modes(e).apply("dry", actor="panel:owner@example.com", channel="panel")
        modes(e).apply("demo", actor="telegram:987654321@4242424", channel="telegram")   # file deleted, key stays
        journal = json.dumps([x["data"] for x in e.trader.store.recent_events(50) if x["type"] == "mode.changed"])
        assert "owner@example.com" not in journal and "987654321" not in journal and "panel:user-" in journal
        await e.aclose()
        assert not (tmp_path / "mode-state.json").exists()
        os.chmod(tmp_path / "mode-state.key", 0o644)
        e2 = penv(tmp_path, mode="demo")
        assert stat.S_IMODE(os.stat(tmp_path / "mode-state.key").st_mode) == 0o600
        await e2.aclose()
    run(go())


def test_restart_timeout_result_fails_the_pending_live_switch(tmp_path):   # M15
    async def go():
        e = penv(tmp_path, mode="demo")
        await online(e)
        modes(e).terminal = InImageTerminal(runner=lambda argv, on_done: on_done(None),
                                            which=lambda _n: "/usr/bin/supervisorctl")
        modes(e).apply("live", actor="t", channel="panel")
        await e.sync()
        assert modes(e).switch is None and "timeout" in modes(e).switch_failed["note"]
        await e.aclose()
    run(go())


def test_default_runner_uses_the_module_timeout(monkeypatch):
    got, done = [], threading.Event()
    monkeypatch.setattr(mt5_control, "RESTART_WAIT_S", 0.3)
    mt5_control._default_runner([sys.executable, "-c", "import time; time.sleep(30)"],
                                lambda c: (got.append(c), done.set()))
    assert done.wait(10) and got == [None]
