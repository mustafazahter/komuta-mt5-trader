"""Algo layer (design §8b): hosted MT5 Expert Advisors ("bots") and Python strategies, both behind one guard.

* Bots: ``experts/<name>/bot.yaml`` (+ EA file, optional ``.set``). Started on their own chart by the bridge EA
  (``ATTACH_EA`` = ChartOpen + ChartApplyTemplate with a template generated here), stopped with ``DETACH_EA``.
* Strategies: ``strategies/*.py`` with ``@strategy(name, symbols, timeframe)`` and ``on_bar(ctx, bars)``; bars come
  from the EA (``GET_BARS``), orders go through the same queue, MODE guards and risk rules as everything else.
* Guard (cannot be raised above the core settings): per-unit magic, max lot, max open positions, daily loss limit.
  On breach -> kill-switch: stop the unit, close/cancel its magic's positions/orders, emit ``bot.killed`` +
  ``order.error``, notify Telegram. EA silent -> units are considered stopped; charts found later are detached.
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import logging
import os
import re
import sys
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from stack_kit import ToolError, env_float, env_int, env_str

from .origin import EA_BOT_SL_NOTE, check_finite, check_sl_band, forbid_sl_removal, open_reference
from .origin import require_sl as _require_sl

log = logging.getLogger("mt5_trader.algo")

TIMEFRAMES = {"M1": (0, 1), "M5": (0, 5), "M15": (0, 15), "M30": (0, 30), "H1": (1, 1), "H4": (1, 4),
              "D1": (2, 1), "W1": (3, 1), "MN1": (4, 1)}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
FOLDER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")     # same rule as deploy/mt5/install-bots.sh
INPUT_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MAX_STRATEGY_ERRORS = 3
START_TIMEOUT_S = 60          # ATTACH_EA must be confirmed (ea_verified / chart report) within this
DETACH_RETRY_S = 60           # reconcile re-sends DETACH_EA after this
CLOSE_RETRY_BASE_S = 5        # kill-switch CLOSE_ALL retry backoff (5, 10, 20 ... 300 s)


# =========================================================================== limits

@dataclass
class Limits:
    max_lot: float
    max_positions: int
    daily_loss_percent: float

    def describe(self) -> str:
        return (f"azami lot {self.max_lot:g} · azami açık pozisyon {self.max_positions} · "
                f"günlük zarar sınırı %{self.daily_loss_percent:g} (bakiye)")


def global_limits(settings) -> Limits:
    """Ceilings from the environment; bot.yaml / strategy limits can only be LOWER."""
    return Limits(
        max_lot=min(env_float("BOT_MAX_LOT", settings.max_lot), settings.max_lot),
        max_positions=max(1, env_int("BOT_MAX_POSITIONS", 3)),
        daily_loss_percent=max(0.1, env_float("BOT_DAILY_LOSS_PERCENT", 3.0)),
    )


def clamp_limits(requested: dict | None, ceiling: Limits) -> Limits:
    req = requested or {}

    def num(key: str, default: float) -> float:
        try:
            v = float(req.get(key, default))
        except (TypeError, ValueError):
            raise ToolError(f"limits.{key} sayı olmalı", code="invalid_bot") from None
        if not (v > 0) or v != v or v == float("inf"):
            raise ToolError(f"limits.{key} pozitif sonlu sayı olmalı", code="invalid_bot")
        return v

    return Limits(
        max_lot=min(num("max_lot", ceiling.max_lot), ceiling.max_lot),
        max_positions=int(min(num("max_positions", ceiling.max_positions), ceiling.max_positions)),
        daily_loss_percent=min(num("daily_loss_percent", ceiling.daily_loss_percent), ceiling.daily_loss_percent),
    )


# =========================================================================== bots (hosted EAs)

@dataclass
class BotSpec:
    name: str
    ea_file: str
    symbol: str
    timeframe: str
    magic: int
    inputs: dict = field(default_factory=dict)
    preset: str | None = None
    limits: dict = field(default_factory=dict)
    folder: str = ""
    description: str = ""
    preset_inputs: dict = field(default_factory=dict)

    @property
    def expert_name(self) -> str:
        return self.ea_file.rsplit(".", 1)[0]

    def effective_inputs(self) -> dict:
        """Preset (.set) values first, bot.yaml ``inputs`` override them."""
        return {**self.preset_inputs, **self.inputs}


def check_input_value(key: str, value: Any) -> Any:
    """Inputs go verbatim into the chart template: scalars only, no line breaks or tag characters."""
    if not INPUT_KEY_RE.match(str(key)):
        raise ValueError(f"invalid input name {key!r}")
    if isinstance(value, bool) or isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            raise ValueError(f"input {key}: not a finite number")
        return value
    if isinstance(value, str):
        if any(c in value for c in "\r\n<>") or len(value) > 256:
            raise ValueError(f"input {key}: line breaks, '<' and '>' are not allowed (max 256 chars)")
        return value
    raise ValueError(f"input {key}: only scalar values (text, number, true/false)")


def parse_set_file(path: Path) -> dict:
    """MT5 preset (.set): ``Name=value`` or ``Name=value||start||step||stop||Y/N`` lines; ';' comments.
    UTF-16 (with BOM) or UTF-8/ANSI."""
    raw = path.read_bytes()
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
    out: dict = {}
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if not line or line.startswith(";") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split("||", 1)[0].strip()
        out[key.strip()] = check_input_value(key.strip(), value)
    return out


def _load_yaml(path: Path) -> dict:
    import yaml  # PyYAML (runtime dependency of mt5-trader)

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("bot.yaml must be a mapping")
    return data


def experts_dirs() -> list[Path]:
    raw = env_str("EXPERTS_DIRS", "experts") or "experts"
    return [Path(p) for p in raw.split(os.pathsep) if p.strip()]


def load_bots(dirs: list[Path] | None = None) -> tuple[dict[str, BotSpec], list[dict]]:
    """Read every ``<dir>/<name>/bot.yaml``. Returns (bots, errors). Later dirs override earlier ones."""
    bots: dict[str, BotSpec] = {}
    errors: list[dict] = []
    for base in dirs if dirs is not None else experts_dirs():
        if not base.is_dir():
            continue
        for yml in sorted(base.glob("*/bot.yaml")):
            folder = yml.parent.name
            try:
                if not FOLDER_RE.match(folder):
                    raise ValueError(f"folder name {folder!r}: only A-Z a-z 0-9 _ - (install-bots.sh skips it)")
                d = _load_yaml(yml)
                if d.get("enabled") is False:
                    continue
                name = str(d.get("name") or folder)
                if not NAME_RE.match(name):
                    raise ValueError(f"name {name!r}: a-z, 0-9, '_' '-' (max 32)")
                tf = str(d.get("timeframe", "H1")).upper()
                if tf not in TIMEFRAMES:
                    raise ValueError(f"timeframe {tf!r}: one of {', '.join(TIMEFRAMES)}")
                ea_file = str(d.get("ea_file") or "")
                if not re.fullmatch(r"[A-Za-z0-9_.-]+\.(ex5|mq5)", ea_file):
                    raise ValueError("ea_file must be a file name like MyEA.ex5 (in the same folder)")
                magic = int(d.get("magic"))
                if magic <= 0:
                    raise ValueError("magic must be a positive integer")
                inputs = d.get("inputs") or {}
                if not isinstance(inputs, dict):
                    raise ValueError("inputs must be a mapping")
                inputs = {str(k): check_input_value(str(k), v) for k, v in inputs.items()}
                preset = d.get("preset")
                preset_inputs: dict = {}
                if preset is not None:
                    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.set", str(preset)):
                        raise ValueError("preset must be a .set file name in the same folder")
                    set_path = yml.parent / str(preset)
                    if not set_path.is_file():
                        raise ValueError(f"preset file {preset} not found next to bot.yaml")
                    preset_inputs = parse_set_file(set_path)
                limits = d.get("limits") or {}
                if not isinstance(limits, dict):
                    raise ValueError("limits must be a mapping")
                bots[name] = BotSpec(name=name, ea_file=ea_file, symbol=str(d.get("symbol") or ""), timeframe=tf,
                                     magic=magic, inputs=inputs,
                                     preset=str(preset) if preset else None, limits=limits, folder=folder,
                                     description=str(d.get("description") or ""), preset_inputs=preset_inputs)
            except Exception as exc:  # a broken bot.yaml never breaks the service
                errors.append({"bot": f"{base}/{folder}", "error": f"{type(exc).__name__}: {exc}"[:300]})
                log.error("bot %s/%s skipped: %s", base, folder, exc)
    return bots, errors


def build_template(bot: BotSpec, symbol: str, timeframe: str) -> str:
    """MT5 chart template (.tpl) that loads ``bot``'s EA with its inputs.

    NOT VERIFIED against a live terminal: the field set follows templates saved by MT5 (``<chart>`` with symbol and
    period, ``<expert>`` with name/path/expertmode and ``<inputs>``); check the EA log on first start (docs/ADD-EA.md).
    """
    ptype, psize = TIMEFRAMES[timeframe]
    stem = bot.ea_file.rsplit(".", 1)[0]
    lines = [
        "<chart>",
        f"symbol={symbol}",
        f"period_type={ptype}",
        f"period_size={psize}",
        "digits=5",
        "<expert>",
        f"name={stem}",
        f"path=Experts\\KomutaBots\\{bot.folder}\\{stem}.ex5",
        "expertmode=5",  # 1 = enabled, 4 = allow algo trading (live trading)
        "<inputs>",
        *[f"{k}={'true' if v is True else 'false' if v is False else v}"
          for k, v in ((k, check_input_value(k, v)) for k, v in bot.effective_inputs().items())],
        "</inputs>",
        "</expert>",
        "</chart>",
    ]
    return "\r\n".join(lines) + "\r\n"


MAX_BOT_CHARTS = 8   # same cap as the EA (MAX_BOT_CHARTS)


def template_problem(template: str, expert: str, magic: int) -> str | None:
    """Same rule as the EA's TemplateMatches: the template must load ``expert`` (``name=<expert>``) and every input
    whose name contains "magic" must equal the declared ``magic``. Returns the problem or None."""
    if not expert:
        return "bot EA adı boş / empty expert name"
    name_ok, in_inputs = False, False
    for raw in template.split("\n"):
        ln = raw.strip()
        if ln == f"name={expert}":
            name_ok = True
        if ln in ("<inputs>", "</inputs>"):
            in_inputs = ln == "<inputs>"
            continue
        if in_inputs and "=" in ln and not ln.startswith("="):
            key, _, val = ln.partition("=")
            if "magic" in key.lower():
                try:
                    same = int(val) == int(magic)
                except ValueError:
                    same = False
                if not same:
                    return f"girdi {key}={val} beyan edilen magic {magic} ile aynı değil / input does not match magic"
    return None if name_ok else f"şablon {expert} EA'sını yüklemiyor / template does not load the expert"


# =========================================================================== strategies

@dataclass
class StrategyDef:
    name: str
    symbols: list[str]
    timeframe: str
    func: Callable[..., Any]
    magic: int
    bars: int = 100
    limits: dict = field(default_factory=dict)
    description: str = ""

    @property
    def is_async(self) -> bool:
        return inspect.iscoroutinefunction(self.func)


_REGISTRY: dict[str, StrategyDef] = {}
_LOADED_FILES: set[str] = set()


def default_magic(name: str) -> int:
    return 800000 + zlib.crc32(name.encode()) % 100000


def strategy(name: str, symbols: list[str] | str, timeframe: str = "H1", *, magic: int | None = None,
             bars: int = 100, limits: dict | None = None, description: str = ""):
    """Register ``on_bar(ctx, bars)`` as a strategy. Disabled until started from Telegram.

    ``async def on_bar``: runs on the event loop — never block it (no time.sleep / long CPU loops).
    ``def on_bar``: runs in a worker thread; ``ctx.buy(...)`` etc. then return the result directly (no await)."""
    if not NAME_RE.match(name):
        raise ValueError(f"invalid strategy name {name!r}")
    tf = timeframe.upper()
    if tf not in TIMEFRAMES:
        raise ValueError(f"invalid timeframe {timeframe!r}")
    syms = [symbols] if isinstance(symbols, str) else list(symbols)
    if not syms or not (2 <= bars <= 500):
        raise ValueError("strategy needs symbols and 2 <= bars <= 500")

    def deco(func):
        if not callable(func):
            raise TypeError(f"strategy {name!r}: on_bar must be a function")
        if name in _REGISTRY:
            raise ValueError(f"strategy {name!r} is already registered")
        _REGISTRY[name] = StrategyDef(name, syms, tf, func, int(magic or default_magic(name)), bars,
                                      dict(limits or {}), description or (inspect.getdoc(func) or "").split("\n")[0])
        return func

    return deco


def load_strategies(directory: str | Path | None = None) -> tuple[list[str], list[dict]]:
    d = Path(directory or env_str("STRATEGIES_DIR", "strategies") or "strategies")
    loaded, errors = [], []
    if not d.is_dir():
        return loaded, errors
    for path in sorted(d.glob("*.py")):
        if path.name.startswith("_"):
            continue
        if str(path.resolve()) in _LOADED_FILES:  # already imported in this process
            loaded.append(path.stem)
            continue
        before = set(_REGISTRY)
        mod_name = f"mt5_strategy_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)  # type: ignore[union-attr]
            loaded.append(path.stem)
            _LOADED_FILES.add(str(path.resolve()))
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, KeyboardInterrupt):
                raise
            for n in set(_REGISTRY) - before:
                del _REGISTRY[n]
            errors.append({"strategy": path.name, "error": f"{type(exc).__name__}: {exc}"[:300]})
            log.error("strategy file %s failed to load: %s", path.name, exc)
    return loaded, errors


@dataclass
class Bar:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class StrategyContext:
    """What ``on_bar`` gets. Orders go through the core's queue, MODE guards, risk rules and the strategy limits.

    No reference to the core is stored on the object (only closures), so a strategy cannot reach the queue
    directly by accident. This is NOT a sandbox: strategy code runs in the core's process and is trusted code.
    """

    __slots__ = ("strategy", "symbol", "timeframe", "magic", "messages", "_ops")

    def __init__(self, manager: "AlgoManager", sdef: StrategyDef, symbol: str):
        self.strategy = sdef.name
        self.symbol = symbol
        self.timeframe = sdef.timeframe
        self.magic = sdef.magic
        self.messages: list[str] = []
        self._ops = _make_ops(manager, self)

    def _run(self, coro):
        """Awaitable on the event-loop thread (async on_bar); blocking call from a worker thread (sync on_bar)."""
        loop = self._ops["loop"]
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            return coro
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=120)

    @property
    def positions(self) -> list[dict]:
        return self._ops["positions"]()

    @property
    def account(self) -> dict:
        return self._ops["account"]()

    def buy(self, volume: float | None = None, *, sl: float | None = None, tp: float | None = None,
            price: float | None = None, risk_percent: float | None = None):
        return self._run(self._ops["open"]("buy", volume, sl, tp, price, risk_percent))

    def sell(self, volume: float | None = None, *, sl: float | None = None, tp: float | None = None,
             price: float | None = None, risk_percent: float | None = None):
        return self._run(self._ops["open"]("sell", volume, sl, tp, price, risk_percent))

    def close(self, ticket: int | None = None):
        return self._run(self._ops["close"](ticket))

    def modify(self, ticket: int, *, sl: float | None = None, tp: float | None = None):
        return self._run(self._ops["modify"](ticket, sl, tp))

    def log(self, message: str) -> None:
        log.info("[strategy %s %s] %s", self.strategy, self.symbol, message)

    def notify(self, message: str) -> None:
        self.messages.append(message)
        self._ops["notify"](f"📈 {self.strategy} ({self.symbol}): {message}")


def _make_ops(manager: "AlgoManager", ctx: "StrategyContext") -> dict:
    trader = manager.trader
    name, symbol, magic = ctx.strategy, ctx.symbol, ctx.magic
    loop = asyncio.get_running_loop()

    def positions() -> list[dict]:
        return [dict(p) for p in trader.positions
                if int(p.get("magic", 0)) == magic and trader.same_symbol(p.get("symbol"), symbol)]

    def account() -> dict:
        return dict(trader.account)

    async def open_(side, volume, sl, tp, price, risk_percent):
        return await manager.strategy_open(name, symbol, magic, side, volume, sl, tp, price, risk_percent)

    async def close(ticket):
        targets = [p for p in positions() if ticket is None or int(p["ticket"]) == int(ticket)]
        if ticket is not None and not targets:
            raise ToolError(f"#{ticket} bu stratejinin pozisyonu değil", code="not_found")
        out = []
        for p in targets:
            out.append(await trader.submit("CLOSE", {"ticket": int(p["ticket"])}, source=f"strategy:{name}"))
        return out

    async def modify(ticket, sl, tp):
        if not any(int(p["ticket"]) == int(ticket) for p in positions()):
            raise ToolError(f"#{ticket} bu stratejinin pozisyonu değil", code="not_found")
        check_finite(sl=sl, tp=tp)
        forbid_sl_removal(trader.settings, sl, origin="strategy")
        pos = next((p for p in positions() if int(p["ticket"]) == int(ticket)), None)
        check_sl_band(trader.settings, sl, float((pos or {}).get("price_current") or 0) or None, origin="strategy")
        payload: dict = {"ticket": int(ticket)}
        if sl is not None:
            payload["sl"] = float(sl)
        if tp is not None:
            payload["tp"] = float(tp)
        return await trader.submit("MODIFY", payload, source=f"strategy:{name}")

    return {"loop": loop, "positions": positions, "account": account, "open": open_, "close": close,
            "modify": modify, "notify": manager.notify}


# =========================================================================== manager + guard

class AlgoManager:
    def __init__(self, trader, *, bots: dict[str, BotSpec] | None = None, bot_errors: list | None = None,
                 strategies: dict[str, StrategyDef] | None = None, notifier: Callable[[str], Any] | None = None):
        self.trader = trader
        self.settings = trader.settings
        self.ceiling = global_limits(self.settings)
        if bots is None:
            bots, bot_errors = load_bots()
        self.bots = dict(bots)
        self.bot_errors = list(bot_errors or [])
        self.strategies = dict(strategies if strategies is not None else _REGISTRY)
        self.notifier = notifier
        self.state: dict[str, dict] = trader.store.get_setting("algo_state", {}) or {}
        self.strategy_errors: dict[str, int] = {}
        self.last_bar: dict[str, int] = trader.store.get_setting("strategy_last_bar", {}) or {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._was_online = False
        self._validate_magics()
        self.restart_stopped: list[str] = self._stop_units_of_another_mode()
        trader.extra_magics = self.magics
        trader.sync_hooks.append(self.on_sync)
        trader.closed_hooks.append(self.on_closed)
        trader.event_hooks.append(self.on_event)
        trader.alert_hooks.append(self.notify)
        # ticket -> magic of every bot/strategy position seen (closing deals may carry another magic)
        self.ticket_magic: dict[str, int] = trader.store.get_setting("ticket_magic", {}) or {}

    # ------------------------------------------------------------------ helpers
    def _validate_magics(self) -> None:
        """Every unit needs its own magic, different from the bridge/manual magic (EA_MAGIC). A colliding bot OR
        strategy is removed: otherwise its kill-switch would close positions that are not its own."""
        seen = {int(self.settings.magic): "köprü EA / elle işlemler (EA_MAGIC)"}
        for kind, coll in (("bot", self.bots), ("strateji", self.strategies)):
            for name, it in list(coll.items()):
                m = int(it.magic)
                if m <= 0 or m in seen:
                    why = "geçersiz" if m <= 0 else f"zaten {seen[m]} için kullanılıyor"
                    self.bot_errors.append({"bot": name, "error": f"magic {m} {why}; {kind} devre dışı"})
                    del coll[name]
                    continue
                seen[m] = f"{kind} {name}"

    def unit(self, name: str) -> tuple[str, Any]:
        if name in self.bots:
            return "bot", self.bots[name]
        if name in self.strategies:
            return "strategy", self.strategies[name]
        raise ToolError(f"bilinmeyen bot/strateji: {name}", code="not_found")

    def limits_of(self, name: str) -> Limits:
        _, u = self.unit(name)
        return clamp_limits(u.limits, self.ceiling)

    def is_running(self, name: str) -> bool:
        return self.state.get(name, {}).get("state") == "running"

    def is_guarded(self, name: str) -> bool:
        """Units the guard watches: running AND starting (an ATTACH_EA may already have put the EA live)."""
        return self.state.get(name, {}).get("state") in ("running", "starting")

    def magics(self) -> list[int]:
        return [b.magic for b in self.bots.values()] + [s.magic for s in self.strategies.values()]

    def _save(self) -> None:
        self.trader.store.set_setting("algo_state", self.state)

    def _stop_units_of_another_mode(self) -> list[str]:
        """A restart is a mode change too: a persisted running/starting unit resumes ONLY if it was started under the
        mode effective at boot (the restored selection, or a pending live restore, else env) (``mode_at_start``); otherwise (other mode, or a legacy row without
        it) it is marked stopped and its bot chart is detached by the reconcile. Positions are not closed."""
        modes = getattr(self.trader, "mode_control", None)
        boot = modes.resume_mode() if modes is not None else self.settings.boot_effective_mode
        stopped = []
        for name, st in list(self.state.items()):
            if st.get("state") not in ("running", "starting") or (name not in self.bots and name not in self.strategies):
                continue
            started = st.get("mode_at_start")
            if started == boot:
                continue
            st.update({"state": "stopped", "since": int(time.time()), "detaching": 0,
                       "reason": f"restart: mode differs / unknown ({started or '?'} → {boot})"})
            stopped.append(name)
            log.warning("restart: unit %s was started under mode %s, boot mode is %s; stopped (positions NOT "
                        "closed, restart it with the normal confirmation)", name, started or "unknown", boot)
        if stopped:
            self._save()
        return stopped

    def set_state(self, name: str, state: str, **extra: Any) -> None:
        cur = self.state.get(name, {})
        cur.update({"state": state, "since": int(time.time()), **extra})
        self.state[name] = cur
        self._save()

    def notify(self, text: str) -> None:
        if self.notifier is None:
            return
        try:
            res = self.notifier(text)
            if inspect.isawaitable(res):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:  # called outside the event loop (sync tool thread / tests): drop quietly
                    if inspect.iscoroutine(res):
                        res.close()
                    log.info("notify outside the event loop skipped: %s", text[:120])
                    return
                loop.create_task(res)
        except Exception:
            log.exception("notify failed")

    # ------------------------------------------------------------------ guard
    def guard_start(self, kind: str) -> None:
        """Bots/strategies start only where manual trading may: demo account in demo mode, LIVE_ACK for live."""
        s = self.settings
        mode = s.effective_mode
        if kind == "bot" and mode == "dry":
            raise ToolError("DRY modda EA botu başlatılamaz: EA emirlerini MT5'te doğrudan açar / no EA bots in dry mode",
                            code="mode_dry")
        self.trader.guard_trading()  # locked / not demo account / EA offline

    def day_key(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def day_start_balance(self) -> float:
        key = f"day_start_balance:{self.day_key()}"
        val = self.trader.store.get_setting(key)
        bal = float(self.trader.account.get("balance") or 0)
        if val is None and bal > 0:
            self.trader.store.set_setting(key, bal)
            return bal
        return float(val or bal or 0)

    def realized_today(self, magic: int) -> float:
        return float(self.trader.store.get_setting(f"pnl:{self.day_key()}:{magic}", 0.0) or 0.0)

    def owner_magic(self, ev: dict) -> int:
        """Unit magic a closing deal belongs to: the deal magic, else the opening magic the EA reports
        (``position_magic``), else the magic last seen for that ticket. 0 = not a bot/strategy position."""
        units = set(self.magics())
        for cand in (ev.get("magic"), ev.get("position_magic"), self.ticket_magic.get(str(ev.get("ticket")))):
            try:
                m = int(cand or 0)
            except (TypeError, ValueError):
                continue
            if m in units:
                return m
        return 0

    def _remember_tickets(self, trader) -> None:
        units = set(self.magics())
        changed = False
        for p in trader.positions:
            try:
                m, t = int(p.get("magic") or 0), str(int(p.get("ticket") or 0))
            except (TypeError, ValueError):
                continue
            if m in units and t != "0" and self.ticket_magic.get(t) != m:
                self.ticket_magic[t] = m
                changed = True
        if changed:
            if len(self.ticket_magic) > 2000:  # keep the newest tickets (ids grow)
                keep = sorted(self.ticket_magic, key=int)[-1000:]
                self.ticket_magic = {k: self.ticket_magic[k] for k in keep}
            self.trader.store.set_setting("ticket_magic", self.ticket_magic)

    def on_closed(self, ev: dict) -> None:
        magic = self.owner_magic(ev)
        if magic:
            key = f"pnl:{self.day_key()}:{magic}"
            total = float(self.trader.store.get_setting(key, 0.0) or 0.0)
            total += float(ev.get("profit") or 0) + float(ev.get("swap") or 0) + float(ev.get("commission") or 0)
            self.trader.store.set_setting(key, round(total, 2))

    def unit_snapshot(self, name: str) -> dict:
        """Positions, P/L and limit usage of one unit, plus ``breach`` (reason or None, read-only) and
        ``stopped_over_limit`` (a unit the guard does not watch — stopped/failed/never started — whose open positions
        exceed a limit: never auto-closed, the owner is alerted; see recovery.py)."""
        snap = self._snapshot(name)
        why = self._breach_of(name, snap)
        state = self.state.get(name, {}).get("state", "stopped")
        snap["breach"] = why
        snap["stopped_over_limit"] = bool(why) and snap["positions"] > 0 and state not in ("running", "starting",
                                                                                            "killed")
        return snap

    def _snapshot(self, name: str) -> dict:
        _, u = self.unit(name)
        pos = [p for p in self.trader.positions if int(p.get("magic", 0)) == u.magic]
        floating = sum(float(p.get("profit") or 0) for p in pos)
        realized = self.realized_today(u.magic)
        lim = self.limits_of(name)
        base = self.day_start_balance()
        return {"positions": len(pos), "floating": round(floating, 2), "realized_today": round(realized, 2),
                "loss_today": round(-(floating + realized), 2),
                "loss_limit": round(base * lim.daily_loss_percent / 100, 2) if base else None,
                "max_volume": max((float(p.get("volume") or 0) for p in pos), default=0.0)}

    def breach(self, name: str) -> str | None:
        return self._breach_of(name, self._snapshot(name))

    def _breach_of(self, name: str, snap: dict) -> str | None:
        lim = self.limits_of(name)
        if snap["loss_limit"] is not None and snap["loss_today"] >= snap["loss_limit"] > 0:
            return f"günlük zarar sınırı aşıldı ({snap['loss_today']:g} ≥ {snap['loss_limit']:g})"
        if snap["positions"] > lim.max_positions:
            return f"azami açık pozisyon aşıldı ({snap['positions']} > {lim.max_positions})"
        if snap["max_volume"] > lim.max_lot + 1e-9:
            return f"azami lot aşıldı ({snap['max_volume']:g} > {lim.max_lot:g})"
        return None

    def _kill_close(self, name: str, magic: int) -> None:
        if int(magic) <= 0 or int(magic) == int(self.settings.magic):
            # never: a kill-switch CLOSE_ALL without its own magic would close manual/bridge positions
            log.error("refusing kill-switch CLOSE_ALL for %s with magic %s", name, magic)
            return
        self.trader.queue_now("CLOSE_ALL", {"symbol": "", "magic": int(magic), "cancel_pending": True, "kill": True},
                              source=f"kill-switch:{name}")

    def kill(self, name: str, reason: str) -> None:
        """Kill-switch: stop, close the unit's positions and cancel its orders, emit and notify. Idempotent."""
        if self.state.get(name, {}).get("state") == "killed":
            return
        kind, u = self.unit(name)
        st = self.state.get(name, {})
        if kind == "bot":
            self.trader.queue_now("DETACH_EA", {"bot": name, "chart_id": str(st.get("chart_id") or "")},
                                  source="kill-switch")
        self._kill_close(name, u.magic)
        self.set_state(name, "killed", reason=reason, close_attempts=1,
                       close_retry_at=time.time() + CLOSE_RETRY_BASE_S)
        data = {"unit": name, "kind": kind, "magic": u.magic, "reason": reason}
        self.trader._emit("bot.killed", data)
        self.trader._emit("order.error", {"reason": "kill_switch", "message": f"{name}: {reason}", "magic": u.magic})
        self.notify(f"🛑 KILL-SWITCH {name}: {reason}. Durduruldu; pozisyonları kapatılıyor. "
                    f"Yeniden başlatmak için onay gerekir.")
        log.warning("kill-switch %s: %s", name, reason)

    def _open_kill_command(self, magic: int) -> bool:
        return any(c["type"] == "CLOSE_ALL" and int(c["payload"].get("magic") or 0) == int(magic)
                   for c in self.trader.store.open_commands())

    def _retry_kill_closes(self) -> None:
        """A killed unit that still has positions gets its CLOSE_ALL re-queued with exponential backoff."""
        now = time.time()
        for name, st in list(self.state.items()):
            if st.get("state") != "killed" or (name not in self.bots and name not in self.strategies):
                continue
            _, u = self.unit(name)
            left = [p for p in self.trader.positions if int(p.get("magic", 0)) == u.magic]
            if not left:
                if st.get("close_attempts"):
                    st.pop("close_attempts", None)
                    st.pop("close_retry_at", None)
                    self._save()
                continue
            if now < float(st.get("close_retry_at") or 0) or self._open_kill_command(u.magic):
                continue
            n = int(st.get("close_attempts") or 1) + 1
            st["close_attempts"] = n
            st["close_retry_at"] = now + min(CLOSE_RETRY_BASE_S * 2 ** (n - 1), 300)
            self._save()
            self._kill_close(name, u.magic)
            self.notify(f"⚠️ {name}: kill-switch sonrası {len(left)} pozisyon hâlâ açık; kapatma yeniden deneniyor ({n}).")

    def on_event(self, ev: dict) -> None:
        """EA-side verification of an attached bot: the chart really runs the expert (or it was closed).
        ``bots_stopped``: the EA closed bot charts (mode no longer allows trading or the account changed)."""
        if ev.get("type") == "bots_stopped":
            names = [str(b) for b in (ev.get("bots") or []) if str(b) in self.bots]
            reason = str(ev.get("reason") or "")[:160]
            for name in names:
                if self.state.get(name, {}).get("state") in ("running", "starting"):
                    self.set_state(name, "stopped", reason=f"EA durdurdu (hesap/mod değişti): {reason}"[:200])
            if names:
                self.notify(f"⚠️ EA bot grafiklerini kapattı ({reason}): {', '.join(names)}. "
                            "Yeniden başlatmak Telegram onayı ister.")
            return
        bot = str(ev.get("bot") or "")
        if bot not in self.bots or self.state.get(bot, {}).get("state") != "starting":
            return
        if ev.get("type") == "ea_verified":
            self.set_state(bot, "running", chart_id=str(ev.get("chart_id") or self.state[bot].get("chart_id") or ""))
            self.notify(f"🟢 {bot} grafikte çalışıyor (EA doğrulandı).")
        else:
            self.set_state(bot, "failed", reason=f"EA grafikte yüklenmedi: {ev.get('reason', '')}"[:200])
            self.notify(f"⚠️ {bot} başlatılamadı: EA grafikte yüklenmedi ({ev.get('reason', '')}). Grafik kapatıldı.")

    def _check_starting(self) -> None:
        now = time.time()
        for name, st in list(self.state.items()):
            if st.get("state") != "starting" or name not in self.bots:
                continue
            stem = self.bots[name].expert_name
            chart = next((c for c in self.trader.charts if c.get("bot") == name), None)
            if chart and str(chart.get("expert") or "") == stem:
                self.set_state(name, "running", chart_id=str(chart.get("id") or st.get("chart_id") or ""))
                continue
            cmd = self.trader.store.get_command(int(st.get("start_cmd") or 0)) if st.get("start_cmd") else None
            if cmd and cmd["status"] in ("failed", "expired"):
                self.set_state(name, "failed", reason=f"ATTACH_EA: {cmd.get('message') or cmd['status']}"[:200])
                continue
            if now - float(st.get("since") or now) > START_TIMEOUT_S:
                self.trader.queue_now("DETACH_EA", {"bot": name, "chart_id": str(st.get("chart_id") or "")},
                                      source="start-timeout")
                self.set_state(name, "failed", reason=f"{START_TIMEOUT_S} sn içinde doğrulanmadı; grafik kapatılıyor")
                self.notify(f"⚠️ {name}: başlatma {START_TIMEOUT_S} sn içinde doğrulanmadı; grafik kapatılıyor.")

    def _mode_tick(self) -> None:
        """Apply a pending live-override expiry first: a mode change stops the units (mode_control.stop_units), so the
        guard below never kills a unit merely because the effective mode changed."""
        modes = getattr(self.trader, "mode_control", None)
        if modes is not None:
            modes.tick()

    def on_sync(self, trader) -> None:
        self._mode_tick()
        if self.restart_stopped:  # first sync runs on the event loop: the Telegram alert can go out now
            names, self.restart_stopped = self.restart_stopped, []
            self.notify(f"⚠️ Yeniden başlatma: mod farklı/bilinmiyor, şu birimler durduruldu (pozisyonlar kapatılmadı): "
                        f"{', '.join(names)}. Yeniden başlatmak için normal onay gerekir.")
        self._remember_tickets(trader)
        self._check_starting()
        guarded = [n for n in list(self.state) if self.is_guarded(n) and (n in self.bots or n in self.strategies)]
        mode_ok = True
        try:
            trader.guard_trading()
        except ToolError as exc:
            mode_ok = exc.code not in ("live_not_acknowledged", "mode_invalid", "not_demo_account")
        for name in guarded:
            if not mode_ok:
                self.kill(name, "mod/hesap koruması (MODE=demo iken DEMO olmayan hesap ya da kilitli mod)")
                continue
            why = self.breach(name)
            if why:
                self.kill(name, why)
        self._retry_kill_closes()
        # reconcile: a bot chart that should not run (killed/stopped/failed) is detached; retried after a timeout
        now = time.time()
        for c in self.trader.charts:
            bot = str(c.get("bot") or "")
            if not bot or bot not in self.bots:
                continue
            st = self.state.get(bot, {})
            if st.get("state") in ("running", "starting"):
                continue
            if now - float(st.get("detaching") or 0) < DETACH_RETRY_S:
                continue
            self.trader.queue_now("DETACH_EA", {"bot": bot, "chart_id": str(c.get("id") or "")}, source="reconcile")
            self.state.setdefault(bot, {})["detaching"] = int(now)
            self._save()
        self._was_online = True

    def watchdog(self) -> None:
        """EA silent -> bots are considered stopped (their charts get detached when the EA is back)."""
        if self.trader.ea_online():
            return
        changed = False
        for name in list(self.state):
            if name in self.bots and self.is_guarded(name):
                self.state[name].update({"state": "stopped", "reason": "EA sessiz (watchdog)", "since": int(time.time())})
                changed = True
                self.notify(f"⚠️ {name}: EA sessiz kaldı, bot durmuş sayıldı. EA dönünce grafik kapatılır.")
        if changed:
            self._save()

    # ------------------------------------------------------------------ bots
    def preview_bot_start(self, name: str, symbol: str | None, timeframe: str | None) -> str:
        bot = self.bots.get(name)
        if bot is None:
            raise ToolError(f"bilinmeyen bot: {name} (/botlar)", code="not_found")
        self.guard_start("bot")
        sym = self.trader.resolve_symbol(symbol or bot.symbol or None)
        tf = (timeframe or bot.timeframe).upper()
        if tf not in TIMEFRAMES:
            raise ToolError(f"periyot {tf}: {', '.join(TIMEFRAMES)}", code="invalid_args")
        running = [n for n in self.bots if n != name and self.is_guarded(n)]
        if len(running) >= MAX_BOT_CHARTS:
            raise ToolError(f"en çok {MAX_BOT_CHARTS} bot aynı anda çalışabilir / too many bots", code="too_many_bots")
        problem = template_problem(build_template(bot, sym, tf), bot.expert_name, bot.magic)
        if problem:
            raise ToolError(f"{name}: {problem}", code="invalid_bot")
        lim = self.limits_of(name)
        return (f"BOT BAŞLAT / START {name}\nEA: {bot.ea_file} · {sym} {tf} · magic {bot.magic}\n"
                f"Sınırlar: {lim.describe()}\nMod: {self.settings.effective_mode}\n"
                "EA emirlerini kendisi açar; sınır aşılırsa kill-switch botu durdurur ve pozisyonlarını kapatır.\n"
                f"{EA_BOT_SL_NOTE}")

    async def start_bot(self, name: str, symbol: str | None, timeframe: str | None) -> dict:
        self.preview_bot_start(name, symbol, timeframe)  # same checks as the preview
        bot = self.bots[name]
        sym = self.trader.resolve_symbol(symbol or bot.symbol or None)
        tf = (timeframe or bot.timeframe).upper()
        if self.is_guarded(name):
            raise ToolError(f"{name} zaten çalışıyor / başlatılıyor", code="already_running")
        payload = {"bot": name, "symbol": sym, "timeframe": tf, "magic": bot.magic, "expert": bot.expert_name,
                   "template": build_template(bot, sym, tf)}
        # "starting" is guarded (limits + kill-switch) from now on: the EA may go live before we hear back
        self.set_state(name, "starting", kind="bot", symbol=sym, timeframe=tf, reason="", detaching=0, chart_id="",
                       mode_at_start=self.settings.effective_mode)
        cmd = self.trader.store.add_command("ATTACH_EA", payload, ttl_s=self.settings.cmd_ttl_s, source=f"bot:{name}") \
            if self.settings.effective_mode != "dry" else None
        if cmd is None:  # unreachable: guard_start refuses dry
            raise ToolError("dry", code="mode_dry")
        self.state[name]["start_cmd"] = cmd["cmd_id"]
        self._save()
        done = await self.trader.wait_result(cmd["cmd_id"], self.settings.result_wait_s)
        try:
            res = self.trader.result_of(done)
        except ToolError:
            self.set_state(name, "failed", reason=f"ATTACH_EA: {done.get('message') or done.get('status')}"[:200])
            raise
        info = res.get("result") or {}
        if info.get("chart_id"):
            self.state[name]["chart_id"] = str(info["chart_id"])
            self._save()
        msg = ("EA grafiğe uygulandı; EA'nın gerçekten yüklendiği doğrulanınca durum 'running' olur "
               f"(en çok {START_TIMEOUT_S} sn, aksi halde grafik kapatılır).")
        return {**res, "bot": name, "state": self.state[name]["state"], "note": msg,
                "limits": self.limits_of(name).__dict__}

    async def stop_bot(self, name: str, close_positions: bool = False) -> dict:
        bot = self.bots.get(name)
        if bot is None:
            raise ToolError(f"bilinmeyen bot: {name}", code="not_found")
        st = self.state.get(name, {})
        res = await self.trader.submit_control("DETACH_EA", {"bot": name, "chart_id": str(st.get("chart_id") or "")},
                                               source=f"bot:{name}")
        self.set_state(name, "stopped", reason="kullanıcı durdurdu")
        out = {"stopped": res}
        if close_positions:
            out["closed"] = await self.trader.submit("CLOSE_ALL", {"symbol": "", "magic": int(bot.magic),
                                                                   "cancel_pending": True}, source=f"bot:{name}")
        return out

    def status(self) -> dict:
        def chart_for(name: str) -> dict | None:
            return next((c for c in self.trader.charts if c.get("bot") == name), None)

        items = []
        for name, b in self.bots.items():
            st = self.state.get(name, {})
            items.append({"name": name, "kind": "bot", "state": st.get("state", "stopped"), "reason": st.get("reason", ""),
                          "symbol": st.get("symbol") or b.symbol, "timeframe": st.get("timeframe") or b.timeframe,
                          "magic": b.magic, "ea_file": b.ea_file, "chart_open": chart_for(name) is not None,
                          "limits": self.limits_of(name).__dict__, **self.unit_snapshot(name)})
        for name, s in self.strategies.items():
            st = self.state.get(name, {})
            items.append({"name": name, "kind": "strategy", "state": st.get("state", "stopped"),
                          "reason": st.get("reason", ""), "symbols": s.symbols, "timeframe": s.timeframe,
                          "magic": s.magic, "errors": self.strategy_errors.get(name, 0),
                          "limits": self.limits_of(name).__dict__, **self.unit_snapshot(name)})
        return {"units": items, "errors": self.bot_errors, "ea_online": self.trader.ea_online(),
                "ceiling": self.ceiling.__dict__}

    # ------------------------------------------------------------------ strategies
    def preview_strategy_start(self, name: str) -> str:
        sdef = self.strategies.get(name)
        if sdef is None:
            raise ToolError(f"bilinmeyen strateji: {name} (/strateji liste)", code="not_found")
        self.guard_start("strategy")
        return (f"STRATEJİ AÇ / START {name}\n{', '.join(sdef.symbols)} {sdef.timeframe} · magic {sdef.magic}\n"
                f"Sınırlar: {self.limits_of(name).describe()}\nMod: {self.settings.effective_mode}\n"
                "Strateji emirleri aynı korumalardan geçer; sınır aşılırsa kill-switch."
                + ("\nHer emir SL ister (BOT_REQUIRE_SL) / every order needs a stop loss" if self.settings.bot_require_sl
                   else ""))

    def start_strategy(self, name: str) -> dict:
        # runs in a worker thread (sync tool): a mode switch on the loop between the guard and set_state must not
        # leave the unit running under the old confirmation (stop_units would have missed it)
        modes = getattr(self.trader, "mode_control", None)
        before = modes.epoch_key() if modes is not None else None
        self.preview_strategy_start(name)
        self.strategy_errors[name] = 0
        if modes is not None and modes.epoch_key() != before:
            raise ToolError("mod onaydan sonra değişti; strateji başlatılmadı, yeniden deneyin / mode changed, not "
                            "started", code="mode_changed")
        self.set_state(name, "running", kind="strategy", reason="", mode_at_start=self.settings.effective_mode)
        return {"strategy": name, "state": "running", "limits": self.limits_of(name).__dict__}

    def stop_strategy(self, name: str, reason: str = "kullanıcı durdurdu") -> dict:
        if name not in self.strategies:
            raise ToolError(f"bilinmeyen strateji: {name}", code="not_found")
        self.set_state(name, "stopped", reason=reason)
        return {"strategy": name, "state": "stopped"}

    def _inflight_opens(self, name: str) -> int:
        return sum(1 for c in self.trader.store.open_commands()
                   if c["type"] == "OPEN" and c.get("source") == f"strategy:{name}")

    def _exposure(self, name: str, magic: int) -> int:
        """Open positions + pending orders of the magic + OPEN commands still queued/sent for the strategy."""
        pos = sum(1 for p in self.trader.positions if int(p.get("magic", 0)) == magic)
        orders = sum(1 for o in self.trader.orders if int(o.get("magic", 0)) == magic)
        return pos + orders + self._inflight_opens(name)

    def _ensure_allowed(self, name: str) -> None:
        self._mode_tick()
        if not self.is_running(name):
            raise ToolError(f"strateji {name} çalışmıyor", code="not_running")
        why = self.breach(name)
        if why:
            self.kill(name, why)
            raise ToolError(why, code="kill_switch")

    async def strategy_open(self, name: str, symbol: str, magic: int, side: str, volume, sl, tp, price,
                            risk_percent) -> dict:
        lock = self._locks.setdefault(name, asyncio.Lock())
        async with lock:  # one order at a time per strategy: concurrent ctx.buy calls cannot all pass the checks
            check_finite(volume=volume, sl=sl, tp=tp, price=price, risk_percent=risk_percent)
            _require_sl(self.settings, sl, origin="strategy")  # BOT_REQUIRE_SL (origin.py)
            check_sl_band(self.settings, sl, open_reference(self.trader, side, symbol, price), origin="strategy")
            self._ensure_allowed(name)
            lim = self.limits_of(name)
            if self._exposure(name, magic) >= lim.max_positions:
                raise ToolError(f"azami açık pozisyon/emir ({lim.max_positions})", code="risk_max_positions")
            self.trader.guard_trading()
            planned = await self.trader.plan_open(side, symbol, price, volume, sl, tp, risk_percent)
            check_sl_band(self.settings, sl, planned["plan"].entry, origin="strategy")
            if planned["payload"]["volume"] > lim.max_lot + 1e-9:
                raise ToolError(f"lot {planned['payload']['volume']:g} strateji sınırını ({lim.max_lot:g}) aşıyor",
                                code="risk_max_lot")
            # re-check right before queueing: a kill-switch may have fired while the order was being planned
            self._ensure_allowed(name)
            if self._exposure(name, magic) >= lim.max_positions:
                raise ToolError(f"azami açık pozisyon/emir ({lim.max_positions})", code="risk_max_positions")
            payload = {**planned["payload"], "magic": int(magic)}
            return await self.trader.submit("OPEN", payload, source=f"strategy:{name}")

    async def fetch_bars(self, symbol: str, timeframe: str, count: int) -> list[Bar]:
        res = await self.trader.submit_control("GET_BARS", {"symbol": symbol, "timeframe": timeframe, "count": count},
                                               source="strategy")
        raw = (res.get("result") or {}).get("bars") or []
        bars: list[Bar] = []
        for b in raw if isinstance(raw, list) else []:
            try:
                if not isinstance(b, (list, tuple)) or len(b) < 6:
                    continue
                vals = [float(x) for x in b[:6]]
                if any(v != v or v in (float("inf"), float("-inf")) for v in vals):
                    continue
                bars.append(Bar(int(vals[0]), *vals[1:]))
            except (TypeError, ValueError):
                continue  # one malformed bar never breaks a strategy pass
        return bars

    async def run_once(self) -> None:
        """One pass: for every running strategy and symbol, fetch bars and call on_bar on a new closed bar."""
        self.watchdog()
        if not self.trader.ea_online():
            return
        for name, sdef in list(self.strategies.items()):
            if not self.is_running(name):
                continue
            for sym in sdef.symbols:
                await self._run_symbol(sdef, self.trader.resolve_symbol(sym))

    def _strategy_failed(self, name: str, symbol: str, msg: str, *, stop_now: bool = False) -> None:
        n = self.strategy_errors.get(name, 0) + 1
        self.strategy_errors[name] = n
        self.trader._emit("strategy.error", {"strategy": name, "symbol": symbol, "error": msg, "count": n})
        self.notify(f"⚠️ strateji {name} hata verdi ({n}/{MAX_STRATEGY_ERRORS}): {msg}")
        if stop_now or n >= MAX_STRATEGY_ERRORS:
            why = msg if stop_now else f"{n} ardışık hata: {msg}"
            self.stop_strategy(name, reason=why[:200])
            self.notify(f"⏸️ strateji {name} durduruldu: {why[:200]}")

    async def _run_symbol(self, sdef: StrategyDef, symbol: str) -> None:
        name = sdef.name
        try:
            bars = await self.fetch_bars(symbol, sdef.timeframe, sdef.bars)
        except ToolError as exc:
            log.info("strategy %s: bars for %s unavailable: %s", name, symbol, exc.message)
            return
        except Exception as exc:  # malformed data must not affect other strategies
            log.warning("strategy %s: bad bar data for %s: %s", name, symbol, exc)
            return
        if len(bars) < 2:
            return
        closed = bars[:-1]  # the last bar is still forming
        key = f"{name}:{symbol}"
        if self.last_bar.get(key) == int(closed[-1].time):
            return
        self.last_bar[key] = int(closed[-1].time)
        self.trader.store.set_setting("strategy_last_bar", self.last_bar)  # a restart does not replay the same bar
        ctx = StrategyContext(self, sdef, symbol)
        timeout = max(1.0, env_float("STRATEGY_TIMEOUT_S", 60.0))
        started = time.monotonic()
        try:
            if sdef.is_async:
                await asyncio.wait_for(sdef.func(ctx, closed), timeout=timeout)
            else:
                # sync on_bar runs in a worker thread, so a slow/blocking strategy cannot freeze the core
                await asyncio.wait_for(asyncio.to_thread(sdef.func, ctx, closed), timeout=timeout)
            self.strategy_errors[name] = 0
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            log.error("strategy %s exceeded %ss on %s", name, timeout, symbol)
            self._strategy_failed(name, symbol, f"süre aşımı ({timeout:g} sn); strateji durduruldu", stop_now=True)
            return
        except BaseException as exc:  # noqa: BLE001 - a strategy must never take the core down
            if isinstance(exc, KeyboardInterrupt):
                raise
            log.exception("strategy %s failed on %s", name, symbol)
            self._strategy_failed(name, symbol, f"{type(exc).__name__}: {exc}"[:300])
            return
        elapsed = time.monotonic() - started
        if sdef.is_async and elapsed > timeout:
            # an async on_bar that blocked the event loop (time.sleep, long CPU loop) cannot be cancelled: stop it
            self._strategy_failed(name, symbol, f"olay döngüsünü {elapsed:.0f} sn blokladı (async on_bar içinde "
                                                f"bloklayan kod); strateji durduruldu", stop_now=True)
        elif elapsed > timeout / 4:
            log.warning("strategy %s is slow: %.1fs on %s", name, elapsed, symbol)

    async def loop(self) -> None:
        interval = max(1.0, env_float("STRATEGY_POLL_S", 10.0))
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("strategy loop pass failed")
            await asyncio.sleep(interval)

