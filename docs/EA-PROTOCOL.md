English · [Türkçe](tr/EA-PROTOCOL.md)

# EA ↔ core protocol (v1)

> The EA polls `POST /ea/sync` on the loopback-only EA listener every second with its account,
> quotes, positions, pending orders and queued events; the core answers with the mode, the symbols to
> watch and the commands to execute. Commands are idempotent (cmd_id), expire (`expires_at`) and only
> run when the mode allows it on BOTH sides.

Implemented by: the core `src/mt5_trader/core.py` + `ea_app.py`, the EA `mt5/KomutaBridgeEA.mq5`,
the simulator `tests/ea_sim.py` (the tests verify this contract end to end).

> ⚠️ **Compile check on first install:** the EA is compiled by MetaEditor in the container (the development machine has no
> MetaEditor). The rules on the EA side are mirrored one to one in the simulator and tested (`tests/test_ea_review2.py` checks that every rule is also present in the MQL source); on first install
> check the build log for the line `Result: 0 errors`.

## Transport

| | |
|---|---|
| Endpoint | `POST http://127.0.0.1:<EA_PORT>/ea/sync` (default 8080) |
| Listener | loopback only (`EA_HOST` = 127.0.0.1 / ::1 / localhost; if any other address is given the core does not start) |
| Identity | `X-EA-Token: <EA_TOKEN>`; wrong/missing → `401`. Constant-time comparison |
| Body | UTF-8 JSON, at most 512 KiB (`413`); `protocol` ≠ 1 or broken JSON → `400` |
| Frequency | the EA uses `OnTimer` with `SyncIntervalMs` (default 1000 ms) |
| HTTP | the EA tries `WebRequest` first; if the MT5 allow-list is empty (error 4014) and the DLL permission is on, it falls back to WinINet (`HttpMode=0`). `1` = WebRequest only, `2` = WinINet only |
| Bridge port | `/ea/sync` is **not** on the bridge/MCP port (404) |

Helper endpoints (on the same loopback listener, unauthenticated, read-only): `GET /ea/status`
(`{ok, ea_online, last_sync_age_s, mode}`; used by the MT5 watchdog), `GET /health`.

EA token: if the `EaToken` input is empty the EA reads the file `MQL5\Files\komuta_ea_token.txt` (then Common\Files).
The container (`deploy/mt5/start-mt5.sh`) writes the `EA_TOKEN` value to these files on every start.

## Request (EA → core)

```json
{
  "protocol": 1,
  "ea_version": "1.00",
  "magic": 770088,
  "events_dropped": 0,
  "account": {
    "login": 12345678, "server": "Exness-MT5Trial8", "currency": "USD",
    "balance": 10000.0, "equity": 10012.4, "margin": 40.1, "margin_free": 9972.3,
    "leverage": 500, "trade_mode": "demo", "margin_mode": "hedging",
    "trade_allowed": true, "trade_block_reason": ""
  },
  "quotes": [
    {"symbol": "XAUUSDm", "bid": 2000.12, "ask": 2000.32, "time": 1795109454,
     "digits": 2, "point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "tick_value_loss": 1.0, "contract_size": 100.0,
     "volume_min": 0.01, "volume_step": 0.01, "volume_max": 200.0,
     "stops_level": 0, "trade_mode": "full"}
  ],
  "positions": [
    {"ticket": 100001, "symbol": "XAUUSDm", "type": "buy", "volume": 0.05,
     "price_open": 2000.30, "price_current": 2000.12, "sl": 1990.0, "tp": 2050.0,
     "profit": -0.9, "swap": 0.0, "magic": 770088, "comment": "kb:109474069", "time": 1795109400}
  ],
  "orders": [
    {"ticket": 100002, "symbol": "XAUUSDm", "type": "buy_limit", "volume": 0.01,
     "price": 1995.0, "sl": 0.0, "tp": 2005.0, "magic": 770088, "comment": "kb:109475001",
     "time": 1795109420}
  ],
  "events": [
    {"type": "ack", "cmd_id": 1795109474069, "ok": true, "message": ""},
    {"type": "opened", "cmd_id": 1795109474069, "ticket": 100001, "symbol": "XAUUSDm", "side": "buy",
     "volume": 0.05, "price": 2000.30, "sl": 1990.0, "tp": 2050.0},
    {"type": "placed", "cmd_id": 1795109475001, "ticket": 100002, "symbol": "XAUUSDm", "side": "buy",
     "order_type": "buy_limit", "volume": 0.01, "price": 1995.0, "sl": 0.0, "tp": 2005.0},
    {"type": "pending_filled", "order": 100002, "ticket": 100002, "deal": 500010, "symbol": "XAUUSDm",
     "side": "buy", "volume": 0.01, "price": 1995.0},
    {"type": "closed", "ticket": 100001, "deal": 500011, "symbol": "XAUUSDm", "price": 2050.0,
     "profit": 248.5, "swap": 0.0, "commission": 0.0, "reason": "tp", "magic": 770088,
     "position_magic": 770088, "volume": 0.05},
    {"type": "error", "cmd_id": 0, "message": "...", "time": 1795109500}
  ]
}
```

