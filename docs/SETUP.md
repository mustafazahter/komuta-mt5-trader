English · [Türkçe](tr/SETUP.md)

# Setup

> Deploy on Komuta by pasting `komuta.yaml` (the console asks for the open values itself, enter 3 secrets), then log in
> to your MT5 account once through the browser VNC screen. Local alternative: `scripts/setup.sh` +
> `docker compose up --build`. The first start installs Wine + MT5 (several minutes).

> ⚠️ This is a development environment shared as is, without warranty. Test everything yourself on a demo account
> first; the repository's authors are not responsible for any loss. Details: [SAFETY](SAFETY.md).

Contents: [On Komuta](#1-step-by-step-on-komuta) · [Logging in to the MT5 account (VNC)](#2-logging-in-to-the-mt5-account-vnc) ·
[Verify the EA is connected](#3-verify-the-ea-is-connected) · [Docker compose](#4-locally-docker-compose) ·
[Core only (no MT5)](#5-core-only-no-mt5) · [Broker server list](#6-broker-server-list) ·
[Troubleshooting](#7-troubleshooting)

## 1. Step by step on Komuta

Prerequisites: a Komuta account, a project **already created** in the panel, a Git connection linked to GitHub,
a bot token created with [@BotFather](https://t.me/BotFather) in Telegram, an MT5 **demo** account.

1. Fork this repo.
2. You do **not** need to fill the placeholders by hand. When you paste or upload `komuta.yaml` (step 4) and press **Create plan**, the
   console first opens a window that asks for the values the YAML leaves open and writes your answers into the YAML. Nothing
   runs until you approve the plan. It asks for:
   - the **project** (`target.project`) → pick the project in your panel
   - the **Git connection** (`target.connections.git`) → pick your Git connection in Komuta
   - the **repository** (`services[0].source.repository`) → pick one repo from that connection's repo list (your fork)
   - free-text values the file marks as open (empty = left as it is); in `examples/komuta-arayuz.yaml` this includes
     `servis-host` (`UI_ALLOWED_HOSTS`): the service host is assigned at the first deploy, so leave it empty and fill
     `UI_ALLOWED_HOSTS` in the service settings after the first deploy (see [ADMIN-UI](ADMIN-UI.md))
   - (If you use Exness, set `DEFAULT_SYMBOL` and `SYMBOL_ALIASES` to `XAUUSDm`.)

   Filling these by hand in `komuta.yaml` first is still possible and optional.
3. Optionally validate locally (if the stack-spec repo is in the neighbouring folder):
   ```bash
   python ../stack-spec/tools/validate_stack.py komuta.yaml --allow-placeholders --strict
   ```
4. `console.komuta.io/stacks/new` → **Source** → **komuta.yaml** → paste the contents of the file (or upload it) → **Create plan** → answer the console's questions → review the plan.
   For a public repo the console also opens it with one link:
   `https://console.komuta.io/stacks/new?template=https://github.com/mustafazahter/komuta-mt5-trader/blob/main/komuta.yaml`
   (the file must be public and at most 1 MiB; while this repo is private, paste the file as above).
5. Enter the Secrets it asks for:
   | Secret | What |
   |---|---|
   | `bot-token` | the BotFather token |
   | `vnc-password` | the password it will ask for when you open the MT5 screen from the browser. **Warning:** only the first 8 characters of a classic VNC password count; the real protection is Komuta sign-in (`access.signIn: true`), so do not publish the remote screen without Komuta sign-in |
   | `allowed-chat-ids` | the chat ids allowed to use the bot, comma-separated. If you do not know it, first enter any number, send `/id` once the bot is up and update the Secret |

   Komuta generates `bridge-token` and `ea-token`.
6. **Publish.** The first start takes long: the image build + in the container the Wine prefix, the MT5 install, (for Exness) the server list,
   the EA compile. Follow the `[mt5]`, `[komuta-ea]` lines in the service log.

**First run of the panel (optional).** When the panel is reachable (`examples/komuta-arayuz.yaml` or self-hosted), the first
sign-in opens the setup wizard: sign in (forwarded Komuta identity, or the panel password set with the one-time setup code
from the log; **Forgot my password** writes a new code to the log), pick the language, then enter the Telegram bot token
(*Test* checks it with `getMe`), the allowed chat ids and, if you want, the MT5 auto-login. Values already given as
environment variables / Secrets show as filled (secrets masked) and can be overridden in the panel; the token and chat ids
apply at once in the standalone service, the MT5 auto-login after a restart. Details:
[ADMIN-UI](ADMIN-UI.md#e-first-run-setup-wizard). Everything in the wizard is optional: MT5 and the remote screen work without it.

Package: `dz-premium` (2 CPU / 4 GiB, ~36 USD per month) — needed for Wine + MT5. Disk: `Small` (10 GB, catalogue code `storage-small`) `/config`.

## 2. Logging in to the MT5 account (VNC)

1. Open the remote screen. Default manifest (`komuta.yaml`): the service's public address (port 3000, noVNC). Panel manifest
   (`examples/komuta-arayuz.yaml`, single port 8081): open `https://<service-host>/ui/`, then the **VNC aç** button in the header
   (or the checklist on the account page) opens the remote screen at `/ui/vnc/` in a new tab with a 30 s, single-use link.
   Either way it asks for Komuta sign-in, then the VNC password (`vnc-password`).
2. In the MT5 window **File → Login to Trade Account**: the account number, password, server (e.g. `Exness-MT5Trial8`).
   Keep "Save password" ticked.
3. The **Algo Trading** button at the top must be green (the startup setting turns it on; if it is off, click it).
4. The EA attaches to a chart by itself (the `DEFAULT_SYMBOL` chart, H1; env `EA_CHART_SYMBOL` overrides it). If the account lists the
   symbol with a broker suffix (Exness: `XAUUSDm`), the start script uses the name MT5 has already seen (saved charts, per-symbol history
   folders) or, from the login server name, the broker list `deploy/mt5/broker-symbols.json` (Exness `XAUUSDm`, XM `GOLD`, HFM, Admirals and others, with sources; a name that fails is skipped at the next restart); a symbol the account does not have makes MT5 drop the EA with "symbol synchronization timeout" and the EA never connects. On the first install, because the EA is compiled **after**
   MT5 is installed, it may not be on the chart at the first start: the watchdog (`ea-once.sh`) restarts MT5 if the EA has not synced
   for 3 minutes while MT5 has been open for 5 minutes, and the EA connects. To connect it sooner: drag **Navigator → Expert Advisors →
   Komuta → KomutaBridgeEA** onto the chart, with "Allow Algo Trading" and "Allow DLL imports" ticked.

> Note (from the tradegram experience): MT5 stores the saved account password bound to the machine; if the service moves to another server
> it deletes it with "Accounts deleted due security reason". Then log in again over VNC, or for automatic login on every start give the
> `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` variables (bind the password with `secrets` + `valueFrom.secret`).

**Auto-login (optional, no remote screen needed).** `deploy/mt5/start-mt5.sh` writes the three variables to MT5's startup file
(in `/tmp`, removed after 60 s) when **all three** are set; otherwise MT5 uses its saved login. To use it, add them in a revision:
three `prompt` secrets (e.g. `mt5-login`, `mt5-password`, `mt5-server`) and three `env` entries with `valueFrom.secret`
(`MT5_PASSWORD` must be `sensitive: true`). `examples/komuta-arayuz.yaml` carries this as a commented block. The same three values can
also be entered in the panel's setup wizard (panel > env; the password is write-only and never shown back; the login is masked)
and apply when the service restarts.

**Changing the trading mode.** The **boot mode** is the environment: `MODE` (`demo`/`dry`/`live`) and `LIVE_ACK` are
changed in the Komuta console (service environment variables) followed by a redeploy; `live` also needs
`LIVE_ACK=I-ACCEPT-THE-RISK`. At runtime the mode can also be switched; the choice is saved in `DATA_DIR` and restored after a restart
(a saved live only for the same MT5 account; otherwise the boot mode returns with a Telegram alert):

- **Panel:** action `mode.set` (Actions → "Modu değiştir") → preview (shows the masked account, server, demo/real, open
  positions) → confirm; for live also type `LIVE I-ACCEPT-THE-RISK`. The panel must be protected (signed in).
- **Telegram:** `/mod dry`, `/mod demo` or `/mod live` → "Onayla" button; for live, then send `LIVE I-ACCEPT-THE-RISK`
  in the same chat within 60 s.
- Live needs the EA connected, a known account kind, no live switch in the last 10 minutes and fewer than 3 in the last
  hour. A live switch reverts to the boot mode only if `MODE_OVERRIDE_TTL_HOURS` is set (default `0` = never).
  Switching to dry/demo always works. If you change `MODE` in the environment and restart, the saved choice is ignored
  (alert) and MT5 logs in with the account of the new boot mode: the environment wins. With `MODE=live` and any account
  profile value, complete the live profile: otherwise live is locked (`live_profile_missing`). Without any profile
  (single account) `MODE=live` trades on whatever account MT5 is logged into (no account binding). Every mode change stops running bots/strategies (positions are not closed;
  restart them with the normal confirmation). With a real account, demo/dry refuse every trade including closing:
  manage open positions from the remote screen or switch back. Details: [SECURITY](SECURITY.md#runtime-mode-switch-panel--telegram-only).

**Separate demo and live accounts (account profiles, optional).** Instead of one account you can give two: a demo
account and a real (live) account. Then switching to demo logs MT5 in to the demo account and switching to live logs it
in to the real account; `dry` keeps whatever account is connected. Without any profile everything above stays as it is.

- **Add the two accounts:** panel setup wizard, group "MT5 accounts": `MT5_DEMO_LOGIN`, `MT5_DEMO_SERVER`,
  `MT5_DEMO_PASSWORD` and `MT5_LIVE_LOGIN`, `MT5_LIVE_SERVER`, `MT5_LIVE_PASSWORD` (all three per account; the server
  exactly as MT5 shows it, e.g. `Exness-MT5Trial9` / `Exness-MT5Real8`). Or as environment variables (passwords as
  `sensitive: true` secrets with `valueFrom.secret`). Passwords are write-only and never shown back; logins are masked.
- **Which account MT5 starts with:** the saved mode choice (a pending account switch first), else the boot `MODE`
  (`live` → live account, `demo`/`dry` → demo account), else the single `MT5_LOGIN` account.
- **What a switch does:** after the normal confirmations, running bots/strategies stop, the choice is saved and MT5
  restarts with the other account. **Expected downtime: about 1-3 minutes** (graceful MT5 close, start, broker login,
  EA reconnect); no orders can be sent meanwhile. Switching to **live** becomes effective only when the EA reports the
  live account; if it does not show up within `ACCOUNT_SWITCH_TIMEOUT_MIN` (default 10 minutes) the switch is cancelled
  and the mode stays as it was (Telegram alert). Switching to **demo** changes the mode at once (demo never trades a
  real account). Live still needs the phrase and every precondition.
- **Open positions:** logging out of an account closes nothing; its positions and pending orders stay open at the broker
  and are no longer managed by this system (no SL/TP changes, no closes from the panel or Telegram until you switch back).
  The preview lists them. Leaving a real account with open positions/orders needs an explicit acknowledgement: the
  checkbox in the panel dialog, or typing `ACIK` after the phrase in Telegram. Close them first if you do not want them
  left open.

### Applying account details: Restart MT5

MT5 reads the account only when it starts. After you save the account in the panel (wizard or Account and connection),
press **Restart MT5** in the header (every page). The confirmation dialog lists what a restart interrupts: the EA is
offline for about 1-3 minutes and no orders can be sent, EA bots and strategies are stopped (their positions are not
closed), the MT5 session on the remote screen closes and unsaved charts can be lost, and open positions and pending orders
stay at the broker without being managed until MT5 is back. Only a protected panel can do it, one restart per 2 minutes,
and never while an account switch is pending. Restarting is not possible from the bot, the bridge or MCP.

### Keep the EA chart open

The XAUUSD H1 chart that opens on top of the others is KomutaBridgeEA's chart. It looks blank until an account is connected
(there are no prices yet), but the EA runs on it. If it is closed, the EA stops; the watchdog (`deploy/mt5/ea-once.sh`)
notices after about 3 minutes and restarts MT5, and the chart opens again. Orders from the bot and the panel resume once
the EA is back. Close the other charts freely.

### Charts and redeploys: back up your MT5 layout first

MetaTrader 5 brings back the layout you saved as a profile or template. **Save whatever you set up on the remote screen
(charts, indicators, drawings, profiles) before the next restart or deploy.** Kept automatically: the account login, positions and orders (they live at the
broker), KomutaBridgeEA (attached again at every start), the bot, the panel settings and the database.

Before every deploy or restart, back up what you care about:

1. **File → Profiles → Save As…** (give it a name). It writes the layout to disk straight away; after the deploy reopen it
   with File → Profiles.
2. **Right-click a chart → Template → Save Template…** for every customised chart (indicators, drawings).
3. Keep your own copy of anything important (screenshots, the saved templates).

These are MT5's own save functions and they write immediately; after your first redeploy, check once that the saved files
are there on this image. `deploy/mt5/chart-tidy.py` only moves blank charts to `profiles/_tidy-backup/`: copies of the EA chart, charts of a symbol MT5
could not open, and MT5's default bare-named charts (`EURUSD`) on an account whose symbols carry a suffix (`XAUUSDm`). It never
touches a chart that has an indicator or a drawing, and never deletes.

## 3. Verify the EA is connected

- In Telegram `/mod` → `EA: bağlı` (connected), `Hesap türü: demo` (account type).
- Service log: `[mt5-experts] … KomutaBridgeEA 1.00 started …` and `core mode: demo`.
- EA build log: `[komuta-ea] … metaeditor: … Result: 0 errors …` and `compile OK`.
  **The container compiles KomutaBridgeEA on first install**; check these lines then. If there is an error, open an issue
  with the `metaeditor:` lines from the log and compile it by hand meanwhile: VNC → MetaEditor (F4) → `Experts/Komuta/KomutaBridgeEA.mq5` → Compile (F7).
- If `/fiyat` returns a bid/ask price, the sync works.

## 4. Locally: docker compose

```bash
scripts/setup.sh                 # interactive; writes .env, generates secrets locally, sends nothing
docker compose up --build        # the image is linux/amd64 only
```

Remote screen: `http://127.0.0.1:3000` (password in `.env` → `PASSWORD`). Bridge/MCP: `http://127.0.0.1:8081` (only from this machine).

Optional variables in `.env.example`: `MODE_OVERRIDE_TTL_HOURS=0` (a live choice from the panel/Telegram returns
to the boot mode after this many hours; 0 = never), `VNC_PROXY_ENABLED=false` (remote screen under `/ui/vnc/`),
`VNC_UPSTREAM_PORT=3000`, `VNC_MAX_SESSIONS=2` (1-2), `VNC_IDLE_TIMEOUT_S=900` (at least 30). See [ADMIN-UI](ADMIN-UI.md#6-environment-variables).
`BOT_REQUIRE_SL=true` and `BRIDGE_REQUIRE_SL=true`: strategy and bridge/MCP orders must carry a stop loss (panel and
Telegram orders never need one); `LIMIT_BREACH_REMINDER_MIN=60`: reminder interval for a stopped bot/strategy whose
positions exceed a limit (`0` = no reminder). See [SECURITY](SECURITY.md#stop-loss-rule-and-crash-recovery).

> The image is built on exactly the same image as tradegram's working one on Komuta; the differences: package names, the core,
> the EA and the names in the scripts. Build it locally on an amd64 machine with `docker compose up --build`.

## 5. Core only (no MT5)

To try the bridge, MCP and Telegram commands without MT5:

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"
MODE=dry EA_TOKEN=yerel-ea-token-123 BRIDGE_TOKEN=yerel-kopru-token-123 .venv/bin/python -m mt5_trader.main
```

In another terminal the EA simulator (it speaks the real EA's protocol):

```bash
.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token yerel-ea-token-123
```

Then `curl -s 127.0.0.1:8081/health`. To try demo mode start with `MODE=demo` (the simulator reports a demo account;
if you pass `--real` the core refuses trades).

## 6. Broker server list

On a clean MT5 install some brokers' servers are **missing** (Exness is the known case, solved first in tradegram): the server name
is not recognised and no login is attempted. A broker's own MT5 installer comes with its servers, so this image can run it once,
copy the resulting `servers.dat` into this terminal's settings folder and keep it as
`/config/mt5-trader/broker-servers-<key>.dat` (at most 3 attempts per broker; if the list disappears it is restored from the kept
copy, also when another broker's list is in place; the list from before the first import is kept once as `servers.dat.orig`).
`BROKER_SERVERS` picks the broker:

| Value | What happens |
|---|---|
| `auto` (default) | the broker is found from the login server: the `Server=` of the account the image logs in with (`MT5_SERVER` or an account profile), else the latest login the MT5 journal names. Only that first server counts; if its broker is not listed, nothing is downloaded. MT5 may not log a login to a server it does not list yet, so with a VNC-only login set the broker key instead. |
| a broker key, e.g. `exness` | that broker's list, even before the first login (use this when you log in only through VNC) |
| `0` | off |

Brokers and installers come from [`deploy/mt5/broker-symbols.json`](../deploy/mt5/broker-symbols.json). Installers that answered on
the MetaQuotes CDN (HTTP 200, checked 2026-12-01): `exness`, `xm`, `hfm`, `pepperstone`, `octa`, `tickmill`, `roboforex`, `axi`;
only the Exness installer has been run in this image so far, so check the `[mt5]` log lines on the first start with another one.
Listed without an installer (symbol names only): `admirals`, `icmarkets`, `vantage`, `fusion`. For those and any other broker, search
the company in VNC on the **File → Open an Account** screen; most brokers are found there. The old `EXNESS_SERVERS=1` still means
`exness` (`0` = off) while `BROKER_SERVERS` is empty, and an earlier Exness import counts as done.

Symbol names vary by broker: on Exness gold is usually `XAUUSDm` (standard account) or `XAUUSDc` (cent).
A plain name (`XAUUSD`, the default, an alias target) is mapped to the account's spelling when the EA reports exactly one
broker-suffixed variant (its chart symbol); the preview shows the symbol before you confirm. With several variants (or none) set
`DEFAULT_SYMBOL` and `SYMBOL_ALIASES`; with a wrong name `/al` is refused with "no price".

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `/mod` → EA NOT CONNECTED (`EA BAĞLI DEĞİL`) | The EA is not on a chart or Algo Trading is off. Log: `[komuta-ea]` compile, `[mt5-experts]` EA output. The watchdog restarts MT5 after 3 min of silence |
| `4014 WebRequest is not allowed` in the EA log | The allow-list is empty; if the DLL permission is on the EA falls back to WinINet (`switching to WinINet`). If neither is on, turn on "Allow DLL imports" in the EA properties |
| `HTTP 401` in the EA log | The EA token does not match the core. Leave the `EaToken` input empty (it reads from the file) and restart MT5 |
| `MODE=demo ama MT5 hesabı DEMO değil` (MODE=demo but the MT5 account is not DEMO) | You logged in to a real account; this is the guard in demo mode. Switch to a demo account (for live see [SECURITY.md](SECURITY.md)) |
| `A debugger has been found` | An old Wine. This image uses Wine 11.21 + the Windows 11 registry; if you use your own base it must be Wine ≥ 11.6 |
| MT5 keeps closing quickly | The log's `[mt5] teşhis` (diagnosis) lines (disk, Wine processes, journal). If the disk is full, enlarge the plan |
| Login/company search broken after the service moved | Reset the settings folder once with `MT5_RESET_CONFIG=1`; if that does not work, rebuild the prefix once from scratch with `MT5_REINSTALL=1` (the database is kept). Then remove the variables |
| No price (`/fiyat`) | The symbol name is wrong (suffix) or the EA is not connected |
