"""Panel actions (``/ui/api/actions``): Telegram/bridge parity through a FIXED registry and a two-step confirm.

Design (CLAUDE.md "Never do", docs/ADMIN-UI.md "Actions"):

* ``REGISTRY`` below is a hard-coded allow-list. ``action_id`` is looked up there; an unknown id is 404. No request
  field can name a tool or a function: every entry maps to ONE registered ``mt5.*`` tool (or the shared ``/risk``
  helper) with a typed, bounded parameter schema. Unknown parameter names are refused (so ``MODE``,
  ``CONFIRM_TRADES``, ``LIVE_ACK``, limits, tokens ... can never be passed). One exception has NO tool on purpose:
  ``mode.set`` (runtime dry/demo/live switch) runs ``mode_control.ModeControl`` directly so that no bridge, MCP or
  plugin path can ever change the mode; it needs a protected panel, and the phrase ``LIVE I-ACCEPT-THE-RISK``
  whenever the target is live.
* Everything that changes state is two steps: ``POST /actions/{id}`` validates and returns the tool's own preview
  plus a UI ``confirm_id`` (random, single use, 60 s, bound to the signed-in user, the action id and a hash of the
  exact params); ``POST /actions/{id}/confirm`` executes. In ``live`` mode, money actions also need ``typed`` equal
  to the server phrase shown in the preview (orders: ``SYMBOL SIDE LOT``; others: the action word).
* Execution is the very same path Telegram uses: ``stack.call(tool, args)`` -> preview + stack confirm id ->
  ``stack.call(tool, args, confirm_id=...)``. MODE guards, the DEMO-account check, limits, ``BOT_*`` ceilings, risk
  rules, kill-switch, magic separation and ``outcome_unknown`` all stay in the core. The stack confirm id never
  leaves the server; ``confirmed=True`` is never used.
* Safety envelope: per-user rate limit, at most a few open confirmations per user, an audit log line for every
  preview / confirm / refusal (no secrets), all state in memory with TTL purge. Auth + CSRF/Origin come from the
  ``stack_ui`` api router this module is mounted on; nothing runs on GET.
"""

from __future__ import annotations

import collections
import hashlib
import json
import logging
import math
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from stack_kit import ToolError, redact
from stack_ui import UIUser, current_user

from .algo import TIMEFRAMES
from .origin import human_channel

log = logging.getLogger("mt5_trader.ui.actions")

