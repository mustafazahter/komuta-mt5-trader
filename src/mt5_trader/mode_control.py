"""Runtime mode switch (dry | demo | live) for the two HUMAN channels only: the panel action ``mode.set``
(``actions_api.py``, two-step engine) and Telegram ``/mod dry|demo|live`` (``commands.py``, confirm button bound to
the asking chat + user, plus the typed phrase for live).

Owner's decision (CLAUDE.md "Never do"):

* The boot mode is the environment ``MODE``/``LIVE_ACK``. A switch sets ``Settings.mode_override`` AND persists the
  selection in ``DATA_DIR/mode-state.json`` (600, atomic, HMAC with the key in ``mode-state.key``, salted account
  fingerprint, never the raw login); the file is written in the same synchronous step as the memory change and a
  write failure refuses the switch. Switching back to the boot mode deletes the file.
* Restore at boot (``load_persisted``): a missing/unreadable/tampered/wrong-version/expired file is ignored (WARNING +
  alert, the file is renamed ``*.rejected``). A dry/demo selection is applied at once. A live selection waits for the
  first EA sync (``_check_pending_restore``): restored only if panel protection is not off and the account
  fingerprint matches the account the EA reports; otherwise boot mode, file deleted, WARNING + alert. The runtime
  LIVE_ACK of a restored live comes from the original two-step switch (recorded in the file), never from env.
* A switch to live grants the runtime LIVE_ACK inside that same call only; it expires after
  ``MODE_OVERRIDE_TTL_HOURS`` (default 0 = never) back to the boot mode (absolute expiry, survives restarts).
* Switching to live needs: the phrase ``LIVE I-ACCEPT-THE-RISK``, a connected EA, a known account kind (shown in the
  preview), panel protection ON (panel), no live switch in the last 10 minutes, at most 3 live switches per hour.
  Switching to dry/demo is always allowed (EA offline too), except from an unprotected panel (no switch at all).
* Never reachable from the bridge, MCP, a ``mt5.*`` tool or a plugin: there is NO stack tool for this and
  ``tests/test_mode_switch.py`` asserts it.
* Every change of the effective mode (switch or TTL revert) bumps ``epoch``; confirmations issued before it (panel
  ``confirm_id`` and the stack's own ``confirm_id`` for Telegram/bridge/MCP) are refused afterwards.
* Every change of the effective mode (switch in either direction or TTL revert) STOPS every running/starting unit
  (EA bots: state stopped + DETACH_EA; Python strategies: state stopped) WITHOUT closing positions and WITHOUT the
  kill-switch (``stop_units``, the one place both paths call). Units are restarted by the user with the normal
  confirmation. Open positions and orders are never touched; the EA gets the effective mode on its next
  ``/ea/sync``.
* With a REAL account, demo/dry refuse every trade command including closes: the preview warns, and a TTL revert into
  that state logs a WARNING and alerts the allowed Telegram chats. Nothing is auto-closed.
* "Panel protection ON" is a system property (``protection_provider``, set by ``mount_admin_ui``): when a panel is
  mounted and runs unprotected (or ``UI_AUTH=off``), live is refused on BOTH channels. Headless (no panel): live from
  Telegram relies on the ``ALLOWED_CHAT_IDS`` allow-list (the asking chat must be in it).

Account profiles (owner's decision; ``runtime_config.py`` fields ``MT5_DEMO_*`` / ``MT5_LIVE_*``). With NO complete
profile nothing below applies (single account, the behaviour above). Otherwise ``demo`` selects the demo profile,
``live`` the live profile and ``dry`` never changes the account. When the target profile's account differs from the
one the EA reports, the switch (after the same confirmations) does, in this order: (a) ``stop_units``; (b) persist the
selection with the TARGET profile's fingerprint plus ``profile`` and ``account_switch: {target, requested_at,
from_mode, from_profile}`` (HMAC covers them); (c) ask ``mt5_control.TerminalControl`` (the one restart helper) to
restart MT5, whose start script logs in with the selected profile. A LIVE target keeps the effective mode until an EA
sync reports the account whose fingerprint matches the live profile (protection still ON, EA online, account kind
known, TTL not passed), then ``MODE APPLIED`` WARNING + alert; without that account within
``ACCOUNT_SWITCH_TIMEOUT_MIN`` (default 10) the switch is cancelled: persisted selection reverted, alert. A DEMO
target changes the mode at once (demo refuses a real account anyway); a demo account that does not show up in time
only raises the failure alert. Leaving a non-demo account with open positions / pending orders needs an explicit
acknowledgement (``open_positions_ack_required``). The persisted ``account_switch`` survives restarts (MT5 starts with
the target profile; the timeout counts from the original ``requested_at``).
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Any, Callable

from stack_kit import ToolError
from stack_kit.confirm import ConfirmStore
from stack_kit.errors import ErrorCode

from .mode_state import (KEY_FILE, PROFILES, STATE_FILE, STATE_VERSION, TARGETS, _canonical,  # noqa: F401
                         _record_problem, read_selection)

log = logging.getLogger("mt5_trader.mode")

LIVE_PHRASE = "LIVE I-ACCEPT-THE-RISK"
LIVE_COOLDOWN_S = 600          # no switch to live within 10 minutes of the previous one
LIVE_MAX_PER_HOUR = 3          # at most 3 switches to live per rolling hour (per process)
PHRASE_TIMEOUT_S = 60          # Telegram: the phrase must be typed within 60 s after the confirm button
OPEN_POSITIONS_ACK_WORD = "ACIK"  # Telegram: typed after the phrase when the account left has open positions
CHANNELS = ("panel", "telegram")
AUTO_LOGIN_OFF = "auto_login_off"   # switch_plan reason: MT5_AUTO_LOGIN is off, the account is never switched
RESTART_COOLDOWN_S = 180.0   # plain MT5 restart (panel button): at most one per three minutes (MT5 needs 1-3 min to come back)
SWITCH_STATES = ("idle", "restarting", "waiting_for_account", "failed")
_AUTO = object()   # _persist: record the account that is connected now (no switch)
PENDING_ORDERS_WARNING = ("⚠️ Bu birimlerin bekleyen emirleri İPTAL EDİLMEZ ve dolabilir: önce panel/Telegram iptal "
                          "eylemiyle iptal edin ya da uzak ekranı kullanın. / pending orders of these units are NOT "
                          "cancelled and may still fill: cancel them first with the panel/Telegram cancel action, or "
                          "use the remote screen.")
REAL_ACCOUNT_WARNING = ("⚠️ GERÇEK HESAP: bu mod kapatma dahil her işlemi reddeder; pozisyonlar açık kalır ve bu sistem "
                        "onları yönetmez. Uzak ekrandan yönetin ya da geri geçin. / REAL ACCOUNT: this mode will refuse "
                        "trading incl. closing; positions stay open and are not managed by this system; use the remote "
                        "screen to manage them or switch back.")


def normalize_phrase(text: Any) -> str:
    return " ".join(str(text or "").split()).upper()


def _mask_login(login: Any) -> str | None:
    s = str(login or "")
    return ("…" + s[-3:]) if s else None


def _iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _mask_actor(actor: str) -> str:
    """Actor for the state file: digit runs (Telegram user/chat ids) reduced to their last 3 digits; a panel user
    (``panel:<label or e-mail>``) becomes ``panel:user-<stable 8-hex hash>`` (never the e-mail)."""
    actor = str(actor)
    if actor.startswith("panel:"):
        return "panel:user-" + hashlib.sha256(actor[6:].encode()).hexdigest()[:8]
    return re.sub(r"\d{4,}", lambda m: "…" + m.group(0)[-3:], actor)[:80]


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


class ModeControl:
    """In-memory mode override with preconditions, TTL, rate caps and audit. One per process (``setup``)."""

    def __init__(self, trader, stack=None):
        self.trader = trader
        self.settings = trader.settings
        self.stack = stack
        self.epoch = 0
        self._live_switches: collections.deque = collections.deque()
        self.listeners: list[Callable[[dict], Any]] = []
        # "is panel protection effectively on" (mount_admin_ui sets it); None = no panel mounted (headless)
        self.protection_provider: Callable[[], bool] | None = None
        self.pending_restore: dict | None = None    # a persisted live selection waiting for the first EA sync
        self.restored: dict | None = None           # the persisted selection applied at this boot (if any)
        self.restored_at: float | None = None
        self._boot_alerts: list[str] = []           # alerts raised before the event loop runs (sent on first tick)
        # account profiles: RuntimeConfig (panel > env), set by mount_admin_ui or created lazily from DATA_DIR
        self.profiles_config = None
        self.terminal = None                        # mt5_control.TerminalControl (the one restart helper; injectable)
        self.selected_profile: str | None = None    # the profile recorded in the saved selection
        self.terminal_restart_at: float | None = None   # clock() of the last plain MT5 restart (cooldown)
        self.switch: dict | None = None             # account switch in progress (persisted as account_switch)
        self.switch_failed: dict | None = None      # last failed/cancelled switch (reporting only)
        # live account binding: the fingerprint live was applied for (switch / restore / account switch); for an
        # env-live boot without a selection the live profile's fingerprint is used (``expected_live_fp``)
        self.live_fp: str | None = None
        self.live_checked_at: int | None = None     # sync_count of the last SUCCESSFUL live account check

    # ------------------------------------------------------------------ persistence (DATA_DIR/mode-state.json)
    def _paths(self) -> tuple[Path, Path]:
        d = Path(self.settings.data_dir)
        return d / STATE_FILE, d / KEY_FILE

    def _key(self, *, create: bool) -> bytes | None:
        _, kp = self._paths()
        try:
            key = bytes.fromhex(kp.read_text(encoding="utf-8").strip())
            if len(key) == 32:
                return key
        except (OSError, ValueError):
            pass
        if not create:
            return None
        key = secrets.token_bytes(32)
        _atomic_write(kp, key.hex())
        return key

    @staticmethod
    def _fingerprint(key: bytes, account: dict | None) -> str | None:
        a = account or {}
        login, server = str(a.get("login") or "").strip(), str(a.get("server") or "").strip()
        if not login or not server:
            return None
        return hmac.new(key, f"fp:v1:{login}|{server}".encode(), hashlib.sha256).hexdigest()

    def _persist(self, target: str, *, actor: str, channel: str, expires: float | None, profile: Any = _AUTO,
                 account_fp: str | None = None, account_switch: dict | None = None) -> dict | None:
        """Write (or delete) the state file. Raises ``OSError`` on failure; the caller refuses the switch.

        With account profiles the record also carries ``profile`` (the account MT5 logs in with at its next start)
        and ``account_switch``; it is kept even for the boot mode while it names another profile than the boot mode
        would, or a switch is pending. Without profiles the format is unchanged."""
        path, _ = self._paths()
        with_profiles = self.profiles_configured()
        if profile is _AUTO:
            profile = None
            if with_profiles:
                active = self.active_profile()
                profile = active if active in PROFILES else self.selected_profile
        if target == self.settings.boot_effective_mode and account_switch is None and \
                (not with_profiles or profile in (None, self._boot_profile())):
            path.unlink(missing_ok=True)
            self.selected_profile = profile if with_profiles else None
            return None
        if target not in TARGETS:  # "locked" is never written (it is the boot mode by definition)
            path.unlink(missing_ok=True)
            self.selected_profile = None
            return None
        key = self._key(create=True)
        rec = {"version": STATE_VERSION, "mode": target, "selected_at": self.clock(), "actor": _mask_actor(actor),
               "channel": channel, "expires_at": expires,
               "account_fp": account_fp if account_fp is not None else self._fingerprint(key, self.trader.account),
               "live_ack_by_switch": target == "live", "boot_mode": self._env_mode()}
        if with_profiles:
            rec["profile"] = profile
            rec["account_switch"] = account_switch
        self._write_record(rec, key)
        self.selected_profile = profile if with_profiles else None
        return rec

    def _env_mode(self) -> str:
        """The env ``MODE`` as typed (lower case); a saved selection is honoured only under the same value."""
        return str(self.settings.mode or "").strip().lower()

    def _write_record(self, rec: dict, key: bytes | None = None) -> None:
        key = key or self._key(create=True)
        rec["hmac"] = hmac.new(key, _canonical(rec), hashlib.sha256).hexdigest()
        _atomic_write(self._paths()[0], json.dumps(rec, sort_keys=True))

    def _reject_file(self, reason: str) -> None:
        path, _ = self._paths()
        try:
            if path.exists():
                os.replace(path, path.with_name(path.name + ".rejected"))
        except OSError:
            log.exception("could not set the rejected mode file aside")
        log.warning("saved mode file ignored: %s (boot mode %s)", reason, self.settings.boot_effective_mode)
        self._queue_alert(f"⚠️ Kaydedilmiş mod dosyası yok sayıldı: {reason}; açılış modu "
                          f"{self.settings.boot_effective_mode}. / saved mode file ignored: {reason}")

    def load_persisted(self) -> None:
        """Boot: read the saved selection (see module doc). Never raises."""
        path, kp = self._paths()
        for f in (path, kp):  # repair permissions (the files must be 600)
            try:
                if f.exists() and (f.stat().st_mode & 0o777) != 0o600:
                    os.chmod(f, 0o600)
                    log.warning("mode file %s had mode %o; repaired to 600", f.name, f.stat().st_mode & 0o777)
            except OSError:
                log.exception("could not repair the permissions of %s", f.name)
        if not path.exists():
            return
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self._reject_file("unreadable")
        problem = _record_problem(rec, self._key(create=False), self.clock(), env_mode=self._env_mode())
        if problem:
            return self._reject_file(problem)
        mode = rec["mode"]
        if mode == "live" and rec.get("live_ack_by_switch") is not True:
            return self._reject_file("live without a recorded two-step switch")
        sw = rec.get("account_switch")
        keep_for_profile = rec.get("profile") not in (None, self._boot_profile())
        if mode == self.settings.boot_effective_mode and sw is None and not keep_for_profile:
            path.unlink(missing_ok=True)
            return
        self.selected_profile = rec.get("profile")
        if sw is not None:
            self._restore_switch(rec)
            if mode == "live":
                return  # applied only when the live account reports (``_check_account_switch``)
        if mode == self.settings.boot_effective_mode:
            return      # kept only for the profile / the pending switch; no override
        if mode == "live":
            self.pending_restore = rec
            log.info("saved live selection found; restored only after the first EA sync confirms the account")
            return
        self._apply_restore(rec)

    def _apply_restore(self, rec: dict) -> None:
        s = self.settings
        if rec["mode"] == "live":
            self.live_fp = rec.get("account_fp") if isinstance(rec.get("account_fp"), str) else None
        s.mode_override = rec["mode"]
        s.mode_override_expires_at = rec.get("expires_at") if rec["mode"] == "live" else None
        self.restored, self.restored_at = rec, self.clock()
        self.epoch += 1
        log.warning("MODE RESTORED mode=%s selected_at=%s actor=%s channel=%s expires=%s", rec["mode"],
                    _iso(rec.get("selected_at")), rec.get("actor"), rec.get("channel"),
                    _iso(rec.get("expires_at")) or "never")
        self._journal({"actor": "system", "channel": "restore", "from": s.boot_effective_mode, "to": rec["mode"],
                       "expires_at": _iso(rec.get("expires_at"))})
        self._queue_alert(f"ℹ️ Yeniden başlatma sonrası mod geri yüklendi: {rec['mode']} (seçen {rec.get('actor')}, "
                          f"{_iso(rec.get('selected_at'))}). / mode restored after restart: {rec['mode']}")

    def _check_pending_restore(self) -> None:
        """First EA sync: restore a saved live selection only for the same account and a protected panel."""
        rec = self.pending_restore
        if rec is None or self.trader.last_sync <= 0:
            return
        self.pending_restore = None
        reason = None
        exp = rec.get("expires_at")
        if exp is not None and self.clock() >= exp:
            reason = "expired"
        elif self.protection_on() is False:
            reason = "panel protection is off"
        else:
            key = self._key(create=False)
            fp = self._fingerprint(key, self.trader.account) if key else None
            if not fp or not isinstance(rec.get("account_fp"), str) or not hmac.compare_digest(fp, rec["account_fp"]):
                reason = "account changed or unknown"
        if reason is None:
            return self._apply_restore(rec)
        path, _ = self._paths()
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.exception("could not delete the mode file")
        self.epoch += 1
        stopped = self.stop_units(f"live not restored: {reason}")
        log.warning("live not restored: %s; boot mode %s (switch again)", reason, self.settings.boot_effective_mode)
        self._queue_alert(f"⚠️ Canlı mod geri yüklenmedi: {reason}; mod {self.settings.boot_effective_mode}. Yeniden "
                          f"geçin. / live not restored: {reason}, switch again"
                          + (f"\nDurdurulan birimler: {', '.join(stopped)}" if stopped else ""))

    def _restore_switch(self, rec: dict) -> None:
        """Boot with a persisted ``account_switch``: MT5 starts with the target profile (start-up helper); the switch
        is decided by ``_check_account_switch`` with the timeout counted from the original ``requested_at``. A live
        target keeps the mode effective before the request."""
        sw = rec["account_switch"]
        self.switch = {"target": sw["target"], "requested_at": float(sw["requested_at"]),
                       "from_mode": sw.get("from_mode"), "from_profile": sw.get("from_profile"),
                       "target_fp": rec["account_fp"], "state": "waiting_for_account", "rec": dict(rec),
                       "actor": rec.get("actor"), "channel": rec.get("channel"), "restored": True}
        s = self.settings
        if sw["target"] == "live":
            fm = sw.get("from_mode")
            if fm in ("dry", "demo") and fm != s.boot_effective_mode:
                s.mode_override, s.mode_override_expires_at = fm, None
                self.epoch += 1
        log.warning("ACCOUNT SWITCH pending after restart: profile %s -> %s (requested %s); MT5 starts with the target "
                    "profile", sw.get("from_profile") or "-", sw["target"], _iso(sw["requested_at"]))
        if self.clock() >= self.switch["requested_at"] + self._switch_timeout_s():
            # the timeout passed while the core was down: never complete it (no live from an expired request)
            reason = "zaman aşımı servis kapalıyken doldu / timed out while the service was down"
            self._queue_alert(f"⚠️ Bekleyen hesap değişimi servis kapalıyken zaman aşımına uğradı; iptal edildi. / "
                              f"pending account switch timed out while the service was down: cancelled")
            if sw["target"] == "live":
                self._cancel_switch(self.switch, reason)
            else:
                self._finish_switch(self.switch, ok=False, reason=reason)

    # ------------------------------------------------------------------ account profiles (demo / live)
    def _config(self):
        if self.profiles_config is None:
            try:
                from .runtime_config import RuntimeConfig

                self.profiles_config = RuntimeConfig(self.settings.data_dir)
            except Exception:
                log.exception("account profiles unreadable; single-account behaviour")
                return None
        return self.profiles_config

    def profiles(self) -> dict[str, dict]:
        """``{demo|live: {login, server, configured, source}}`` (server side only; never a password)."""
        cfg = self._config()
        out = {}
        for name in PROFILES:
            p: dict = {}
            if cfg is not None:
                try:
                    p = cfg.profile(name)
                except Exception:
                    log.exception("account profile %s unreadable", name)
            out[name] = {"login": p.get("login"), "server": p.get("server"), "configured": bool(p.get("configured")),
                         "source": p.get("source")}
        return out

    def profiles_configured(self) -> bool:
        return any(p["configured"] for p in self.profiles().values())

    @staticmethod
    def _account_id(account: dict | None) -> tuple[str, str] | None:
        a = account or {}
        login, server = str(a.get("login") or "").strip(), str(a.get("server") or "").strip()
        return (login, server) if login and server else None

    def active_profile(self, profiles: dict | None = None) -> str:
        """``demo``/``live`` when the EA's account is that configured profile (same login + server, the fingerprint
        input), ``none`` when it is another account, ``unknown`` when no account is known."""
        acct = self._account_id(self.trader.account)
        if acct is None:
            return "unknown"
        for name, p in (profiles or self.profiles()).items():
            if p["configured"] and self._account_id(p) == acct:
                return name
        return "none"

    def _boot_profile(self) -> str:
        """The profile the start-up helper uses without a saved selection (env ``MODE``: live -> live, else demo)."""
        return "live" if str(self.settings.mode).lower() == "live" else "demo"

    def _terminal(self):
        if self.terminal is None:
            from .mt5_control import TerminalControl

            self.terminal = TerminalControl()
        return self.terminal

    def open_exposure(self) -> dict:
        """Positions / pending orders of the CURRENT account the EA reports (bridge + unit magics), per unit/magic."""
        t, a = self.trader, self.algo
        names: dict[int, tuple[str, str]] = {}
        if a is not None:
            for n, u in list(a.bots.items()) + list(a.strategies.items()):
                try:
                    names[int(u.magic)] = (n, "bot" if n in a.bots else "strategy")
                except (TypeError, ValueError):
                    pass
        groups: dict[int, dict] = {}
        for kind, items in (("positions", t.positions), ("orders", t.orders)):
            for it in items:
                try:
                    m = int(it.get("magic") or 0)
                except (TypeError, ValueError):
                    m = 0
                groups.setdefault(m, {"magic": m, "positions": 0, "orders": 0})[kind] += 1
        units = []
        for m, g in sorted(groups.items()):
            if m in names:
                n, k = names[m]
            elif m == int(self.settings.magic):
                n, k = "manual", "manual"
            else:
                n, k = f"magic {m}", "other"
            units.append({"name": n, "kind": k, **g})
        kind = str((t.account or {}).get("trade_mode") or "").lower()
        kind = kind if kind in ("demo", "real") else "unknown"
        count, orders = len(t.positions), len(t.orders)
        known = t.ea_online()
        # unknown positions (EA offline) or an unknown account kind: the acknowledgement is required too
        return {"count": count, "orders": orders, "units": units, "account_kind": kind, "known": known,
                "ack_required": not known or kind == "unknown" or ((count + orders) > 0 and kind != "demo")}

    def _auto_login(self) -> bool:
        cfg = self._config()
        try:
            return bool(cfg.auto_login()) if cfg is not None else False
        except Exception:
            return False

    def switch_plan(self, target: str) -> dict | None:
        """What a switch to ``target`` does to the MT5 account, or ``None`` without profiles / for ``dry``."""
        profs = self.profiles()
        if target not in PROFILES or not any(p["configured"] for p in profs.values()):
            return None
        active = self.active_profile(profs)
        configured = profs[target]["configured"]
        restart = configured and active != target
        ok, why = self._terminal().available() if restart else (True, None)
        if restart and ok and not self._auto_login():
            ok, why = False, AUTO_LOGIN_OFF   # no login is written at MT5 start: the account is never switched here
        return {"from": active, "to": target, "configured": configured, "restart": restart,
                "restart_available": ok, "restart_unavailable_reason": why,
                "open_positions": self.open_exposure() if restart else None}

    def switching_view(self) -> dict:
        sw, f = self.switch, self.switch_failed
        if sw is not None:
            state = sw["state"]
            return {"state": state, "target": sw["target"], "since": _iso(sw["requested_at"]),
                    "timeout_at": _iso(sw["requested_at"] + self._switch_timeout_s()),
                    "note_key": f"switch.{state}", "note": None}
        if f is not None:
            return {"state": "failed", "target": f["target"], "since": _iso(f["at"]), "timeout_at": None,
                    "note_key": "switch.failed" if f["target"] == "live" else "switch.failed_demo", "note": f["note"]}
        return {"state": "idle", "target": None, "since": None, "timeout_at": None, "note_key": None, "note": None}

    def profiles_view(self) -> dict:
        """The API contract (``/connection`` and ``/overview`` ``profiles``): never a full login or a password."""
        profs = self.profiles()
        out: dict[str, Any] = {name: {"configured": p["configured"], "login_masked": _mask_login(p["login"]),
                                      "server": p["server"], "source": p["source"]} for name, p in profs.items()}
        out["active"] = self.active_profile(profs)
        out["configured_any"] = any(p["configured"] for p in profs.values())
        out["switching"] = self.switching_view()
        out["auto_login"] = self._auto_login()
        return out

    def _switch_timeout_s(self) -> float:
        return float(getattr(self.settings, "account_switch_timeout_min", 10.0)) * 60

    def resume_mode(self) -> str:
        """The mode units resume under after a restart: a pending live restore, else the effective mode."""
        return self.pending_restore["mode"] if self.pending_restore else self.settings.effective_mode

    def _queue_alert(self, text: str) -> None:
        self._boot_alerts.append(text)  # sent by the next tick (after setup registered the Telegram alert hook)

    def _flush_alerts(self) -> None:
        if not self._boot_alerts:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # sent from the first tick on the event loop (Telegram notifier needs it)
        texts, self._boot_alerts = self._boot_alerts, []
        for text in texts:
            self._alert(text)

    # ------------------------------------------------------------------ state
    @property
    def clock(self) -> Callable[[], float]:
        return self.settings.clock

    def epoch_key(self) -> tuple[int, str]:
        """Changes whenever the effective mode changes (explicit switch, or TTL expiry even before ``tick``)."""
        return self.epoch, self.settings.effective_mode

    def tick(self) -> None:
        """Clear an expired override (it already stopped counting in ``Settings.effective_mode``) and log it; also
        decides a pending live restore at the first EA sync and sends queued boot alerts."""
        self.live_checked_at = None
        try:
            self._check_live_account()          # FIRST: a failing later step can never skip it
            self.live_checked_at = self.trader.sync_count
        except Exception:
            log.exception("live account check failed; live is not granted in this sync")
        try:
            self._check_pending_restore()
            self._check_account_switch()
        finally:
            self.live_checked_at = None
            self._check_live_account()          # again: a live just applied above is checked in the same sync
            self.live_checked_at = self.trader.sync_count
        self._flush_alerts()
        s = self.settings
        if s.mode_override is not None and s.active_override() is None:
            old = s.mode_override
            s.mode_override = None
            s.mode_override_expires_at = None
            try:
                self._paths()[0].unlink(missing_ok=True)
            except OSError:
                log.exception("could not delete the expired mode file (its expires_at still blocks a restore)")
            self.epoch += 1
            log.warning("MODE SWITCH actor=system channel=ttl %s -> %s (override expired; boot mode restored)",
                        old, s.effective_mode)
            self._journal({"actor": "system", "channel": "ttl", "from": old, "to": s.effective_mode,
                           "expires_at": None})
            stopped = self.stop_units(f"mod süresi doldu ({old} → {s.effective_mode})")
            if self.real_account() and s.effective_mode in ("demo", "dry", "locked"):
                text = (f"⚠️ Canlı mod süresi doldu: mod {s.effective_mode}. " + REAL_ACCOUNT_WARNING)
                log.warning("live override expired with a REAL account: mode %s refuses trading incl. closing; "
                            "positions stay open and are not managed by this system; use the remote screen to "
                            "manage them or switch back", s.effective_mode)
                self._alert(text + (f"\nDurdurulan birimler: {', '.join(stopped)}" if stopped else ""))
            elif stopped:
                self._alert(f"ℹ️ Canlı mod süresi doldu (mod {s.effective_mode}); durdurulan birimler: "
                            f"{', '.join(stopped)}. Yeniden başlatmak için normal onay gerekir.")
            self._notify()

    def info(self) -> dict:
        self.tick()
        s = self.settings
        ov = s.active_override()
        return {"value": s.effective_mode, "boot_value": s.boot_effective_mode, "boot_env": s.mode,
                "override": ov is not None,
                "override_expires_at": _iso(s.mode_override_expires_at) if ov is not None else None,
                "ttl_hours": s.mode_override_ttl_h, "persisted": ov is not None,
                "restored": self.restored is not None and ov is not None,
                "restored_at": _iso(self.restored_at) if self.restored is not None and ov is not None else None,
                "restore_pending": self.pending_restore is not None,
                "account_lock": s.account_lock,
                "account_switch": self.switching_view()}

    def _expiry_for(self, target: str) -> float | None:
        s = self.settings
        if target != "live" or target == s.boot_effective_mode or s.mode_override_ttl_h <= 0:
            return None
        return self.clock() + s.mode_override_ttl_h * 3600

    def _prune(self, now: float) -> None:
        while self._live_switches and now - self._live_switches[0] >= 3600:
            self._live_switches.popleft()

    # ------------------------------------------------------------------ units / account / alerts
    @property
    def algo(self):
        return getattr(self.stack, "algo", None) if self.stack is not None else None

    def units_to_stop(self) -> list[str]:
        a = self.algo
        if a is None:
            return []
        return sorted(n for n in list(a.state) if a.is_guarded(n) and (n in a.bots or n in a.strategies))

    def units_to_stop_detail(self) -> list[dict]:
        a = self.algo
        out = []
        for name in self.units_to_stop():
            kind, unit = ("bot", a.bots[name]) if name in a.bots else ("strategy", a.strategies[name])
            pending = sum(1 for o in self.trader.orders if int(o.get("magic") or 0) == int(unit.magic))
            out.append({"name": name, "kind": kind, "pending_orders": pending})
        return out

    def stop_units(self, reason: str, *, label: str = "mod değişti, yeniden başlatın / mode changed") -> list[str]:
        """THE one place a mode change stops units (switch and TTL revert both call it): running/starting EA bots and
        strategies become ``stopped``; bot charts get a DETACH_EA (control command, sent in every mode). Never closes
        positions, never trips the kill-switch. Returns the stopped names."""
        a = self.algo
        names = self.units_to_stop()
        for name in names:
            try:
                if name in a.bots:
                    st = a.state.get(name, {})
                    # sent here (not only by the reconcile): a "starting" bot's chart may not be reported yet, and
                    # the reconcile only detaches charts the EA already reported
                    self.trader.queue_now("DETACH_EA", {"bot": name, "chart_id": str(st.get("chart_id") or "")},
                                          source="mode-change")
                    a.set_state(name, "stopped", reason=f"{label}: {reason}"[:200],
                                detaching=int(time.time()))
                else:
                    a.set_state(name, "stopped", reason=f"{label}: {reason}"[:200])
            except Exception:
                log.exception("could not stop unit %s on mode change", name)
        if names:
            log.warning("mode change stopped units (positions NOT closed, no kill-switch): %s", ", ".join(names))
        return names

    # ------------------------------------------------------------------ plain MT5 restart (panel header button)
    def restart_check(self, *, channel: str, protected: bool = True) -> tuple[str, str, dict] | None:
        """``(code, bilingual message, extra)`` when MT5 may not be restarted now, else ``None``. The panel is the ONLY
        channel (never the bridge, MCP, a tool, a plugin, a webhook or Telegram) and it must be protected."""
        if channel != "panel":
            return ("channel_not_allowed", "MT5 yalnız korumalı panelden yeniden başlatılır / MT5 is restarted only "
                    "from the protected panel", {})
        if not protected:
            return ("unprotected", "panel koruması kapalı: MT5 yeniden başlatılamaz / panel protection is off, MT5 "
                    "cannot be restarted", {})
        if self.switch is not None:
            return ("account_switch_pending", "bir hesap değişimi sürüyor; bitmesini ya da iptalini bekleyin / an "
                    "account switch is in progress", {})
        if self.terminal_restart_at is not None:
            left = RESTART_COOLDOWN_S - (self.clock() - self.terminal_restart_at)
            if left > 0:
                return ("restart_cooldown", f"MT5 az önce yeniden başlatıldı; {int(left) + 1} sn sonra yeniden "
                        f"deneyin / MT5 was just restarted, retry in {int(left) + 1} s", {})
        ok, why = self._terminal().available()
        if not ok:
            return ("terminal_restart_unavailable", "MT5 terminali buradan yeniden başlatılamıyor (imajın içinde "
                    "değil) / the MT5 terminal cannot be restarted here (not inside the image)", {})
        return None

    def restart_preview(self) -> dict:
        """What a plain restart interrupts (the confirm dialog shows these as warnings). Changes nothing."""
        t = self.trader
        units = self.units_to_stop_detail()
        exposure = self.open_exposure()
        queued = len(t.store.open_commands()) if getattr(t, "store", None) is not None else 0
        auto = self._auto_login()
        lines = [
            "MT5 yeniden başlatılacak: yaklaşık 1-3 dk EA bağlı olmaz, bu sürede panel, bot ve köprü emir gönderemez / "
            "MT5 restarts: the EA is offline for about 1-3 minutes, no orders can be sent meanwhile",
            "Uzak ekranda açık MT5 oturumu kapanır; kaydetmediğiniz grafik, gösterge ve çizimler kaybolabilir "
            "(önce File → Profiles → Save As…) / the MT5 session on the remote screen closes; charts, indicators and "
            "drawings you did not save may be lost",
        ]
        if units:
            lines.append("Durdurulacak birimler / units to stop: " + ", ".join(u["name"] for u in units)
                         + " (pozisyonları kapanmaz; yeniden başlatma onay ister / positions are not closed)")
        if queued:
            lines.append(f"{queued} gönderilmemiş komut var; EA kesilince süresi dolup iptal olabilir / {queued} "
                         "command(s) not yet delivered may expire")
        if exposure["count"] or exposure["orders"]:
            lines.append(f"{exposure['count']} açık pozisyon ve {exposure['orders']} bekleyen emir KAPANMAZ, "
                         "aracı kurumda kalır; yeniden bağlanana kadar bu sistem onları yönetmez / "
                         f"{exposure['count']} open position(s) and {exposure['orders']} pending order(s) stay at the "
                         "broker, this system does not manage them until MT5 is back")
        elif not exposure["known"]:
            lines.append("Açık pozisyonlar bilinmiyor (EA bağlı değil) / open positions are unknown (EA offline)")
        lines.append("Hesap: otomatik giriş açık, MT5 panelde kayıtlı hesapla girer / account: auto-login is on, MT5 logs "
                     "in with the account saved in the panel" if auto else
                     "Hesap: otomatik giriş kapalı, MT5 kayıtlı girişini kullanır; gerekirse uzak ekrandan girin / "
                     "account: auto-login is off, MT5 uses its saved login; log in on the remote screen if needed")
        return {"units_to_stop": units,
                "pending_orders_warning": PENDING_ORDERS_WARNING if any(u["pending_orders"] for u in units) else None,
                "open_positions": exposure["count"], "pending_orders": exposure["orders"], "queued_commands": queued,
                "auto_login": auto, "ea_online": t.ea_online(), "text": "\n".join(lines)}

    def restart_terminal(self, *, actor: str, channel: str, protected: bool = True) -> dict:
        """Stop the units (positions are NOT closed, no kill-switch), then ask the ONE restart helper for a plain MT5
        restart. Raises ``ToolError``. MT5 re-reads the saved account at its start (``mt5-ini``)."""
        ref = self.restart_check(channel=channel, protected=protected)
        if ref:
            log.warning("MT5 RESTART refused actor=%s channel=%s: %s", _mask_actor(actor), channel, ref[0])
            raise ToolError(ref[1], code=ref[0])
        stopped = self.stop_units("MT5 yeniden başlatılıyor", label="MT5 yeniden başlatıldı, birimi yeniden başlatın / "
                                                                   "MT5 restarted")
        try:
            self._terminal().restart(f"panel restart ({_mask_actor(actor)})")
        except Exception as exc:
            log.warning("MT5 RESTART failed actor=%s: %s", _mask_actor(actor), type(exc).__name__)
            raise ToolError("MT5 yeniden başlatılamadı; birimler durduruldu, MT5 olduğu gibi çalışıyor / MT5 could not "
                            "be restarted; units were stopped, MT5 keeps running", code="terminal_restart_unavailable") from None
        self.terminal_restart_at = self.clock()
        log.warning("MT5 RESTART requested actor=%s channel=%s (units stopped: %s; positions NOT closed)",
                    _mask_actor(actor), channel, ", ".join(stopped) or "-")
        self._alert(f"🔄 MT5 yeniden başlatılıyor ({channel}); EA 1-3 dk bağlı olmaz. Durdurulan birimler: "
                    f"{', '.join(stopped) or '-'}. / MT5 is restarting; the EA is offline for 1-3 minutes.")
        return {"restarting": True, "stopped_units": stopped, "positions_closed": False,
                "expected_offline_minutes": "1-3"}

    def real_account(self) -> bool:
        return str((self.trader.account or {}).get("trade_mode") or "").lower() == "real"

    def _alert(self, text: str) -> None:
        for hook in list(getattr(self.trader, "alert_hooks", [])):
            try:
                hook(text)
            except Exception:
                log.exception("mode alert hook failed")

    def protection_on(self) -> bool | None:
        """``True``/``False`` when a panel is mounted, ``None`` when headless."""
        if self.protection_provider is None:
            return None
        try:
            return bool(self.protection_provider())
        except Exception:
            log.exception("protection provider failed; treating the panel as unprotected")
            return False

    # ------------------------------------------------------------------ checks
    def check(self, target: Any, *, channel: str, protected: bool = True) -> tuple[str, str, dict] | None:
        """``(code, Turkish/English reason, extra)`` when the switch is refused now, else ``None``."""
        self.tick()
        if channel not in CHANNELS:
            return ("channel_not_allowed", "mod yalnız panelden veya Telegram'dan değiştirilebilir / mode can only be "
                    "changed from the panel or Telegram", {})
        if target not in TARGETS:
            return "invalid_mode", "mod dry, demo veya live olmalı / mode must be dry, demo or live", {}
        if not protected:
            return ("unprotected", "panel koruması kapalı: mod değiştirilemez; korumayı açıp giriş yapın / panel "
                    "protection is off, mode changes are refused", {})
        if self.switch is not None:
            if self.is_cancel(target):
                return None  # the current mode = "cancel the pending account switch" (risk-reducing)
            return ("account_switch_pending", "hesap değişimi sürüyor; bitmesini bekleyin ya da mevcut modu seçip "
                    "iptal edin / an account switch is in progress: wait, or choose the current mode to cancel it", {})
        if target == self.settings.effective_mode:
            return "mode_unchanged", f"mod zaten {target} / mode is already {target}", {}
        if target != "live":
            return None  # risk-reducing: always allowed (EA offline too)
        if self.protection_on() is False:  # system property: holds for Telegram too
            return ("unprotected", "panel koruması kapalı (korumasız panel ya da UI_AUTH=off): canlıya geçilemez / "
                    "panel protection is off, switching to live is refused", {})
        t = self.trader
        if not t.ea_online():
            return "ea_offline", "canlıya geçmek için EA bağlı olmalı / EA must be connected to switch to live", {}
        kind = str((t.account or {}).get("trade_mode") or "").lower()
        if kind not in ("demo", "real"):
            return ("account_unknown", "hesap türü bilinmiyor (demo/gerçek); canlıya geçilemez / account kind unknown",
                    {})
        plan = self.switch_plan("live")
        if not (plan and plan["restart"]) and self._account_id(t.account) is None:
            return ("account_unknown", "hesap numarası/sunucu bilinmiyor; canlı bir hesaba bağlanamaz / account login "
                    "or server unknown, live cannot be bound to the account", {})
        if plan and plan["restart"] and plan["restart_unavailable_reason"] == AUTO_LOGIN_OFF:
            return ("auto_login_off", "otomatik giriş kapalı: canlıya geçmeden önce uzak ekrandan canlı hesaba girin "
                    "(ya da Hesap ve bağlantı sayfasından otomatik girişi açın); mod değişmedi / auto-login is off: "
                    "log in to the live account on the remote screen first (or turn auto-login on); mode unchanged", {})
        if plan and plan["restart"] and self.terminal_restart_at is not None and \
                self.clock() - self.terminal_restart_at < RESTART_COOLDOWN_S:
            return ("restart_in_progress", "MT5 az önce yeniden başlatıldı, henüz açılıyor; birkaç dakika sonra "
                    "deneyin; mod değişmedi / MT5 was just restarted and is still starting, retry in a few minutes; "
                    "mode unchanged", {})
        if plan and plan["restart"] and not plan["restart_available"]:
            return ("terminal_restart_unavailable", "canlı hesap profiline geçmek için MT5 yeniden başlatılmalı ama "
                    "burada yapılamıyor (imajın içinde değil); mod değişmedi / the MT5 terminal cannot be restarted "
                    "here (not inside the image), switch to the live profile refused", {})
        now = self.clock()
        self._prune(now)
        if self._live_switches:
            left = LIVE_COOLDOWN_S - (now - self._live_switches[-1])
            if left > 0:
                secs = int(left) + (1 if left % 1 else 0)
                return ("live_cooldown", f"son canlı geçişten sonra 10 dk beklenmeli; {secs} sn kaldı / live switch "
                        f"cooldown, {secs}s left", {"retry_after_s": secs})
        if len(self._live_switches) >= LIVE_MAX_PER_HOUR:
            left = 3600 - (now - self._live_switches[0])
            secs = max(1, int(left) + (1 if left % 1 else 0))
            return ("live_hourly_cap", f"saatte en çok {LIVE_MAX_PER_HOUR} canlı geçiş; {secs} sn sonra / at most "
                    f"{LIVE_MAX_PER_HOUR} live switches per hour, retry in {secs}s", {"retry_after_s": secs})
        return None

    def is_cancel(self, target: Any) -> bool:
        """``target`` cancels the pending account switch: a switch is pending and ``target`` is the current mode
        (never live: cancelling never grants live)."""
        eff = self.settings.effective_mode
        return self.switch is not None and target in ("dry", "demo") and (target == eff or eff == "locked")

    def targets(self, *, channel: str, protected: bool = True) -> dict:
        out = {}
        for target in TARGETS:
            ref = self.check(target, channel=channel, protected=protected)
            out[target] = {"available": ref is None, "unavailable_code": ref[0] if ref else None,
                           "unavailable_reason": ref[1] if ref else None,
                           "retry_after_s": ref[2].get("retry_after_s") if ref else None,
                           "phrase_required": target == "live"}
        return out

    # ------------------------------------------------------------------ preview
    def preview(self, target: str) -> dict:
        """What the human sees before confirming: from -> to, the account that goes live, open positions/orders."""
        if self.is_cancel(target):
            return self._preview_cancel(target)
        t, s = self.trader, self.settings
        a = t.account or {}
        kind = str(a.get("trade_mode") or "").lower()
        kind = kind if kind in ("demo", "real") else "unknown"
        expires = self._expiry_for(target)
        kind_tr = {"demo": "DEMO", "real": "GERÇEK / REAL", "unknown": "bilinmiyor / unknown"}[kind]
        lines = [f"MOD DEĞİŞİKLİĞİ / MODE CHANGE: {s.effective_mode} → {target}",
                 f"Açılış modu / boot mode (MODE ortam değişkeni): {s.boot_effective_mode}",
                 f"Hesap / account: {_mask_login(a.get('login')) or '-'} @ {a.get('server') or '-'} — {kind_tr}",
                 f"EA: {'bağlı / connected' if t.ea_online() else 'BAĞLI DEĞİL / offline'}",
                 f"Açık pozisyon / open positions: {len(t.positions)} · bekleyen emir / pending orders: "
                 f"{len(t.orders)} (kapatılmaz / not closed)"]
        units = self.units_to_stop_detail()
        shown = [u["name"] + (f" (bekleyen emir/pending orders: {u['pending_orders']})" if u["pending_orders"] else "")
                 for u in units]
        lines.append("Durdurulacak birimler / units to stop: " + (", ".join(shown) if shown else "yok / none")
                     + " (pozisyonları kapanmaz; yeniden başlatma onay ister / positions not closed; restart needs "
                       "confirmation)")
        pending_warn = any(u["pending_orders"] for u in units)
        if pending_warn:
            lines.append(PENDING_ORDERS_WARNING)
        warn = kind == "real" and target in ("demo", "dry")
        if warn:
            lines.append(REAL_ACCOUNT_WARNING)
        if target == "live":
            if expires is not None:
                lines.append(f"Süre / expiry: {s.mode_override_ttl_h:g} saat sonra açılış moduna döner / reverts to "
                             f"the boot mode after {s.mode_override_ttl_h:g} h")
            lines.append("⚠️ GERÇEK PARA: emirler canlı hesapta çalışır / REAL MONEY")
            lines.append(f"Onay için şu ifade yazılmalı / type to confirm: {LIVE_PHRASE}")
        plan = self.switch_plan(target) if target in PROFILES else None
        switch = None
        account_note = None
        if plan is not None:
            if plan["restart"] and (target == "live" or plan["restart_available"]):
                op = plan["open_positions"]
                switch = {"from": plan["from"], "to": target, "restart": True,
                          "open_positions": {"count": op["count"], "orders": op["orders"], "units": op["units"],
                                             "account_kind": op["account_kind"], "known": op["known"],
                                             "ack_required": op["ack_required"]},
                          "timeout_min": self._switch_timeout_s() / 60}
                lines.append(f"HESAP DEĞİŞİMİ / ACCOUNT SWITCH: {plan['from']} → {target} profili; MT5 yeniden başlar "
                             f"(1-3 dk bağlantı yok) / MT5 restarts with the {target} profile (1-3 min offline)")
                shown_u = ", ".join(f"{u['name']}: {u['positions']}/{u['orders']}" for u in op["units"])
                lines.append(f"Ayrılan hesap / account left: {op['count']} açık pozisyon / open positions, {op['orders']} "
                             f"bekleyen emir / pending orders" + (f" ({shown_u})" if shown_u else "")
                             + " — oturum kapatmak bunları KAPATMAZ, bu sistem artık yönetmez / logging out closes "
                               "nothing, they are no longer managed by this system")
                if not op["known"] or op["account_kind"] == "unknown":
                    lines.append("⚠️ Ayrılan hesabın pozisyonları bilinmiyor (EA bağlı değil ya da hesap türü bilinmiyor); "
                                 "açıkça onaylayın / positions of the account being left are unknown (EA offline or "
                                 "account kind unknown): explicit acknowledgement required")
                if op["ack_required"]:
                    lines.append("⚠️ Açık pozisyon/emir onayı gerekir (panel: onay kutusu, Telegram: ACIK) / "
                                 "acknowledgement of the open positions required")
                if target == "live":
                    lines.append(f"Canlı mod ancak canlı hesap EA'da görülünce etkin olur; {self._switch_timeout_s() / 60:g} "
                                 "dk içinde görülmezse geçiş iptal edilir / live applies only when the live account "
                                 "reports; otherwise cancelled after the timeout")
            elif not plan["configured"]:
                account_note = "profile.no_profile"
                lines.append("Hesap profili yok: hesap olduğu gibi kalır / no profile configured: the account stays as "
                             "it is")
            elif plan["restart"] and plan["restart_unavailable_reason"] == AUTO_LOGIN_OFF:
                account_note = "profile.auto_login_off"
                lines.append("Otomatik giriş kapalı: hesap olduğu gibi kalır (uzak ekrandan elle değiştirin) / "
                             "auto-login is off: the account stays as it is (change it on the remote screen)")
            elif plan["restart"]:
                account_note = "profile.restart_unavailable"
                lines.append("MT5 yeniden başlatılamıyor: hesap olduğu gibi kalır / the terminal cannot be restarted "
                             "here: the account stays as it is")
            else:
                account_note = "profile.same_account"
        elif target == "dry" and self.profiles_configured():
            account_note = "profile.dry_keeps_account"
        lines.append("Seçim kaydedilir ve yeniden başlatmadan sonra da geçerli kalır (canlı için aynı hesap şartıyla) / "
                     "the choice is saved and survives restarts (live only for the same account)"
                     if target != s.boot_effective_mode else
                     "Açılış moduna dönülür; kayıtlı seçim silinir / back to the boot mode, the saved choice is deleted")
        lines.append("Bekleyen onaylar geçersiz olur / pending confirmations become invalid")
        return {"from": s.effective_mode, "to": target, "boot_value": s.boot_effective_mode,
                "account": {"login_masked": _mask_login(a.get("login")), "server": a.get("server") or None,
                            "kind": kind},
                "ea_online": t.ea_online(), "open_positions": len(t.positions), "pending_orders": len(t.orders),
                "units_to_stop": units, "pending_orders_warning": PENDING_ORDERS_WARNING if pending_warn else None,
                "real_account_warning": REAL_ACCOUNT_WARNING if warn else None,
                "expires_at": _iso(expires), "phrase_required": target == "live",
                "phrase": LIVE_PHRASE if target == "live" else None, "account_switch": switch,
                "account_note": account_note, "text": "\n".join(lines)}

    CANCEL_NOTE = ("MT5 hâlâ diğer hesaba girebilir; hesap koruması, hesap moda uyana kadar işlemi kapalı tutar / MT5 "
                   "may still log into the other account; the account guard keeps trading blocked until the account "
                   "matches the mode")

    def _preview_cancel(self, target: str) -> dict:
        t, s, sw = self.trader, self.settings, self.switch
        a = t.account or {}
        kind = str(a.get("trade_mode") or "").lower()
        kind = kind if kind in ("demo", "real") else "unknown"
        lines = [f"BEKLEYEN HESAP DEĞİŞİMİNİ İPTAL / CANCEL PENDING ACCOUNT SWITCH: → {sw['target']} profili; mod "
                 f"{s.effective_mode} kalır / the mode stays {s.effective_mode}",
                 "Kayıtlı seçim geri alınır / the saved choice is reverted",
                 self.CANCEL_NOTE]
        if s.effective_mode == "locked":
            lines.insert(1, f"Ardından {target} moduna geçilir (kilitli moddan çıkış) / then switches to {target} "
                            "(the way out of the locked mode)")
        return {"from": s.effective_mode, "to": target, "boot_value": s.boot_effective_mode, "cancel_pending": True,
                "account": {"login_masked": _mask_login(a.get("login")), "server": a.get("server") or None,
                            "kind": kind},
                "ea_online": t.ea_online(), "open_positions": len(t.positions), "pending_orders": len(t.orders),
                "units_to_stop": [], "pending_orders_warning": None, "real_account_warning": None,
                "expires_at": None, "phrase_required": False, "phrase": None, "account_switch": None,
                "account_note": "switch.cancel", "text": "\n".join(lines)}

    def _cancel_pending(self, *, actor: str, channel: str) -> dict:
        """Explicit cancel of the pending account switch (the current mode chosen while a switch is pending)."""
        sw = self.switch
        reason = f"kullanıcı iptal etti / cancelled by the user ({channel})"
        if sw["target"] == "live":
            self._cancel_switch(sw, reason, by_user=True)
        else:
            self.switch = None
            self.switch_failed = {"target": sw["target"], "at": self.clock(), "note": reason}
            self._clear_switch_in_file(sw)
            self.epoch += 1
            log.warning("ACCOUNT SWITCH cancelled by %s (%s): profile -> %s; mode stays %s", _mask_actor(actor),
                        channel, sw["target"], self.settings.effective_mode)
            self._journal({"actor": _mask_actor(actor), "channel": channel, "from": "account-switch",
                           "to": self.settings.effective_mode, "expires_at": None, "cancelled": reason})
            self._alert(f"⚠️ Bekleyen hesap değişimi iptal edildi ({channel}); mod {self.settings.effective_mode}. "
                        + self.CANCEL_NOTE)
            self._notify()
        return {**self.info(), "stopped_units": [], "cancelled": True}

    # ------------------------------------------------------------------ apply
    def apply(self, target: str, *, actor: str, channel: str, protected: bool = True,
              expect_epoch: tuple | None = None, ack_open_positions: bool = False) -> dict:
        """Switch the effective mode (in memory). Preconditions are checked again here; raises ``ToolError``."""
        ref = self.check(target, channel=channel, protected=protected)
        if ref:
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: %s", _mask_actor(actor), channel, target, ref[0])
            raise ToolError(ref[1], code=ref[0])
        if expect_epoch is not None and tuple(expect_epoch) != self.epoch_key():
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: mode_changed", _mask_actor(actor), channel, target)
            raise ToolError("mod önizlemeden sonra değişti; yeniden deneyin / mode changed since the preview",
                            code="mode_changed")
        if self.is_cancel(target):
            locked = self.settings.effective_mode == "locked"
            out = self._cancel_pending(actor=actor, channel=channel)
            if not locked or target == self.settings.effective_mode:
                return out
            # locked (e.g. env live on a non-matching account): cancel, then the risk-reducing switch itself
            return self.apply(target, actor=actor, channel=channel, protected=protected,
                              ack_open_positions=ack_open_positions)
        plan = self.switch_plan(target)
        if plan is not None and plan["restart"] and (target == "live" or plan["restart_available"]):
            return self._apply_switch(target, plan, actor=actor, channel=channel, ack=ack_open_positions is True)
        if plan is not None and plan["restart"]:
            log.warning("MODE SWITCH -> %s: the MT5 terminal cannot be restarted here (%s); the account stays as it is",
                        target, plan["restart_unavailable_reason"])
        s = self.settings
        old = s.effective_mode
        expires = self._expiry_for(target)
        try:  # same synchronous step as the memory change (no await): disk and memory never disagree
            self._persist(target, actor=actor, channel=channel, expires=expires)
        except OSError as exc:
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: mode file not written (%s)", _mask_actor(actor),
                        channel, target, type(exc).__name__)
            raise ToolError("mod seçimi diske yazılamadı; mod değişmedi / could not save the mode choice, mode "
                            "unchanged", code="mode_persist_failed") from None
        self.pending_restore, self.restored, self.restored_at = None, None, None
        self.switch, self.switch_failed = None, None  # a new choice supersedes a pending account switch
        if target == "live":   # bind live to the account it was switched on (fingerprint, as saved in the file)
            k = self._key(create=False)
            self.live_fp = self._fingerprint(k, self.trader.account) if k else None
        else:
            self.live_fp = None
        if target == s.boot_effective_mode:
            s.mode_override, s.mode_override_expires_at = None, None
        else:
            s.mode_override, s.mode_override_expires_at = target, expires
        if target == "live":
            self._live_switches.append(self.clock())
        self.epoch += 1
        log.warning("MODE SWITCH actor=%s channel=%s %s -> %s expires=%s (boot=%s, saved)", _mask_actor(actor),
                    channel, old, target, _iso(expires) or "never", s.boot_effective_mode)
        self._journal({"actor": _mask_actor(actor), "channel": channel, "from": old, "to": target,
                       "expires_at": _iso(expires)})
        stopped = self.stop_units(f"{old} → {target}")
        self._notify()
        return {**self.info(), "stopped_units": stopped}

    # ------------------------------------------------------------------ account switch (profiles)
    def _apply_switch(self, target: str, plan: dict, *, actor: str, channel: str, ack: bool) -> dict:
        """Mode switch that changes the MT5 account: open-position guard, then (a) stop units, (b) persist with the
        target fingerprint + ``account_switch``, (c) the one restart helper. Live waits for the live account."""
        op = plan["open_positions"]
        if op["ack_required"] and not ack:
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: open_positions_ack_required (%d positions, %d "
                        "orders on the %s account)", _mask_actor(actor), channel, target, op["count"], op["orders"],
                        op["account_kind"])
            raise ToolError(f"ayrılan hesapta {op['count']} açık pozisyon ve {op['orders']} bekleyen emir var; hesap "
                            "değişince bunlar KAPANMAZ ve bu sistemce yönetilmez. Açıkça onaylayın (panel: onay kutusu, "
                            "Telegram: ACIK) / open positions or pending orders on the account being left: explicit "
                            "acknowledgement required", code="open_positions_ack_required")
        s = self.settings
        old, now = s.effective_mode, self.clock()
        key = self._key(create=True)
        profs = self.profiles()
        target_fp = self._fingerprint(key, profs[target])
        if not target_fp:
            raise ToolError("hesap profili okunamadı; mod değişmedi / profile unreadable, mode unchanged",
                            code="profile_switch_failed")
        stopped = self.stop_units(f"{old} → {target} (hesap değişimi / account switch)")   # (a) units first
        sw = {"target": target, "requested_at": now, "from_mode": old,
              "from_profile": plan["from"] if plan["from"] in PROFILES else None}
        path = self._paths()[0]
        try:
            previous = path.read_text(encoding="utf-8") if path.exists() else None
        except OSError:
            previous = None
        expires = self._expiry_for(target)
        try:                                                                                 # (b) persist
            rec = self._persist(target, actor=actor, channel=channel, expires=expires, profile=target,
                                account_fp=target_fp, account_switch=sw)
        except OSError as exc:
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: mode file not written (%s)", _mask_actor(actor),
                        channel, target, type(exc).__name__)
            raise ToolError("mod seçimi diske yazılamadı; mod değişmedi / could not save the mode choice, mode "
                            "unchanged", code="mode_persist_failed") from None
        from .mt5_control import TerminalUnavailable

        try:                                                                                 # (c) restart
            self._terminal().restart(f"account switch {plan['from']} -> {target}")
        except TerminalUnavailable as exc:
            try:
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write(path, previous)
                prev_rec = json.loads(previous) if previous else {}
                self.selected_profile = prev_rec.get("profile") if isinstance(prev_rec, dict) else None
            except (OSError, ValueError):
                log.exception("could not put the previous mode file back")
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: terminal_restart_unavailable (%s)", _mask_actor(actor),
                        channel, target, exc)
            raise ToolError("MT5 terminali yeniden başlatılamadı; mod değişmedi / the MT5 terminal could not be "
                            "restarted, mode unchanged", code="terminal_restart_unavailable") from None
        self.pending_restore, self.restored, self.restored_at = None, None, None
        self.switch_failed = None
        self.switch = {**sw, "target_fp": target_fp, "state": "restarting", "rec": dict(rec or {}),
                       "actor": _mask_actor(actor), "channel": channel,
                       "restart_no": getattr(self._terminal(), "requests", None)}
        if target != "live":
            self.live_fp = None
        if target == "live":
            self._live_switches.append(now)     # the request counts for the cooldown / hourly cap
        elif target == s.boot_effective_mode:
            s.mode_override, s.mode_override_expires_at = None, None
        else:
            s.mode_override, s.mode_override_expires_at = target, None
        self.epoch += 1                          # confirmations issued for the old account are refused
        log.warning("ACCOUNT SWITCH requested actor=%s channel=%s profile %s -> %s mode %s -> %s (%s; open positions "
                    "%d, orders %d, ack=%s)", _mask_actor(actor), channel, plan["from"], target, old, target,
                    "live applies when the live account reports" if target == "live" else "mode changed now",
                    op["count"], op["orders"], ack)
        self._journal({"actor": _mask_actor(actor), "channel": channel, "from": old, "to": target,
                       "expires_at": _iso(expires), "account_switch": {"from": plan["from"], "to": target}})
        self._alert(f"🔄 Hesap değişimi istendi ({channel}): {plan['from']} → {target} profili; MT5 yeniden başlıyor. "
                    + ("Canlı mod canlı hesap görülünce etkin olur." if target == "live" else f"Mod: {target}.")
                    + f" / account switch requested: {plan['from']} -> {target}"
                    + (f"\nDurdurulan birimler: {', '.join(stopped)}" if stopped else ""))
        self._notify()
        return {**self.info(), "stopped_units": stopped, "pending": target == "live"}

    def _check_account_switch(self) -> None:
        """Decide a pending account switch: the target account reported -> complete (live: preconditions re-checked,
        then applied); ``ACCOUNT_SWITCH_TIMEOUT_MIN`` passed -> cancel (live) / failure alert (demo)."""
        sw = self.switch
        if sw is None:
            return
        t = self.trader
        if sw["state"] == "restarting" and not t.ea_online():
            sw["state"] = "waiting_for_account"
        if self.clock() >= sw["requested_at"] + self._switch_timeout_s():   # timeout FIRST: never apply late
            reason = "hedef hesap süresinde bağlanmadı / target account did not report in time"
            if sw["target"] == "live":
                return self._cancel_switch(sw, reason)
            return self._finish_switch(sw, ok=False, reason=reason)
        key = self._key(create=False)
        fp = self._fingerprint(key, t.account) if key and t.last_sync > 0 else None
        if fp and hmac.compare_digest(fp, sw["target_fp"]):
            if sw["target"] == "live":
                return self._complete_live_switch(sw)
            return self._finish_switch(sw, ok=True)
        fail = getattr(self.terminal, "last_failure", None) if self.terminal is not None else None
        if fail and sw.get("restart_no") is not None and fail.get("request_no") == sw.get("restart_no"):
            reason = f"MT5 yeniden başlatılamadı ({fail.get('reason')}) / terminal restart failed"
            self.terminal.last_failure = None
            if sw["target"] == "live":
                return self._cancel_switch(sw, reason)
            return self._finish_switch(sw, ok=False, reason=reason)
        if sw.get("restored") and not sw.get("re_requested") and t.last_sync > 0 and fp is not None and \
                self.clock() < sw["requested_at"] + self._switch_timeout_s():
            # the core may have died between saving the switch and asking for the restart: MT5 still reports another
            # account -> ask once more (idempotent: once per boot, timeout still counted from requested_at)
            sw["re_requested"] = True
            from .mt5_control import TerminalUnavailable

            try:
                self._terminal().restart(f"account switch -> {sw['target']} (re-requested after a core restart)")
                sw["restart_no"] = getattr(self._terminal(), "requests", None)
                log.warning("ACCOUNT SWITCH re-requested after a core restart: MT5 still reports another account")
            except TerminalUnavailable as exc:
                log.warning("ACCOUNT SWITCH could not re-request the MT5 restart: %s", exc)
                self._alert("⚠️ Bekleyen hesap değişimi için MT5 yeniden başlatılamadı; MT5 hâlâ başka hesapta. Uzak "
                            "ekrandan kontrol edin; zaman aşımında geçiş iptal edilir. / account switch pending but the "
                            "terminal restart could not be requested again; MT5 still reports another account")
        if self.clock() >= sw["requested_at"] + self._switch_timeout_s():
            reason = "hedef hesap süresinde bağlanmadı / target account did not report in time"
            if sw["target"] == "live":
                return self._cancel_switch(sw, reason)
            return self._finish_switch(sw, ok=False, reason=reason)

    # ------------------------------------------------------------------ live account binding
    def expected_live_fp(self) -> str | None:
        """The fingerprint live is bound to while the (unlocked) mode is live: the account live was applied for, else
        for an env-live boot the live profile's fingerprint, else ``None`` (no binding, single-account behaviour)."""
        s = self.settings
        ov = s.active_override()
        if (ov if ov is not None else s.boot_effective_mode) != "live":
            return None
        if self.live_fp:
            return self.live_fp
        if ov is None:
            prof = self.profiles().get("live") or {}
            if prof.get("configured"):
                return self._fingerprint(self._key(create=True), prof)
        return None

    def _live_profile_missing(self) -> bool:
        """Env live, the live profile incomplete, but some profile value exists (panel or env): fail closed."""
        cfg = self._config()
        if cfg is None:
            return False
        try:
            from .runtime_config import _any_profile

            return not cfg.profile("live")["configured"] and _any_profile(cfg)
        except Exception:
            log.exception("profiles unreadable; treating the live profile as missing")
            return True

    def _check_live_account(self) -> None:
        """Every sync while the mode is live: the reported account must be the one live is bound to. Mismatch (or no
        account reported): units stopped, WARNING + alert; a runtime live falls back to the boot mode (saved choice
        reverted), an env-live boot is LOCKED (``Settings.account_lock``) until the account matches again."""
        s, t = self.settings, self.trader
        ov = s.active_override()
        if (ov if ov is not None else s.boot_effective_mode) != "live":
            s.account_lock = None
            return
        if ov is None and not self.live_fp and self._live_profile_missing():
            if s.account_lock != "live_profile_missing":
                s.account_lock = "live_profile_missing"
                self.epoch += 1
                stopped = self.stop_units("canlı profil eksik / live profile missing")
                log.warning("LIVE PROFILE MISSING: MODE=live but the live account profile is incomplete while another "
                            "profile exists; trading BLOCKED (fail closed) until the live profile is complete")
                self._alert("⚠️ MODE=live ama canlı hesap profili eksik (başka bir profil var): canlı hangi hesaba ait "
                            "bilinemiyor, işlem KAPALI. Profili tamamlayın ya da MODE'u değiştirin. / live profile "
                            "missing: trading blocked until the live profile is complete"
                            + (f"\nDurdurulan birimler: {', '.join(stopped)}" if stopped else ""))
                self._notify()
            return
        if s.account_lock == "live_profile_missing":
            s.account_lock = None
            self.epoch += 1
        expected = self.expected_live_fp()
        if expected is None:
            if ov == "live":
                expected = ""   # a runtime live without a bound account fails closed (treated as a mismatch)
            else:
                s.account_lock = None
                return
        if t.last_sync <= 0:
            return
        key = self._key(create=False)
        fp = self._fingerprint(key, t.account) if key else None
        a = t.account or {}
        if fp and expected and hmac.compare_digest(fp, expected):
            if s.account_lock:
                s.account_lock = None
                self.epoch += 1
                log.warning("LIVE ACCOUNT matches again (%s @ %s): live trading unblocked", _mask_login(a.get("login")),
                            a.get("server"))
                self._alert("✅ Canlı hesap yeniden eşleşti; canlı işlem açıldı. / live account matches again")
                self._notify()
            return
        shown = f"{_mask_login(a.get('login')) or '-'} @ {a.get('server') or '-'}"
        if ov == "live":
            s.mode_override, s.mode_override_expires_at = None, None
            self.live_fp = None
            try:
                self._persist(s.boot_effective_mode, actor="system", channel="account-guard", expires=None)
            except OSError:
                log.exception("could not revert the mode file; deleting it")
                try:
                    self._paths()[0].unlink(missing_ok=True)
                except OSError:
                    log.exception("could not delete the mode file")
            self.epoch += 1
            stopped = self.stop_units("canlı hesap değişti / live account changed")
            log.warning("LIVE ACCOUNT MISMATCH: MT5 reports %s, not the account live was applied for; live -> %s (boot "
                        "mode), saved choice reverted", shown, s.effective_mode)
            self._journal({"actor": "system", "channel": "account-guard", "from": "live", "to": s.effective_mode,
                           "expires_at": None, "reason": "live_account_mismatch"})
            self._alert(f"⚠️ CANLI HESAP DEĞİŞTİ: MT5 şimdi {shown}; canlı mod kapatıldı, mod {s.effective_mode}. "
                        "Yeniden geçin. / live account mismatch: live stopped, switch again"
                        + (f"\nDurdurulan birimler: {', '.join(stopped)}" if stopped else ""))
        elif not s.account_lock:
            s.account_lock = "live_account_mismatch"
            self.epoch += 1
            stopped = self.stop_units("canlı hesap eşleşmiyor / live account mismatch")
            log.warning("LIVE ACCOUNT MISMATCH: MT5 reports %s, not the live profile; boot mode is live -> trading "
                        "BLOCKED until the account matches", shown)
            self._alert(f"⚠️ CANLI HESAP EŞLEŞMİYOR: MT5 {shown}; canlı profil değil. Hesap eşleşene kadar işlem KAPALI. "
                        "/ live account mismatch: trading blocked until the account matches"
                        + (f"\nDurdurulan birimler: {', '.join(stopped)}" if stopped else ""))
        else:
            return
        self._notify()

    def _clear_switch_in_file(self, sw: dict) -> None:
        rec = dict(sw.get("rec") or {})
        if not rec:
            return
        rec.pop("hmac", None)
        rec["account_switch"] = None
        try:
            if rec.get("mode") == self.settings.boot_effective_mode and rec.get("profile") in (None, self._boot_profile()):
                self._paths()[0].unlink(missing_ok=True)
            else:
                self._write_record(rec)
        except OSError:
            log.exception("could not clear the account switch in the mode file (decided again at the next start)")

    def _complete_live_switch(self, sw: dict) -> None:
        s, t = self.settings, self.trader
        exp = (sw.get("rec") or {}).get("expires_at")
        reason = None
        if self.protection_on() is False:
            reason = "panel koruması kapalı / panel protection is off"
        elif not t.ea_online():
            reason = "EA bağlı değil / EA offline"
        elif str((t.account or {}).get("trade_mode") or "").lower() not in ("demo", "real"):
            reason = "hesap türü bilinmiyor / account kind unknown"
        elif exp is not None and self.clock() >= exp:
            reason = "süre doldu / expired"
        if reason:
            return self._cancel_switch(sw, reason)
        self.switch = None
        self._clear_switch_in_file(sw)
        old = s.effective_mode
        self.live_fp = sw["target_fp"]
        s.mode_override, s.mode_override_expires_at = "live", exp
        self.epoch += 1
        a = t.account or {}
        log.warning("MODE APPLIED mode=live profile=live actor=%s channel=%s (account switch complete: %s @ %s) %s -> "
                    "live expires=%s", sw.get("actor"), sw.get("channel"), _mask_login(a.get("login")),
                    a.get("server"), old, _iso(exp) or "never")
        self._journal({"actor": "system", "channel": "account-switch", "from": old, "to": "live",
                       "expires_at": _iso(exp)})
        stopped = self.stop_units(f"{old} → live (hesap değişimi tamamlandı / account switch complete)")
        self._alert(f"🔴 CANLI MOD ETKİN: canlı hesap bağlandı ({_mask_login(a.get('login'))} @ {a.get('server')}). "
                    "Emirler GERÇEK parayla çalışır. / MODE APPLIED: live, the live account is connected"
                    + (f"\nDurdurulan birimler: {', '.join(stopped)}" if stopped else ""))
        self._notify()

    def _finish_switch(self, sw: dict, *, ok: bool, reason: str | None = None) -> None:
        """Demo target: the account showed up (complete) or not in time (failure alert; the mode stays demo, whose
        guard refuses a real account)."""
        self.switch = None
        self._clear_switch_in_file(sw)
        if ok:
            log.warning("ACCOUNT SWITCH complete: profile %s -> %s (mode %s)", sw.get("from_profile") or "-",
                        sw["target"], self.settings.effective_mode)
            self._alert(f"✅ Hesap değişimi tamamlandı: {sw['target']} profili bağlı. / account switch complete: "
                        f"{sw['target']}")
        else:
            self.switch_failed = {"target": sw["target"], "at": self.clock(), "note": reason}
            log.warning("ACCOUNT SWITCH failed: profile %s -> %s: %s (mode %s; the demo guard refuses a real account)",
                        sw.get("from_profile") or "-", sw["target"], reason, self.settings.effective_mode)
            self._alert(f"⚠️ Hesap değişimi başarısız: {sw['target']} hesabı {self._switch_timeout_s() / 60:g} dk içinde "
                        f"bağlanmadı; mod {self.settings.effective_mode} (gerçek hesapta işlem yapılmaz). Uzak ekrandan "
                        f"bakın. / account switch failed, mode stays {self.settings.effective_mode}")
        self._notify()

    def _cancel_switch(self, sw: dict, reason: str, *, by_user: bool = False) -> None:
        """Live target not reached: revert the persisted selection to the previous mode/profile; mode unchanged."""
        self.switch = None
        self.switch_failed = {"target": sw["target"], "at": self.clock(), "note": reason}
        s = self.settings
        back = sw.get("from_mode") if sw.get("from_mode") in TARGETS else s.boot_effective_mode
        try:
            self._persist(back, actor="system", channel="account-switch", expires=None,
                          profile=sw.get("from_profile"))
        except OSError:
            log.exception("could not revert the mode file; deleting it")
            try:
                self._paths()[0].unlink(missing_ok=True)
            except OSError:
                log.exception("could not delete the mode file")
        self.epoch += 1
        log.warning("ACCOUNT SWITCH cancelled: profile %s -> live: %s; mode unchanged (%s), saved selection reverted",
                    sw.get("from_profile") or "-", reason, s.effective_mode)
        self._journal({"actor": "system", "channel": "account-switch", "from": "live(pending)",
                       "to": s.effective_mode, "expires_at": None, "cancelled": reason})
        if by_user:
            self._alert(f"⚠️ Bekleyen canlı hesap değişimi iptal edildi; mod {s.effective_mode}, kayıtlı seçim geri alındı. "
                        + self.CANCEL_NOTE)
        else:
            self._alert(f"⚠️ Hesap değişimi başarısız, mod değişmedi ({s.effective_mode}): {reason}. MT5'in bağlı olduğu "
                        "hesabı uzak ekrandan kontrol edin. / account switch failed, mode unchanged")
        self._notify()

    async def watch(self, interval: float = 15.0) -> None:
        """Background task: decides a pending account switch while the EA is silent (no sync ticks), e.g. the
        timeout when the terminal never comes back."""
        while True:
            await asyncio.sleep(interval)
            if self.switch is None:
                continue
            try:
                self.tick()
            except Exception:
                log.exception("account switch watch failed")

    def _journal(self, data: dict) -> None:
        try:
            self.trader.store.log_event("mode.changed", data)  # audit trail only; never read back as state
        except Exception:
            log.exception("mode change journal failed")

    def _notify(self) -> None:
        for fn in list(self.listeners):
            try:
                fn(self.info_raw())
            except Exception:
                log.exception("mode listener failed")

    def info_raw(self) -> dict:
        s = self.settings
        return {"value": s.effective_mode, "epoch": self.epoch}


