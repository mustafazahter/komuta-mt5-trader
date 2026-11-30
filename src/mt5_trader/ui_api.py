"""Admin UI (``/ui``) of mt5-trader: optional panel on top of ``stack_ui`` (the core is MT5 + remote screen).

What the panel CAN do (all behind sign-in + CSRF, all through the existing tools and their guards):

* read: overview, positions/orders, bots/strategies, command queue, events, settings, setup checklist, log;
* everything a Telegram command can do, through the FIXED action registry in ``actions_api.py``
  (``GET/POST /actions``, ``POST /actions/{id}/confirm``): open orders, SL/TP, close / partial close / close all,
  cancel, breakeven, start/stop EA bots and Python strategies. Each one is a two-step confirmation (preview ->
  one-time ``confirm_id`` bound to user + action + params -> run; live mode also needs the typed phrase) through
  the very same ``confirm=True`` tools Telegram and MCP use, so MODE guards, the demo-account check, limits,
  ``BOT_*`` ceilings and the kill-switch apply. The older per-route risk-reducing endpoints below run on the
  same engine;
* account/connection page (``/connection``) and the remote screen under ``/ui/vnc/`` (``vnc_proxy.py``, off
  unless ``VNC_PROXY_ENABLED=true``; a 30 s single-use ticket from ``POST /vnc/ticket`` opens its WebSocket);
* edit a few SAFE preferences: ``DEFAULT_SYMBOL``, ``DEFAULT_LOT`` (never above ``MAX_LOT``), ``SYMBOL_ALIASES``.

Mode (dry | demo | live) changes ONLY through the registry action ``mode.set`` (two steps, protected panel, live
phrase + preconditions; persisted in DATA_DIR/mode-state.json with HMAC + account fingerprint, guarded restore;
``mode_control.py``).

What it can NEVER do (tests assert it): set MODE / LIVE_ACK in the environment or persist a mode, turn
``CONFIRM_TRADES`` off, raise any limit or
``BOT_*`` ceiling, bypass the kill-switch, call an arbitrary tool, run an action in one step or on GET, or show a
secret (only ``…last4``).
"""

from __future__ import annotations

import collections
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse

from stack_kit import env_bool, env_int, env_list, env_str, redact
from stack_ui import Setting, UIUser, current_user, mount_ui, secret_store, settings_store

from .actions_api import ActionEngine, build_actions_router
from .config import parse_aliases
from .vnc_proxy import VncProxy, install_log_filter, mount_vnc


def broker_servers_setting() -> str:
    """The effective BROKER_SERVERS value, as deploy/mt5/start-mt5.sh reads it: ``auto`` (the default), a broker key
    (``exness``) or ``0``. The old EXNESS_SERVERS counts only while BROKER_SERVERS is empty (1 -> exness, else 0)."""
    value = os.environ.get("BROKER_SERVERS", "").strip()
    if value:
        return value[:40]
    legacy = os.environ.get("EXNESS_SERVERS", "").strip()
    if legacy:
        return "exness" if legacy == "1" else "0"
    return "auto"


BROKER_LIST_PATHS = (Path("/komuta/broker-symbols.json"),
                     Path(__file__).resolve().parents[2] / "deploy" / "mt5" / "broker-symbols.json")


def broker_servers_known(value: str, paths: tuple[Path, ...] = BROKER_LIST_PATHS) -> bool | None:
    """Whether start-mt5.sh will recognise this BROKER_SERVERS value (same rules as chart-tidy.py
    broker_for_servers): auto/off always; else a broker key, a name prefix (3+ characters) or a server-name prefix.
    None when the broker list is not readable here (the core may run without the MT5 image files)."""
    v = value.strip().lower()
    if v in ("", "auto", "0", "off", "no", "false", "none"):
        return True
    norm = lambda s: re.sub(r"[^a-z0-9]", "", str(s).lower())
    for path in paths:
        try:
            brokers = json.loads(path.read_text(encoding="utf-8")).get("brokers", [])
        except (OSError, ValueError, AttributeError):
            continue
        want = norm(v)
        for b in brokers if isinstance(brokers, list) else []:
            if not isinstance(b, dict):
                continue
            if want and (want == norm(b.get("key", "")) or (len(want) >= 3 and norm(b.get("name", "")).startswith(want))
                         or any(norm(p) and want.startswith(norm(p)) for p in b.get("server_prefixes") or [])):
                return True
        return False
    return None

log = logging.getLogger("mt5_trader.ui")

UI_DIR = Path(__file__).resolve().parent / "ui"
SECRET_NAMES = ["TELEGRAM_BOT_TOKEN", "BRIDGE_TOKEN", "EA_TOKEN", "HOOK_SECRET", "PASSWORD"]
SYMBOL_RE = r"[A-Za-z0-9._#-]{1,32}"
ALIASES_RE = rf"(\s*[A-Za-z0-9_]{{1,32}}\s*=\s*{SYMBOL_RE}\s*)(,\s*[A-Za-z0-9_]{{1,32}}\s*=\s*{SYMBOL_RE}\s*)*|"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
COMMAND_STATUS = {"queued": "queued", "sent": "sent", "done": "acked", "failed": "failed", "expired": "failed",
                  "unknown": "failed", "dry": "dry"}


