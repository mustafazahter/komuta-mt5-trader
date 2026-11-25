"""EA simulator: speaks the same /ea/sync protocol as mt5/KomutaBridgeEA.mq5 (docs/EA-PROTOCOL.md).

Used by the tests, and from the command line to drive a real core without MT5:

    .venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token <EA_TOKEN> [--real]

Rules mirrored from the EA:
* commands are applied in order; each yields an ``ack`` event (ok or not);
* executed cmd_ids are remembered; a repeated cmd_id is not applied again, its stored result is re-acked;
* an expired command (``expires_at`` in the past) is refused; a command WITHOUT ``expires_at`` is refused too;
* the result event (opened/placed/bars/...) is queued BEFORE the ack;
* closes are written with the position's own magic; ``closed`` carries ``position_magic`` (opening magic);
* bot policy: mode not allowing trading or a changed account (login/server/trade_mode) closes every bot chart and
  queues ``bots_stopped``;
* DETACH_EA only closes charts the EA opened; ATTACH_EA needs ``expert`` and a template that loads it with the
  declared magic; at most 8 bot charts;
* netting account: OPEN is refused when the symbol has a position of another magic;
* CLOSE_PARTIAL larger than the position, MODIFY of a stop-limit order and max_deviation > 200 points are refused;
* BREAKEVEN only touches the explicitly given magic (default: the bridge magic);
* a full event queue drops the oldest events and reports the count once as ``events_dropped``;
* execution only if (mode == "demo" and the account is DEMO) or (mode == "live" and live_ack);
* events stay queued until a sync gets HTTP 200 (then they are dropped);
* pending orders fill when the price crosses; SL/TP close positions.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import time
from dataclasses import dataclass, field

import httpx

PROTOCOL = 1
EA_VERSION = "sim-1.0"


@dataclass
class SimQuote:
    symbol: str
    bid: float
    ask: float
    digits: int = 2
    point: float = 0.01
    tick_size: float = 0.01
    tick_value: float = 1.0
    tick_value_loss: float = 0.0          # 0 = not reported (older EA); the real EA always reports it
    volume_min: float = 0.01
    volume_step: float = 0.01
    volume_max: float = 100.0

    def as_json(self) -> dict:
        return {"symbol": self.symbol, "bid": self.bid, "ask": self.ask, "time": int(time.time()),
                "digits": self.digits, "point": self.point, "tick_size": self.tick_size,
                "tick_value": self.tick_value, **({"tick_value_loss": self.tick_value_loss}
                                                  if self.tick_value_loss else {}), "contract_size": 100.0, "volume_min": self.volume_min,
                "volume_step": self.volume_step, "volume_max": self.volume_max, "stops_level": 0,
                "trade_mode": "full"}


@dataclass
class EASim:
    token: str
    trade_mode: str = "demo"          # demo | real | contest
    balance: float = 10_000.0
    magic: int = 770088
    quotes: dict = field(default_factory=dict)
    positions: list = field(default_factory=list)
    orders: list = field(default_factory=list)
    events: list = field(default_factory=list)
    executed: dict = field(default_factory=dict)       # cmd_id -> (ok, message)
    applied_count: dict = field(default_factory=dict)  # cmd_id -> times actually executed
    log: list = field(default_factory=list)
    drop_next_response: bool = False                   # simulate a lost HTTP response
    url: str = "/ea/sync"
    bot_magics: set = field(default_factory=set)       # from the core's bot_magics
    charts: list = field(default_factory=list)         # open charts: {id(str), symbol, timeframe, expert, bot}
    bars: dict = field(default_factory=dict)           # (symbol, timeframe) -> [[t, o, h, l, c, v], ...]
    templates: dict = field(default_factory=dict)      # bot -> template text the core sent
    terminal_algo: bool = True
    verify_fail: bool = False
    close_fail_magic: int = 0                          # simulate: CLOSE_ALL for this magic fails
    margin_mode: str = "hedging"                       # hedging | netting
    legacy_close_magic: bool = False                   # simulate the OLD EA: closing deals carry the bridge magic
    max_events: int = 1000                             # MAX_EVENTS mirror
    events_dropped: int = 0
    acct_key: str = ""                          # simulate: template applied but the EA did not load
    attach_silent: bool = False                        # simulate: ATTACH_EA executed, but no answer reaches the core
    login: int = 1234567                               # account the terminal is logged in to (account profiles)
    server: str = "Sim-Demo"

    def __post_init__(self) -> None:
        self._tickets = itertools.count(100001)
        self._deals = itertools.count(500001)
        self._chart_ids = itertools.count(133264412435452046)   # real chart ids exceed 2**53
        if not self.quotes:
            self.quotes["XAUUSD"] = SimQuote("XAUUSD", 2000.00, 2000.30)

    # ------------------------------------------------------------------ market
    def set_price(self, symbol: str, bid: float, ask: float | None = None) -> None:
        q = self.quotes.setdefault(symbol, SimQuote(symbol, bid, ask or bid))
        q.bid, q.ask = bid, (ask if ask is not None else bid + 0.3)
        self._check_pending(symbol)
        self._check_stops(symbol)

    def _check_pending(self, symbol: str) -> None:
        q = self.quotes[symbol]
        for o in list(self.orders):
            if o["symbol"] != symbol:
                continue
            t = o["type"]
            hit = ((t == "buy_limit" and q.ask <= o["price"]) or (t == "buy_stop" and q.ask >= o["price"])
                   or (t == "sell_limit" and q.bid >= o["price"]) or (t == "sell_stop" and q.bid <= o["price"]))
            if hit:
                self.orders.remove(o)
                side = "buy" if t.startswith("buy") else "sell"
                pos = self._new_position(symbol, side, o["volume"], o["price"], o["sl"], o["tp"], ticket=o["ticket"])
                pos["comment"] = o.get("comment", "kb")   # the filled order keeps its comment
                self.events.append({"type": "pending_filled", "order": o["ticket"], "ticket": pos["ticket"],
                                    "deal": next(self._deals), "symbol": symbol, "side": side,
                                    "volume": o["volume"], "price": o["price"]})

    def _check_stops(self, symbol: str) -> None:
        q = self.quotes[symbol]
        for p in list(self.positions):
            if p["symbol"] != symbol:
                continue
            px = q.bid if p["type"] == "buy" else q.ask
            if p["sl"] and ((p["type"] == "buy" and px <= p["sl"]) or (p["type"] == "sell" and px >= p["sl"])):
                self._close(p, p["volume"], p["sl"], "sl")
            elif p["tp"] and ((p["type"] == "buy" and px >= p["tp"]) or (p["type"] == "sell" and px <= p["tp"])):
                self._close(p, p["volume"], p["tp"], "tp")

    def _new_position(self, symbol, side, volume, price, sl, tp, ticket=None, magic=None) -> dict:
        p = {"ticket": ticket or next(self._tickets), "symbol": symbol, "type": side, "volume": volume,
             "price_open": price, "price_current": price, "sl": sl, "tp": tp, "profit": 0.0, "swap": 0.0,
             "magic": magic or self.magic, "comment": "kb", "time": int(time.time())}
        self.positions.append(p)
        return p

    def _close(self, p: dict, volume: float, price: float, reason: str) -> None:
        q = self.quotes[p["symbol"]]
        sign = 1 if p["type"] == "buy" else -1
        profit = round(sign * (price - p["price_open"]) / q.tick_size * q.tick_value * volume, 2)
        self.balance += profit
        if volume >= p["volume"] - 1e-9:
            self.positions.remove(p)
        else:
            p["volume"] = round(p["volume"] - volume, 2)
        if p.get("profit_override") is not None:
            profit = p["profit_override"]
        ev = {"type": "closed", "ticket": p["ticket"], "deal": next(self._deals),
              "symbol": p["symbol"], "volume": volume, "price": price, "profit": profit,
              "swap": 0.0, "commission": 0.0, "reason": reason,
              "magic": self.magic if (self.legacy_close_magic and reason == "command") else p["magic"]}
        if not self.legacy_close_magic:
            ev["position_magic"] = p["magic"]
        self.push(ev)

    # --- helpers to play a hosted EA ("bot") trading on its own
    def bot_open(self, magic: int, side: str = "buy", volume: float = 0.01, symbol: str = "XAUUSD") -> dict:
        q = self.quotes[symbol]
        return self._new_position(symbol, side, volume, q.ask if side == "buy" else q.bid, 0.0, 0.0, magic=magic)

    def set_profit(self, ticket: int, profit: float) -> None:
        for p in self.positions:
            if p["ticket"] == ticket:
                p["profit"] = profit
                p["profit_override"] = profit

    def push(self, ev: dict) -> None:
        """PushEvent mirror: a full queue drops the oldest event and counts it."""
        if len(self.events) >= self.max_events:
            self.events.pop(0)
            self.events_dropped += 1
        self.events.append(ev)

    def account_key(self) -> str:
        return f"{self.login}|{self.server}|{self.trade_mode}"

    def mode_allows(self, mode, live_ack) -> bool:
        return (mode == "demo" and self.trade_mode == "demo") or (mode == "live" and bool(live_ack))

    def enforce_bot_policy(self, reason: str) -> None:
        bots = [c["bot"] for c in self.charts if c.get("bot")]
        if not bots:
            return
        self.charts = [c for c in self.charts if not c.get("bot")]
        self.push({"type": "bots_stopped", "reason": reason, "bots": bots})

    def check_bot_policy(self, mode, live_ack) -> None:
        key = self.account_key()
        if self.acct_key and key != self.acct_key:
            self.enforce_bot_policy(f"account changed: {self.acct_key} -> {key}")
        elif not self.mode_allows(mode, live_ack):
            self.enforce_bot_policy("mode does not allow trading")
        self.acct_key = key

    def _ours(self, magic) -> bool:
        return int(magic) == self.magic or int(magic) in self.bot_magics

    # ------------------------------------------------------------------ protocol
    def request_body(self, watch: list[str] | None = None) -> dict:
        # like the EA: a watched name is matched case-insensitively and reported in the broker's spelling
        wanted = None if watch is None else {w.lower() for w in watch}
        syms = set(self.quotes) if wanted is None else {s for s in self.quotes if s.lower() in wanted}
        return {
            "protocol": PROTOCOL,
            "ea_version": EA_VERSION,
            "account": {"login": self.login, "server": self.server, "currency": "USD", "balance": round(self.balance, 2),
                        "equity": round(self.balance, 2), "margin": 0.0, "margin_free": round(self.balance, 2),
                        "leverage": 500, "trade_mode": self.trade_mode, "margin_mode": "hedging",
                        "trade_allowed": self.terminal_algo, "terminal_trade_allowed": self.terminal_algo,
                        "trade_block_reason": "" if self.terminal_algo else "10027 autotrading disabled"},
            "quotes": [self.quotes[s].as_json() for s in sorted(syms | {"XAUUSD"} if "XAUUSD" in self.quotes else syms)],
            "positions": [{k: v for k, v in p.items() if k != "profit_override"}
                          for p in self.positions if self._ours(p["magic"])],
            "orders": [dict(o) for o in self.orders if self._ours(o["magic"])],
            "charts": [dict(c) for c in self.charts],
            "events": list(self.events),
            "events_dropped": self.events_dropped,
        }

    async def sync(self, client: httpx.AsyncClient, watch: list[str] | None = None) -> dict | None:
        body = self.request_body(watch)
        sent = len(body["events"])
        resp = await client.post(self.url, json=body, headers={"X-EA-Token": self.token})
        if resp.status_code != 200:
            self.log.append(f"HTTP {resp.status_code}")
            return None
        if self.drop_next_response:
            # The core processed the request but the EA never saw the answer: keep events, skip commands.
            self.drop_next_response = False
            return None
        del self.events[:sent]
        self.events_dropped -= body["events_dropped"]
        data = resp.json()
        self.handle_response(data)
        return data

    def handle_response(self, data: dict) -> None:
        mode = data.get("mode")
        live_ack = bool(data.get("live_ack"))
        if "bot_magics" in data:
            self.bot_magics = {int(m) for m in data.get("bot_magics") or []}
        self.check_bot_policy(mode, live_ack)
        for cmd in data.get("commands") or []:
            cid = int(cmd["cmd_id"])
            if cid in self.executed:
                ok, msg = self.executed[cid]
                self.events.append({"type": "ack", "cmd_id": cid, "ok": ok,
                                    "message": "duplicate cmd_id: already processed"})
                continue
            control = cmd["type"] in ("GET_BARS", "LIST_CHARTS", "DETACH_EA")
            allowed = control or (mode == "demo" and self.trade_mode == "demo") or (mode == "live" and live_ack)
            if int(cmd.get("expires_at") or 0) <= 0:
                ok, msg = False, "command without expires_at refused"
            elif not allowed:
                ok, msg = False, f"refused: mode={mode} account={self.trade_mode}"
            elif time.time() > int(cmd["expires_at"]):
                ok, msg = False, "command expired"
            else:
                ok, msg = self.execute(cmd)
                self.applied_count[cid] = self.applied_count.get(cid, 0) + 1
            self.executed[cid] = (ok, msg)
            if self._extra is not None:  # EA mirror: the result event is queued BEFORE the ack
                for x in (self._extra if isinstance(self._extra, list) else [self._extra]):
                    self.push(x)
                self._extra = None
            self.push({"type": "ack", "cmd_id": cid, "ok": ok, "message": msg})
        if self.attach_silent:
            self.events = [e for e in self.events if e.get("type") not in ("ack", "ea_attached", "ea_verified")]

    _extra: dict | None = None

    def execute(self, cmd: dict) -> tuple[bool, str]:
        t = cmd["type"]
        if t == "GET_BARS":
            n = int(cmd["count"])
            if not 1 <= n <= 500 or cmd["symbol"] not in self.quotes:
                return False, "invalid symbol or count"
            data = self.bars.get((cmd["symbol"], cmd["timeframe"]))
            if data is None:
                q = self.quotes[cmd["symbol"]]
                now = int(time.time()) // 3600 * 3600
                data = [[now - (n - i) * 3600, q.bid, q.bid + 1, q.bid - 1, q.bid, 100] for i in range(n)]
            self._extra = {"type": "bars", "cmd_id": cmd["cmd_id"], "symbol": cmd["symbol"],
                           "timeframe": cmd["timeframe"], "bars": data[-n:]}
            return True, ""
        if t == "LIST_CHARTS":
            self._extra = {"type": "charts", "cmd_id": cmd["cmd_id"], "charts": [dict(c) for c in self.charts]}
            return True, ""
        if t == "ATTACH_EA":
            m = int(cmd.get("magic") or 0)
            if m <= 0 or m == self.magic or m not in self.bot_magics:
                return False, "bot magic must be one of the core's bot_magics"
            if any(c["bot"] == cmd["bot"] for c in self.charts):
                return False, "bot already attached"
            if len([c for c in self.charts if c.get("bot")]) >= 8:
                return False, "too many bot charts (max 8)"
            if not cmd.get("expert"):
                return False, "missing expert name; refused (verification needs it)"
            why = template_mismatch(cmd["template"], cmd["expert"], m)
            if why:
                return False, why
            if cmd["symbol"] not in self.quotes:
                return False, f"symbol '{cmd['symbol']}' not found"
            cid = str(next(self._chart_ids))
            self.templates[cmd["bot"]] = cmd["template"]
            expert = "" if (self.verify_fail or self.attach_silent) else cmd["expert"]
            self.charts.append({"id": cid, "symbol": cmd["symbol"], "timeframe": cmd["timeframe"],
                                "expert": expert, "bot": cmd["bot"], "self": False})
            attached = {"type": "ea_attached", "cmd_id": cmd["cmd_id"], "bot": cmd["bot"], "chart_id": cid,
                        "symbol": cmd["symbol"], "timeframe": cmd["timeframe"], "magic": m}
            # EA mirror: after ChartApplyTemplate it checks CHART_EXPERT_NAME and reports the outcome
            if self.verify_fail:
                self.charts = [c for c in self.charts if c["id"] != cid]
                verdict = {"type": "ea_attach_failed", "bot": cmd["bot"], "chart_id": cid,
                           "reason": "expert not loaded on the chart"}
            else:
                verdict = {"type": "ea_verified", "bot": cmd["bot"], "chart_id": cid, "expert": expert}
            self._extra = [attached, verdict]
            return True, ""
        if t == "DETACH_EA":
            cid = cmd.get("chart_id") or ""
            if cid and not any(c["id"] == cid and c.get("bot") for c in self.charts):
                return False, f"chart {cid} was not opened by this EA; refused"
            before = len(self.charts)
            # EA mirror: closes the given chart AND the chart mapped to the bot (they may differ)
            self.charts = [c for c in self.charts
                           if not (c["bot"] == cmd.get("bot") or (cmd.get("chart_id") and c["id"] == cmd["chart_id"]))]
            closed = len(self.charts) < before
            self._extra = {"type": "ea_detached", "cmd_id": cmd["cmd_id"], "bot": cmd.get("bot"),
                           "chart_id": cmd.get("chart_id", ""), "closed": closed}
            return True, "" if closed else "chart already closed"
        if t == "OPEN":
            sym = cmd["symbol"]
            q = self.quotes.get(sym)
            if q is None:
                return False, f"symbol {sym} not found"
            if float(cmd.get("max_deviation") or 0) > 0 and round(float(cmd["max_deviation"]) / q.point) > 200:
                return False, "max_deviation exceeds 200 points"
            om = int(cmd.get("magic") or self.magic)
            if self.margin_mode == "netting":
                other = next((p for p in self.positions if p["symbol"] == sym and p["magic"] != om), None)
                if other is not None:
                    return False, (f"netting_foreign_position: {sym} already has position #{other['ticket']} "
                                   f"with magic {other['magic']}; refused on a netting account")
            side, order = cmd["direction"], cmd["order"]
            if order == "market":
                price = q.ask if side == "buy" else q.bid
                m = int(cmd.get("magic") or self.magic)
                if not self._ours(m):
                    return False, f"magic {m} is not managed by this EA"
                p = self._new_position(sym, side, cmd["volume"], price, cmd["sl"], cmd["tp"], magic=m)
                p["comment"] = f"kb:{int(cmd['cmd_id']) % 1000000000}"   # EA mirror: comment kb:<cmd_id>
                self._extra = {"type": "opened", "cmd_id": cmd["cmd_id"], "ticket": p["ticket"], "symbol": sym,
                               "side": side, "volume": cmd["volume"], "price": price, "sl": cmd["sl"], "tp": cmd["tp"]}
                return True, ""
            otype = f"{side}_{order}"
            o = {"ticket": next(self._tickets), "symbol": sym, "type": otype, "volume": cmd["volume"],
                 "price": cmd["price"], "sl": cmd["sl"], "tp": cmd["tp"], "magic": int(cmd.get("magic") or self.magic),
                 "comment": f"kb:{int(cmd['cmd_id']) % 1000000000}",
                 "time": int(time.time())}
            self.orders.append(o)
            self._extra = {"type": "placed", "cmd_id": cmd["cmd_id"], "ticket": o["ticket"], "symbol": sym,
                           "side": side, "order_type": otype, "volume": cmd["volume"], "price": cmd["price"],
                           "sl": cmd["sl"], "tp": cmd["tp"]}
            return True, ""
        if t in ("CLOSE", "CLOSE_PARTIAL"):
            p = next((x for x in self.positions if x["ticket"] == cmd["ticket"]), None)
            if p is None:
                return False, f"position #{cmd['ticket']} not found"
            q = self.quotes[p["symbol"]]
            vol = p["volume"] if t == "CLOSE" else cmd["volume"]
            if t == "CLOSE_PARTIAL" and vol > p["volume"] + 1e-9:
                return False, f"partial volume {vol} exceeds position volume {p['volume']}"
            self._close(p, vol, q.bid if p["type"] == "buy" else q.ask, "command")
            return True, ""
        if t == "CLOSE_ALL":
            if "magic" in cmd and int(cmd["magic"] or 0) <= 0:
                return False, "CLOSE_ALL with magic <= 0 refused"
            m = int(cmd.get("magic") or self.magic)
            if cmd.get("kill") and m == self.magic:
                return False, "kill-switch CLOSE_ALL must not target the bridge/manual magic"
            if not self._ours(m):
                return False, f"magic {m} is not managed by this EA"
            if self.close_fail_magic == m:
                return False, "simulated close failure"
            targets = [p for p in self.positions if p["magic"] == m and
                       (not cmd.get("symbol") or p["symbol"] == cmd["symbol"])]
            if cmd.get("cancel_pending"):
                self.orders = [o for o in self.orders if o["magic"] != m]
            for p in targets:
                q = self.quotes[p["symbol"]]
                self._close(p, p["volume"], q.bid if p["type"] == "buy" else q.ask, "command")
            if not targets and cmd.get("symbol"):
                # EA mirror: a symbol that matches nothing is a failure, not a silent success
                return False, f"no positions for symbol {cmd['symbol']}"
            return True, "" if targets else "no positions to close"
        if t == "MODIFY":
            target = next((x for x in self.positions + self.orders if x["ticket"] == cmd["ticket"]), None)
            if target is None:
                return False, f"#{cmd['ticket']} not found"
            if str(target.get("type", "")).endswith("_stop_limit"):
                return False, f"stop-limit orders cannot be modified by this EA (#{cmd['ticket']})"
            for k in ("sl", "tp"):
                if k in cmd:
                    target[k] = cmd[k]
            return True, ""
        if t == "CANCEL_PENDING":
            o = next((x for x in self.orders if x["ticket"] == cmd["ticket"]), None)
            if o is None:
                return False, f"order #{cmd['ticket']} not found"
            self.orders.remove(o)
            return True, ""
        if t == "BREAKEVEN":
            moved = 0
            bm = int(cmd.get("magic") or self.magic)
            if cmd.get("ticket"):
                p = next((x for x in self.positions if x["ticket"] == cmd["ticket"]), None)
                if p is None or p["magic"] != bm:
                    return False, f"position #{cmd['ticket']} not found or not of magic {bm}"
            for p in self.positions:
                if p["magic"] != bm or (cmd.get("ticket") and p["ticket"] != cmd["ticket"]):
                    continue
                buf = cmd.get("buffer_points", 0) * self.quotes[p["symbol"]].point
                p["sl"] = p["price_open"] + (buf if p["type"] == "buy" else -buf)
                moved += 1
            return (True, f"{moved} position(s) moved") if moved else (False, "no position to move")
        return False, f"unknown command type: {t}"


async def _cli() -> None:
    ap = argparse.ArgumentParser(description="EA simulator for a running mt5-trader core")
    ap.add_argument("--url", default="http://127.0.0.1:8080/ea/sync")
    ap.add_argument("--token", required=True)
    ap.add_argument("--real", action="store_true", help="report a REAL account (demo mode must refuse)")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--count", type=int, default=0, help="stop after N syncs (0 = forever)")
    args = ap.parse_args()
    sim = EASim(token=args.token, trade_mode="real" if args.real else "demo", url=args.url)
    async with httpx.AsyncClient(timeout=5) as client:
        n = 0
        watch = None
        while not args.count or n < args.count:
            data = await sim.sync(client, watch)
            if data:
                watch = data.get("watch")
                for c in data.get("commands") or []:
                    print(f"[sim] command {c['cmd_id']} {c['type']}", flush=True)
            n += 1
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(_cli())


# --------------------------------------------------------------------------- EA mirrors (pure functions)

def template_mismatch(tpl: str, expert: str, magic: int) -> str:
    """KomutaBridgeEA.mq5 TemplateMatches mirror: "" when the template loads ``expert`` and every input whose name
    contains "magic" equals ``magic``; otherwise the reason."""
    name_ok, in_inputs = False, False
    for raw in tpl.split("\n"):
        ln = raw.strip()
        if ln == f"name={expert}":
            name_ok = True
        if ln == "<inputs>":
            in_inputs = True
            continue
        if ln == "</inputs>":
            in_inputs = False
            continue
        if not in_inputs or "=" not in ln or ln.index("=") == 0:
            continue
        key, _, val = ln.partition("=")
        if "magic" in key.lower():
            try:
                ok = int(val) == magic
            except ValueError:
                ok = False
            if not ok:
                return f"template input {key} does not match the declared magic {magic}"
    return "" if name_ok else f"template does not load the declared expert '{expert}'"


def take_instance_lock(gv: dict, me: int, alive, sleep, wait_steps: int = 10) -> bool:
    """TakeInstanceLock mirror. ``gv`` holds the terminal global variables (flag, owner); ``alive(id)`` says whether a
    chart exists; ``sleep()`` is one LOCK_OWNER_WAIT_MS step (tests use it to interleave the winner's write)."""
    gv.setdefault("flag", 0.0)
    if gv["flag"] == 0.0:            # GlobalVariableSetOnCondition(name, 1, 0): atomic
        gv["flag"] = 1.0
        gv["owner"] = me             # WriteLockOwner (another copy may run between these two lines)
        return True
    owner = gv.get("owner", 0)
    steps = 0
    while owner == 0 and steps < wait_steps:   # flag taken, owner not written yet: wait instead of taking over
        sleep()
        owner = gv.get("owner", 0)
        steps += 1
    if owner == me:
        return True
    if owner != 0 and alive(owner):
        return False
    gv["owner"] = me                 # dead owner (or none after waiting): take over and verify
    return gv.get("owner") == me


# --------------------------------------------------------------------------- EA lock id helpers
# Mirror of KomutaBridgeEA.mq5 SplitId/JoinId: a chart id (~1.3e17) does not fit a double's 53-bit
# mantissa, so the instance lock stores it as two 32-bit halves in two terminal global variables.

def split_id(chart_id: int) -> tuple[float, float]:
    u = chart_id & 0xFFFFFFFFFFFFFFFF
    return float(u >> 32), float(u & 0xFFFFFFFF)


def join_id(hi: float, lo: float) -> int:
    u = (int(hi) << 32) | int(lo)
    return u - (1 << 64) if u >= (1 << 63) else u
