English · [Türkçe](tr/BOTS.md)

# Algo trading: EA bots and Python strategies

> Two ways to trade automatically, both behind the same guard (MODE, per-unit magic, max lot, max positions,
> daily loss limit, kill-switch): host your own MT5 Expert Advisor (`experts/<name>/`) or write a Python strategy
> (`strategies/*.py`). Everything starts OFF and needs a Telegram confirmation. Not investment advice.

> ⚠️ **Strategy and EA code must be TRUSTED code.** Python strategies run in the same process as the core (they can reach
> the environment variables/secrets); EAs run inside MT5 with DLL permission. Read code from someone else before you run it.

## Two layers — which one when?

| | EA bot (`experts/<name>/`) | Python strategy (`strategies/*.py`) |
|---|---|---|
| What | A ready-made or self-written MT5 Expert Advisor (`.ex5`/`.mq5`) | `async def on_bar(ctx, bars)` |
| Who opens orders | the EA, **directly** inside MT5 | the core, through the bridge EA (the same queue) |
| Pre-order checks | none (the EA opens by itself); limits are **monitored afterwards**, the kill-switch fires if breached | on every order: MODE, risk rules, strategy limits |
| Speed | tick level | closed bar (checked every 10 s by default) |
| Knowledge needed | MQL5 / a ready EA | Python |
| Dry mode | **starts in demo/live only** | orders are recorded, not sent |
| Guide | [ADD-EA.md](ADD-EA.md) | [WRITE-A-STRATEGY.md](WRITE-A-STRATEGY.md) |

In short: the first if you have a working EA; the second if you prefer Python over MQL or want every order to pass through the core's protection.

```mermaid
flowchart LR
    TG[Telegram<br/>/botbaslat · /strateji ac] -- "confirm button + limits" --> ALGO
    subgraph Core
      ALGO[AlgoManager<br/>limits · kill-switch · watchdog]
      STR[strategies/*.py<br/>on_bar] --> Q[(command queue<br/>MODE + risk)]
      ALGO --> Q
    end
    Q -- "OPEN · CLOSE_ALL{magic} · ATTACH_EA · DETACH_EA · GET_BARS" --> KB[KomutaBridgeEA]
    KB -- "ChartOpen + ChartApplyTemplate" --> BOT[Your EA<br/>on its own chart]
    KB -- "positions (magic) · closes · bars" --> ALGO
```

## Shared protection (cannot be exceeded)

1. **Confirmation:** starting a bot/strategy always needs a Telegram button (even with `CONFIRM_TRADES=false`) and shows the limits. Two steps over MCP.
2. **Mode:** with `MODE=demo` it does not start if the account is not DEMO; `live` only with `LIVE_ACK=I-ACCEPT-THE-RISK`; an EA bot does not start in `dry`.
3. **Magic separation:** each bot/strategy has its own magic number; a bot **and** strategy that collides with the bridge EA's/manual trades' magic (`EA_MAGIC`) or
   with each other is disabled. The kill-switch close command always carries the unit's own magic;
   the EA refuses a kill-switch close with no magic/magic 0 or aimed at the bridge magic (a position you opened by hand is not closed).
4. **Limits** (for each bot/strategy; `bot.yaml`/`@strategy(limits=…)` can only give LOWER ones):
   | Variable | Default | Meaning |
   |---|---|---|
   | `BOT_MAX_LOT` | `0.1` as set in the manifests and `.env.example`; when unset the code falls back to `MAX_LOT` (never above it) | the maximum lot of a single position |
   | `BOT_MAX_POSITIONS` | `3` | the maximum open positions of that magic |
   | `BOT_DAILY_LOSS_PERCENT` | `3` | today's (UTC) realised + open loss ≥ this % of the start-of-day balance |
5. **Kill-switch:** if a limit is breached or the mode/account protection breaks while running (e.g. switched to a real account in demo mode):
   the bot chart is closed / the strategy stops, that magic's positions are closed and its pending orders deleted,
   the `bot.killed` + `order.error` events are emitted, and a 🛑 notification goes to Telegram. The state becomes `killed`; restarting needs a new confirmation.
   If closing fails (a broker refusal, etc.) the close is retried with exponential backoff
   (5, 10, 20 … 300 s) as long as a position remains on that magic, and Telegram is notified on every attempt.
   The protection also covers bots in the `starting` state (the template was applied but verification has not arrived yet).
