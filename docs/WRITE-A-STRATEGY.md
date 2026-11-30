English · [Türkçe](tr/WRITE-A-STRATEGY.md)

# Write a Python strategy

> `strategies/*.py` → `@strategy(name, symbols, timeframe)` on `async def on_bar(ctx, bars)`. Bars come from the
> EA (`GET_BARS` / CopyRates); `ctx.buy/sell/close/modify` go through the same queue, MODE guards, risk rules and the
> strategy's limits. Off by default; `/strateji ac <name>` + confirm. Not investment advice.

> ⚠️ **STRATEGY CODE MUST BE TRUSTED CODE.** A strategy runs **in the same process** as the core: it can reach the environment variables
> and the secrets (the bot token, the bridge token, the MT5 password if given) and can reach the network. `ctx` carries no reference
> to the core, but this is **not a sandbox**. **Read a strategy you got from someone else before you run it.**

## The smallest strategy

```python
# strategies/mine.py
from mt5_trader.algo import strategy

@strategy("mine", symbols=["XAUUSD"], timeframe="H1", bars=60,
          limits={"max_lot": 0.01, "max_positions": 1, "daily_loss_percent": 1})
async def on_bar(ctx, bars):
    if bars[-1].close > bars[-2].close and not ctx.positions:
        await ctx.buy(0.01, sl=bars[-1].low)
```

Full example: [`strategies/ornek_ma_cross.py`](../strategies/ornek_ma_cross.py) (an SMA crossover, **not investment advice**).

## `@strategy(...)`

| Parameter | Meaning |
|---|---|
| `name` | a-z 0-9 _ - (at most 32); the name in Telegram |
| `symbols` | a list of symbols (aliases and case are resolved with `SYMBOL_ALIASES`) |
| `timeframe` | `M1 M5 M15 M30 H1 H4 D1 W1 MN1` |
| `bars` | the number of bars requested on each call (2–500); only **closed** bars are given (the forming bar is left out) |
| `magic` | optional; derived from the name if absent (800000–899999). Positions are opened with this magic. The same magic as `EA_MAGIC` (bridge/manual trades) or another bot/strategy is **rejected** (the strategy is disabled, an error in `/botlar`) |
| `limits` | `max_lot`, `max_positions`, `daily_loss_percent` — can only be lower than the `BOT_*` ceilings |

`on_bar` can be written in two forms:

- **`async def on_bar`** → runs in the event loop; `await ctx.buy(...)`. **Never block** (`time.sleep`, a long CPU
  loop, a synchronous network request): it freezes the whole core (Telegram, EA sync). An async strategy that blocks is detected
  and stopped, but the core waits for as long as the blocking continues.
- **`def on_bar`** (synchronous) → runs in a separate thread; `ctx.buy(...)` returns the result directly (no `await`).
  Choose this if you will do heavy computation.

Every `STRATEGY_POLL_S` (10 s) the core asks for bars; **if a new bar has closed** `on_bar(ctx, bars)` is called once.
The time limit is `STRATEGY_TIMEOUT_S` (60 s): a strategy that exceeds it is stopped and reported (a synchronous thread cannot be
forcibly killed in Python; it continues until it finishes in the background). The last processed bar is kept in SQLite: after a restart processing continues with the next new bar.

## `bars`

A list of `Bar` from oldest to newest: `time` (Unix UTC, open), `open`, `high`, `low`, `close`, `volume` (tick volume).
`bars[-1]` is the last **closed** bar.

## `ctx`

| Member | What |
|---|---|
| `ctx.symbol`, `ctx.timeframe`, `ctx.magic`, `ctx.strategy` | context |
| `ctx.positions` | this strategy's (magic) open positions on this symbol (the EA's last report) |
| `ctx.account` | balance, equity, account type … |
| `await ctx.buy(volume=None, *, sl=None, tp=None, price=None, risk_percent=None)` | buy; with `price` limit/stop is automatic |
| `await ctx.sell(...)` | sell |
| `await ctx.close(ticket=None)` | close this strategy's position(s) |
| `await ctx.modify(ticket, *, sl=None, tp=None)` | SL/TP |
| `ctx.log(msg)` · `ctx.notify(msg)` | the service log · a Telegram notification |