# --------------------------------------------------------------------------- log ring (redacted)

class RingHandler(logging.Handler):
    """Keeps the last WARNING+ records, redacted (registered secrets become ``***``), no tracebacks."""

    def __init__(self, size: int = 200):
        super().__init__(level=logging.WARNING)
        self.records: collections.deque = collections.deque(maxlen=size)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        if record.exc_info and record.exc_info[0] is not None:
            msg += f" ({record.exc_info[0].__name__})"
        self.records.append({"ts": record.created, "level": record.levelname, "logger": record.name,
                             "message": redact(msg)[:500]})


_ring: RingHandler | None = None


def _install_ring() -> RingHandler:
    global _ring
    if _ring is None:
        _ring = RingHandler()
        logging.getLogger().addHandler(_ring)
    return _ring


# --------------------------------------------------------------------------- helpers

def _day_start() -> float:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _mask_login(login: Any) -> str | None:
    s = str(login or "")
    return ("…" + s[-3:]) if s else None


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": {"code": code, "message": redact(message)[:300]}}, status_code=status)


def _clean_payload(payload: Any) -> Any:
    if isinstance(payload, dict):
        return {k: v for k, v in payload.items() if k not in ("template",)}
    return payload


# --------------------------------------------------------------------------- router

def build_router(stack, trader, algo, *, prefs, secrets, vnc=None, actions=None) -> APIRouter:
    s = trader.settings
    router = APIRouter()
    env_defaults = {"DEFAULT_SYMBOL": s.default_symbol, "DEFAULT_LOT": s.default_lot,
                    "SYMBOL_ALIASES": ",".join(f"{k.lower()}={v}" for k, v in s.symbol_aliases.items())}

    def label_for(magic: Any) -> dict:
        try:
            m = int(magic or 0)
        except (TypeError, ValueError):
            m = 0
        if m == int(s.magic):
            return {"kind": "manual", "name": "elle / köprü"}
        for name, b in algo.bots.items():
            if int(b.magic) == m:
                return {"kind": "bot", "name": name}
        for name, st in algo.strategies.items():
            if int(st.magic) == m:
                return {"kind": "strategy", "name": name}
        return {"kind": "other", "name": f"magic {m}"}

    def today_pnl() -> dict:
        realized = 0.0
        closed = trader.store.events_since(_day_start(), "order.closed")
        for ev in closed:
            d = ev.get("data") or {}
            realized += sum(_num(d.get(k)) or 0.0 for k in ("profit", "swap", "commission"))
        floating = sum(_num(p.get("profit")) or 0.0 for p in trader.positions)
        return {"realized": round(realized, 2), "floating": round(floating, 2),
                "total": round(realized + floating, 2), "closed_deals": len(closed)}

    def units() -> list[dict]:
        out = []
        for u in algo.status()["units"]:
            lim = u.get("limits") or {}
            loss_limit = u.get("loss_limit")
            out.append({
                "name": u["name"], "kind": u["kind"], "state": u["state"], "reason": u.get("reason", ""),
                "symbols": [u["symbol"]] if u["kind"] == "bot" else list(u.get("symbols") or []),
                "timeframe": u.get("timeframe"), "magic": u["magic"], "positions": u["positions"],
                "floating": u["floating"], "realized_today": u["realized_today"], "loss_today": u["loss_today"],
                "loss_limit": loss_limit, "limits": lim, "max_volume": u.get("max_volume", 0.0), "chart_open": u.get("chart_open"),
                "errors": u.get("errors", 0),
                "usage": {
                    "loss_pct": round(max(0.0, u["loss_today"]) / loss_limit * 100, 1) if loss_limit else 0.0,
                    "positions_pct": round(u["positions"] / lim["max_positions"] * 100, 1)
                    if lim.get("max_positions") else 0.0,
                    "lot_pct": round(u["max_volume"] / lim["max_lot"] * 100, 1) if lim.get("max_lot") else 0.0,
                },
                "killed": u["state"] == "killed",
                "breach": u.get("breach"), "stopped_over_limit": bool(u.get("stopped_over_limit")),
            })
        return out

    # ------------------------------------------------------------------ read
    @router.get("/overview")
    async def overview(request: Request, user: UIUser = Depends(current_user)):
        a = trader.account or {}
        cfg = getattr(request.app.state, "config", None)
        tg = getattr(stack, "telegram_bot", None)
        unit_list = units()
        killed = [{"name": u["name"], "reason": u["reason"]} for u in unit_list if u["killed"]]
        age = trader.last_sync_age()
        profs = profiles_view()
        return {
            "ok": True,
            "mode": {"configured": s.mode, "effective": s.effective_mode, "live_acknowledged": s.live_acknowledged,
                     "confirm_trades": s.confirm_trades, **mode_runtime()},
            "account": {
                "known": bool(a), "balance": _num(a.get("balance")), "equity": _num(a.get("equity")),
                "margin": _num(a.get("margin")), "margin_free": _num(a.get("margin_free")),
                "currency": a.get("currency") or "", "leverage": a.get("leverage"), "server": a.get("server") or "",
                "login": _mask_login(a.get("login")), "trade_mode": a.get("trade_mode"),
                "trade_allowed": a.get("trade_allowed"), "terminal_trade_allowed": a.get("terminal_trade_allowed"),
                "profile": profs["active"],
            },
            "profiles": profs,
            "ea": {"online": trader.ea_online(), "last_sync_age_s": age, "silent": age is not None and not trader.ea_online(),
                   "never_seen": age is None, "version": trader.ea_version, "syncs": trader.sync_count,
                   "offline_after_s": s.ea_offline_s},
            "bridge": {"host": env_str("HTTP_HOST", "127.0.0.1"), "port": env_int("HTTP_PORT", 8081),
                       "token_from_env": bool(cfg and not getattr(cfg, "token_generated", False)),
                       "confirm_roundtrip": bool(getattr(stack, "require_confirm_roundtrip", False)),
                       "tools": len(stack.tools), "webhook_targets": len(stack.webhooks.targets),
                       "telegram": tg is not None},
            "kill_switch": {"triggered": bool(killed), "units": killed},
            "pnl_today": today_pnl(),
            "counts": {"positions": len(trader.positions), "orders": len(trader.orders),
                       "queued_commands": len(trader.store.open_commands()),
                       "units_running": sum(1 for u in unit_list if u["state"] in ("running", "starting"))},
            "restart_report": restart_report(),
        }

    @router.get("/trading")
    async def trading(user: UIUser = Depends(current_user)):
        def pos(p: dict) -> dict:
            return {"ticket": int(p.get("ticket") or 0), "symbol": p.get("symbol"), "type": p.get("type"),
                    "volume": _num(p.get("volume")), "price_open": _num(p.get("price_open")),
                    "price_current": _num(p.get("price_current")), "sl": _num(p.get("sl")), "tp": _num(p.get("tp")),
                    "profit": _num(p.get("profit")), "swap": _num(p.get("swap")), "magic": p.get("magic"),
                    "time": p.get("time"), "owner": label_for(p.get("magic"))}

        def order(o: dict) -> dict:
            return {"ticket": int(o.get("ticket") or 0), "symbol": o.get("symbol"), "type": o.get("type"),
                    "volume": _num(o.get("volume")), "price": _num(o.get("price")), "sl": _num(o.get("sl")),
                    "tp": _num(o.get("tp")), "magic": o.get("magic"), "time": o.get("time"),
                    "owner": label_for(o.get("magic"))}

        return {"ok": True, "mode": s.effective_mode, "ea_online": trader.ea_online(),
                "positions": [pos(p) for p in trader.positions], "orders": [order(o) for o in trader.orders],
                "currency": (trader.account or {}).get("currency") or ""}

    @router.get("/units")
    async def list_units(user: UIUser = Depends(current_user)):
        st = algo.status()
        return {"ok": True, "units": units(), "errors": [{"bot": e.get("bot"), "error": redact(str(e.get("error")))}
                                                       for e in st["errors"]],
                "ceiling": st["ceiling"], "ea_online": st["ea_online"], "mode": s.effective_mode}

    @router.get("/history")
    async def history(limit: int = 60, user: UIUser = Depends(current_user)):
        limit = max(1, min(int(limit), 200))
        cmds = [{"cmd_id": c["cmd_id"], "created_at": c["created_at"], "type": c["type"], "source": c["source"],
                 "status": COMMAND_STATUS.get(c["status"], c["status"]), "raw_status": c["status"],
                 "message": redact(c.get("message") or ""), "payload": _clean_payload(c["payload"])}
                for c in trader.store.recent_commands(limit)]
        events = [{"id": e["id"], "ts": e["ts"], "type": e["type"], "data": _clean_payload(e["data"])}
                  for e in trader.store.recent_events(limit * 2)]
        counts = collections.Counter(c["status"] for c in cmds)
        return {"ok": True, "commands": cmds, "events": events, "counts": dict(counts)}

    def prefs_view() -> list[dict]:
        return [{**prefs.resolve(n), "description": prefs.schema[n].description, "type": prefs.schema[n].type,
                 "min": prefs.schema[n].min, "max": prefs.schema[n].max} for n in prefs.schema]

    @router.get("/config")
    async def config(request: Request, user: UIUser = Depends(current_user)):
        runtime = getattr(request.app.state, "ui", None)
        ui_cfg = runtime.config if runtime is not None else None  # resolved mode (UI_AUTH or default_auth)
        locked = [
            {"name": "MODE", "value": s.mode, "note": "açılış modu (ortam değişkeni); çalışma anında yalnız 'Modu "
                                                     "değiştir' eylemi / Telegram /mod ile, bellekte değişir"},
            {"name": "LIVE_ACK", "value": "verildi" if s.live_acknowledged else "yok",
             "note": "live için zorunlu; çalışma anında yalnız canlıya geçiş onayıyla (ifade) verilir"},
            {"name": "CONFIRM_TRADES", "value": s.confirm_trades, "note": "kilitli: arayüz kapatamaz"},
            {"name": "MAX_LOT", "value": s.max_lot, "note": "tek emir üst sınırı"},
            {"name": "MAX_RISK_PERCENT", "value": s.max_risk_percent, "note": "risk ile lot hesabında üst sınır"},
            {"name": "MAX_DEVIATION_POINTS", "value": s.max_deviation_points, "note": "piyasa emri sapması"},
            {"name": "CMD_TTL_S", "value": s.cmd_ttl_s, "note": "komut EA'ya bu sürede ulaşmazsa düşer"},
            {"name": "EA_MAGIC", "value": s.magic, "note": "elle / köprü işlemleri"},
            {"name": "EA_HOST", "value": f"{s.ea_host}:{s.ea_port}", "note": "yalnız loopback"},
            {"name": "HTTP_HOST", "value": f"{env_str('HTTP_HOST', '127.0.0.1')}:{env_int('HTTP_PORT', 8081)}",
             "note": "köprü / MCP / arayüz"},
        ]
        ceil = algo.ceiling
        bot_limits = [
            {"name": "BOT_MAX_LOT", "value": ceil.max_lot, "note": "bot.yaml bunu aşamaz"},
            {"name": "BOT_MAX_POSITIONS", "value": ceil.max_positions, "note": "bot başına açık pozisyon"},
            {"name": "BOT_DAILY_LOSS_PERCENT", "value": ceil.daily_loss_percent, "note": "aşılırsa kill-switch"},
        ]
        return {"ok": True, "locked": locked, "bot_limits": bot_limits, "prefs": prefs_view(),
                "aliases": s.symbol_aliases, "audit": prefs.audit(30),
                "ui": {"auth": ui_cfg.auth if ui_cfg else None,
                       "allowed_hosts": list(ui_cfg.allowed_hosts) if ui_cfg else [],
                       "allowed_emails": len(ui_cfg.allowed_emails) if ui_cfg else 0}}

    def apply_pref(name: str, value: Any) -> None:
        if name == "DEFAULT_SYMBOL":
            s.default_symbol = str(value)
        elif name == "DEFAULT_LOT":
            lot = float(value)
            if not (0 < lot <= s.max_lot):
                raise ValueError(f"DEFAULT_LOT: 0 < lot ≤ MAX_LOT ({s.max_lot:g})")
            s.default_lot = lot
        elif name == "SYMBOL_ALIASES":
            s.symbol_aliases = parse_aliases(str(value))

    @router.put("/prefs/{name}")
    async def put_pref(name: str, request: Request, user: UIUser = Depends(current_user)):
        if name not in prefs.schema:
            return _error(404, "not_found", "bu ayar arayüzden değiştirilemez / not editable here")
        try:
            body = await request.json()
        except ValueError:
            return _error(400, "bad_request", "body must be JSON")
        if not isinstance(body, dict):
            return _error(400, "bad_request", "body must be a JSON object")
        try:
            value = prefs.schema[name].coerce(body.get("value"))
            if name == "SYMBOL_ALIASES":
                parse_aliases(value)
            if name == "DEFAULT_LOT" and not (0 < float(value) <= s.max_lot):
                raise ValueError(f"DEFAULT_LOT: 0 < lot ≤ MAX_LOT ({s.max_lot:g})")
            prefs.set(name, value, actor=user.label)
            apply_pref(name, prefs.get(name))
        except Exception as exc:  # ValueError / ConfigError: user-facing, no secret inside
            return _error(422, "invalid_value", str(exc))
        log.info("UI preference %s changed by %s", name, user.label)
        return {"ok": True, "prefs": prefs_view()}

    @router.delete("/prefs/{name}")
    async def reset_pref(name: str, user: UIUser = Depends(current_user)):
        if name not in prefs.schema:
            return _error(404, "not_found", "bu ayar arayüzden değiştirilemez / not editable here")
        prefs.reset(name, actor=user.label)
        apply_pref(name, env_defaults[name])
        return {"ok": True, "prefs": prefs_view()}

    @router.get("/setup")
    async def setup(user: UIUser = Depends(current_user)):
        a = trader.account or {}
        tg = getattr(stack, "telegram_bot", None)
        chats = sorted(getattr(tg, "allowed_chat_ids", ()) or ()) if tg is not None else []
        if not chats:
            try:
                chats = [x for x in env_list("ALLOWED_CHAT_IDS") if x]
            except Exception:
                chats = []
        sec = secrets.describe(SECRET_NAMES)
        for item in sec:
            if item["name"] == "EA_TOKEN" and not item["set"] and s.ea_token:
                item.update({"set": True, "source": "generated", "preview": None})
        return {"ok": True,
                "telegram": {"token_set": any(x["name"] == "TELEGRAM_BOT_TOKEN" and x["set"] for x in sec),
                             "running": tg is not None, "allowed_chats": len(chats)},
                "secrets": sec,
                "mt5": {"ea_online": trader.ea_online(), "ea_version": trader.ea_version,
                        "account_known": bool(a), "trade_mode": a.get("trade_mode"), "server": a.get("server") or "",
                        "terminal_trade_allowed": a.get("terminal_trade_allowed"),
                        "trade_allowed": a.get("trade_allowed"),
                        "broker_servers": broker_servers_setting(),
                        "broker_servers_known": broker_servers_known(broker_servers_setting()),
                        "default_symbol": s.default_symbol},
                "ea_build": ea_build_status(),
                "mode": s.effective_mode}

    @router.get("/logs")
    async def logs(user: UIUser = Depends(current_user)):
        ring = list(_ring.records) if _ring else []
        errors = [{"id": e["id"], "ts": e["ts"], "type": e["type"],
                   "message": redact(str((e["data"] or {}).get("message") or (e["data"] or {}).get("reason") or ""))[:300],
                   "data": _clean_payload(e["data"])}
                  for e in trader.store.recent_events(300) if e["type"] in ("order.error", "bot.killed", "strategy.error")]
        return {"ok": True, "log": ring[::-1], "errors": errors[:100]}

    # ------------------------------------------------------------------ account + connection page (read-only)
    @router.get("/connection")
    async def connection(request: Request, user: UIUser = Depends(current_user)):
        a = trader.account or {}
        login = a.get("login")
        trade_mode = str(a.get("trade_mode") or "").lower()
        kind = trade_mode if trade_mode in ("demo", "real") else "unknown"
        try:
            leverage = int(a["leverage"]) if a.get("leverage") is not None else None
        except (TypeError, ValueError):
            leverage = None
        age = trader.last_sync_age()
        vnc_status = await vnc.status() if vnc is not None else {"available": False, "reason": "disabled",
                                                                   "open_path": "/ui/vnc/"}
        # auto-login presence: wizard value > env (setup_api / runtime_config); the password is never read here
        rcfg = getattr(request.app.state, "ui_runtime_config", None)
        if rcfg is not None:
            r_login, r_server = rcfg.resolve("MT5_LOGIN"), rcfg.resolve("MT5_SERVER")
            auto_login, auto_server = r_login["value"] or "", r_server["value"] or ""
            auto_source = "ui" if "ui" in (r_login["source"], r_server["source"]) else (
                "env" if auto_login or auto_server else None)
        else:
            auto_login = env_str("MT5_LOGIN", "") or ""
            auto_server = env_str("MT5_SERVER", "") or ""
            auto_source = "env" if auto_login or auto_server else None
        account_connected = bool(a) and bool(login)
        ea_connected = trader.ea_online()
        algo_ok = a.get("terminal_trade_allowed") is True
        opened = bool(vnc is not None and vnc.sessions_opened)
        profs = profiles_view()
        return {
            "ok": True,
            "mode": mode_info(),
            "account": {"connected": account_connected, "login_masked": _mask_login(login),
                        "server": (a.get("server") or None) if a else None, "kind": kind,
                        "currency": (a.get("currency") or None) if a else None, "leverage": leverage,
                        "profile": profs["active"]},
            "profiles": profs,
            "ea": {"connected": ea_connected, "last_sync_seconds": round(age, 1) if age is not None else None,
                   "version": trader.ea_version or None},
            "vnc": vnc_status,
            "restart_report": restart_report(),
            # presence only: MT5_PASSWORD is never read here
            "autologin": {"configured": bool(auto_login and auto_server),
                          "login_masked": _mask_login(auto_login), "server": auto_server or None,
                          "source": auto_source},
            "steps": [
                {"id": "vnc", "title": "Uzak ekranı aç", "done": opened or account_connected,
                 "hint": ("Panelin üstündeki 'VNC aç' düğmesi uzak ekranı yeni sekmede açar; VNC şifresini girin."
                          if vnc_status["available"] else
                          "Uzak ekran bu kurulumda kapalı veya ulaşılamıyor: VNC_PROXY_ENABLED=true (panel manifesti) "
                          "ya da otomatik giriş (MT5_LOGIN / MT5_PASSWORD / MT5_SERVER) kullanın.")},
                {"id": "login", "title": "İşlem hesabına giriş yap", "done": account_connected,
                 "hint": "MT5'te Dosya → İşlem Hesabına Giriş: hesap numarası, şifre ve sunucu. 'Şifreyi kaydet' "
                         "işaretli olsun; oturum /config diskinde kalır."},
                {"id": "algo", "title": "Algo Trading yeşil olsun", "done": algo_ok,
                 "hint": "MT5 araç çubuğundaki 'Algo Trading' düğmesi yeşil olmalı; kırmızıysa bir kez tıklayın."},
                {"id": "ea", "title": "EA bağlantısı", "done": ea_connected,
                 "hint": "KomutaBridgeEA grafikte çalışınca birkaç saniye içinde bağlanır; olmazsa Kurulum sayfasına "
                         "bakın."},
            ],
        }

    def profiles_view() -> dict:
        """Account profiles (demo / live) + switch state (mode_control.ModeControl.profiles_view): masked logins
        only, never a password."""
        modes = getattr(stack, "mode_control", None)
        if modes is not None:
            try:
                return modes.profiles_view()
            except Exception:
                log.exception("profiles view failed")
        empty = {"configured": False, "login_masked": None, "server": None, "source": None}
        return {"demo": dict(empty), "live": dict(empty), "active": "unknown", "configured_any": False,
                "switching": {"state": "idle", "target": None, "since": None, "timeout_at": None, "note_key": None,
                              "note": None}}

    def restart_report() -> dict | None:
        """Once-per-boot report built at the first EA sync (recovery.py); ``None`` until then."""
        rec = getattr(stack, "recovery", None)
        return rec.report if rec is not None else None

    def mode_runtime() -> dict:
        modes = getattr(stack, "mode_control", None)
        if modes is None:
            return {"boot": s.boot_effective_mode, "override": False, "override_expires_at": None, "restored": False,
                    "restored_at": None, "restore_pending": False, "account_lock": None}
        info = modes.info()
        return {"boot": info["boot_value"], "override": info["override"],
                "override_expires_at": info["override_expires_at"], "restored": info["restored"],
                "restored_at": info["restored_at"], "restore_pending": info["restore_pending"],
                "account_lock": info.get("account_lock")}

    def mode_info() -> dict:
        titles = {"demo": "Demo hesap", "dry": "Kuru çalışma (emir gönderilmez)", "live": "Gerçek hesap",
                  "locked": "Kilitli (emir gönderilmez)"}
        meanings = {
            "demo": "Emirler yalnız DEMO bir hesapta çalışır; gerçek hesaba bağlanırsa her emir reddedilir.",
            "dry": "Hiçbir emir MT5'e gönderilmez; komutlar yalnız kaydedilir. Denemek için güvenli mod.",
            "live": "Emirler gerçek parayla çalışır (onay düğmesi ve limitler yine geçerlidir).",
            "locked": "MODE=live ama LIVE_ACK verilmemiş (ya da MODE geçersiz): hiçbir emir gönderilmez.",
        }
        value = s.effective_mode if s.effective_mode in titles else "locked"
        rt = mode_runtime()
        ttl = s.mode_override_ttl_h
        return {
            "value": value, "boot_value": rt["boot"], "override": rt["override"],
            "override_expires_at": rt["override_expires_at"], "restored": rt["restored"],
            "restored_at": rt["restored_at"], "restore_pending": rt["restore_pending"],
            # "live_account_mismatch" | "live_profile_missing" | None (UI key: lock.<value>)
            "account_lock": rt["account_lock"],
            "restored_note": ("Yeniden başlatma sonrası geri yüklendi" if rt["restored"] else
                              "Kayıtlı canlı seçim ilk EA senkronunda hesap denetiminden sonra geri yüklenecek"
                              if rt["restore_pending"] else None),
            "title": titles[value], "meaning": meanings[value],
            "can_change_in_panel": True,
            "how_to_change": [
                "Panel: Eylemler → 'Modu değiştir' (mode.set) → hedef mod → önizleme → onay. Canlı (live) için "
                "ayrıca 'LIVE I-ACCEPT-THE-RISK' yazılır.",
                "Telegram: /mod dry, /mod demo veya /mod live → Onayla düğmesi; live için 60 sn içinde aynı "
                "sohbette 'LIVE I-ACCEPT-THE-RISK' yazılır.",
                "Canlıya geçiş için: EA bağlı, hesap türü (demo/gerçek) görünüyor, panel koruması açık, son canlı "
                "geçişten 10 dk geçmiş ve son 1 saatte 3'ten az canlı geçiş olmalı.",
                ("Seçilen mod kaydedilir ve yeniden başlatmadan sonra da geçerlidir; canlı yalnız aynı MT5 hesabı ve "
                 "açık panel korumasıyla geri yüklenir, aksi halde açılış moduna dönülür ve uyarı gönderilir. Canlı "
                 "mod " + (f"{ttl:g} saat sonra açılış moduna döner" if ttl > 0 else "süresizdir") +
                 " (MODE_OVERRIDE_TTL_HOURS)."),
                "Açılış modunu kalıcı değiştirmek için: Komuta konsolunda MODE değişkenini demo, dry veya live yapın "
                "(live için ayrıca LIVE_ACK=I-ACCEPT-THE-RISK) ve servisi yeniden dağıtın.",
                "Mod değişikliği çalışan botları/stratejileri durdurur (pozisyonları kapatılmaz; yeniden başlatma onay "
                "ister) ve bekleyen onayları geçersiz kılar. Gerçek hesapta demo/dry, kapatma dahil her işlemi reddeder: "
                "pozisyonları uzak ekrandan yönetin ya da geri geçin.",
            ],
            "live_requires": "Panel/Telegram: 'LIVE I-ACCEPT-THE-RISK' ifadesi + ön koşullar (seçim kaydedilir). "
                             "Açılış modu için: LIVE_ACK=I-ACCEPT-THE-RISK ortam değişkeni.",
        }

    @router.post("/vnc/ticket")
    async def vnc_ticket(request: Request, user: UIUser = Depends(current_user)):
        if vnc is None or not vnc.settings.enabled:
            return _error(404, "not_found", "not found")
        host = vnc.ticket_host(request)
        if not host:
            return _error(400, "bad_request", "host")
        return {"ok": True, **vnc.issue(user.id, host)}

    # ------------------------------------------------------------------ risk-reducing actions (two steps)
    # Both these per-route endpoints and the action registry (/actions, actions_api.py) run on ONE engine: the
    # confirm_id is single use, 60 s, bound to the user + action + exact params, and execution is the core tool's
    # own preview -> confirm path (never the confirmed shortcut).
    engine = actions if actions is not None else ActionEngine(stack, trader, algo)

    async def two_step(action_id: str, args: dict, request: Request, user: UIUser):
        try:
            body = await request.json() if (await request.body()) else {}
        except ValueError:
            return _error(400, "bad_request", "body must be JSON")
        status, out = await engine.legacy(user, action_id, args, body)
        return out if status == 200 else JSONResponse(out, status_code=status)

    @router.post("/positions/{ticket}/close")
    async def close_position(ticket: int, request: Request, user: UIUser = Depends(current_user)):
        if ticket <= 0:
            return _error(422, "invalid_args", "ticket")
        return await two_step("position.close", {"ticket": ticket}, request, user)

    @router.post("/positions/close-all")
    async def close_all(request: Request, user: UIUser = Depends(current_user)):
        return await two_step("positions.close_all", {}, request, user)

    @router.post("/orders/{ticket}/cancel")
    async def cancel_order(ticket: int, request: Request, user: UIUser = Depends(current_user)):
        if ticket <= 0:
            return _error(422, "invalid_args", "ticket")
        return await two_step("order.cancel", {"ticket": ticket}, request, user)

    @router.post("/units/{name}/stop")
    async def stop_unit(name: str, request: Request, close_positions: bool = False,
                        user: UIUser = Depends(current_user)):
        if not NAME_RE.match(name):
            return _error(422, "invalid_args", "name")
        if name in algo.bots:
            return await two_step("bot.stop", {"name": name, "close_positions": bool(close_positions)}, request, user)
        if name in algo.strategies:
            return await two_step("strategy.stop", {"name": name}, request, user)
        return _error(404, "not_found", "bilinmeyen bot/strateji / unknown unit")

    # Telegram/bridge parity: fixed registry + two-step confirm (+ live phrase) -- actions_api.py
    build_actions_router(engine, router)
    router.actions_engine = engine  # type: ignore[attr-defined]
    return router


