English · [Türkçe](tr/SAFETY.md)

# Safety rules: how mt5-trader protects your money

> One page for everyone who runs mt5-trader: what the system does to protect your money, what happens in each
> situation, and what it can NOT do for you. Every value here was checked against the code
> (`src/mt5_trader/`, `mt5/KomutaBridgeEA.mq5`). When a rule changes, this page changes in the same commit.
> This is not investment advice.

> ⚠️ **Development environment, no warranty.** mt5-trader is a development environment shared as is, without any
> warranty ([LICENSE](../LICENSE)). Test every part you use yourself on a demo account before trusting it with money.
> The authors and contributors of this repository are not responsible for any loss, missed trade, wrong order, outage
> or other damage from using it; every trade is your own decision and responsibility. The rules below reduce risk,
> they do not remove it.

## 1. The idea in 10 lines

1. The **core** is MetaTrader 5 (MT5) running in a container, with a remote screen (noVNC) to see and use it.
2. Inside MT5 a bridge Expert Advisor (**KomutaBridgeEA**) talks to the Python core over `127.0.0.1` only.
3. **Optional layers** sit on top: the admin panel (`/ui`), the Telegram bot, the HTTP bridge / MCP for other programs,
   and the algo layer (hosted EA bots and Python strategies, together called **units**).
4. Every order from the panel, Telegram, the bridge, MCP or a unit goes through the same core: mode guard, limits,
   confirmation and audit.
5. **You own every order you place by hand** (panel, Telegram, remote screen), including an order without a stop loss.
   The system does not stop a person from taking a risk on purpose.
6. **The system protects against automation and against mistakes:** automation must carry a stop loss, units have hard
   ceilings and a kill-switch, typos are caught, nothing moves money without a second step.
7. The default is safe: **demo accounts only**; `live` needs a deliberate environment setting or a guarded switch.
8. The mode can be changed at runtime only by a person, from the panel or Telegram, never by a program.
9. After a crash nothing is re-sent late and nothing that was stopped is closed automatically; you get a report.
10. Positions live at your broker. The system cannot stop a broker gap, slippage or stop-out, and it cannot see trades
    you open by hand on the remote screen.

## 2. Rules table

"Env" means the value is set only in the service environment (Komuta service settings or `.env`) and needs a restart.
Nobody can change an "Env" value from the panel, Telegram, the bridge or MCP. "Fixed" means it is in the code.