CONFIRM_TTL_S = 60
RATE_PER_MIN = 30
MAX_PENDING = 5
MAX_PRICE = 10_000_000.0
PRICE_BAND = 0.5          # a price/SL/TP more than 50 % away from the live mid price is refused as a typo
SYMBOL_RE = re.compile(r"^[A-Za-z0-9._#-]{1,32}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
PARAM_KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
TICKET_MAX = 2 ** 63 - 1

# Names that are environment-only and must never be accepted by the panel in any form (tests assert this).
FORBIDDEN_NAMES = ("MODE", "LIVE_ACK", "CONFIRM_TRADES", "MAX_LOT", "MAX_RISK_PERCENT", "BOT_MAX_LOT",
                   "BOT_MAX_POSITIONS", "BOT_DAILY_LOSS_PERCENT", "EA_TOKEN", "BRIDGE_TOKEN", "UI_AUTH",
                   "UI_PASSWORD", "confirmed", "tool", "function")


# --------------------------------------------------------------------------- registry

@dataclass(frozen=True)
class Param:
    name: str
    type: str                      # int | float | str | bool | choice
    label: str
    required: bool = False
    min: float | Callable[[Any], float] | None = None
    max: float | Callable[[Any], float] | None = None
    choices: tuple | Callable[[Any], list] | None = None
    pattern: re.Pattern | None = None
    default: Any = None


@dataclass(frozen=True)
class Action:
    id: str
    group: str
    label: str
    label_key: str
    risk: str                      # read | low | money
    tool: str | None               # registered stack tool (None: shared read helper)
    params: tuple[Param, ...] = ()
    phrase_word: str | None = None  # live-mode phrase for non-order money actions
    telegram: tuple[str, ...] = ()  # Telegram commands this action is the panel twin of (parity matrix)

    @property
    def needs_confirm(self) -> bool:
        return self.risk != "read"


def _max_lot(ctx) -> float:
    return float(ctx.trader.settings.max_lot)


def _max_risk(ctx) -> float:
    return float(ctx.trader.settings.max_risk_percent)


def _bot_names(ctx) -> list:
    return sorted(ctx.algo.bots)


def _strategy_names(ctx) -> list:
    return sorted(ctx.algo.strategies)


TICKET = Param("ticket", "int", "Ticket", required=True, min=1, max=TICKET_MAX)
SYMBOL = Param("symbol", "str", "Sembol", pattern=SYMBOL_RE)
PRICE = Param("price", "float", "Fiyat (boş = piyasa)", min=0.0, max=MAX_PRICE)
LOT = Param("volume", "float", "Lot", min=0.01, max=_max_lot)
SL = Param("sl", "float", "SL", min=0.0, max=MAX_PRICE)
TP = Param("tp", "float", "TP", min=0.0, max=MAX_PRICE)
RISK = Param("risk_percent", "float", "Risk %", min=0.01, max=_max_risk)
ORDER_TYPE = Param("order_type", "choice", "Emir tipi", choices=("auto", "market", "limit", "stop"), default="auto")
PERCENT = Param("percent", "float", "Yüzde", min=1.0, max=100.0, default=100.0)

_OPEN_PARAMS = (SYMBOL, LOT, PRICE, SL, TP, RISK, ORDER_TYPE)
MODE_TARGET = Param("mode", "choice", "Hedef mod", required=True, choices=("dry", "demo", "live"))
# account profiles: leaving a non-demo account with open positions / pending orders needs this explicit acknowledgement
# (bound into the params hash at the preview; mode_control refuses with open_positions_ack_required without it)
ACK_OPEN_POSITIONS = Param("ack_open_positions", "bool", "Açık pozisyonları/emirleri bırakmayı onaylıyorum")
# Users whose sign-in proves who they are; an unprotected panel ("off" / "unprotected") can never change the mode.
PROTECTED_METHODS = ("komuta", "password")

REGISTRY: dict[str, Action] = {a.id: a for a in (
    Action("order.buy", "trade", "Alış emri", "action.order.buy", "money", "mt5.buy", _OPEN_PARAMS, telegram=("al",)),
    Action("order.sell", "trade", "Satış emri", "action.order.sell", "money", "mt5.sell", _OPEN_PARAMS,
           telegram=("sat",)),
    Action("position.close", "positions", "Pozisyonu kapat (tam veya kısmi)", "action.position.close", "low",
           "mt5.close", (TICKET, PERCENT), telegram=("kapat",)),
    Action("positions.close_symbol", "positions", "Sembolün pozisyonlarını kapat", "action.positions.close_symbol",
           "low", "mt5.close", (Param("symbol", "str", "Sembol", required=True, pattern=SYMBOL_RE), PERCENT),
           telegram=("kapat",)),
    Action("positions.close_all", "positions", "Tüm pozisyonları kapat", "action.positions.close_all", "low",
           "mt5.close_all", (SYMBOL,), telegram=("hepsinikapat",)),
    Action("position.modify", "positions", "SL/TP değiştir", "action.position.modify", "money", "mt5.modify",
           (TICKET, SL, TP), phrase_word="DEGISTIR", telegram=("sl", "tp")),
    Action("position.breakeven", "positions", "Başa baş (SL girişe)", "action.position.breakeven", "money",
           "mt5.breakeven", (Param("ticket", "int", "Ticket (boş = hepsi)", min=1, max=TICKET_MAX),
                             Param("buffer_points", "int", "Tampon (point)", min=0, max=100000, default=0)),
           phrase_word="BASABAS", telegram=("be",)),
    Action("order.cancel", "orders", "Bekleyen emri iptal et", "action.order.cancel", "low", "mt5.cancel", (TICKET,),
           telegram=("iptal",)),
    Action("bot.start", "automation", "EA botunu başlat", "action.bot.start", "money", "mt5.bot_start",
           (Param("name", "choice", "Bot", required=True, choices=_bot_names),
            Param("symbol", "str", "Sembol (boş = bot.yaml)", pattern=SYMBOL_RE),
            Param("timeframe", "choice", "Periyot (boş = bot.yaml)", choices=tuple(TIMEFRAMES))),
           phrase_word="BASLAT", telegram=("botbaslat",)),
    Action("bot.stop", "automation", "EA botunu durdur", "action.bot.stop", "low", "mt5.bot_stop",
           (Param("name", "choice", "Bot", required=True, choices=_bot_names),
            Param("close_positions", "bool", "Pozisyonlarını da kapat", default=False)), telegram=("botdurdur",)),
    Action("strategy.start", "automation", "Stratejiyi başlat", "action.strategy.start", "money",
           "mt5.strategy_start", (Param("name", "choice", "Strateji", required=True, choices=_strategy_names),),
           phrase_word="BASLAT", telegram=("strateji",)),
    Action("strategy.stop", "automation", "Stratejiyi durdur", "action.strategy.stop", "low", "mt5.strategy_stop",
           (Param("name", "choice", "Strateji", required=True, choices=_strategy_names),), telegram=("strateji",)),
    Action("market.price", "market", "Anlık fiyat", "action.market.price", "read", "mt5.price", (SYMBOL,),
           telegram=("fiyat",)),
    Action("risk.calc", "market", "Riskten lot hesapla (emir açmaz)", "action.risk.calc", "read", None,
           (SYMBOL, Param("sl", "float", "SL", required=True, min=0.0, max=MAX_PRICE),
            Param("risk_percent", "float", "Risk %", min=0.01, max=_max_risk),
            Param("price", "float", "Giriş fiyatı (boş = piyasa)", min=0.0, max=MAX_PRICE)), telegram=("risk",)),
    # Runtime mode switch (owner's decision): NOT a stack tool (tool=None) so no bridge/MCP/plugin path exists;
    # handled by mode_control.ModeControl (memory only, preconditions, TTL); live target needs the typed phrase.
    Action("mode.set", "system", "Modu değiştir (dry / demo / live)", "action.mode.set", "money", None,
           (MODE_TARGET, ACK_OPEN_POSITIONS), telegram=("mod",)),
    # Plain MT5 restart (header button; owner's decision): also NOT a stack tool, so no bridge/MCP/plugin/Telegram path
    # can restart MT5; mode_control.restart_terminal stops the units first (positions are never closed).
    Action("terminal.restart", "system", "MT5'i yeniden başlat", "action.terminal.restart", "low", None, ()),
)}

# Telegram commands that have a panel equivalent OUTSIDE the registry (read pages) or are intentionally not a panel
# action. ``tests/test_actions_api.py`` fails if a Telegram command is neither here nor in ``REGISTRY``.
READ_PAGE_EQUIVALENTS = {
    "pozisyonlar": "GET /ui/api/trading (İşlemler sayfası)",
    "bekleyen": "GET /ui/api/trading (İşlemler sayfası)",
    "bakiye": "GET /ui/api/overview (Genel bakış)",
    "mod": "GET /ui/api/overview + GET /ui/api/connection (durum); değiştirme: mode.set eylemi",
    "botlar": "GET /ui/api/units (Botlar sayfası)",
    "botdurum": "GET /ui/api/units (Botlar sayfası)",
    "otoislem": "GET /ui/api/overview account.terminal_trade_allowed + uzak ekran",
}
READ_TOOL_EQUIVALENTS = {
    "mt5.status": "GET /ui/api/overview",
    "mt5.account": "GET /ui/api/overview + GET /ui/api/connection",
    "mt5.positions": "GET /ui/api/trading",
    "mt5.orders": "GET /ui/api/trading",
    "mt5.bots": "GET /ui/api/units",
    "mt5.bot_status": "GET /ui/api/units",
    "mt5.strategies": "GET /ui/api/units",
    "mt5.autotrading": "GET /ui/api/overview (account.terminal_trade_allowed)",
}
EXCLUDED_COMMANDS = {
    "yardim": "Telegram help text; the panel is self-describing (GET /ui/api/actions lists every action).",
    "help": "built-in Telegram help.",
    "id": "built-in Telegram chat id; meaningless in the panel.",
    "start": "built-in Telegram greeting.",
}


# --------------------------------------------------------------------------- errors / helpers

class ActionError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra


def _err_body(code: str, message: str, **extra: Any) -> dict:
    return {"ok": False, "error": {"code": code, "message": redact(str(message))[:300], **extra}}


def _resp(status: int, body: dict) -> JSONResponse | dict:
    return body if status == 200 else JSONResponse(body, status_code=status)


def _bound(v, ctx) -> float | None:
    return v(ctx) if callable(v) else v


def params_hash(action_id: str, params: dict) -> str:
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=repr)
    return hashlib.sha256(f"{action_id}\n{canonical}".encode()).hexdigest()