def ea_build_status() -> dict:
    """KomutaBridgeEA compile state inside the image (install-ea.sh paths); all False outside the container."""
    home = os.environ.get("HOME") or "/config"
    prefix = Path(os.environ.get("WINEPREFIX") or f"{home}/.wine")
    base = prefix / "drive_c" / "Program Files" / "MetaTrader 5" / "MQL5" / "Experts" / "Komuta"
    src, ex5, logf = base / "KomutaBridgeEA.mq5", base / "KomutaBridgeEA.ex5", base / "KomutaBridgeEA.log"
    result_line = ""
    ok = False
    try:
        if logf.is_file():
            text = logf.read_bytes().replace(b"\x00", b"").decode("utf-8", "replace")
            for line in text.splitlines():
                if "Result:" in line:
                    result_line = line.strip()[:200]
            ok = "0 errors" in result_line
    except OSError:
        pass
    mt5_installed = (prefix / "drive_c" / "Program Files" / "MetaTrader 5" / "terminal64.exe").is_file()
    return {"mt5_installed": mt5_installed, "source_copied": src.is_file(), "compiled": ex5.is_file(),
            "log_found": logf.is_file(), "compile_ok": ok, "result": result_line,
            "fresh": ex5.is_file() and src.is_file() and ex5.stat().st_mtime >= src.stat().st_mtime}


