English · [Türkçe](tr/COMMANDS.md)

# Telegram commands and tools

> Turkish Telegram commands (rule-based) and the bridge/MCP tools they call. Money-moving commands always
> show a preview with Confirm/Cancel buttons (unless `CONFIRM_TRADES=false`); MODE guards always apply.

Telegram is the default channel; to use another one see [CHANNELS.md](CHANNELS.md).

Every command also has a panel equivalent (the bot and the panel are optional layers on top of MT5 + the remote screen):
see the parity matrix in [ADMIN-UI.md → 2a](ADMIN-UI.md#2a-action-registry-telegram-parity). The panel uses its own
two-step confirmation (and a typed phrase in live mode), also when `CONFIRM_TRADES=false`.

**Panel-only protections.** The live phrase for money actions, the 50% typo guard (price/SL/TP far from a fresh quote,
`no_quote` without one), the rate limits (30 actions/min, 5 open confirmations) and "no new orders during a kill-switch
cleanup" exist only in the panel. Telegram has only its confirm button, and with `CONFIRM_TRADES=false` Telegram trade
commands run in one step (`/mod` and bot/strategy start keep their button). The mode guards, limits and `BOT_*`
ceilings apply to both. Full list: [SAFETY.md](SAFETY.md).

The bot answers only chats in `ALLOWED_CHAT_IDS`; to anyone else only `/id` and `/start` (tells the chat id).

## Opening trades: `/al` (buy), `/sat` (sell)

```
/al [symbol] [@price|price] [lot 0.1|0.1x] [sl N] [tp N] [risk 1%]
```

| Part | Forms | Meaning |
|---|---|---|
| symbol | `XAUUSD`, `altin` | `DEFAULT_SYMBOL` if absent; aliases are `SYMBOL_ALIASES` (`altin=XAUUSD`) |
| price | `2004`, `@2004`, `@ 2004` | **a bare number is a price** → a pending order. If absent, a market order |
| lot | `lot 0.1`, `lot=0.1`, `lot0.1`, `0.1lot`, `0.1x` | `DEFAULT_LOT` if absent. Rounded down to the step |
| sl / tp | `sl 1990`, `sl=1990`, `sl1990` | absolute price |
| risk | `risk 1%`, `risk 1`, `risk%1`, `%1`, `1%` | compute the lot from the SL distance (SL required; not given together with lot) |

A decimal comma is accepted (`lot 0,25`).

**Limit / stop automatic:** on a buy, if the price is below the current ask it is a **limit**, if above it is a **stop**; on a sell, if the price is above the bid
it is a **limit**, if below it is a **stop**. The type is fixed at preview time: until you confirm, the order type
does not change even if the market price crosses it (the EA refuses it if it has become invalid).

Examples:

| What you type | What happens |
|---|---|
| `/al` | default symbol, default lot, market |
| `/al 2004` | default symbol/lot, pending at 2004 (a limit if the price is below the ask) |
| `/al altin lot 0.02 sl 1990 tp 2050` | XAUUSD 0.02 lot market, with SL/TP |
| `/sat XAUUSD @2100 risk 1% sl 2110` | a sell limit at 2100, with a lot such that 1% of the balance is lost at the SL |
| `/sat 0.1x` | default symbol, 0.1 lot, market sell |

Flow: the bot shows the preview with **✅ Onayla / ❌ İptal** (Confirm / Cancel) buttons (120 s). On confirming, the command goes to the EA; the result:
`✅ Açıldı (pozisyon) #100001 XAUUSD 0.02 lot @ 2000.3` (opened, position), for a pending order `(bekleyen emir)` (pending order). In dry mode `🧪 DRY: kaydedildi, MT5'e gönderilmedi` (recorded, not sent to MT5).
If the EA does not answer within 15 s, `⏳ Komut kuyrukta` (command queued) and the result arrives as an event.

## Management

| Command | Example | Tool |
|---|---|---|
| `/kapat <ticket\|symbol> [percent]` (close) | `/kapat 100001`, `/kapat 100001 50%`, `/kapat XAUUSD` | `mt5.close` |
| `/hepsinikapat [symbol]` (close all) | `/hepsinikapat`, `/hepsinikapat XAUUSD` | `mt5.close_all` |
| `/sl <ticket> <price>` | `/sl 100001 1995` · `/sl 100001 0` (remove) | `mt5.modify` |
| `/tp <ticket> <price>` | `/tp 100001 2060` | `mt5.modify` |
| `/be <ticket\|hepsi> [points]` (breakeven; `hepsi` = all) | `/be 100001`, `/be hepsi 20` | `mt5.breakeven` |
| `/iptal <ticket>` (cancel) | `/iptal 100002` | `mt5.cancel` |

All of them need a confirm button. The bot manages only positions/orders it opened itself (with a magic number).

## Information (no confirmation)

| Command | What it shows |
|---|---|
| `/pozisyonlar` (positions) | open positions (ticket, symbol, direction, lot, entry, SL, TP, P/L) |
| `/bekleyen` (pending) | pending orders |
| `/bakiye` (balance) | account, server, account type, balance, equity, free margin, leverage |
| `/fiyat [symbol]` (price) | bid/ask and spread |
| `/risk [symbol] sl <price> [risk 1%] [@entry]` | lot calculator (opens no order). 1% if no risk is given |
| `/mod` (mode) | mode (DEMO / DRY / LIVE / LOCKED), boot mode (`MODE`) vs effective mode and the expiry of a runtime switch, EA link, last sync, settings |
| `/yardim` (help) | the command list · `/help` the kit's automatic list · `/id` the chat id |

### Changing the mode

| Command | What it does |
|---|---|
| `/mod dry` · `/mod demo` | preview (from → to, account, open positions) with a confirm button; only the sender can press it |
| `/mod live` | the same preview (masked login, server, demo/real) + confirm button, then **send `LIVE I-ACCEPT-THE-RISK` in the same chat within 60 s** (same user); a wrong phrase or a timeout changes nothing |
| `/mod demo` · `/mod live` with account profiles | when the target profile is another MT5 account the preview adds the account switch (MT5 restarts, 1-3 min offline) and the open positions / pending orders of the account being left. If that account is not a demo account and has any, **send `ACIK` in the same chat within 60 s** after the button (after the phrase for live); otherwise nothing changes (`open_positions_ack_required`). A live switch answers "🔄 …" and becomes live only when the live account reports (alert); see [SETUP](SETUP.md) |

While an account switch is in flight every other `/mod <mode>` is refused (`account_switch_pending`); `/mod <current mode>`
cancels the pending switch (confirm button; MT5 may still log into the other account, the account guard keeps trading
blocked until the account matches); while the mode is `locked`, `/mod dry` or `/mod demo` cancels it and switches there. Live stays bound to its account: if MT5 ends up on another account, live is
stopped and the chat gets an alert.

The choice is saved and restored after a restart (a saved live only for the same MT5 account and a protected panel;
otherwise the boot mode returns and the chat gets an alert). `MODE_OVERRIDE_TTL_HOURS` (default 0 = never) can make a
live choice revert after that many hours. Live needs the EA connected, a known account kind, no live switch in the last
10 minutes and at most 3 per hour; switching to dry/demo always works. The confirm button is shown even with
`CONFIRM_TRADES=false`. The preview lists the bots/strategies that will be stopped: every mode change (and a live
expiry) stops running units without closing their positions; restart them with the normal confirmation. Open
positions are not closed; confirmations still waiting from before the switch become invalid. With a real account,
demo/dry refuse every trade including closing (the preview warns; manage positions from the remote screen or switch
back). Pending orders of the stopped units are NOT cancelled and may still fill: the preview counts them; cancel them
first with `/iptal` (or the panel) or use the remote screen. After a restart a unit resumes only if it was started
under the boot mode. If the panel is mounted and unprotected, `/mod live` is refused; the allow-list is checked again
right before the switch. Only the Telegram bot can do this (not the bridge, MCP, a tool or another channel); the panel twin is the
`mode.set` action.

## Algo trading (bots and strategies)

Details: [BOTS.md](BOTS.md). Starting **always** needs a confirm button (even with `CONFIRM_TRADES=false`) and shows the limits.

| Command | Example | Tool |
|---|---|---|
| `/botlar` (bots) | `/botlar` | `mt5.bots` |
| `/botbaslat <name> [symbol] [tf]` (start bot) | `/botbaslat my-bot XAUUSDm M15` | `mt5.bot_start` |
| `/botdurdur <name> [kapat]` (stop bot; `kapat` = also close positions) | `/botdurdur my-bot kapat` | `mt5.bot_stop` |
| `/botdurum [name]` (bot status) | `/botdurum my-bot` | `mt5.bot_status` |
| `/otoislem` (autotrading) | `/otoislem` | `mt5.autotrading` |
| `/strateji liste\|durum` (strategy list/status) | `/strateji liste` | `mt5.strategies` |
| `/strateji ac <name>` (on) · `/strateji kapat <name>` (off) | `/strateji ac ornek_ma_cross` | `mt5.strategy_start` / `mt5.strategy_stop` |

Errors: `⚠️ bilinmeyen bot: …` (unknown bot), `⚠️ DRY modda EA botu başlatılamaz` (an EA bot cannot be started in DRY mode), `⚠️ MODE=demo ama MT5 hesabı DEMO değil` (MODE=demo but the MT5 account is not DEMO),
`⚠️ … zaten çalışıyor` (already running), `🛑 KILL-SWITCH <name>: günlük zarar sınırı aşıldı …` (daily loss limit exceeded; notification), `⚠️ strateji <name> hata verdi (n/3)` (the strategy raised an error).

## Error messages

The bot's messages are in Turkish; the meaning is given beside each.

| Message | Why |
|---|---|
| `⚠️ anlaşılmayan kelime: '…'` (unrecognised word) | a part that does not fit the grammar (e.g. two symbols, two prices) |
| `⚠️ 'sl' değer bekliyor` (expects a value) · `lot sayı olmalı` (lot must be a number) · `… iki kez verildi` (given twice) | a missing/wrong/repeated value |
| `⚠️ lot ve risk birlikte verilemez` (lot and risk cannot be given together) | use one of the two |
| `⚠️ risk ile lot hesabı için SL gerekir` (an SL is needed to compute the lot from risk) | you gave `risk` but no `sl` |
| `⚠️ alışta SL (…) giriş fiyatının (…) altında olmalı` (on a buy the SL must be below the entry price) | SL/TP on the wrong side |
| `⚠️ XAUUSD için fiyat yok: sembol adı doğru mu …` (no price for XAUUSD: is the symbol name right) | a wrong symbol (suffix) or the EA is not connected |
| `⚠️ lot … MAX_LOT sınırını aşıyor` (lot exceeds the MAX_LOT limit) · `bu işlem SL'de bakiyenin %… kaybettirir` (this trade would lose …% of the balance at the SL) | risk rules (`MAX_LOT`, `MAX_RISK_PERCENT`) |
| `⚠️ lot … en küçük lottan küçük` (lot is smaller than the minimum lot) | the symbol's `volume_min` value |
| `⚠️ EA bağlı değil` (EA not connected) | MT5 is closed / the EA is not on a chart (`/mod`) |
| `⚠️ MODE=demo ama MT5 hesabı DEMO değil` | the demo guard |
| `⚠️ MODE=live ama LIVE_ACK=I-ACCEPT-THE-RISK verilmemiş` (MODE=live but LIVE_ACK was not given) | live mode is locked |
| `⚠️ EA: … (cmd …)` | the EA refused; the text contains MT5's reason (e.g. `10027 autotrading disabled`, `buy limit price … must be below ask …`) |
| `❌ İptal edildi` (cancelled) · `⌛ Onay süresi doldu` (confirmation expired) | the button was not pressed / Cancel |

## Bridge / MCP tools

| Tool (MCP name) | Kind | Parameters |
|---|---|---|
| `mt5.buy` (`mt5_buy`), `mt5.sell` | trade, confirmation | `symbol?`, `price?`, `volume?`, `sl?`, `tp?`, `risk_percent?`, `order_type` auto/market/limit/stop |
| `mt5.close` | trade, confirmation | `ticket?` or `symbol?`, `percent` (100) |
| `mt5.close_all` | trade, confirmation | `symbol?` |
| `mt5.modify` | trade, confirmation | `ticket`, `sl?`, `tp?` (0 = remove) |
| `mt5.cancel` | trade, confirmation | `ticket` |
| `mt5.breakeven` | trade, confirmation | `ticket?`, `buffer_points` |
| `mt5.positions`, `mt5.orders` | read | `symbol?` |
| `mt5.account`, `mt5.status` | read | — |
| `mt5.price` | read | `symbol?` |
| `mt5.bot_start` / `mt5.strategy_start` | trade, confirmation | `name`, (bot) `symbol?`, `timeframe?` |
| `mt5.bot_stop` / `mt5.strategy_stop` | trade, confirmation | `name`, (bot) `close_positions` |
| `mt5.bots`, `mt5.bot_status`, `mt5.strategies`, `mt5.autotrading` | read | (`name`) |

**Automation (n8n, TradingView, a script):** give the trading tools a top-level `idempotency_key`; if the same key + the same arguments
arrive again within 10 min, the order is **not opened again** (the previous result is returned with `idempotent_replay: true`):

For money tools **two steps are mandatory** (the kit default): call first, then send the same arguments a second
time with the `confirm_id` from the response; the same key in both calls:

```json
{"args": {"symbol": "XAUUSD", "volume": 0.01, "sl": 1990}, "idempotency_key": "tv-alarm-20261119-0915"}
{"args": {"symbol": "XAUUSD", "volume": 0.01, "sl": 1990}, "confirm_id": "cf_…", "idempotency_key": "tv-alarm-20261119-0915"}
```

The `"confirmed": true` one-step shortcut is **off** for `trade`/`admin` tools; it is turned on only for a deliberate automation with
`BRIDGE_ALLOW_ONESTEP_CONFIRM=1` (risk: someone who steals the token, or a faulty alert, opens an order without a preview).
`BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` overrides that setting too and closes the shortcut in every case (it is on in manifests exposed to the outside). For the responses and the timeout (`outcome_unknown`): [BRIDGES.md](BRIDGES.md#preventing-double-orders-in-automation-idempotency_key).
It is not needed in Telegram commands: an edited message does not run a command, and only the person who wrote the command can press the confirm button.

Events: `order.opened`, `order.closed`, `order.error`, `pending.filled`, `bot.killed`, `strategy.error` (`GET /bridge/events`, `WEBHOOKS_OUT`).
