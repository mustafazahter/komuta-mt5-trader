"""The trading core: EA state, command queue, EA sync protocol, mode guards and order planning.

The EA talks to :meth:`Trader.handle_sync` (``POST /ea/sync`` on the loopback-only EA
listener). Tools and Telegram commands talk to the planning/submit methods. Nothing here
opens a network connection: the EA always calls in.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import time
from typing import Any

from stack_kit import Stack, ToolError

from . import risk
from .config import Settings

# a short broker suffix after the plain symbol name: XAUUSDm, XAUUSD.r, XAUUSD#, XAUUSD-Z
BROKER_SUFFIX_RE = re.compile(r"[A-Za-z0-9._#+-]{1,5}")
from .db import Store
from .sizing import SymbolSpec, check_stops, choose_order_type, normalize_lot, risk_lot

log = logging.getLogger("mt5_trader")

PROTOCOL = 1
EVENTS = ("order.opened", "order.closed", "order.error", "pending.filled")
TRADE_COMMANDS = ("OPEN", "CLOSE", "CLOSE_PARTIAL", "CLOSE_ALL", "MODIFY", "CANCEL_PENDING", "BREAKEVEN", "ATTACH_EA")
# Read-only or risk-reducing EA commands: sent in every mode (dry too) and never blocked by the demo check.
CONTROL_COMMANDS = ("GET_BARS", "LIST_CHARTS", "DETACH_EA")
RESULT_EVENTS = ("ea_attached", "ea_detached", "bars", "charts")
WATCH_TTL_S = 600

# Sanity bounds for numbers the EA reports. The EA is trusted (loopback + EA_TOKEN), but a bug or a forged sync
# must not poison today's P/L, the daily loss limit or the event journal with 1e308 / NaN / inf.
MONEY_MAX = 1e12          # balance, equity, margin, profit, swap, commission (absolute)
PRICE_MAX = 1e9           # bid, ask, prices, sl, tp (0 allowed = "none")
VOLUME_MAX = 1e6          # lots
NUM_FIELDS = {
    **{k: ("money", -MONEY_MAX, MONEY_MAX) for k in ("balance", "equity", "margin", "margin_free", "profit", "swap",
                                                    "commission", "credit", "pnl")},
    **{k: ("price", 0.0, PRICE_MAX) for k in ("bid", "ask", "price", "price_open", "price_current", "sl", "tp")},
    **{k: ("volume", 0.0, VOLUME_MAX) for k in ("volume",)},
}


def check_number(key: str, value: Any) -> tuple[bool, Any]:
    """``(ok, value)`` for one reported field: unknown keys and non-numbers pass through unchanged; a known numeric
    field must be a finite number inside its bounds."""
    rule = NUM_FIELDS.get(key)
    if rule is None or value is None or isinstance(value, str) and not value.strip():
        return True, value
    if isinstance(value, bool):
        return False, None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return False, None
    _, lo, hi = rule
    if not math.isfinite(num) or num < lo or num > hi:
        return False, None
    return True, value
SNAPSHOT_SAVE_S = 30


class Trader:
    def __init__(self, settings: Settings, store: Store | None = None, stack: Stack | None = None):
        self.settings = settings
        self.store = store or Store(settings.db_path)
        self.stack = stack
        self.account: dict = {}
        self.positions: list[dict] = []
        self.orders: list[dict] = []
        self.quotes: dict[str, dict] = {}
        self.ea_version: str = ""
        self.last_sync: float = 0.0
        self.sync_count = 0
        self._watch: dict[str, float] = {}
        self.charts: list[dict] = []
        # extension points (the algo layer plugs in here)
        self.sync_hooks: list = []          # called after every EA sync: hook(trader)
        self.closed_hooks: list = []        # called for every new closed deal: hook(event)
        self.event_hooks: list = []         # called for bot chart events (ea_verified / ea_attach_failed): hook(event)
        self.extra_magics = lambda: []      # extra magic numbers the EA must report and may manage
        self.alert_hooks: list = []         # operator alerts (e.g. EA dropped events): hook(text)
        self._snapshot_saved = 0.0
        saved = self.store.get_setting("snapshot")
        if isinstance(saved, dict):
            self.account = saved.get("account") or {}
            self.positions = saved.get("positions") or []
            self.orders = saved.get("orders") or []
            self.ea_version = saved.get("ea_version") or ""

    # ================================================================== state
    def ea_online(self) -> bool:
        return self.last_sync > 0 and (time.time() - self.last_sync) < self.settings.ea_offline_s

    def last_sync_age(self) -> float | None:
        return None if self.last_sync <= 0 else round(time.time() - self.last_sync, 1)

    def status(self) -> dict:
        s = self.settings
        return {
            "mode": s.mode,
            "effective_mode": s.effective_mode,
            "live_acknowledged": s.live_acknowledged,
            "ea_online": self.ea_online(),
            "last_sync_age_s": self.last_sync_age(),
            "ea_version": self.ea_version,
            "account_trade_mode": self.account.get("trade_mode"),
            "account_server": self.account.get("server"),
            "open_positions": len(self.positions),
            "pending_orders": len(self.orders),
            "queued_commands": len(self.store.open_commands()),
            "confirm_trades": s.confirm_trades,
            "default_symbol": s.default_symbol,
            "default_lot": s.default_lot,
            "max_lot": s.max_lot,
            "max_risk_percent": s.max_risk_percent,
            "risk_rules": risk.rules(),
        }

    def _emit(self, event: str, data: dict) -> None:
        self.store.log_event(event, data)
        if self.stack is not None:
            try:
                self.stack.emit(event, data)
            except Exception:  # never break the EA sync because of a webhook problem
                log.exception("emit %s failed", event)

    # ================================================================== symbols / prices
    def known_symbols(self) -> list[str]:
        """Symbols with their exact broker spelling: EA quotes, positions, orders, default, alias targets."""
        syms = [*self.quotes, *(p.get("symbol") for p in self.positions), *(o.get("symbol") for o in self.orders),
                self.settings.default_symbol, *self.settings.symbol_aliases.values()]
        return [s for s in dict.fromkeys(syms) if s]

    def reported_symbols(self) -> list[str]:
        """Symbols the EA itself reported (exact broker spelling): quotes, positions, orders."""
        syms = [*self.quotes, *(p.get("symbol") for p in self.positions), *(o.get("symbol") for o in self.orders)]
        return [s for s in dict.fromkeys(syms) if s]

    def broker_spelling(self, sym: str) -> str:
        """``sym`` as this account spells it. A reported symbol matched exactly or case-insensitively wins; else, when
        the account gives the instrument a short broker suffix (Exness ``XAUUSDm`` for ``XAUUSD``) and exactly ONE
        reported symbol is ``sym`` + such a suffix, that one (the EA always reports its chart symbol, which the start
        script already resolved to the account's real name); else ``sym`` unchanged. The preview shows the result
        before anything is confirmed."""
        reported = self.reported_symbols()
        if sym in reported:
            return sym
        folded = [k for k in reported if k.lower() == sym.lower()]
        if folded:
            return folded[0]
        up = sym.upper()
        suffixed = [k for k in reported
                    if len(k) > len(sym) and k.upper().startswith(up) and BROKER_SUFFIX_RE.fullmatch(k[len(sym):])]
        return suffixed[0] if len(suffixed) == 1 else sym

    def resolve_symbol(self, symbol: str | None) -> str:
        """Alias or known symbol, matched case-insensitively; otherwise the text as typed (never upper-cased:
        broker suffixes such as ``XAUUSDm`` are case-sensitive). The default, an alias target and a typed name are
        mapped to the account's spelling (``broker_spelling``: ``XAUUSD`` -> ``XAUUSDm`` on an Exness Standard
        account). Unknown names fail later with a clear "no price" error."""
        sym = (symbol or "").strip()
        if not sym:
            return self.broker_spelling(self.settings.default_symbol)
        alias = self.settings.symbol_aliases.get(sym.upper())
        if alias:
            return self.broker_spelling(alias)
        if not all(c.isalnum() or c in "._#-" for c in sym) or len(sym) > 32:
            raise ToolError(f"geçersiz sembol / invalid symbol: {sym[:32]!r}", code="invalid_symbol")
        spelled = self.broker_spelling(sym)
        if spelled != sym:
            return spelled
        exact = [k for k in self.known_symbols() if k == sym]
        if exact:
            return exact[0]
        folded = [k for k in self.known_symbols() if k.lower() == sym.lower()]
        return folded[0] if folded else sym

    @staticmethod
    def same_symbol(a: str | None, b: str | None) -> bool:
        return bool(a) and bool(b) and str(a).lower() == str(b).lower()

    def watch(self, symbol: str) -> None:
        self._watch[symbol] = time.time()

    def watch_list(self) -> list[str]:
        now = time.time()
        for sym, ts in list(self._watch.items()):
            if now - ts > WATCH_TTL_S:
                del self._watch[sym]
        syms = {self.settings.default_symbol, *self.settings.symbol_aliases.values(), *self._watch}
        syms.update(p.get("symbol") for p in self.positions if p.get("symbol"))
        syms.update(o.get("symbol") for o in self.orders if o.get("symbol"))
        return sorted(s for s in syms if s)[:30]

    def quote(self, symbol: str) -> dict | None:
        q = self.quotes.get(symbol)
        if not q:  # the EA reports the broker's exact spelling (XAUUSDm) for a watched "xauusdm"
            q = next((v for k, v in self.quotes.items() if k.lower() == symbol.lower()), None)
        if not q:
            return None
        if time.time() - q.get("_received", 0) > self.settings.quote_fresh_s:
            return None
        return q

    async def get_quote(self, symbol: str, *, wait: bool = True) -> dict | None:
        """Fresh quote, asking the EA for it (watch list) and waiting up to PRICE_WAIT_S."""
        self.watch(symbol)
        q = self.quote(symbol)
        if not q and wait and self.ea_online():
            deadline = time.monotonic() + self.settings.price_wait_s
            while time.monotonic() < deadline:
                await asyncio.sleep(0.2)
                q = self.quote(symbol)
                if q:
                    break
        if q and q.get("symbol") and q["symbol"] != symbol:
            # keep watching the broker's spelling, not the typed one
            self._watch.pop(symbol, None)
            self.watch(q["symbol"])
        return q

    async def spec(self, symbol: str) -> SymbolSpec | None:
        q = await self.get_quote(symbol)
        return SymbolSpec.from_quote(q) if q else None

    # ================================================================== guards
    def guard_trading(self) -> None:
        """Raise unless a trade command may be queued in the current mode."""
        s = self.settings
        mode = s.effective_mode
        if mode == "locked":
            lock = getattr(s, "account_lock", None)
            if lock == "live_profile_missing":
                raise ToolError("MODE=live ama canlı hesap profili eksik; profil tamamlanana kadar işlem kapalı / live "
                                "profile missing: trading blocked until it is complete", code="live_profile_missing")
            if lock:
                raise ToolError("canlı mod başka bir MT5 hesabında: hesap seçilen canlı hesapla eşleşene kadar işlem kapalı "
                                "/ live is bound to another MT5 account; trading blocked until the account matches",
                                code="live_account_mismatch")
            if s.mode == "live":
                raise ToolError("MODE=live ama LIVE_ACK=I-ACCEPT-THE-RISK verilmemiş; işlem kapalı / "
                                "live mode requires LIVE_ACK", code="live_not_acknowledged")
            raise ToolError(f"geçersiz MODE {s.mode!r}; demo, dry veya live olmalı / invalid MODE", code="mode_invalid")
        if mode == "dry":
            return
        if not self.ea_online():
            raise ToolError("EA bağlı değil (MT5 açık mı, EA grafikte mi?) / EA is offline", code="ea_offline")
        if mode == "demo" and self.account.get("trade_mode") != "demo":
            raise ToolError("MODE=demo ama MT5 hesabı DEMO değil; işlem reddedildi / account is not a demo account",
                            code="not_demo_account")

    # ================================================================== planning
    async def plan_open(self, side: str, symbol: str | None = None, price: float | None = None,
                        volume: float | None = None, sl: float | None = None, tp: float | None = None,
                        risk_percent: float | None = None, order_type: str = "auto") -> dict:
        """Validate and size a new order. Returns ``{"payload", "plan", "text"}`` (nothing queued)."""
        if side not in ("buy", "sell"):
            raise ToolError("yön buy/sell olmalı / side must be buy or sell", code="invalid_args")
        if volume is not None and risk_percent is not None:
            raise ToolError("lot ve risk birlikte verilemez / give either volume or risk_percent", code="invalid_args")
        if order_type not in ("auto", "market", "limit", "stop"):
            raise ToolError("order_type auto/market/limit/stop olmalı", code="invalid_args")
        sl = sl or None
        tp = tp or None
        sym = self.resolve_symbol(symbol)
        spec = await self.spec(sym)
        if spec is None and self.settings.effective_mode != "dry":
            raise ToolError(f"{sym} için fiyat yok: sembol adı doğru mu (ör. Exness'te XAUUSDm), EA bağlı mı? / "
                            f"no live price for {sym}", code="no_price")
        if spec is not None:
            sym = spec.symbol  # canonical broker spelling from the EA
        if order_type == "market":
            if price is not None:
                raise ToolError("piyasa emrinde fiyat verilmez / market order takes no price", code="invalid_args")
            otype = "market"
        elif order_type == "auto":
            otype = choose_order_type(side, price, spec or SymbolSpec(sym))
        else:
            if price is None:
                raise ToolError(f"{order_type} emri fiyat ister / {order_type} order needs a price", code="invalid_args")
            otype = order_type
            if spec and spec.bid > 0:
                expected = choose_order_type(side, price, spec)
                if expected != otype:
                    raise ToolError(f"fiyat {price:g} şu an bir {side} {otype} için geçersiz (piyasa değişti?) / "
                                    f"price is on the wrong side for a {otype}", code="invalid_price")
        if otype == "market":
            entry = (spec.ask if side == "buy" else spec.bid) if spec and spec.bid > 0 else None
        else:
            entry = price
        if entry is not None:
            check_stops(side, entry, sl, tp)
        base_spec = spec or SymbolSpec(sym)
        if risk_percent is not None:
            if not sl:
                raise ToolError("risk ile lot hesabı için SL gerekir / risk sizing needs a stop loss", code="invalid_args")
            if entry is None or spec is None:
                raise ToolError(f"{sym} için güncel fiyat yok; risk hesaplanamadı / no live price", code="no_price")
            lot = risk_lot(float(self.account.get("balance") or 0), risk_percent, entry, sl, spec)
        else:
            lot = normalize_lot(volume if volume is not None else self.settings.default_lot, base_spec)
        plan = risk.OrderPlan(side=side, symbol=sym, order=otype, volume=lot, entry=entry or 0.0, sl=sl, tp=tp,
                              risk_percent=risk_percent, spec=spec)
        risk.check(plan, risk.RiskContext(self.settings, self.account, self.positions, self.orders))
        point = base_spec.point if base_spec.point > 0 else 0.01
        payload = {
            "symbol": sym,
            "direction": side,
            "order": otype,
            "volume": lot,
            "price": float(price) if otype != "market" else 0.0,
            "sl": float(sl or 0.0),
            "tp": float(tp or 0.0),
            "max_deviation": round(self.settings.max_deviation_points * point, 10) if otype == "market" else 0.0,
        }
        return {"payload": payload, "plan": plan, "text": self.describe_open(payload, entry, risk_percent)}

    def describe_open(self, p: dict, entry: float | None, risk_percent: float | None) -> str:
        side = "AL / BUY" if p["direction"] == "buy" else "SAT / SELL"
        kind = {"market": "piyasa / market", "limit": "limit (bekleyen)", "stop": "stop (bekleyen)"}[p["order"]]
        lines = [f"{side} {p['symbol']} {p['volume']:g} lot — {kind}"]
        if p["order"] != "market":
            lines.append(f"Fiyat / price: {p['price']:g}")
        elif entry:
            lines.append(f"Yaklaşık giriş / approx. entry: {entry:g}")
        lines.append(f"SL: {p['sl']:g}" if p["sl"] else "SL: yok / none")
        lines.append(f"TP: {p['tp']:g}" if p["tp"] else "TP: yok / none")
        if risk_percent is not None:
            lines.append(f"Risk: %{risk_percent:g} bakiye / of balance")
        lines.append(f"Mod / mode: {self.settings.effective_mode}")
        if self.settings.effective_mode == "dry":
            lines.append("DRY: emir kaydedilir, MT5'e GÖNDERİLMEZ / recorded only, not sent")
        return "\n".join(lines)

    # ================================================================== lookups
    def find_position(self, ticket: int) -> dict | None:
        return next((p for p in self.positions if int(p.get("ticket", 0)) == int(ticket)), None)

    def find_order(self, ticket: int) -> dict | None:
        return next((o for o in self.orders if int(o.get("ticket", 0)) == int(ticket)), None)

    def require_position(self, ticket: int) -> dict | None:
        """In dry mode without EA data the ticket cannot be checked; elsewhere it must exist."""
        pos = self.find_position(ticket)
        if pos is None and self.settings.effective_mode != "dry":
            raise ToolError(f"#{ticket} açık pozisyon değil (bot'un pozisyonları: /pozisyonlar) / no such position",
                            code="not_found")
        return pos

    # ================================================================== submit
    async def submit(self, ctype: str, payload: dict, *, source: str = "") -> dict:
        """Queue one EA command (or record it in dry mode) and wait for the EA's answer."""
        if ctype not in TRADE_COMMANDS:
            raise ToolError(f"unknown command {ctype}", code="invalid_args")
        self.guard_trading()
        if self.settings.effective_mode == "dry":
            cmd = self.store.add_command(ctype, payload, ttl_s=self.settings.cmd_ttl_s, source=source, status="dry")
            self.store.log_event("dry", {"cmd_id": cmd["cmd_id"], "type": ctype, **payload})
            return {"status": "dry", "cmd_id": cmd["cmd_id"], "type": ctype, "would_send": payload,
                    "message": "DRY modu: kaydedildi, MT5'e gönderilmedi / dry mode: recorded, not sent"}
        cmd = self.store.add_command(ctype, payload, ttl_s=self.settings.cmd_ttl_s, source=source)
        done = await self.wait_result(cmd["cmd_id"], self.settings.result_wait_s)
        return self.result_of(done)

    async def submit_control(self, ctype: str, payload: dict, *, source: str = "", wait: bool = True,
                             timeout: float | None = None) -> dict:
        """Queue a read-only/risk-reducing EA command (GET_BARS, LIST_CHARTS, DETACH_EA). No mode guard."""
        if ctype not in CONTROL_COMMANDS:
            raise ToolError(f"not a control command: {ctype}", code="invalid_args")
        cmd = self.store.add_command(ctype, payload, ttl_s=self.settings.cmd_ttl_s, source=source)
        if not wait:
            return {"status": "queued", "cmd_id": cmd["cmd_id"], "type": ctype}
        done = await self.wait_result(cmd["cmd_id"], self.settings.result_wait_s if timeout is None else timeout)
        return self.result_of(done)

    def queue_now(self, ctype: str, payload: dict, *, source: str = "") -> dict:
        """Queue without waiting and without the interactive guard (kill-switch use only)."""
        return self.store.add_command(ctype, payload, ttl_s=self.settings.cmd_ttl_s, source=source)

    async def wait_result(self, cmd_id: int, timeout: float) -> dict:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            cmd = self.store.get_command(cmd_id) or {}
            if cmd.get("status") not in ("queued", "sent") or time.monotonic() >= deadline:
                return cmd
            await asyncio.sleep(0.1)

    def result_of(self, cmd: dict) -> dict:
        status = cmd.get("status")
        out = {"status": status, "cmd_id": cmd.get("cmd_id"), "type": cmd.get("type"),
               "message": cmd.get("message", ""), "result": cmd.get("result")}
        if status in ("failed", "expired", "unknown"):
            raise ToolError(f"EA: {cmd.get('message') or status} (cmd {cmd.get('cmd_id')})",
                            code={"failed": "ea_rejected", "expired": "expired", "unknown": "no_ack"}[status])
        if status in ("queued", "sent"):
            out["status"] = "pending"
            out["message"] = ("EA henüz yanıt vermedi; sonuç olay olarak gelecek / EA has not answered yet; "
                              "the result arrives as an event")
        return out

    # ================================================================== EA sync
    def handle_sync(self, body: dict) -> dict:
        """Process one ``POST /ea/sync`` body and build the response (see docs/EA-PROTOCOL.md)."""
        now = time.time()
        if not isinstance(body, dict):
            raise ValueError("body must be a JSON object")
        if int(body.get("protocol") or 0) != PROTOCOL:
            raise ValueError("unsupported protocol version")
        self.last_sync = now
        self.sync_count += 1
        try:
            dropped = int(body.get("events_dropped") or 0)
        except (TypeError, ValueError):
            dropped = 0
        if dropped > 0:
            dropped = min(dropped, 10**9)
            log.warning("EA event queue overflowed: %d event(s) were dropped before delivery", dropped)
            self.store.log_event("ea.events_dropped", {"count": dropped,
                                                       "message": "EA olay kuyruğu doldu; olaylar kayboldu / events lost"})
            for hook in list(self.alert_hooks):
                try:
                    hook(f"⚠️ EA olay kuyruğu doldu: {dropped} olay kayboldu. Pozisyonları ve kapanışları kontrol et.")
                except Exception:
                    log.exception("alert hook failed")
        self.ea_version = str(body.get("ea_version") or "")
        if isinstance(body.get("account"), dict):
            acc = self._sanitize(body["account"], "account")
            for key in ("balance", "equity"):  # an invalid balance keeps the last good one (daily loss base)
                if not check_number(key, body["account"].get(key))[0] and self.account.get(key) is not None:
                    acc[key] = self.account[key]
            self.account = acc
        else:
            self.account = {}   # no account reported = no account (never the old one / the DB snapshot)
        if isinstance(body.get("positions"), list):
            self.positions = [self._sanitize(p, "position") for p in body["positions"] if isinstance(p, dict)]
        if isinstance(body.get("orders"), list):
            self.orders = [self._sanitize(o, "order") for o in body["orders"] if isinstance(o, dict)]
        if isinstance(body.get("charts"), list):
            self.charts = [c for c in body["charts"] if isinstance(c, dict)]
        for q in body.get("quotes") or []:
            if isinstance(q, dict) and q.get("symbol"):
                q = self._sanitize(q, "quote")
                if q.get("bid") is None or q.get("ask") is None:
                    continue  # never trade on a quote with an invalid price
                q["_received"] = now
                self.quotes[str(q["symbol"])] = q
        for ev in body.get("events") or []:
            if isinstance(ev, dict):
                try:
                    self._handle_event(self._sanitize(ev, "event"))
                except Exception:
                    log.exception("EA event could not be processed: %s", str(ev)[:200])
        if now - self._snapshot_saved > SNAPSHOT_SAVE_S:
            self._snapshot_saved = now
            self.store.set_setting("snapshot", {"account": self.account, "positions": self.positions,
                                                "orders": self.orders, "ea_version": self.ea_version, "ts": now})
        # stale commands are finished BEFORE the hooks (restart report / reconcile see them) and are never sent late
        self.expire_stale(now)
        for hook in list(self.sync_hooks):
            try:
                hook(self)
            except Exception:
                log.exception("sync hook failed")
        return self._build_response(now)

    def _sanitize(self, item: dict, where: str) -> dict:
        """Copy of ``item`` with every out-of-range / non-finite known number replaced: money -> 0 (so P/L and the
        daily loss limit are not poisoned), prices/volumes -> None. Each rejection is journaled as
        ``ea.invalid_value`` (field name and kind only; the raw value is not stored)."""
        out = dict(item)
        bad = []
        for key, value in item.items():
            ok, _ = check_number(key, value)
            if not ok:
                kind = NUM_FIELDS[key][0]
                out[key] = 0.0 if kind == "money" else None
                bad.append(key)
        if bad:
            log.warning("EA reported invalid numbers in %s: %s (replaced)", where, ", ".join(bad))
            self.store.log_event("ea.invalid_value", {"where": where, "fields": bad, "type": str(item.get("type") or "")[:40],
                                                      "ticket": item.get("ticket") if isinstance(item.get("ticket"), int) else None,
                                                      "message": "geçersiz değer / invalid value (sınır dışı, NaN veya sonsuz)"})
        return out

    def _handle_event(self, ev: dict) -> None:
        etype = ev.get("type")
        if etype == "ack":
            cmd_id = int(ev.get("cmd_id") or 0)
            if cmd_id <= 0 or self.store.seen(f"ack:{cmd_id}"):
                return
            ok = bool(ev.get("ok"))
            message = str(ev.get("message") or "")
            cmd = self.store.get_command(cmd_id)
            self.store.log_event("ack", ev)
            if cmd is None:
                return
            if self.store.finish(cmd_id, "done" if ok else "failed", message) and not ok:
                self._emit("order.error", {"cmd_id": cmd_id, "type": cmd["type"], "message": message,
                                           "symbol": cmd["payload"].get("symbol"), "reason": "rejected"})
        elif etype in ("opened", "placed"):
            cmd_id = int(ev.get("cmd_id") or 0)
            if self.store.seen(f"{etype}:{cmd_id}:{ev.get('ticket')}"):
                return
            data = {k: ev.get(k) for k in ("cmd_id", "ticket", "symbol", "side", "order_type", "volume",
                                          "price", "sl", "tp") if k in ev}
            data["kind"] = "market" if etype == "opened" else "pending"
            if cmd_id:
                self.store.attach_result(cmd_id, data)
            self._emit("order.opened", data)
        elif etype == "closed":
            if self.store.seen(f"closed:{ev.get('deal') or ev.get('ticket')}:{ev.get('volume')}"):
                return
            self._emit("order.closed", {k: ev.get(k) for k in ("ticket", "deal", "symbol", "volume", "price",
                                                               "profit", "swap", "commission", "reason", "magic",
                                                               "position_magic")
                                        if k in ev})
            for hook in list(self.closed_hooks):
                try:
                    hook(ev)
                except Exception:
                    log.exception("closed hook failed")
        elif etype == "bots_stopped":
            self.store.log_event("ea.bots_stopped", ev)
            for hook in list(self.event_hooks):
                try:
                    hook(ev)
                except Exception:
                    log.exception("event hook failed")
        elif etype in ("ea_verified", "ea_attach_failed"):
            if self.store.seen(f"{etype}:{ev.get('bot')}:{ev.get('chart_id')}"):
                return
            self.store.log_event("ea." + etype, ev)
            for hook in list(self.event_hooks):
                try:
                    hook(ev)
                except Exception:
                    log.exception("event hook failed")
        elif etype in RESULT_EVENTS:
            cmd_id = int(ev.get("cmd_id") or 0)
            if etype == "charts" and isinstance(ev.get("charts"), list):
                self.charts = [c for c in ev["charts"] if isinstance(c, dict)]
            if cmd_id and not self.store.seen(f"{etype}:{cmd_id}"):
                self.store.attach_result(cmd_id, {k: v for k, v in ev.items() if k != "type"} | {"event": etype})
        elif etype == "pending_filled":
            if self.store.seen(f"filled:{ev.get('deal') or ev.get('order')}"):
                return
            self._emit("pending.filled", {k: ev.get(k) for k in ("order", "ticket", "deal", "symbol", "side",
                                                                 "volume", "price") if k in ev})
        elif etype == "error":
            digest = hashlib.sha1(str(ev.get("message")).encode(), usedforsecurity=False).hexdigest()[:16]
            key = f"error:{ev.get('cmd_id')}:{digest}:{ev.get('time', '')}"
            if self.store.seen(key):
                return
            self._emit("order.error", {"cmd_id": ev.get("cmd_id"), "message": str(ev.get("message") or ""),
                                       "reason": "ea_error"})
        else:
            self.store.log_event("ea." + str(etype)[:40], ev)

    def _expire_one(self, cmd: dict, now: float) -> bool:
        """True when ``cmd`` is past its window: a queued command past ``expires_at`` is finished as ``expired`` (it
        is NEVER delivered late, also after a restart); a sent one without an ack after the grace becomes
        ``unknown``."""
        cid = cmd["cmd_id"]
        if cmd["status"] == "queued" and now > cmd["expires_at"]:
            if self.store.finish(cid, "expired", "EA komutu süresinde almadı / command expired before delivery"):
                self._emit("order.error", {"cmd_id": cid, "type": cmd["type"], "reason": "expired",
                                           "message": "command expired before the EA received it"})
            return True
        if cmd["status"] == "sent" and now > cmd["expires_at"] + self.settings.ack_grace_s:
            if self.store.finish(cid, "unknown", "EA'dan onay (ack) gelmedi; pozisyonları kontrol et / no ack"):
                self._emit("order.error", {"cmd_id": cid, "type": cmd["type"], "reason": "no_ack",
                                           "message": "no ack from the EA; check positions"})
            return True
        return False

    def expire_stale(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        for cmd in self.store.open_commands():
            self._expire_one(cmd, now)

    def _build_response(self, now: float) -> dict:
        s = self.settings
        mode = s.effective_mode
        mc = getattr(self, "mode_control", None)
        if mode == "live" and mc is not None and getattr(mc, "live_checked_at", None) != self.sync_count:
            mode = "locked"     # the live account check did not complete in this sync: fail closed
        send: list[dict] = []
        for cmd in self.store.open_commands():
            cid = cmd["cmd_id"]
            if self._expire_one(cmd, now):
                continue
            control = cmd["type"] in CONTROL_COMMANDS
            if not control and (mode not in ("demo", "live") or
                                (mode == "demo" and self.account.get("trade_mode") != "demo")):
                if cmd["status"] == "sent":
                    # Already delivered: the EA may have executed it. Do not resend, do not mark failed;
                    # its ack (or the no-ack timeout above) decides the final status.
                    continue
                if mode == "locked" and getattr(s, "account_lock", None):
                    reason, msg = s.account_lock, "live is bound to another MT5 account or the live profile is missing"
                    tr = "canlı mod başka hesapta: komut gönderilmedi / live account mismatch, not sent"
                elif mode not in ("demo", "live"):
                    reason, msg = "mode", f"not sent in mode {mode}"
                    tr = f"mod {mode}: komut gönderilmedi / not sent in mode {mode}"
                else:
                    reason, msg = "not_demo_account", "MODE=demo but the account is not a demo account"
                    tr = "MODE=demo ama hesap DEMO değil / account is not demo"
                if self.store.finish(cid, "failed", tr):
                    self._emit("order.error", {"cmd_id": cid, "type": cmd["type"], "reason": reason, "message": msg})
                continue
            send.append({"cmd_id": cid, "type": cmd["type"], "expires_at": int(cmd["expires_at"]),
                         **cmd["payload"]})
            if len(send) >= 20:
                break
        self.store.mark_sent([c["cmd_id"] for c in send])
        return {
            "protocol": PROTOCOL,
            "mode": mode,
            "live_ack": mode == "live" and s.live_acknowledged,
            "magic": s.magic,
            "bot_magics": sorted({int(m) for m in self.extra_magics() if int(m) != s.magic}),
            "server_time": int(now),
            "watch": self.watch_list(),
            "commands": send,
        }