| Field | Note |
|---|---|
| `account.trade_mode` | `demo` \| `real` \| `contest` (MT5 `ACCOUNT_TRADE_MODE`). The basis of the demo guard |
| `quotes` | the chart symbol + the core's `watch` list (the EA adds the symbol to Market Watch) |
| `quotes[].tick_value_loss` | **optional** (EA 1.00+ sends it): `SYMBOL_TRADE_TICK_VALUE_LOSS`, the tick value in the losing direction. The core uses it in risk/lot calculation if present, otherwise `tick_value` (compatible with older EAs) |
| `opened.ticket` | the **position** ticket: the `DEAL_POSITION_ID` of the deal (on a netting account the order ticket is not the position ticket) |
| `positions`, `orders` | only those with `magic == MagicNumber`, all symbols; `orders` only pending types |
| `events` | events accumulated since the last successful sync (kept persistently in a file). If the response is not 200 the same events are sent again |
| `closed.reason` | `tp`, `sl`, `manual`, `command`, `stopout`, `unknown` (MT5 `DEAL_REASON`) |
| `pending_filled` | a pending order was filled (the entry deal, order type limit/stop) |
| `closed.magic` / `closed.position_magic` | the magic of the closing deal / the **opening** magic of the position (**optional**, EA 1.00+ revision). The EA now closes with the position's own magic; the old EA closed with the bridge magic. The core attributes the loss to a unit in order `magic` → `position_magic` → a previously seen ticket→magic mapping (a close with an unknown magic also counts toward the daily loss if it was a bot position) |
| `events_dropped` | **optional**: the number of events dropped when the queue (1000) is full. If >0 the core writes a warning, records `ea.events_dropped` and notifies Telegram; the EA subtracts from the counter what it reported |
| numeric fields | the core bounds them: money absolute ≤ 1e12, price 0…1e9, volume 0…1e6, no NaN/infinity ([SECURITY.md](SECURITY.md)) |

## Response (core → EA)

```json
{
  "protocol": 1,
  "mode": "demo",
  "live_ack": false,
  "magic": 770088,
  "server_time": 1795109455,
  "watch": ["XAUUSDm", "EURUSDm"],
  "commands": [
    {"cmd_id": 1795109474069, "type": "OPEN", "expires_at": 1795109504,
     "symbol": "XAUUSDm", "direction": "buy", "order": "market", "volume": 0.05,
     "price": 0.0, "sl": 1990.0, "tp": 2050.0, "max_deviation": 2.0},
    {"cmd_id": 1795109475001, "type": "OPEN", "expires_at": 1795109505,
     "symbol": "XAUUSDm", "direction": "buy", "order": "limit", "volume": 0.01,
     "price": 1995.0, "sl": 0.0, "tp": 2005.0, "max_deviation": 0.0},
    {"cmd_id": 1795109476000, "type": "CLOSE", "expires_at": 1795109506, "ticket": 100001},
    {"cmd_id": 1795109476001, "type": "CLOSE_PARTIAL", "expires_at": 1795109506, "ticket": 100001, "volume": 0.02},
    {"cmd_id": 1795109476002, "type": "CLOSE_ALL", "expires_at": 1795109506, "symbol": ""},
    {"cmd_id": 1795109476003, "type": "MODIFY", "expires_at": 1795109506, "ticket": 100001, "sl": 1995.0},
    {"cmd_id": 1795109476004, "type": "CANCEL_PENDING", "expires_at": 1795109506, "ticket": 100002},
    {"cmd_id": 1795109476005, "type": "BREAKEVEN", "expires_at": 1795109506, "ticket": 0, "buffer_points": 20}
  ]
}
```

### Commands