Orders are processed **in sequence** per strategy (a lock): several `ctx.buy` at the same time cannot exceed the limit. `max_positions`
counts open positions **+ pending orders + queued/sent OPEN commands**.
Each order: is the strategy on → the kill-switch check → `max_positions` → the MODE guard (a DEMO account in `demo`, only
a record in `dry`) → lot/SL/TP validation and risk rules (`MAX_LOT`, `MAX_RISK_PERCENT`, the rules in plugins) → `max_lot` →
just before it is queued, the strategy state and limits are checked **again** (if the kill-switch fired in between, the order does not go).
A blocked order raises `ToolError`; if you do not catch it, it counts as a strategy error.

**A stop loss is required.** Every `ctx.buy` / `ctx.sell` must pass `sl=<price>` (a price level, not a distance);
without it the order is refused with `ToolError` code `sl_required` (`BOT_REQUIRE_SL`, default `true`, environment
only). `ctx.modify(ticket, sl=0)` (removing the SL) is refused the same way; moving it is fine. The SL must lie within
`SL_MAX_DISTANCE_PERCENT` (default 20) of the entry / current price, else `sl_invalid`; nan / inf are refused
(`invalid_args`). Keep it simple, e.g.
the lowest low of the last bars for a buy:

```python
recent = bars[-10:]
await ctx.buy(0.01, sl=min(b.low for b in recent))   # sell: sl=max(b.high for b in recent)
```

That rule is only an example (the same one `strategies/ornek_ma_cross.py` uses); use your own.

## Error isolation

An exception in `on_bar` stays inside the strategy and the core keeps running: a `strategy.error` event + a Telegram ⚠️; after **3 consecutive errors** the strategy stops
(`/strateji durum` shows the reason). A successful call resets the counter.

## On / off

```
/strateji liste
/strateji ac mine           preview (symbols, magic, limits) + Confirm
/strateji kapat mine        open positions stay (use /kapat to close them)
```

The on/off state is kept in SQLite; when the service restarts, strategies that were on continue (if the mode allows).

## Test (with `tests/ea_sim.py`)

```python
from conftest import Env, run
from mt5_trader.algo import StrategyDef

async def on_bar(ctx, bars):
    if not ctx.positions:
        await ctx.buy(0.01, sl=bars[-1].low - 5)   # a stop loss is required (BOT_REQUIRE_SL)

def test_mine():
    async def go():
        s = StrategyDef("mine", ["XAUUSD"], "H1", on_bar, magic=820010, bars=30)
        e = Env(strategies={"mine": s})
        e.sim.bars[("XAUUSD", "H1")] = [[1_700_000_000 + i * 3600, 2000, 2001, 1999, 2000, 1] for i in range(31)]
        await e.sync()
        first = await e.stack.call("mt5.strategy_start", {"name": "mine"})
        await e.run(e.stack.call("mt5.strategy_start", {"name": "mine"}, confirm_id=first["confirm_id"]))
        await e.run(e.algo.run_once())        # asks for bars, calls on_bar
        await e.sync()
        assert [p["magic"] for p in e.sim.positions] == [820010]
    run(go())
```

```bash
.venv/bin/python -m pytest -q
```

To see the real flow locally: start the core and the EA simulator ([SETUP §5](SETUP.md#5-core-only-no-mt5)),
call `mt5.strategy_start` in two steps with `curl`; the simulator produces fixed bars.

## Rules

- The strategy file is loaded at start; the service keeps running with a broken file (`/botlar` → error).
- Do not write code that switches off the limits/kill-switch; do not bypass the core's `trader.submit` and put commands to the EA directly in the queue.
- Pass an SL with every order (`sl=`); do not try to open without one or remove it later.
- Try your strategy forward on a demo account first.
