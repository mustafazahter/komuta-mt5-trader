"""Crash / restart recovery (owner's decision; reference design: tradegram ``engine/manager.py``).

Everything here is READ-ONLY towards the market: it never opens, closes or restarts anything. The only automatic
close in the system stays the kill-switch of RUNNING units (``algo.py``).

* Restart report: once per boot, at the first EA sync, ONE consolidated alert (and ``restart_report`` in
  ``/ui/api/overview`` + ``/ui/api/connection``): the restored mode, every unit with open positions (running AND
  stopped, profit and loss alike, limit status, high-priority marker when over a limit), positions closed while the
  core was down (broker SL/TP/stop-out ... with the realized result per unit and in total) and the commands that were
  in flight and expired or ended without an ack. Those are NEVER executed late. "No downtime activity" otherwise.
* Reconcile (every sync, cheap, idempotent): an ``unknown`` command (sent, no ack) is matched against the EA's
  position/order list (OPEN by the ``kb:<cmd_id>`` comment, CLOSE/CANCEL by ticket, CLOSE_ALL by magic) and resolved
  or reported once; a close command that expired before reaching the EA reports that the position is still OPEN
  (it stays counted open: positions always come from the EA). Nothing is re-sent.
* Stopped units over a limit: ``breach()``-style limits are evaluated read-only for units the guard does not watch;
  first detection -> high-priority alert, then a reminder at most every ``LIMIT_BREACH_REMINDER_MIN`` minutes
  (0 = none) while it persists. Their positions are never closed automatically.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

log = logging.getLogger("mt5_trader.recovery")

RECONCILE_WINDOW_S = 24 * 3600
CLOSE_TYPES = ("CLOSE", "CLOSE_PARTIAL", "CLOSE_ALL")
# money-relevant types the reconcile looks at (ATTACH/DETACH charts: algo.py; GET_BARS/LIST_CHARTS: read-only)
UNKNOWN_TYPES = ("OPEN", *CLOSE_TYPES, "MODIFY", "BREAKEVEN", "CANCEL_PENDING")
PAGE = 200
MAX_LINES = 15
HIGH = "‼️ YÜKSEK ÖNCELİK / HIGH PRIORITY"


def _money(x: float) -> str:
    return f"{x:+.2f}"


def _result(x: float) -> str:
    return "kâr / profit" if x > 0 else "zarar / loss" if x < 0 else "başa baş / flat"


def _num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


class Recovery:
    def __init__(self, trader, algo, notify: Callable[[str], Any], mode_info: Callable[[], dict] | None = None):
        self.trader = trader
        self.mode_info = mode_info  # read-only view of the mode state (same field names as /ui/api mode)
        self.algo = algo
        self.settings = trader.settings
        self.notify = notify
        self.boot_at = time.time()
        # commands in flight across the restart (queued / sent before this process started)
        self.boot_open = {c["cmd_id"]: c for c in trader.store.open_commands()}
        self.restart_stopped = list(getattr(algo, "restart_stopped", []) or [])
        self.report: dict | None = None
        self._first = True
        self._closed: list[dict] = []
        self._breach: dict[str, dict] = {}
        self.mono = time.monotonic   # reminder cadence: immune to wall-clock jumps (tests inject a fake)
        trader.closed_hooks.append(self._on_closed)
        trader.sync_hooks.append(self.on_sync)

    # ------------------------------------------------------------------ helpers
    def _units(self) -> list[str]:
        return [*self.algo.bots, *self.algo.strategies]

    def _unit_of_magic(self, magic: int) -> str | None:
        for name in self._units():
            if int(self.algo.unit(name)[1].magic) == int(magic):
                return name
        return None

    @staticmethod
    def _unit_of_source(source: str) -> str:
        for prefix in ("strategy:", "bot:", "kill-switch:"):
            if source.startswith(prefix):
                return source[len(prefix):]
        return source or "?"

    def _on_closed(self, ev: dict) -> None:
        if not self._first:
            return
        magic = self.algo.owner_magic(ev)
        self._closed.append({
            "ticket": ev.get("ticket"), "symbol": ev.get("symbol"), "volume": _num(ev.get("volume")),
            "price": _num(ev.get("price")), "reason": str(ev.get("reason") or "unknown")[:20],
            "result": round(_num(ev.get("profit")) + _num(ev.get("swap")) + _num(ev.get("commission")), 2),
            "unit": self._unit_of_magic(magic) if magic else None,
        })

    # ------------------------------------------------------------------ sync hook
    def on_sync(self, trader) -> None:
        reconciled = self.reconcile()
        if self._first:
            self._first = False
            self.report = self.build_report(reconciled)
            self.notify(self.report["text"])
            log.warning("restart report: %s", self.report["text"].replace("\n", " | ")[:600])
            for u in self.report["units"]:
                if u["stopped_over_limit"]:  # the report is the first alert for these
                    self._breach[u["name"]] = {"reason": u["breach"], "last": self.mono(), "since": time.time()}
        else:
            for text in reconciled:
                self.notify(text)
        self.check_stopped_limits()

    # ------------------------------------------------------------------ reconcile
    def reconcile(self) -> list[str]:
        """Resolve or report (once) every ``unknown`` command, and every close that expired before delivery."""
        store = self.trader.store
        since = time.time() - RECONCILE_WINDOW_S
        out: list[str] = []
        for cmd in self._pages(since, ("unknown",), UNKNOWN_TYPES):
            resolved, text = self._match(cmd)
            if text is None:
                store.seen(f"reconcile:{cmd['cmd_id']}")
                continue
            if resolved:
                if store.resolve_unknown(cmd["cmd_id"], "done", f"uzlaştırıldı / reconciled · {text}"[:500]):
                    store.log_event("reconcile", {"cmd_id": cmd["cmd_id"], "type": cmd["type"], "resolved": True,
                                                  "message": text})
                    out.append(f"🔎 {text}")
                store.seen(f"reconcile:{cmd['cmd_id']}")
            elif not store.seen(f"reconcile:{cmd['cmd_id']}"):
                store.log_event("reconcile", {"cmd_id": cmd["cmd_id"], "type": cmd["type"], "resolved": False,
                                              "message": text})
                out.append(f"⚠️ {text}")
        for cmd in self._pages(since, ("expired",), CLOSE_TYPES):
            if str(cmd.get("source") or "").startswith("kill-switch"):
                store.seen(f"reconcile:{cmd['cmd_id']}")
                continue  # the kill-switch retries its own CLOSE_ALL (algo._retry_kill_closes)
            left = self._close_targets(cmd)
            if not store.seen(f"reconcile:{cmd['cmd_id']}") and left:
                text = (f"{cmd['type']} #{cmd['cmd_id']} ({cmd.get('source') or '?'}): EA'ya ulaşmadı, süresi doldu; "
                        f"{len(left)} pozisyon hâlâ AÇIK ve açık sayılıyor, komut geç GÖNDERİLMEZ, panelden veya "
                        f"Telegram'dan yeniden kapatın / the close never reached the EA, expired; {len(left)} position(s) "
                        "still OPEN and counted open, never sent late: close again (panel or Telegram)")
                store.log_event("reconcile", {"cmd_id": cmd["cmd_id"], "type": cmd["type"], "resolved": False,
                                              "message": text})
                out.append(f"⚠️ {text}")
        return out

    def _pages(self, since: float, statuses: tuple[str, ...], types: tuple[str, ...]):
        """Every not-yet-reconciled command of these statuses/types, page by page until exhausted. Each one is marked
        seen when handled, so the steady state costs one indexed empty query per status."""
        after = 0
        while True:
            page = self.trader.store.unreconciled(since, statuses, types, after=after, limit=PAGE)
            if not page:
                return
            yield from page
            after = page[-1]["cmd_id"]

    def _close_targets(self, cmd: dict) -> list[dict]:
        p, t = cmd.get("payload") or {}, self.trader
        if cmd["type"] in ("CLOSE", "CLOSE_PARTIAL"):
            pos = t.find_position(int(p.get("ticket") or 0))
            return [pos] if pos else []
        magic = int(p.get("magic") or self.settings.magic)
        sym = p.get("symbol") or ""
        return [x for x in t.positions if int(x.get("magic") or 0) == magic and (not sym or t.same_symbol(x.get("symbol"), sym))]

    def _match(self, cmd: dict) -> tuple[bool, str | None]:
        """(resolved, text) for one ``unknown`` command; text None = nothing to say (read-only commands)."""
        t, p, cid, ctype = self.trader, cmd.get("payload") or {}, cmd["cmd_id"], cmd["type"]
        src = cmd.get("source") or "?"
        head = f"{ctype} #{cid} ({src}): sonucu bilinmiyordu"
        unk = "outcome was unknown"
        if ctype == "OPEN":
            comment = f"kb:{cid % 1000000000}"
            hit = next((x for x in [*t.positions, *t.orders] if str(x.get("comment") or "") == comment), None)
            if hit is not None:
                t.store.attach_result(cid, {"ticket": hit.get("ticket"), "symbol": hit.get("symbol"), "reconciled": True})
                tk = hit.get("ticket")
                return True, f"{head}, EA'da #{tk} olarak bulundu ve izleniyor / {unk}, found at the broker as #{tk}, tracked"
            return False, (f"{head}, EA'nın açık listesinde yok; açılmamış ya da açılıp kapanmış olabilir, MT5 geçmişine "
                           f"bakın; komut geç GÖNDERİLMEZ / {unk}, not in the broker's open list; it may never have opened "
                           "or already closed, check the MT5 history; never sent late")
        if ctype in CLOSE_TYPES:
            left = self._close_targets(cmd)
            if not left:
                return True, f"{head}, hedef pozisyon artık açık değil / {unk}, the target is no longer open"
            if ctype == "CLOSE_PARTIAL":
                return False, (f"{head}, #{p.get('ticket')} hâlâ açık; hacmi kontrol edin, geç GÖNDERİLMEZ / {unk}, "
                               f"#{p.get('ticket')} still open; check its volume, never sent late")
            return False, (f"{head}; {len(left)} pozisyon hâlâ AÇIK ve açık sayılıyor, kapatma yeniden GÖNDERİLMEZ, "
                           f"panelden veya Telegram'dan yeniden kapatın / {unk}; {len(left)} position(s) still OPEN and "
                           "counted open, the close is not resent: close again (panel or Telegram)")
        if ctype == "CANCEL_PENDING":
            if t.find_order(int(p.get("ticket") or 0)) is None:
                return True, f"{head}, bekleyen emir artık yok / {unk}, the pending order is gone"
            return False, (f"{head}, bekleyen emir #{p.get('ticket')} hâlâ duruyor / {unk}, pending order "
                           f"#{p.get('ticket')} is still there")
        if ctype in ("MODIFY", "BREAKEVEN"):
            return False, f"{head}; SL ve TP'yi kontrol edin, geç GÖNDERİLMEZ / {unk}; check SL and TP, never sent late"
        return False, None  # ATTACH_EA / DETACH_EA (charts reconciled by algo.py), GET_BARS, LIST_CHARTS

    # ------------------------------------------------------------------ restart report
    def build_report(self, reconciled: list[str]) -> dict:
        t, algo = self.trader, self.algo
        if self.mode_info is not None:
            info = self.mode_info()
            mode = {k: info[k] for k in ("value", "boot_value", "restored", "restore_pending")}
        else:
            mode = {"value": self.settings.effective_mode, "boot_value": self.settings.boot_effective_mode,
                    "restored": False, "restore_pending": False}
        units = []
        unit_magics = set()
        for name in self._units():
            kind, u = algo.unit(name)
            unit_magics.add(int(u.magic))
            snap = algo.unit_snapshot(name)
            if snap["positions"] <= 0:
                continue
            st = algo.state.get(name, {})
            state = st.get("state", "stopped")
            units.append({
                "name": name, "kind": kind, "state": state, "positions": snap["positions"],
                "floating": snap["floating"], "result": "profit" if snap["floating"] > 0 else
                "loss" if snap["floating"] < 0 else "flat", "loss_today": snap["loss_today"],
                "loss_limit": snap["loss_limit"], "breach": snap["breach"], "high_priority": bool(snap["breach"]),
                "stopped_over_limit": snap["stopped_over_limit"],
                "kill_cleanup_pending": state == "killed" and bool(st.get("close_attempts")),
            })
        other = [p for p in t.positions if int(p.get("magic") or 0) not in unit_magics]
        per_unit: dict[str, float] = {}
        for c in self._closed:
            key = c["unit"] or "manual"
            per_unit[key] = round(per_unit.get(key, 0.0) + c["result"], 2)
        now = time.time()
        commands = []
        for cid, old in self.boot_open.items():
            cur = t.store.get_command(cid) or {}
            if cur.get("status") in ("expired", "unknown"):
                commands.append({"cmd_id": cid, "type": old["type"], "source": old.get("source") or "",
                                 "unit": self._unit_of_source(str(old.get("source") or "")),
                                 "status": cur["status"], "age_s": int(now - float(old.get("created_at") or now)),
                                 "executed_late": False})
        report = {
            "boot_at": self.boot_at, "at": now, "mode": mode, "units": units,
            "other_positions": {"positions": len(other),
                                "floating": round(sum(_num(p.get("profit")) for p in other), 2)},
            "closed_while_down": {"items": list(self._closed), "per_unit": per_unit,
                                  "total": round(sum(c["result"] for c in self._closed), 2)},
            "commands_not_executed": commands, "reconciled": list(reconciled),
            "units_stopped_by_restart": list(self.restart_stopped),
        }
        report["quiet"] = not (self._closed or commands or reconciled)
        report["high_priority"] = any(u["high_priority"] for u in units)
        report["text"] = self.format_report(report)
        self._closed = []
        return report

    def format_report(self, r: dict) -> str:
        """Telegram text; every line is "Türkçe / English" pairs that the panel's generic preview split (actions.js
        ``previewText`` + ``MT5_PREVIEW_RULES``) turns into English."""
        m = r["mode"]
        lines = [("‼️ " if r["high_priority"] else "") + "🔄 Sistem yeniden başladı / system is back (ilk EA senkronu / "
                 "first EA sync)",
                 f"Mod / mode: {m['value']}" + (" (geri yüklendi / restored)" if m.get("restored") else "")
                 + (" (canlı geri yükleme bekliyor / live restore pending)" if m.get("restore_pending") else "")]
        if r["units"]:
            lines.append("Açık pozisyonlu birimler / units with open positions:")
            for u in r["units"][:MAX_LINES]:
                state = {"running": "çalışıyor / running", "starting": "başlıyor / starting",
                         "killed": "kill-switch", "failed": "başarısız / failed"}.get(u["state"], "durdu / stopped")
                limit = (f"SINIR AŞILDI / OVER LIMIT: {u['breach']}" if u["breach"] else "sınırlar içinde / within limits")
                extra = ""
                if u["stopped_over_limit"]:
                    extra = (" — otomatik kapatılmaz, panelden veya Telegram'dan kapatın ya da yeniden başlatın / not "
                             "closed automatically, close them (panel or Telegram) or restart the unit")
                elif u["kill_cleanup_pending"]:
                    extra = " — kill-switch kapatması sürüyor / kill-switch close in progress"
                lines.append(f"• {HIGH + ' · ' if u['high_priority'] else ''}{u['name']} ({state}) · poz. / pos. "
                             f"{u['positions']} · kâr-zarar / P/L {_money(u['floating'])} ({_result(u['floating'])}) · "
                             f"{limit}{extra}")
        o = r["other_positions"]
        if o["positions"]:
            lines.append(f"Elle veya köprü pozisyonları / manual or bridge positions: {o['positions']} · kâr-zarar / P/L "
                         f"{_money(o['floating'])} ({_result(o['floating'])})")
        if r["units_stopped_by_restart"]:
            lines.append("Mod farkı nedeniyle durdurulan birimler / units stopped by the restart rule: "
                         + ", ".join(r["units_stopped_by_restart"]))
        if r["quiet"]:
            lines.append("Kapalıyken etkinlik yok / no downtime activity")
            return "\n".join(lines)
        cw = r["closed_while_down"]
        if cw["items"]:
            lines.append("Kapalıyken kapanan pozisyonlar / positions closed while down:")
            for c in cw["items"][:MAX_LINES]:
                lines.append(f"• #{c['ticket']} {c['symbol']} {c['volume']:g} lot · sebep / reason {c['reason']} · "
                             f"sonuç / result {_money(c['result'])} ({_result(c['result'])})"
                             f"{' — ' + c['unit'] if c['unit'] else ''}")
            if len(cw["items"]) > MAX_LINES:
                lines.append(f"… +{len(cw['items']) - MAX_LINES}")
            per = "; ".join(f"{k} {_money(v)}" for k, v in cw["per_unit"].items())
            lines.append(f"Gerçekleşen / realized: {per} · toplam / total {_money(cw['total'])} ({_result(cw['total'])})")
        if r["commands_not_executed"]:
            lines.append("Süresi dolan veya sonucu bilinmeyen komutlar, geç GÖNDERİLMEDİ / expired or unknown commands, "
                         "NOT executed late:")
            for c in r["commands_not_executed"][:MAX_LINES]:
                what = ("süresi doldu / expired" if c["status"] == "expired"
                        else "onay yok, sonuç bilinmiyor / no ack, outcome unknown")
                lines.append(f"• {c['type']} #{c['cmd_id']} ({c['unit']}) · yaş / age {c['age_s']} s · {what}")
        for text in r["reconciled"][:MAX_LINES]:
            lines.append(text)
        return "\n".join(lines)

    # ------------------------------------------------------------------ stopped units over a limit
    def check_stopped_limits(self) -> None:
        now = self.mono()
        remind = float(self.settings.limit_breach_reminder_min) * 60
        active = set()
        for name in self._units():
            snap = self.algo.unit_snapshot(name)
            if not snap["stopped_over_limit"]:
                continue
            active.add(name)
            rec = self._breach.get(name)
            if rec is None:
                self._breach[name] = {"reason": snap["breach"], "last": now, "since": time.time()}  # since: display
                self._alert_breach(name, snap, reminder=False)
            elif remind > 0 and now - rec["last"] >= remind:
                rec["last"] = now
                self._alert_breach(name, snap, reminder=True)
        for name in [n for n in self._breach if n not in active]:
            del self._breach[name]

    def _alert_breach(self, name: str, snap: dict, *, reminder: bool) -> None:
        loss = f" · zarar / loss {snap['loss_today']:g} · sınır / limit {snap['loss_limit']:g}" \
            if snap.get("loss_limit") is not None else ""
        text = (f"{HIGH}{' (hatırlatma / reminder)' if reminder else ''} · {name}: durdurulmuş ama pozisyonları sınırı "
                "aşıyor, otomatik kapatılmaz; pozisyonları panelden veya Telegram'dan kapatın ya da birimi yeniden "
                f"başlatın / unit {name} is stopped but its positions exceed a limit, nothing is closed automatically; "
                f"close them (panel or Telegram) or restart the unit · neden / reason: {snap['breach']}{loss}")
        self.trader.store.log_event("unit.stopped_over_limit", {"unit": name, "reason": snap["breach"],
                                                                "reminder": reminder})
        log.warning("stopped unit %s over limit: %s", name, snap["breach"])
        self.notify(text)