def make_prefs(trader, path: str | Path | None = None):
    s = trader.settings
    schema = [
        Setting("DEFAULT_SYMBOL", "str", default=s.default_symbol, pattern=SYMBOL_RE, max_length=32,
                description="Sembolsüz /al ve /sat için. Exness'te genelde XAUUSDm."),
        Setting("DEFAULT_LOT", "float", default=s.default_lot, min=0.01, max=float(s.max_lot),
                description=f"Lotsuz emirlerde. MAX_LOT ({s.max_lot:g}) üstüne çıkamaz."),
        Setting("SYMBOL_ALIASES", "str", default=",".join(f"{k.lower()}={v}" for k, v in s.symbol_aliases.items()),
                pattern=ALIASES_RE, max_length=600, description="altin=XAUUSD,gold=XAUUSD biçiminde takma adlar."),
    ]
    return settings_store(schema, path or Path(s.data_dir) / "ui-settings.db")


BRAND_FILES = {"logo.svg": "image/svg+xml", "logo.png": "image/png"}


def mount_brand(app) -> None:
    """Public ``/ui/brand/logo.svg|png`` (the app logo; favicon and iOS home-screen icon requests carry no cookie, so
    they must not sit behind the sign-in). Registered before ``mount_ui`` so the kit's ``/ui/{path}`` catch-all does
    not shadow it. Only the two fixed files are served."""

    @app.get("/ui/brand/{name}", include_in_schema=False)
    async def brand_asset(name: str):
        kind = BRAND_FILES.get(name)
        if kind is None:
            return JSONResponse({"ok": False, "error": {"code": "not_found", "message": "not found"}}, status_code=404)
        return FileResponse(UI_DIR / name, media_type=kind, headers={"Cache-Control": "public, max-age=3600",
                                                                      "X-Content-Type-Options": "nosniff"})