def _summary(params: dict) -> str:
    """Short audit form of the validated params (all values are bounded numbers / charset-checked names)."""
    return redact(",".join(f"{k}={v}" for k, v in sorted(params.items())))[:200]


@dataclass
class Pending:
    user_id: str
    action_id: str
    digest: str
    tool: str
    args: dict
    stack_confirm_id: str
    phrase: str | None
    expires_at: float
    epoch: tuple = ()          # mode epoch at preview: a mode change in between refuses the confirm (mode_changed)


@dataclass
class ActionEngine:
    """Registry execution: validation, availability, two-step confirm, rate limit, audit. In memory only."""

    stack: Any
    trader: Any
    algo: Any
    clock: Callable[[], float] = time.monotonic
    ttl: float = CONFIRM_TTL_S
    rate_per_min: int = RATE_PER_MIN
    max_pending: int = MAX_PENDING
    pending: dict = field(default_factory=dict)
    calls: dict = field(default_factory=lambda: collections.defaultdict(collections.deque))

    # ------------------------------------------------------------------ audit / housekeeping
    def audit(self, stage: str, user: UIUser, action_id: str, params: dict | None, outcome: str) -> None:
        level = logging.INFO if stage == "preview" and outcome == "ok" else logging.WARNING
        log.log(level, "UI action %s user=%s action=%s params=%s -> %s", stage, redact(user.label)[:80],
                action_id[:40], _summary(params or {}), redact(outcome)[:80])

    def _purge(self, now: float) -> None:
        for cid in [c for c, p in self.pending.items() if now > p.expires_at]:
            del self.pending[cid]
        for uid in [u for u, q in self.calls.items() if not q]:
            del self.calls[uid]

    def _rate(self, user: UIUser) -> None:
        now = self.clock()
        q = self.calls[user.id]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.rate_per_min:
            raise ActionError(429, "rate_limited", f"çok fazla işlem isteği; dakikada en çok {self.rate_per_min} "
                                                   "/ too many actions, try again in a minute")
        q.append(now)

    # ------------------------------------------------------------------ validation
    def validate(self, action: Action, raw: Any) -> dict:
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ActionError(422, "invalid_params", "params bir JSON nesnesi olmalı / params must be an object")
        known = {p.name for p in action.params}
        for key in raw:
            if key not in known:
                shown = key if isinstance(key, str) and PARAM_KEY_RE.match(key) else "?"
                raise ActionError(422, "invalid_params", f"bu eylemde '{shown}' alanı yok / unknown field")
        out: dict = {}
        for p in action.params:
            v = raw.get(p.name)
            if v is None or v == "":
                if p.required:
                    raise ActionError(422, "invalid_params", f"{p.label}: zorunlu / required")
                if p.default is not None:
                    out[p.name] = p.default
                continue
            out[p.name] = self._coerce(p, v)
        return out

    def _coerce(self, p: Param, v: Any) -> Any:
        bad = ActionError(422, "invalid_params", f"{p.label}: geçersiz değer / invalid value")
        if p.type == "bool":
            if not isinstance(v, bool):
                raise bad
            return v
        if p.type in ("int", "float"):
            if isinstance(v, bool):
                raise bad
            try:
                if p.type == "int":
                    if isinstance(v, float) and not v.is_integer():
                        raise ValueError
                    num: float = int(v) if not isinstance(v, str) else int(v.strip().lstrip("#"))
                else:
                    num = float(str(v).replace(",", ".")) if isinstance(v, str) else float(v)
            except (TypeError, ValueError):
                raise bad from None
            if isinstance(num, float) and not math.isfinite(num):
                raise bad
            lo, hi = _bound(p.min, self), _bound(p.max, self)
            if (lo is not None and num < lo) or (hi is not None and num > hi):
                rng = f"{lo if lo is not None else '-∞'} … {hi if hi is not None else '∞'}"
                raise ActionError(422, "invalid_params", f"{p.label}: {rng} aralığında olmalı / out of range")
            return num
        if not isinstance(v, str):
            raise bad
        v = v.strip()
        if p.type == "choice":
            choices = p.choices(self) if callable(p.choices) else p.choices
            if p.name == "timeframe":
                v = v.upper()
            if v not in (choices or ()):
                raise bad
            return v
        if p.pattern is not None and not p.pattern.match(v):
            raise bad
        return v

    # ------------------------------------------------------------------ mode epoch / protection
    @property
    def modes(self):
        return getattr(self.stack, "mode_control", None)

    def _epoch(self) -> tuple:
        m = self.modes
        return m.epoch_key() if m is not None else (0, self.trader.settings.effective_mode)

    @staticmethod
    def protected(user: UIUser | None) -> bool:
        return user is not None and getattr(user, "method", None) in PROTECTED_METHODS

    def _mode_refusal(self, params: dict | None, user: UIUser | None) -> tuple[str, str, dict] | None:
        m = self.modes
        if m is None:
            return "unavailable", "mod değiştirme bu kurulumda yok / mode switch unavailable", {}
        if not self.protected(user):
            return m.check("dry", channel="panel", protected=False)
        if params and params.get("mode"):
            return m.check(params["mode"], channel="panel", protected=True)
        return None

    def _restart_refusal(self, user: UIUser | None) -> tuple[str, str, dict] | None:
        m = self.modes
        if m is None:
            return "unavailable", "MT5 yeniden başlatma bu kurulumda yok / MT5 restart unavailable", {}
        return m.restart_check(channel="panel", protected=self.protected(user))

    # ------------------------------------------------------------------ availability (mode / EA / kill-switch)
    def _killed_cleanup(self) -> list[str]:
        """Units whose kill-switch fired and whose positions are still open (cleanup in progress)."""
        out = []
        for u in self.algo.status()["units"]:
            if u["state"] == "killed" and u.get("positions"):
                out.append(u["name"])
        return out

    def refusal(self, action: Action, params: dict | None = None, user: UIUser | None = None) -> tuple[str, str] | None:
        """``(code, Turkish reason)`` when the action cannot run now, else ``None``. Uses the core's own guards."""
        if action.id == "mode.set":
            ref = self._mode_refusal(params, user)
            return (ref[0], ref[1]) if ref else None
        if action.id == "terminal.restart":
            ref = self._restart_refusal(user)
            return (ref[0], ref[1]) if ref else None
        try:
            if action.risk == "read":
                if not self.trader.ea_online():  # prices come from the EA in every mode
                    return "ea_offline", "EA bağlı değil; fiyat okunamaz / EA is offline"
                return None
            if action.id in ("bot.start", "bot.stop") and not self.algo.bots:
                return "unavailable", "tanımlı EA botu yok (experts/<ad>/bot.yaml) / no bots defined"
            if action.id in ("strategy.start", "strategy.stop") and not self.algo.strategies:
                return "unavailable", "tanımlı strateji yok (strategies/*.py) / no strategies defined"
            if action.id in ("bot.stop", "strategy.stop"):
                return None  # stopping is risk-reducing and works without the trading guard (same as Telegram)
            if action.id == "bot.start":
                self.algo.guard_start("bot")
            elif action.id == "strategy.start":
                self.algo.guard_start("strategy")
            else:
                self.trader.guard_trading()
        except ToolError as exc:
            return exc.code, exc.message
        if action.id in ("order.buy", "order.sell"):
            killed = self._killed_cleanup()
            if killed:
                return "kill_switch", (f"kill-switch tetiklendi ({', '.join(killed)}); pozisyonları kapanana kadar "
                                       "panelden yeni emir açılmaz / kill-switch cleanup in progress")
        if action.id in ("bot.start", "strategy.start") and params and params.get("name"):
            name = params["name"]
            try:
                why = self.algo.breach(name)
            except ToolError:
                why = None
            if why:
                return "kill_switch", f"{name}: kill-switch koşulu sürüyor ({why}); başlatılamaz / limit still breached"
            st = self.algo.state.get(name, {}).get("state")
            if st == "killed" and name in self._killed_cleanup():
                return "kill_switch", f"{name}: kill-switch kapanışı sürüyor; başlatılamaz / kill-switch cleanup running"
        return None

    def live(self) -> bool:
        return self.trader.settings.effective_mode == "live"

    def describe(self, user: UIUser | None = None) -> dict:
        actions = []
        for a in REGISTRY.values():
            ref = self.refusal(a, None, user)
            extra: dict = {}
            if a.id == "mode.set" and self.modes is not None:
                # per target: dry/demo always possible (protected panel), live only when its preconditions hold
                extra = {"mode": self.modes.info(),
                         "mode_targets": self.modes.targets(channel="panel", protected=self.protected(user))}
            actions.append({**extra,
                "id": a.id, "group": a.group, "label": a.label, "label_key": a.label_key, "risk": a.risk,
                "needs_confirm": a.needs_confirm,
                "live_phrase_required": (a.risk == "money" and self.live()) if a.id != "mode.set" else False,
                "available": ref is None, "unavailable_code": ref[0] if ref else None,
                "unavailable_reason": redact(ref[1])[:300] if ref else None,
                "params": [{"name": p.name, "type": p.type, "label": p.label, "required": p.required,
                            "min": _bound(p.min, self), "max": _bound(p.max, self),
                            "choices": list(p.choices(self) if callable(p.choices) else p.choices)
                            if p.choices is not None else None, "default": p.default} for p in a.params],
            })
        return {"ok": True, "mode": self.trader.settings.effective_mode, "live": self.live(), "actions": actions,
                "limits": {"confirm_ttl_s": int(self.ttl), "rate_per_min": self.rate_per_min,
                           "max_pending": self.max_pending}}

    # ------------------------------------------------------------------ tool args / sanity / phrase
    async def _price_sanity(self, symbol: str | None, values: dict) -> None:
        """Typo guard: every given price/SL/TP must be within PRICE_BAND of a FRESH quote. Fail safe: when a value
        is given and no quote can be obtained (stale, unwatched, EA offline, unknown symbol), refuse (``no_quote``)."""
        if not any(values.values()):
            return  # market order / nothing to check
        q = await self.trader.get_quote(symbol) if symbol else None  # asks the EA, waits up to PRICE_WAIT_S
        try:
            bid, ask = (float(q.get("bid") or 0), float(q.get("ask") or 0)) if q else (0.0, 0.0)
        except (TypeError, ValueError):
            bid = ask = 0.0
        if bid <= 0 or ask <= 0:
            raise ActionError(409, "no_quote", "güncel fiyat alınamadı; fiyat/SL/TP kontrol edilemediği için işlem "
                                               "reddedildi (EA bağlı mı, sembol doğru mu?) / no fresh quote, price "
                                               "could not be checked")
        mid = (bid + ask) / 2
        for name, v in values.items():
            if v and not (mid * (1 - PRICE_BAND) <= float(v) <= mid * (1 + PRICE_BAND)):
                raise ActionError(422, "invalid_params", f"{name.upper()} {float(v):g} piyasadan ({mid:g}) çok uzak; "
                                                         "yazım hatası mı? / price far from market")

    def tool_args(self, action: Action, params: dict) -> dict:
        a = action.id
        if a in ("order.buy", "order.sell"):
            args = {k: params[k] for k in ("symbol", "price", "volume", "sl", "tp", "risk_percent") if k in params}
            args["order_type"] = params.get("order_type", "auto")
            if "volume" in args and "risk_percent" in args:
                raise ActionError(422, "invalid_params", "lot ve risk birlikte verilmez / give volume or risk_percent")
            return args
        if a == "position.close":
            return {"ticket": params["ticket"], "percent": params.get("percent", 100.0)}
        if a == "positions.close_symbol":
            return {"symbol": params["symbol"], "percent": params.get("percent", 100.0)}
        if a == "position.modify":
            if "sl" not in params and "tp" not in params:
                raise ActionError(422, "invalid_params", "SL veya TP ver (0 = kaldır) / give sl or tp")
            return dict(params)
        return dict(params)

    async def _prepare(self, action: Action, params: dict, args: dict) -> tuple[dict, str | None]:
        """Order planning (same as Telegram ``open_cmd``): fix limit/stop now, compute the live phrase."""
        if action.id in ("order.buy", "order.sell"):
            side = "buy" if action.id == "order.buy" else "sell"
            await self._sanity_for(action, args)
            planned = await self.trader.plan_open(side, args.get("symbol"), args.get("price"), args.get("volume"),
                                                  args.get("sl"), args.get("tp"), args.get("risk_percent"),
                                                  args.get("order_type", "auto"))
            if args.get("price") is not None:
                args["order_type"] = planned["payload"]["order"]
            p = planned["payload"]
            return args, f"{p['symbol']} {side.upper()} {float(p['volume']):g}"
        await self._sanity_for(action, args)
        return args, action.phrase_word

    async def _sanity_for(self, action: Action, args: dict) -> None:
        """Typo guard on the tool args (preview: just validated; confirm: the STORED args, never the client's)."""
        if action.id in ("order.buy", "order.sell"):
            sym = self.trader.resolve_symbol(args.get("symbol"))
            await self._price_sanity(sym, {k: args.get(k) for k in ("price", "sl", "tp")})
        elif action.id == "position.modify":
            target = self.trader.find_position(args["ticket"]) or self.trader.find_order(args["ticket"]) or {}
            await self._price_sanity(target.get("symbol"), {k: args.get(k) for k in ("sl", "tp")})

    # ------------------------------------------------------------------ the two steps
    async def preview(self, user: UIUser, action_id: str, raw: Any) -> tuple[int, dict]:
        action = REGISTRY.get(action_id)
        if action is None:
            return 404, _err_body("unknown_action", "bilinmeyen eylem / unknown action")
        params: dict | None = None
        try:
            self._rate(user)
            params = self.validate(action, raw)
            if action.id == "mode.set":
                return await self._preview_mode(user, action, params)
            if action.id == "terminal.restart":
                return await self._preview_restart(user, action)
            ref = self.refusal(action, params)
            if ref:
                raise ActionError(409, ref[0], ref[1])
            args = self.tool_args(action, params)
            if not action.needs_confirm:
                return 200, await self._read(user, action, params, args)
            now = self.clock()
            self._purge(now)
            if sum(1 for p in self.pending.values() if p.user_id == user.id) >= self.max_pending:
                raise ActionError(429, "too_many_pending", f"en çok {self.max_pending} bekleyen onay olabilir; "
                                                           "önce onaylayın ya da bekleyin / too many open confirmations")
            args, phrase = await self._prepare(action, params, args)
            with human_channel("panel"):  # a person's own order: no SL requirement (origin.py)
                res = await self.stack.call(action.tool, args, allow_shortcut=False)
            if not res.get("needs_confirmation"):
                err = res.get("error") or {}
                raise ActionError(409, err.get("code") or "failed", err.get("message") or "önizleme yapılamadı")
        except ActionError as exc:
            self.audit("refused", user, action_id, params, exc.code)
            return exc.status, _err_body(exc.code, exc.message, **exc.extra)
        except ToolError as exc:
            self.audit("refused", user, action_id, params, exc.code)
            return 409, _err_body(exc.code, exc.message)
        live_phrase = phrase if (action.risk == "money" and self.live()) else None
        confirm_id = "uc_" + secrets.token_urlsafe(24)
        self.pending[confirm_id] = Pending(user.id, action.id, params_hash(action.id, params), action.tool, args,
                                           res["confirm_id"], live_phrase, self.clock() + self.ttl, self._epoch())
        self.audit("preview", user, action_id, params, "ok")
        text = res.get("preview")
        return 200, {"ok": True, "action": action.id, "needs_confirmation": True, "confirm_id": confirm_id,
                     "expires_in": int(self.ttl), "live_phrase_required": live_phrase is not None,
                     "live_phrase": live_phrase,
                     "preview": {"title": action.label, "text": text if isinstance(text, str) else json.dumps(
                         text, ensure_ascii=False), "params": params, "mode": self.trader.settings.effective_mode,
                         "risk": action.risk}}

    async def confirm(self, user: UIUser, action_id: str, body: Any) -> tuple[int, dict]:
        action = REGISTRY.get(action_id)
        if action is None:
            return 404, _err_body("unknown_action", "bilinmeyen eylem / unknown action")
        if not isinstance(body, dict):
            return 400, _err_body("bad_request", "body must be a JSON object")
        confirm_id, typed = body.get("confirm_id"), body.get("typed")
        if not isinstance(confirm_id, str) or not 1 <= len(confirm_id) <= 200:
            return 400, _err_body("bad_request", "confirm_id gerekli / confirm_id required")
        if typed is not None and (not isinstance(typed, str) or len(typed) > 100):
            return 400, _err_body("bad_request", "typed must be a short string")
        pending: Pending | None = None
        try:
            self._rate(user)
            if not action.needs_confirm:
                raise ActionError(400, "not_confirmable", "bu eylem onay gerektirmez / action needs no confirmation")
            # ownership first, WITHOUT consuming: a foreign user's attempt neither learns nor burns the id
            pending = self.pending.get(confirm_id)
            if pending is None or not secrets.compare_digest(str(pending.user_id).encode(), str(user.id).encode()):
                raise ActionError(409, "confirm_unknown", "onay kimliği bilinmiyor ya da kullanıldı / unknown or used")
            if pending.action_id != action.id:
                raise ActionError(409, "confirm_mismatch", "onay başka bir eylem için / issued for another action")
            self.pending.pop(confirm_id, None)  # the owner's attempt is single use from here on (also when refused)
            if self.clock() > pending.expires_at:
                raise ActionError(409, "confirm_expired", "onay süresi doldu; yeniden önizleyin / expired")
            if "params" in body:
                params = self.validate(action, body.get("params"))
                if not secrets.compare_digest(params_hash(action.id, params), pending.digest):
                    raise ActionError(409, "confirm_mismatch", "parametreler önizlemeden farklı / params changed")
            if pending.epoch and pending.epoch != self._epoch():
                raise ActionError(409, "mode_changed", "mod önizlemeden sonra değişti; yeniden önizleyin")
            if action.id == "mode.set":
                return await self._confirm_mode(user, action, pending, typed)
            if action.id == "terminal.restart":
                return await self._confirm_restart(user, action)
            if pending.phrase is not None:
                if not self.live():
                    raise ActionError(409, "mode_changed", "mod önizlemeden sonra değişti; yeniden önizleyin")
                if typed is None:
                    raise ActionError(409, "phrase_required", f"canlı mod: onay için '{pending.phrase}' yazın")
                if " ".join(typed.split()).upper() != pending.phrase.upper():
                    raise ActionError(409, "phrase_mismatch", "yazılan ifade eşleşmedi; işlem yapılmadı / phrase "
                                                              "mismatch, nothing executed")
            elif action.risk == "money" and self.live():
                raise ActionError(409, "mode_changed", "mod önizlemeden sonra değişti; yeniden önizleyin")
            if action.id in ("order.buy", "order.sell"):
                ref = self.refusal(action)  # kill-switch may have fired between the two steps
                if ref:
                    raise ActionError(409, ref[0], ref[1])
            # the market may have moved / the quote may be gone since the preview: re-check the STORED args against a
            # freshly fetched quote. The id is already spent (strict single use, also on a temporary no_quote gap).
            await self._sanity_for(action, pending.args)
        except ActionError as exc:
            self.audit("refused", user, action_id, None, exc.code)
            return exc.status, _err_body(exc.code, exc.message, **exc.extra)
        with human_channel("panel"):
            res = await self.stack.call(pending.tool, pending.args, confirm_id=pending.stack_confirm_id)
        summary = _summary({k: v for k, v in pending.args.items()})
        if res.get("ok"):
            log.warning("UI action confirm user=%s action=%s params=%s -> ok", redact(user.label)[:80], action.id,
                        summary)
            return 200, {"ok": True, "action": action.id, "result": res.get("result")}
        err = res.get("error") or {}
        code = err.get("code") or "failed"
        log.warning("UI action confirm user=%s action=%s params=%s -> %s%s", redact(user.label)[:80], action.id,
                    summary, code, " (outcome unknown)" if err.get("outcome_unknown") else "")
        if err.get("outcome_unknown"):
            return 504, _err_body(code, err.get("message") or "sonuç bilinmiyor", outcome_unknown=True)
        return 409, _err_body(code, err.get("message") or "işlem yapılamadı / failed")

    # ------------------------------------------------------------------ mode.set (no stack tool; mode_control.py)
    async def _preview_mode(self, user: UIUser, action: Action, params: dict) -> tuple[int, dict]:
        """Raises ActionError on refusal (caught by ``preview``)."""
        ref = self._mode_refusal(params, user)
        if ref:
            raise ActionError(409, ref[0], ref[1], **ref[2])
        now = self.clock()
        self._purge(now)
        if sum(1 for p in self.pending.values() if p.user_id == user.id) >= self.max_pending:
            raise ActionError(429, "too_many_pending", f"en çok {self.max_pending} bekleyen onay olabilir; "
                                                       "önce onaylayın ya da bekleyin / too many open confirmations")
        from .mode_control import LIVE_PHRASE

        target = params["mode"]
        info = self.modes.preview(target)
        phrase = LIVE_PHRASE if target == "live" else None
        confirm_id = "uc_" + secrets.token_urlsafe(24)
        self.pending[confirm_id] = Pending(user.id, action.id, params_hash(action.id, params), "", dict(params), "",
                                           phrase, now + self.ttl, self._epoch())
        self.audit("preview", user, action.id, params, "ok")
        return 200, {"ok": True, "action": action.id, "needs_confirmation": True, "confirm_id": confirm_id,
                     "expires_in": int(self.ttl), "live_phrase_required": phrase is not None, "live_phrase": phrase,
                     "preview": {"title": action.label, "text": info["text"], "params": params,
                                 "mode": self.trader.settings.effective_mode, "risk": action.risk,
                                 "mode_change": {k: v for k, v in info.items() if k != "text"}}}

    async def _confirm_mode(self, user: UIUser, action: Action, pending: Pending, typed: str | None) -> tuple[int, dict]:
        from .mode_control import normalize_phrase

        try:
            if pending.phrase is not None:
                if typed is None:
                    raise ActionError(409, "phrase_required", f"canlıya geçiş: onay için '{pending.phrase}' yazın")
                if normalize_phrase(typed) != normalize_phrase(pending.phrase):
                    raise ActionError(409, "phrase_mismatch", "yazılan ifade eşleşmedi; mod değişmedi / phrase "
                                                              "mismatch, mode unchanged")
            try:
                info = self.modes.apply(pending.args["mode"], actor=f"panel:{redact(user.label)[:60]}",
                                        channel="panel", protected=self.protected(user), expect_epoch=pending.epoch,
                                        ack_open_positions=pending.args.get("ack_open_positions") is True)
            except ToolError as exc:
                raise ActionError(409, exc.code, exc.message) from None
        except ActionError as exc:
            self.audit("refused", user, action.id, pending.args, exc.code)
            return exc.status, _err_body(exc.code, exc.message, **exc.extra)
        log.warning("UI action confirm user=%s action=%s params=%s -> ok", redact(user.label)[:80], action.id,
                    _summary(pending.args))
        return 200, {"ok": True, "action": action.id, "result": info}

    # ------------------------------------------------------------------ terminal.restart (no stack tool; mode_control.py)
    async def _preview_restart(self, user: UIUser, action: Action) -> tuple[int, dict]:
        """Raises ActionError on refusal (caught by ``preview``)."""
        ref = self._restart_refusal(user)
        if ref:
            raise ActionError(409, ref[0], ref[1], **ref[2])
        now = self.clock()
        self._purge(now)
        if sum(1 for p in self.pending.values() if p.user_id == user.id) >= self.max_pending:
            raise ActionError(429, "too_many_pending", f"en çok {self.max_pending} bekleyen onay olabilir; "
                                                       "önce onaylayın ya da bekleyin / too many open confirmations")
        info = self.modes.restart_preview()
        confirm_id = "uc_" + secrets.token_urlsafe(24)
        self.pending[confirm_id] = Pending(user.id, action.id, params_hash(action.id, {}), "", {}, "", None,
                                           now + self.ttl, self._epoch())
        self.audit("preview", user, action.id, {}, "ok")
        return 200, {"ok": True, "action": action.id, "needs_confirmation": True, "confirm_id": confirm_id,
                     "expires_in": int(self.ttl), "live_phrase_required": False, "live_phrase": None,
                     "preview": {"title": action.label, "text": info["text"], "params": {},
                                 "mode": self.trader.settings.effective_mode, "risk": action.risk,
                                 "mode_change": {k: v for k, v in info.items() if k != "text"}}}

    async def _confirm_restart(self, user: UIUser, action: Action) -> tuple[int, dict]:
        try:
            try:
                info = self.modes.restart_terminal(actor=f"panel:{redact(user.label)[:60]}", channel="panel",
                                                   protected=self.protected(user))
            except ToolError as exc:
                raise ActionError(409, exc.code, exc.message) from None
        except ActionError as exc:
            self.audit("refused", user, action.id, {}, exc.code)
            return exc.status, _err_body(exc.code, exc.message, **exc.extra)
        log.warning("UI action confirm user=%s action=%s -> ok", redact(user.label)[:80], action.id)
        return 200, {"ok": True, "action": action.id, "result": info}

    async def _read(self, user: UIUser, action: Action, params: dict, args: dict) -> dict:
        if action.id == "risk.calc":
            from .commands import risk_plan

            result = await risk_plan(self.trader, args.get("symbol"), float(args["sl"]), args.get("risk_percent"),
                                     args.get("price"))
        else:
            res = await self.stack.call(action.tool, args)
            if not res.get("ok"):
                err = res.get("error") or {}
                raise ActionError(409, err.get("code") or "failed", err.get("message") or "okunamadı")
            result = res.get("result")
        self.audit("read", user, action.id, params, "ok")
        return {"ok": True, "action": action.id, "result": result}

    # ------------------------------------------------------------------ legacy routes (/positions/..., /units/...)
    async def legacy(self, user: UIUser, action_id: str, params: dict, body: Any) -> tuple[int, dict]:
        """The original per-route two-step (risk-reducing only): no ``confirm_id`` -> preview, with -> run.

        Same engine (user/params binding, single use, rate limit, audit); the response keeps the old shape."""
        if REGISTRY[action_id].risk != "low":
            raise RuntimeError("legacy routes are risk-reducing only")
        confirm_id = body.get("confirm_id") if isinstance(body, dict) else None
        if confirm_id is not None and (not isinstance(confirm_id, str) or len(confirm_id) > 200):
            return 400, _err_body("bad_request", "invalid confirm_id")
        if not confirm_id:
            status, out = await self.preview(user, action_id, params)
            if status == 200:
                out = {"ok": True, "needs_confirmation": True, "confirm_id": out["confirm_id"],
                       "preview": out["preview"]["text"], "expires_in": out["expires_in"]}
            return status, out
        return await self.confirm(user, action_id, {"confirm_id": confirm_id, "params": params})


