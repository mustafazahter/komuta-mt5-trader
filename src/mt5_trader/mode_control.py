"""Runtime mode switch (dry | demo | live) for the two HUMAN channels only: the panel action ``mode.set``
(``actions_api.py``, two-step engine) and Telegram ``/mod dry|demo|live`` (``commands.py``, confirm button bound to
the asking chat + user, plus the typed phrase for live).

Owner's decision (CLAUDE.md "Never do"):

* The boot mode is the environment ``MODE``/``LIVE_ACK``. A switch only sets ``Settings.mode_override`` in memory;
  nothing is persisted and a restart returns to the boot mode (a live override must never survive a redeploy).
* A switch to live grants the runtime LIVE_ACK inside that same call only, and expires after
  ``MODE_OVERRIDE_TTL_HOURS`` (default 12, 0 = never) back to the boot mode.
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
"""

from __future__ import annotations

import collections
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable

from stack_kit import ToolError
from stack_kit.confirm import ConfirmStore
from stack_kit.errors import ErrorCode

log = logging.getLogger("mt5_trader.mode")

TARGETS = ("dry", "demo", "live")
LIVE_PHRASE = "LIVE I-ACCEPT-THE-RISK"
LIVE_COOLDOWN_S = 600          # no switch to live within 10 minutes of the previous one
LIVE_MAX_PER_HOUR = 3          # at most 3 switches to live per rolling hour (per process)
PHRASE_TIMEOUT_S = 60          # Telegram: the phrase must be typed within 60 s after the confirm button
CHANNELS = ("panel", "telegram")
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

    # ------------------------------------------------------------------ state
    @property
    def clock(self) -> Callable[[], float]:
        return self.settings.clock

    def epoch_key(self) -> tuple[int, str]:
        """Changes whenever the effective mode changes (explicit switch, or TTL expiry even before ``tick``)."""
        return self.epoch, self.settings.effective_mode

    def tick(self) -> None:
        """Clear an expired override (it already stopped counting in ``Settings.effective_mode``) and log it."""
        s = self.settings
        if s.mode_override is not None and s.active_override() is None:
            old = s.mode_override
            s.mode_override = None
            s.mode_override_expires_at = None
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
                "ttl_hours": s.mode_override_ttl_h}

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

    def stop_units(self, reason: str) -> list[str]:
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
                    a.set_state(name, "stopped", reason=f"mod değişti, yeniden başlatın / mode changed: {reason}"[:200],
                                detaching=int(time.time()))
                else:
                    a.set_state(name, "stopped", reason=f"mod değişti, yeniden başlatın / mode changed: {reason}"[:200])
            except Exception:
                log.exception("could not stop unit %s on mode change", name)
        if names:
            log.warning("mode change stopped units (positions NOT closed, no kill-switch): %s", ", ".join(names))
        return names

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
        lines.append("Yalnız bellekte; servis yeniden başlarsa açılış moduna döner / runtime only, a restart "
                     "returns to the boot mode")
        lines.append("Bekleyen onaylar geçersiz olur / pending confirmations become invalid")
        return {"from": s.effective_mode, "to": target, "boot_value": s.boot_effective_mode,
                "account": {"login_masked": _mask_login(a.get("login")), "server": a.get("server") or None,
                            "kind": kind},
                "ea_online": t.ea_online(), "open_positions": len(t.positions), "pending_orders": len(t.orders),
                "units_to_stop": units, "pending_orders_warning": PENDING_ORDERS_WARNING if pending_warn else None,
                "real_account_warning": REAL_ACCOUNT_WARNING if warn else None,
                "expires_at": _iso(expires), "phrase_required": target == "live",
                "phrase": LIVE_PHRASE if target == "live" else None, "text": "\n".join(lines)}

    # ------------------------------------------------------------------ apply
    def apply(self, target: str, *, actor: str, channel: str, protected: bool = True,
              expect_epoch: tuple | None = None) -> dict:
        """Switch the effective mode (in memory). Preconditions are checked again here; raises ``ToolError``."""
        ref = self.check(target, channel=channel, protected=protected)
        if ref:
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: %s", actor[:80], channel, target, ref[0])
            raise ToolError(ref[1], code=ref[0])
        if expect_epoch is not None and tuple(expect_epoch) != self.epoch_key():
            log.warning("MODE SWITCH refused actor=%s channel=%s -> %s: mode_changed", actor[:80], channel, target)
            raise ToolError("mod önizlemeden sonra değişti; yeniden deneyin / mode changed since the preview",
                            code="mode_changed")
        s = self.settings
        old = s.effective_mode
        expires = self._expiry_for(target)
        if target == s.boot_effective_mode:
            s.mode_override, s.mode_override_expires_at = None, None
        else:
            s.mode_override, s.mode_override_expires_at = target, expires
        if target == "live":
            self._live_switches.append(self.clock())
        self.epoch += 1
        log.warning("MODE SWITCH actor=%s channel=%s %s -> %s expires=%s (boot=%s, runtime only)", actor[:80],
                    channel, old, target, _iso(expires) or "never", s.boot_effective_mode)
        self._journal({"actor": actor[:80], "channel": channel, "from": old, "to": target,
                       "expires_at": _iso(expires)})
        stopped = self.stop_units(f"{old} → {target}")
        self._notify()
        return {**self.info(), "stopped_units": stopped}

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
    return modes


__all__ = ["ModeControl", "ModeBoundConfirmStore", "install", "LIVE_PHRASE", "LIVE_COOLDOWN_S",
           "LIVE_MAX_PER_HOUR", "PHRASE_TIMEOUT_S", "TARGETS", "normalize_phrase"]