6. **Watchdog:** if the EA goes silent the bots are **considered stopped**; when the EA returns, the bot charts MT5 restored are closed
   (so they do not run again without confirmation). The strategy runner does not run while the EA is not connected.
7. **EA-side bot policy (tightening):** the bridge EA closes all bot charts itself if the mode does not allow trading or the account/server/account type
   changed (a `bots_stopped` event); because the mode is not yet known every time the bridge EA starts,
   restored bot charts are also closed. At most 8 bots run at the same time. The template must load the EA named by `ea_file` in `bot.yaml`, and
   every input whose name contains "magic" must equal the bot's `magic` (the core and the EA check it twice).
   Closes are written with the position's own magic; the core also attributes the loss to a unit through the ticket→magic mapping.
8. **A strategy error** stays contained and the core keeps running: the error is a `strategy.error` event + a Telegram notification; after 3 consecutive errors the strategy stops.
9. **Stop loss:** every strategy order needs `sl=` (`BOT_REQUIRE_SL`, default `true`; otherwise refused with
   `sl_required`), it must lie within `SL_MAX_DISTANCE_PERCENT` (default 20) of the price (`sl_invalid`) and
   `ctx.modify` cannot remove it. EA bots open their own orders inside MT5, so the core cannot
   enforce an SL for them: make sure your EA sets one (the start preview says so).
10. **Stopped units and restarts:** a unit that is not running (stopped by you, by a mode change or by the restart rule)
    is never killed or closed automatically. If its open positions exceed a limit you get a high-priority alert,
    repeated every `LIMIT_BREACH_REMINDER_MIN` minutes (default 60, `0` = none): close them (panel/Telegram) or restart
    the unit. After a restart the first EA sync sends one restart report (units with positions, positions closed while
    down, expired commands that were NOT executed late); a kill-switch close that was retrying keeps retrying.

Note: an EA bot's orders are opened inside MT5; the core cannot stop them **in advance**. The protection is the kill-switch that monitors
positions on every sync (≈1 s) and fires when the limit is exceeded. Your own EA should have its own risk settings too.

## Telegram

| Command | What |
|---|---|
| `/botlar` | all bots/strategies: state, magic, positions, today's P/L, definition errors |
| `/botbaslat <name> [symbol] [tf]` | start an EA bot (confirmation + limits) |
| `/botdurdur <name> [kapat]` | close the chart; with `kapat` also close its positions |
| `/botdurum [name]` | details: limits, the loss-limit amount, the EA link |
| `/otoislem` | the MT5 AutoTrading state (report only; switch it with the button on the remote screen) |
| `/strateji liste\|durum\|ac <name>\|kapat <name>` | Python strategies |

Tools (bridge/MCP): `mt5.bots`, `mt5.bot_status`, `mt5.bot_start`, `mt5.bot_stop`, `mt5.strategies`,
`mt5.strategy_start`, `mt5.strategy_stop`, `mt5.autotrading`. Events: `bot.killed`, `strategy.error`.

## AutoTrading

The container turns the terminal's "Algo Trading" button on at start with `common.ini` (`[Experts] Enabled=1`,
`deploy/mt5/mt5-settings.py`) and the startup setting (`AllowLiveTrading=1`). If `/otoislem` says it is off, press the
button on the remote screen. The bot template gives the EA algo permission with `expertmode=5` (verify on first install, see ADD-EA.md).

## Verify on first install

- The template (`.tpl`) format and `ChartApplyTemplate`'s behaviour when loading from the `\Files\` path are yet to be tried on a live MT5.
  Check them on first install: [ADD-EA.md → First-install check](ADD-EA.md#first-install-check).
- KomutaBridgeEA's new commands (ATTACH_EA, DETACH_EA, LIST_CHARTS, GET_BARS) are tested with the EA simulator; confirm they compile
  on first install (`metaeditor: … Result: 0 errors` in the container log).