def mount_admin_ui(app, stack, *, config=None, data_path: str | Path | None = None, vnc_proxy=None,
                   http_transport=None, telegram_api_base: str = "https://api.telegram.org"):
    """Mount ``/ui`` on the bridge app (``create_app`` result). Returns the kit ``UIRuntime``."""
    trader = stack.trader
    algo = stack.algo
    base = Path(data_path or trader.settings.data_dir)
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    prefs = make_prefs(trader, base / "ui-settings.db")
    secrets = secret_store(base / "ui-secrets.json")
    # panel values (source "ui") override the environment, applied once at start
    s = trader.settings
    for name in prefs.schema:
        r = prefs.resolve(name)
        if r.get("source") != "ui":
            continue
        try:
            if name == "DEFAULT_SYMBOL":
                s.default_symbol = str(r["value"])
            elif name == "DEFAULT_LOT" and 0 < float(r["value"]) <= s.max_lot:
                s.default_lot = float(r["value"])
            elif name == "SYMBOL_ALIASES":
                s.symbol_aliases = parse_aliases(str(r["value"]))
        except Exception:
            log.warning("stored UI preference %s ignored (invalid)", name)
    _install_ring()
    # remote screen under /ui/vnc/ (off unless VNC_PROXY_ENABLED=true); registered before mount_ui so the
    # kit's /ui/{path} catch-all does not shadow it
    mount_brand(app)
    vnc = vnc_proxy if vnc_proxy is not None else VncProxy()
    mount_vnc(app, vnc)
    install_log_filter()
    router = build_router(stack, trader, algo, prefs=prefs, secrets=secrets, vnc=vnc)
    # first-run setup wizard (/ui/api/wizard*, setup_api.py): panel > env > default, money locks never editable
    from .runtime_config import RuntimeConfig
    from .setup_api import build_setup_router

    app.state.ui_runtime_config = rcfg = RuntimeConfig(base)
    setup_router = build_setup_router(stack, trader, config=rcfg, prefs=prefs,
                                      http_transport=http_transport, telegram_api_base=telegram_api_base)
    # bridge_panel=True (owner's decision, 2026-12-01): a signed-in panel user can mint / rotate / revoke the
    # bridge + MCP token (shown once, only its digest is stored) and copy a ready MCP quick-connect prompt, so an AI
    # agent can be connected without editing env. A panel token gives exactly what an env BRIDGE_TOKEN gives: MCP
    # money tools are always two-step, the bridge one-step shortcut stays off (BRIDGE_ALLOW_ONESTEP_CONFIRM, default
    # off; BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP closes it for good), automation needs an SL (BRIDGE_REQUIRE_SL) and the
    # lot / risk ceilings apply; the mode can never be switched from it. The panel itself is always protected. allow_protection_off=False: sign-in can never be switched off (money is at stake).
    # default_auth="auto" (like km-ai): a forwarded Komuta identity signs in; without one the panel password is
    # required (first start: one-time setup code in the log; "forgot my password" -> /ui/reset code in the log).
    # UI_AUTH still wins (komuta = identity only, password = password only).
    runtime = mount_ui(app, stack, title="mt5-trader", static_dir=UI_DIR, api_router=[router, setup_router],
                       config=config, default_auth="auto", bridge_panel=True, allow_protection_off=False,
                       setup_hint="Kurulum: docs/ADMIN-UI.md (Komuta girişi veya panel parolası / setup code)")
    # "panel protection ON" is a system property for the mode switch (Telegram /mod live too): unprotected or
    # UI_AUTH=off -> live is refused on every channel (mode_control.ModeControl.protection_provider)
    modes = getattr(stack, "mode_control", None)
    if modes is not None:
        modes.protection_provider = lambda: runtime.config.auth != "off" and bool(runtime.protection_enabled)
        modes.profiles_config = rcfg  # account profiles: the same panel > env layer as the wizard
    app.state.ui_prefs = prefs
    app.state.ui_router = router  # tests list every panel endpoint from here
    app.state.ui_actions = router.actions_engine  # action registry engine (actions_api.py; tests inspect it)
    app.state.ui_setup_router = setup_router  # wizard endpoints (tests/test_setup_api.py lists them)
    return runtime


__all__ = ["mount_admin_ui", "build_router", "make_prefs", "ea_build_status", "RingHandler", "UI_DIR"]