| `type` | Fields | EA behaviour |
|---|---|---|
| `OPEN` | `symbol`, `direction` buy/sell, `order` market/limit/stop, `volume`, `price` (pending), `sl`, `tp` (0 = none), `max_deviation` (market, in price units; at most **200 points**, more is refused; the core's `MAX_DEVIATION_POINTS` is 1..200) | **On a netting account**, if the symbol already has a position with another magic (including a manually opened `0`) it is refused (`netting_foreign_position: …`). The volume is rounded **down** to the step; min/max are checked. SL/TP on the correct side + stops level. Refused if `OrderCalcMargin` exceeds 50% of free margin. A market order retries once on requote. Pending: buy limit < ask < buy stop, sell stop < bid < sell limit; the filling type is RETURN first, and if refused the symbol's type. The comment is `kb:<cmd_id>` |
| `CLOSE` | `ticket` | only a position of this EA (magic); success if it is already closed |
| `CLOSE_PARTIAL` | `ticket`, `volume` | the volume is rounded down; refused if the remainder would fall below the minimum lot; **refused if the volume is larger than the position**, closes everything if equal. The close uses the position's own magic |
| `CLOSE_ALL` | `symbol` ("" = all) | positions with the magic, 3 rounds. If a symbol is given and no position matches, `ok=false` ("no positions for symbol …"); with no symbol and no positions, `ok=true` |
| `MODIFY` | `ticket`, `sl`?, `tp`? | unchanged if the field is missing, `0` removes it. A position or a pending order; **stop-limit orders are refused** (OrderModify resets the stop-limit price) |
| `CANCEL_PENDING` | `ticket` | deletes a pending order with the magic |
| `BREAKEVEN` | `ticket` (0 = all), `buffer_points`, `magic`? | SL = entry ± buffer; only improves; skipped if the price has not passed the entry. Both a single ticket and "all" touch only the **explicitly given** `magic` (otherwise the bridge magic); `magic` is required for a bot position |

### Rules

1. **Mode (both sides enforce it).** The EA executes a command only if `mode == "demo"` and the account is `ACCOUNT_TRADE_MODE_DEMO`, or
   `mode == "live"` and `live_ack == true`. `dry`, `locked`, a missing/unknown mode → ack `ok=false`.
   The core sends no commands at all in `dry`; in `demo`, if the account is not demo it marks the commands `failed` without sending them;
   in `live`, `live_ack` is `true` only if `LIVE_ACK=I-ACCEPT-THE-RISK` (otherwise the mode is `locked`).
2. **Order and ack.** Commands are executed in order; for each one the result event (`opened`/`placed`/`bars`/…), if any, is
   written to the file first, then the command state and the `ack` (ok/not). If a crash happens in between the result is not lost; the command stays "pending" and
   if it arrives again it is acked with "interrupted, check positions".
   If one of them is malformed (no cmd_id/type), none of the commands in the response is executed.
3. **De-duplication (idempotency).** The EA keeps the `cmd_id`s it executed in `MQL5\Files\komuta_<magic>_cmds.txt` (the last 200;
   "pending" is written before executing). If the same id arrives again it does not execute it, and re-acks the recorded result.
   The core resends a command for which it did not get an ack on every sync.
4. **Expiry.** `expires_at` is **mandatory**: a command without the field or with `<= 0` is refused (`command without expires_at
   refused`); this way an old `cmd_id` that has fallen out of the last 200 records cannot be replayed. If `expires_at` (Unix UTC) + 5 s
   has passed the EA refuses it (`command expired`). Core: a command that could never be sent becomes
   `expired` after `CMD_TTL_S` (30 s); a command that was sent but got no ack becomes `unknown` after `expires_at + 300 s` and
   `order.error` is emitted ("check positions").
5. **`cmd_id`** is time-based (ms) and always grows; even if the database is deleted it will not collide with an old id in the EA's list.
6. **Events are idempotent.** The core keeps the keys `ack:<cmd_id>`, `opened:<cmd_id>:<ticket>`, `closed:<deal>:<volume>`, `filled:<deal>`
   in SQLite; resent events are not emitted a second time.
7. **Single instance.** A second EA with the same magic on the same terminal gets `INIT_FAILED`. The lock flag `kb_lock_<magic>`
   is taken atomically with `GlobalVariableSetOnCondition(0→1)`; the owner chart id is stored as `kb_lock_<magic>_hi` / `_lo` in **two
   32-bit parts** (a chart id is ~1.3e17 and does not fit the 53 bits of a double; storing it in one variable broke the lock).
   `OnDeinit` releases it only if it is the owner. A lock belonging to a dead chart is taken over. **Race:** while the copy that took the flag
   is between `SetOnCondition` and `WriteLockOwner`, a second copy sees the flag as 1 and the owner as 0; it no longer takes over immediately,
   it waits 10 × 50 ms for the owner to be written, and takes over only if it is still 0 (the winner died before it could write). The logic
   is tested with `split_id/join_id` and `take_instance_lock` in `tests/ea_sim.py`.
8. **A sent command and a mode change.** The core applies the mode/account check only to commands that have not been sent yet (`queued`).
   A command that was already sent (`sent`) is not marked `failed` and not resent even if the mode changes; its result is decided by the EA's ack
   (or the ack wait time).

## Algo layer additions (backward compatible, [BOTS.md](BOTS.md))

All are **optional** fields/commands: an old EA refuses an unknown command with `unknown command type` (safe) and ignores an unknown field.

**Response** `bot_magics: [910001, 820001]` — the magics of the hosted bots and strategies. The EA reports the positions/orders of these magics
in `positions`/`orders`, sends their closes as `closed` (field `magic`) and accepts commands with these magics.

**Request** `charts: [{"id": "133264412435452046", "symbol": "XAUUSD", "timeframe": "H1", "expert": "MyEA", "bot": "my-bot", "self": false}]`
(the chart id is **text**: ~1.3e17, it does not fit a double). `account.terminal_trade_allowed` (the AutoTrading button).

| Command | Fields | EA | Event |
|---|---|---|---|
| `ATTACH_EA` (trading: the mode guard applies) | `bot`, `symbol`, `timeframe`, `magic` (in bot_magics), `expert` (**required**, the expected EA name), `template` (.tpl text) | The template is validated before writing: it must have a `name=<expert>` line and every input whose name contains "magic" under `<inputs>` must equal the declared `magic` (the core applies the same rule before starting). At most **8** bot charts. Then it writes the template to `MQL5\Files\kb_bot_<bot>.tpl` (UTF-16), `ChartOpen`, `ChartApplyTemplate(id, "\Files\kb_bot_<bot>.tpl")`; it keeps the bot→chart mapping in `komuta_<magic>_charts.txt`. **Verify the template format and behaviour on first install** | `ea_attached {cmd_id, bot, chart_id, symbol, timeframe, magic}` |
| `DETACH_EA` (control) | `bot`, `chart_id` ("" = find from the mapping) | `chart_id` can only be a chart **opened by this EA** (in the mapping); otherwise refused (user charts and other EAs cannot be closed). The pending verification is deleted (no spurious `ea_attach_failed`). `ChartClose` on the given chart **and** the bot's chart in the mapping (if different); the mapping is removed only if the chart really closed; the bridge EA does not close its own chart | `ea_detached {cmd_id, bot, chart_id, closed}` |
| `LIST_CHARTS` (control) | — | open charts | `charts {cmd_id, charts}` |
| `GET_BARS` (control) | `symbol`, `timeframe`, `count` (1–500) | `CopyRates`, oldest to newest | `bars {cmd_id, symbol, timeframe, bars: [[t, o, h, l, c, tick_volume], …]}` (t: Unix UTC) |
| `OPEN` + `magic` | strategy order | the order is opened with that magic (only bot_magics) | — |
| `CLOSE_ALL` + `magic`, `cancel_pending`, `kill` | kill-switch | only the positions of that magic; with `cancel_pending` it also deletes pending orders. If the `magic` field is **present** it must be positive (`0`/negative → refused; it does not fall back to the bridge magic); `kill:true` cannot target the bridge magic | — |
| (the EA itself) | 20 s after ATTACH | is the chart's `CHART_EXPERT_NAME` the expected EA (an empty name is never verified)? The verification list is kept persistently in `komuta_<magic>_verify.txt` | `ea_verified {bot, chart_id, expert}` or it closes the chart and sends `ea_attach_failed {bot, chart_id, reason}` |
| (the EA itself) bot policy | at start and on every response | if the mode does not allow trading (mode unknown/`dry`/`locked`, a real account in demo mode, no live_ack) or the account key (login\|server\|account type) changed it **closes all bot charts**. Because the mode is unknown at every start of the bridge EA, restored bot charts are also closed; restarting needs Telegram confirmation | `bots_stopped {reason, bots: [...]}` → the core marks `running/starting` units `stopped` (one in kill-switch stays `killed`) and notifies Telegram |

**Why the bot policy:** bot EAs open their own orders without going through the bridge EA's `ModeAllows` check. In demo mode, if
the account turned real, a bot could have traded with real money. This is a **tightening** (the MODE guard does not loosen).
For the risk-reducing `CLOSE`/`CLOSE_ALL` the demo-account requirement was deliberately not changed: in demo mode on a real account the EA also refuses
close commands; in that case positions must be closed by hand from MT5.

**Control commands** (`GET_BARS`, `LIST_CHARTS`, `DETACH_EA`) are read-only or risk-reducing: the core sends them in **every mode**
(including dry), and the EA does not apply the mode guard (only `expires_at`). `ATTACH_EA` is a trading command: it needs a DEMO account in demo mode and
`live_ack` in live; the core never starts an EA bot in dry mode.

## Events the core emits (bridge, webhook)

| EA event | Kit event (`emit`) |
|---|---|
| `opened` | `order.opened` (`kind: "market"`) |
| `placed` | `order.opened` (`kind: "pending"`) |
| `pending_filled` | `pending.filled` |
| `closed` | `order.closed` |
| `ack ok=false`, `error`, expiry, no ack | `order.error` (`reason`: `rejected`, `ea_error`, `expired`, `no_ack`, `mode`, `not_demo_account`, `kill_switch`) |
| (core) limit breach | `bot.killed {unit, kind, magic, reason}` |
| (core) strategy exception | `strategy.error {strategy, symbol, error, count}` |