| Rule | Default | Set by | Who can change it, from where | Details |
|---|---|---|---|---|
| Boot mode (`dry` never sends, `demo` trades only a demo account, `live` real money) | `demo` | `MODE` | Env | [SECURITY → Modes](SECURITY.md) |
| Live needs an exact acknowledgement, otherwise the mode is locked (no trading) | empty (live locked) | `LIVE_ACK` = `I-ACCEPT-THE-RISK` | Env | [SECURITY → Modes](SECURITY.md) |
| Runtime mode switch | no switch | panel action `mode.set`, Telegram `/mod dry\|demo\|live` | A person only, in two steps: panel (protected session) or Telegram; never the bridge, MCP, a tool, a plugin or a webhook | [ADMIN-UI §2b](ADMIN-UI.md) |
| Switch to live: phrase `LIVE I-ACCEPT-THE-RISK`, EA connected, account kind (demo/real) known, panel protection ON, 10 min cooldown, at most 3 per hour | always on | Fixed | Nobody | [SECURITY → Runtime mode switch](SECURITY.md) |
| Telegram `/mod` works only from an allowed chat (any target) | empty list = `/mod` refused in every chat | `ALLOWED_CHAT_IDS` | Env, or the panel wizard (protected session) | [COMMANDS](COMMANDS.md) |
| Saved mode choice: `DATA_DIR/mode-state.json` (mode 600, HMAC, salted account fingerprint, never the raw login) | written by every switch | Fixed | Only the two switch flows above | [SECURITY → Runtime mode switch](SECURITY.md) |
| Optional live timer: a runtime live reverts to the boot mode after N hours (0 to 720) | `0` (no expiry) | `MODE_OVERRIDE_TTL_HOURS` | Env | [SECURITY → Runtime mode switch](SECURITY.md) |
| Panel two-step confirm: random, single-use, 60 s id bound to user + action + params | always on | Fixed | Nobody | [ADMIN-UI §2a](ADMIN-UI.md) |
| Bridge / MCP / Telegram button confirm: single-use, 120 s id bound to the tool + an argument digest | always on | Fixed (kit) | Nobody | [SECURITY → Confirmation flow](SECURITY.md) |
| Telegram trade commands ask a Confirm/Cancel button | on | `CONFIRM_TRADES` | Env (when off, Telegram trade commands run in one step; the panel stays two-step) | [COMMANDS](COMMANDS.md) |
| Live phrase for panel money actions (`SYMBOL SIDE LOT`, e.g. `XAUUSD BUY 0.01`, or the action word) | in `live` mode | Fixed | Nobody (panel only; Telegram uses its confirm button) | [ADMIN-UI §2a](ADMIN-UI.md) |
| Typo guard: a panel price/SL/TP more than 50% away from a fresh quote is refused; no fresh quote, refused with `no_quote` | always on | Fixed | Nobody (panel only) | [ADMIN-UI §2a](ADMIN-UI.md) |
| Panel rate limits: 30 action calls per minute, 5 open confirmations per user | always on | Fixed | Nobody | [SECURITY → Panel actions](SECURITY.md) |
| Lot and risk limits for every order | `1` lot, `2` % | `MAX_LOT`, `MAX_RISK_PERCENT` | Env | [SECURITY → Defaults](SECURITY.md) |
| EA margin check: an order needing more than 50% of free margin is refused | always on | Fixed (EA) | Nobody | [EA-PROTOCOL](EA-PROTOCOL.md) |
| Unit ceilings (a unit's own limits can only be lower) | `0.1` lot (shipped config), `3` positions, `3` % daily loss | `BOT_MAX_LOT`, `BOT_MAX_POSITIONS`, `BOT_DAILY_LOSS_PERCENT` | Env | [BOTS](BOTS.md) |
| Kill-switch: a running unit over a limit is stopped, its positions closed and its orders cancelled (only its own magic) | always on | Fixed | Nobody can bypass it | [BOTS](BOTS.md) |
| Watchdog: EA silent, running bots are marked stopped | EA silent after 10 s | `EA_OFFLINE_S` | Env | [BOTS](BOTS.md) |
| Stop loss required for Python strategies (may move it, may not remove it) | `true` | `BOT_REQUIRE_SL` | Env | [SECURITY → Stop loss rule](SECURITY.md) |
| Stop loss required for bridge / MCP / plugin / AI callers of `mt5.buy` / `mt5.sell` | `true` | `BRIDGE_REQUIRE_SL` | Env | [BRIDGES](BRIDGES.md) |
| Bridge + MCP token from the panel (create, rotate, revoke; shown once, only its digest stored; never skips the two-step confirmation, the SL rule, the limits or the mode guard) | on | — (code, `bridge_panel=True`) | Signed-in panel user (protected panel, CSRF) on Account and connection → AI agent (MCP); also the CLI `stack_kit gate` | [BRIDGES](BRIDGES.md) |
| Automation SL must be within this distance of the entry / current price, else `sl_invalid` (humans exempt; applies while the SL rule is on) | `20` % | `SL_MAX_DISTANCE_PERCENT` | Env | [SECURITY → Stop loss rule](SECURITY.md) |
| Non-finite numbers (nan / inf) as price, SL, TP or lot are refused for every caller | always on | Fixed | Nobody | [SECURITY → Stop loss rule](SECURITY.md) |
| Stopped unit over a limit: high-priority alert, then a reminder every N minutes, never auto-closed | `60` (0 = no reminder) | `LIMIT_BREACH_REMINDER_MIN` | Env | [SECURITY → Stop loss rule](SECURITY.md) |
| Commands expire: a queued command older than this is never sent | `30` s | `CMD_TTL_S` | Env | [EA-PROTOCOL](EA-PROTOCOL.md) |
| Separate demo and live MT5 accounts (optional profiles) | none (single account) | `MT5_DEMO_LOGIN`, `MT5_LIVE_LOGIN` (+ `_SERVER`, `_PASSWORD`) | Env, or the panel wizard (protected session) | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| Log in to the MT5 account automatically (switch): off = nothing is written to MT5 at start and a mode switch never changes or restarts the account (live needs you to be logged in to the live account already) | `true` | `MT5_AUTO_LOGIN` | Env, or the panel (wizard / Account and connection page, protected session) | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| Restart MT5 from the panel header (the EA is offline 1-3 min, units are stopped, positions are never closed): panel only, two steps, protected panel, one per 3 minutes, refused while an account switch is pending | on | — (code) | Panel action `terminal.restart`; no tool, so never from the bridge, MCP, a plugin, a webhook or Telegram | [ADMIN-UI](ADMIN-UI.md) |
| Pending live account switch is cancelled if the live account does not report in time (1 to 120 min) | `10` min | `ACCOUNT_SWITCH_TIMEOUT_MIN` | Env | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| An account switch needs an explicit acknowledgement when the account left is not demo and has open positions or pending orders, or when its positions or account kind are unknown (EA offline); without it the switch is refused (`open_positions_ack_required`) | always on | panel checkbox, Telegram word `ACIK` | Only the person switching gives it; the switch never proceeds without it | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| Live account binding: on every EA sync the reported account must match the account live was applied for (runtime switch or restore), or for an env-live boot the complete live profile. Env `MODE=live` with any profile value but an incomplete live profile is locked (`live_profile_missing`). A runtime live on an account without login/server is refused (`account_unknown`). No binding exists only for a legacy single-account env-live setup (no profile value at all) | always on | Fixed | Nobody | [SECURITY → Runtime mode switch](SECURITY.md) |
| No second mode switch while an account switch is in flight (`account_switch_pending`); choosing the current mode cancels it, and while the mode is `locked` choosing `dry` or `demo` cancels it and switches there | always on | Fixed | A person, from the panel or Telegram | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| A `MODE` set on purpose in the environment wins over the saved choice: the file records the env `MODE` of the switch and is ignored (alert) when it differs; the MT5 start-up helper applies the same check | always on | `MODE` | Env | [SETUP](SETUP.md) |
| Panel sign-in (Komuta identity or panel password); protection cannot be switched off | `auto` | `UI_AUTH` | Env | [ADMIN-UI §3](ADMIN-UI.md) |
| First-run setup code and forgot-password code (written to the service log; reset code single-use, 15 min) | random | `UI_SETUP_CODE`, `UI_PASSWORD` | Env | [ADMIN-UI §3](ADMIN-UI.md) |
| Setup wizard writes only for a protected (signed-in) user; otherwise read-only | always on | Fixed | Nobody | [ADMIN-UI §3e](ADMIN-UI.md) |
| Secrets are never shown back (only the last characters) and never editable in the panel | always on | `EA_TOKEN`, `BRIDGE_TOKEN` | Env | [SECURITY → Secrets](SECURITY.md) |
| Bridge / MCP reachable only inside the container | `127.0.0.1` | `HTTP_HOST` | Env / manifest | [BRIDGES](BRIDGES.md) |
| EA endpoint `/ea/sync` bound to loopback (any other address refuses to start) | `127.0.0.1` | `EA_HOST` | Env (loopback only) | [SECURITY → EA and core](SECURITY.md) |
| Remote screen through the panel (`/ui/vnc/`): off; when on, single-use 30 s tickets, at most 2 sessions, idle close after 15 min | off | `VNC_PROXY_ENABLED`, `VNC_MAX_SESSIONS`, `VNC_IDLE_TIMEOUT_S` | Env | [ADMIN-UI §3](ADMIN-UI.md) |

Notes on the table:

- **Live switch preconditions.** The cooldown and the hourly counter are kept in memory (per process). Switching to
  `dry` or `demo` needs only the second step and works with the EA offline (getting out of live is never blocked),
  except from an unprotected panel, which cannot change the mode at all. When a panel is mounted, "panel protection
  ON" is required for live on both channels: an unprotected panel also blocks `/mod live` in Telegram.
- **Saved choice and restore.** At boot, a missing, unreadable, tampered, wrong-version or expired file is ignored
  (WARNING + Telegram alert, the file is renamed `*.rejected`). A saved `dry`/`demo` is applied at once. A saved
  `live` is applied only at the first EA sync, only for the same account fingerprint and only if panel protection is
  not off; otherwise the boot mode stays, the file is deleted and you get "live not restored, switch again". The
  environment `LIVE_ACK` is never copied into the file. Switching back to the environment `MODE` deletes the file.
  A write failure refuses the switch. The file records the environment `MODE` at the time of the switch
  (`boot_mode`); if you change `MODE` and restart, the file is ignored ("saved mode ignored: MODE in the environment
  changed") and the MT5 start-up helper does not use its account profile either. Older files without that field: a
  saved `live` is honoured only while `MODE=live`.
- **`BOT_MAX_LOT`.** `.env.example` and `komuta.yaml` set `0.1`. If the variable is not set at all, the code falls
  back to `MAX_LOT` (default `1`). Set it explicitly.
- **`CONFIRM_TRADES=false`** removes the Telegram confirm button for trade commands. It does not change the panel
  (always two steps) or MCP (always two steps). The bridge one-step shortcut is a separate kit setting, off by default
  for money tools ([SECURITY → Confirmation flow](SECURITY.md)).
- **Secrets.** Telegram token, chat ids and MT5 logins/passwords entered in the wizard are kept write-only in
  `DATA_DIR/ui-secrets.json` (mode 600), redacted from logs and never sent back. `MODE`, `LIVE_ACK`,
  `CONFIRM_TRADES`, the limits, `BOT_*`, the tokens and the `UI_*` sign-in settings are not in the wizard at all.

## 3. What happens when…

### 3.1 The service crashes or is redeployed

1. Your positions and pending orders stay at the broker. Stop losses and take profits set on them stay active at the
   broker while the system is down.
2. At boot the saved mode choice is restored with the guards above.
3. A unit that was running resumes only if it was started under the mode that is effective at boot. Otherwise it is
   marked stopped (positions not closed), its bot chart is detached, a WARNING is logged and Telegram is alerted.
4. At the first EA sync you get **one restart report** (Telegram + the panel): restored mode, every unit with open
   positions (profit and loss, limit status, a high-priority marker when over a limit), positions closed while the
   system was down (broker SL/TP/stop-out), and commands that expired or ended without an answer.
5. Stale commands never run late: a queued command past its expiry is marked `expired` and never sent. A sent command
   without an answer is matched against what the EA reports and resolved or reported once, never re-sent; every
   such command is checked (page by page, never cut off at a fixed count) and then marked as handled.
6. A kill-switch close that was in progress before the crash resumes (its retry state is saved in the database).

**What you do:** read the restart report; restart stopped units with the normal confirmation if you still want them.

### 3.2 A stop-loss level was passed while the system was down

1. **A stop loss set on the order** is held by the broker. It triggers without the system; the close shows up in the
   restart report.
2. **Software limits** (unit daily loss, max positions, max lot) are checked only when the EA syncs. Nothing is
   checked while the system is down.
3. At the first sync, a **running** unit that is over a limit trips the kill-switch: its positions are closed **at the
   market price of that moment**. The loss can therefore be larger than the limit you intended.
4. A **stopped** unit over a limit is **never closed automatically**: you get a high-priority alert and a reminder
   every `LIMIT_BREACH_REMINDER_MIN` minutes until it is resolved.
5. An order you placed by hand without a stop loss is not protected by anything in the system.

**What you do:** put a real stop loss on every position you care about; act on high-priority alerts yourself.

### 3.3 The mode changes (switch, live timer, refused live restore)

1. Every running or starting unit is stopped (bots also get their chart detached). Positions are **not** closed and the
   kill-switch is **not** used.
2. Pending (limit/stop) orders of stopped units are **not cancelled** and may still fill under the new mode. The
   preview lists them per unit.
3. Confirmations issued before the change (panel, Telegram buttons, bridge, MCP) are refused afterwards.
4. The EA gets the new mode on its next sync.

**What you do:** cancel pending orders first if you do not want them to fill; restart units with the normal confirmation.

### 3.4 Switching from live to demo or dry while a real account holds positions

1. With a real account, `demo` and `dry` refuse **every** trade command, including closes.
2. The preview warns that positions stay open and are not managed by this system.
3. With account profiles, the switch also logs MT5 into the demo account. Leaving a non-demo account that has open
   positions or pending orders is refused (`open_positions_ack_required`) until you acknowledge it (panel checkbox,
   Telegram `ACIK`). Nothing is closed: those positions stay at the broker, unmanaged, until you switch back.

**What you do:** close or protect real positions before you switch, or manage them on the remote screen.

### 3.5 The live account does not show up after a switch

1. With account profiles, a switch to live first stops units, saves the choice and restarts MT5 with the live profile.
2. The mode stays as it was until the EA reports the account whose fingerprint matches the live profile (and panel
   protection is still ON). Then live is applied (`MODE APPLIED` WARNING + alert).
3. The timeout is checked FIRST: once `ACCOUNT_SWITCH_TIMEOUT_MIN` minutes have passed (also while the core was
   down), the switch is cancelled even if the live account reports at that moment; a failed or hung terminal restart
   (120 s) cancels it earlier. The saved choice is reverted and you get an alert.
4. A pending switch survives a restart of the core if it has not timed out; the timeout counts from the original
   request. If MT5 reports another known account at the first sync after that restart, the core asks for the terminal
   restart once more (or alerts you that it could not); never while the account is still unknown.
5. While a switch is pending, every other switch is refused (`account_switch_pending`). Choose the current mode to
   cancel it (while the mode is `locked`: choose `dry` or `demo`, which cancels it and switches there). The saved
   choice is reverted, but MT5 may still log into the other account; the live account binding keeps live trading
   blocked until the account matches.
6. After live is applied, every sync checks the account (a sync without an account counts as no account). If MT5
   ends up on another account, or reports none, live is stopped and you get an alert. The binding exists when live
   was switched or restored (saved fingerprint) or the live profile is complete; with any profile value but an
   incomplete live profile, env `MODE=live` is locked (`live_profile_missing`). A legacy single-account env-live
   setup (no profile at all) has NO account binding: MT5 trades live on whatever account it is logged into.

**What you do:** after a cancel, check on the remote screen which account MT5 is logged into.

### 3.6 The saved mode file is tampered with, expired or for another account

1. A tampered, unreadable, wrong-version or expired file is ignored and renamed `*.rejected`; WARNING + alert.
2. A saved live for another account (fingerprint mismatch) is not restored; the file is deleted; alert.
3. A file saved under another environment `MODE` is ignored and renamed `*.rejected`; alert.
4. The system runs in the boot mode from the environment. A file with a wider permission than 600 is repaired.

**What you do:** switch again from the panel or Telegram if you still want the previous mode.

### 3.7 The EA goes silent

1. After `EA_OFFLINE_S` seconds without a sync the EA counts as offline; new trade commands are refused (`ea_offline`).
2. The watchdog marks running bots as stopped and alerts you; their charts are detached when the EA is back.
3. Positions are not closed. Units stopped this way are watched read-only (alerts, no automatic close).

**What you do:** check MT5 on the remote screen; restart units with the normal confirmation.

### 3.8 The panel runs unprotected

1. An unprotected session (no identity, or `UI_AUTH=off`) cannot change the mode at all.
2. When a panel is mounted and unprotected, live is refused on Telegram too, and a saved live is not restored.
3. The setup wizard is read-only (every write answers 403 `unprotected`).

**What you do:** keep panel sign-in on (`UI_AUTH=auto`, `komuta` or `password`); `off` is refused unless an
insecure override is set ([ADMIN-UI §4](ADMIN-UI.md)).

### 3.9 A person trades by hand on the remote screen

1. The bridge EA reports only positions and orders with its own magic number and the unit magic numbers. A trade
   opened by hand in the terminal (magic 0) is **not reported**.
2. Such trades are invisible to the limits, the kill-switch, the open-position acknowledgement and the restart report.
3. The EA never touches them; nothing in the system closes them.

**What you do:** treat remote-screen trades as fully your own; set their stop loss in MT5.

## 4. What the system does NOT guarantee

- **Price gaps and slippage.** The broker may fill a stop loss or a kill-switch close worse than the level, or a
  stop-out may happen first. Know your broker's margin call and stop-out levels.
- **Software limits are checked on EA syncs only.** Between syncs, and while the system or MT5 is down, no software
  limit is checked. If only the core is down and MT5 keeps running, hosted EA bots keep trading inside MT5; we found
  no core-offline stop for them in the bridge EA.
- **Manual trades are invisible.** Trades opened in the terminal via the remote screen are not counted by the limits
  or by the open-position acknowledgement, because the EA reports only the bridge and unit magic numbers.
- **EA bots manage their own stops.** The stop-loss rule cannot be enforced inside a hosted MQL5 EA; the bot start
  preview says so.
- **The live account password is stored unencrypted.** `MT5_LIVE_PASSWORD` entered in the wizard is kept in
  `DATA_DIR/ui-secrets.json` (mode 600) on the data volume. Anyone with that disk can read it. Use a Komuta secret
  instead if you do not want it on disk.
- **Not verified end to end.** The authors tested with an EA simulator and a fake Telegram API. Real MT5/Wine
  behaviour (how long a terminal restart takes, the graceful stop, real close reasons, the bot template) has never been
  verified end to end. Check it yourself on demo first.
- **Single replica.** Confirmation ids and counters are in memory; run one replica only.
- **Not investment advice.** Nothing here is investment advice. The example strategy is a code sample, not a
  recommendation. Automated trading can lose money on a real account.

## 5. Before you trade live

- [ ] Run the same setup on a **demo** account first, for long enough to see restarts and alerts.
- [ ] Every automation (strategies, bridge/MCP callers) uses a stop loss; your EA bots set their own SL.
- [ ] `MAX_LOT`, `MAX_RISK_PERCENT` and the `BOT_*` ceilings are lowered to what you can afford to lose.
- [ ] Panel protection is on and `UI_ALLOWED_EMAILS` / the panel password are tight.
- [ ] `ALLOWED_CHAT_IDS` holds only your own chat(s).
- [ ] Telegram alerts arrive (restart report, kill-switch, mode change).
- [ ] With account profiles: test the account switch on demo and watch it on the remote screen.
- [ ] You know your broker's margin call and stop-out levels.

## 6. Detailed documents

- [SECURITY](SECURITY.md): the full security model, defaults and good-to-know notes.
- [ADMIN-UI](ADMIN-UI.md): panel actions, mode switch, account profiles, sign-in, remote screen.
- [SETUP](SETUP.md): installation step by step.
- [BOTS](BOTS.md): EA bots, Python strategies, limits and kill-switch.
- [BRIDGES](BRIDGES.md): bridge, MCP and the price of opening them.
- [COMMANDS](COMMANDS.md): every Telegram command, including `/mod`.
- [CHANNELS](CHANNELS.md): adding a channel other than Telegram.