# --------------------------------------------------------------------------- router

def build_actions_router(engine: ActionEngine, router: APIRouter | None = None) -> APIRouter:
    """``GET /actions`` (registry), ``POST /actions/{id}`` (preview or read), ``POST /actions/{id}/confirm``.

    Registered on ``router`` when given (the panel's main router, so every endpoint is listed in one place)."""
    router = router if router is not None else APIRouter()

    async def _body(request: Request) -> Any:
        raw = await request.body()
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return None

    @router.get("/actions")
    async def list_actions(user: UIUser = Depends(current_user)):
        return engine.describe(user)

    @router.post("/actions/{action_id}")
    async def preview_action(action_id: str, request: Request, user: UIUser = Depends(current_user)):
        if action_id not in REGISTRY:
            return _resp(404, _err_body("unknown_action", "bilinmeyen eylem / unknown action"))
        body = await _body(request)
        if not isinstance(body, dict):
            return _resp(400, _err_body("bad_request", "body must be a JSON object"))
        extra = [k for k in body if k != "params"]
        if extra:
            return _resp(422, _err_body("invalid_params", "yalnız 'params' alanı kabul edilir / only 'params'"))
        status, out = await engine.preview(user, action_id, body.get("params"))
        return _resp(status, out)

    @router.post("/actions/{action_id}/confirm")
    async def confirm_action(action_id: str, request: Request, user: UIUser = Depends(current_user)):
        if action_id not in REGISTRY:
            return _resp(404, _err_body("unknown_action", "bilinmeyen eylem / unknown action"))
        body = await _body(request)
        if isinstance(body, dict) and [k for k in body if k not in ("confirm_id", "typed", "params")]:
            return _resp(422, _err_body("invalid_params", "yalnız confirm_id, typed, params / unknown field"))
        status, out = await engine.confirm(user, action_id, body)
        return _resp(status, out)

    return router


__all__ = ["REGISTRY", "READ_PAGE_EQUIVALENTS", "READ_TOOL_EQUIVALENTS", "EXCLUDED_COMMANDS", "FORBIDDEN_NAMES", "ActionEngine",
           "build_actions_router", "params_hash", "CONFIRM_TTL_S", "RATE_PER_MIN", "MAX_PENDING"]