class ModeBoundConfirmStore(ConfirmStore):
    """The stack's confirm store (Telegram buttons, bridge, MCP, panel): an id issued under one effective mode is
    refused (``confirm_expired``, "request a new preview") once the mode changed. Subclass only; ``stack_kit`` is
    not edited."""

    def __init__(self, modes: ModeControl, *, ttl: float, max_items: int = 1000, clock=None):
        kw = {"clock": clock} if clock is not None else {}
        super().__init__(ttl=ttl, max_items=max_items, **kw)
        self._modes = modes
        self._issued_under: dict[str, tuple] = {}

    def issue(self, tool_name: str, args: dict) -> str:
        cid = super().issue(tool_name, args)
        for k in [k for k in self._issued_under if k not in self._items]:
            del self._issued_under[k]
        self._issued_under[cid] = self._modes.epoch_key()
        return cid

    def consume(self, confirm_id: str, tool_name: str, args: dict) -> str | None:
        issued = self._issued_under.pop(confirm_id, None) if isinstance(confirm_id, str) else None
        problem = super().consume(confirm_id, tool_name, args)
        if problem is None and issued is not None and issued != self._modes.epoch_key():
            log.warning("confirmation refused: the mode changed after the preview (%s)", tool_name)
            return ErrorCode.CONFIRM_EXPIRED
        return problem


def install(stack, trader) -> ModeControl:
    """Create the process' :class:`ModeControl` and bind the stack's confirmations to the mode epoch."""
    modes = ModeControl(trader, stack)
    old = stack.confirmations
    stack.confirmations = ModeBoundConfirmStore(modes, ttl=old.ttl, max_items=old.max_items)
    trader.sync_hooks.append(lambda _t: modes.tick())
    stack.mode_control = modes  # type: ignore[attr-defined]
    trader.mode_control = modes  # type: ignore[attr-defined]
    modes.load_persisted()
    if hasattr(stack, "background"):
        stack.background(modes.watch)
    return modes


__all__ = ["ModeControl", "ModeBoundConfirmStore", "install", "read_selection", "PROFILES", "LIVE_PHRASE", "LIVE_COOLDOWN_S",
           "LIVE_MAX_PER_HOUR", "PHRASE_TIMEOUT_S", "OPEN_POSITIONS_ACK_WORD", "TARGETS", "normalize_phrase"]
