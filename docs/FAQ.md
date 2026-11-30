English · [Türkçe](tr/FAQ.md)

# Frequently asked questions

> FAQ — modes, safety, brokers, costs, bridges, good to know.

**Can it open trades with real money?**
Not by default. With `MODE=demo` both the core and the EA refuse every trade if the MT5 account is not DEMO. For live you need
`MODE=live` **and** `LIVE_ACK=I-ACCEPT-THE-RISK`; if either is missing the mode locks and no trade goes through.

**Is there AI?**
The core is rule-based: commands are parsed with a fixed grammar. To add AI, connect the ai-bot stack over the bridge or in the combined service
([COMBINED.md](COMBINED.md)); the AI too must go through the Telegram confirmation to trade.

**Why did `/al 2004` not open a market order?**
A bare number is a **price**: a pending order is placed at 2004 (a limit if it is below the market, a stop if above). To give a lot
write `lot 0.1` or `0.1x`.

**Can I turn off the confirm button?**
With `CONFIRM_TRADES=false` Telegram does not ask for the button; the MODE guards and risk rules still apply. MCP is always two-step.

**Which brokers?**
Any broker that offers MT5. For the brokers in `deploy/mt5/broker-symbols.json` with a known installer (Exness, XM, HFM, Pepperstone, Octa, Tickmill, RoboForex, Axi) the
server list is imported automatically (`BROKER_SERVERS=auto`, [SETUP §6](SETUP.md#6-broker-server-list)). Mind the symbol suffix
(`XAUUSDm`, `XAUUSDc`): the EA chart opens on the account's real name, and a plain name (`XAUUSD`, the default, an alias target) is
mapped to the one broker-suffixed symbol the EA reports (the preview shows it). Set `DEFAULT_SYMBOL` and `SYMBOL_ALIASES` when an
account offers several variants.

**Why `dz-premium`?**
MT5 runs under Wine and needs 2 CPU / 4 GiB (the package tradegram uses on Komuta). About 36 USD per month; the disk is
`Small` (10 GB; catalogue code `storage-small`).

**Does the bot close trades I opened by hand?**
No. The EA sees and manages only positions and orders with its own magic number (default 770088, `EA_MAGIC`).

**What happens to the next order if MT5 closes?**
An order that cannot be sent drops after 30 s (`CMD_TTL_S`), and `order.error` (`expired`) is emitted. When the EA comes back it does not
execute an old order (`expires_at`).

**Can the EA open the same order twice?**
No: the `cmd_id` list is kept on disk, a repeated id is not executed again; a second EA copy with the same magic does not start.
The tests verify the lost-response and lost-ack cases with the simulator.

**Why is the bridge port closed, and how do I open it?**
It is the safe default. `examples/komuta-kopru-acik.yaml` opens the bridge; the price is that Komuta sign-in goes away ([BRIDGES.md](BRIDGES.md)).

**Multiple replicas?**
Run a single replica: confirmation ids live in memory and there is one EA.

**Was the EA compiled?**
MetaEditor compiles it headless inside the container (`deploy/mt5/install-ea.sh`); the development machine has no MetaEditor, so on
first install check the `metaeditor: … Result: 0 errors` line in the log. It is built from TradegramEA's compiled and deployed transport/sync/order code.

**How is the Docker image built?**
The base is tradegram's image that works on Komuta. The Python core was tested end to end with a real uvicorn and the EA
simulator. Locally, `docker compose up --build` builds it.

**Where is the data?**
On Komuta the `/config` disk: the Wine prefix + MT5 + `mt5-trader/mt5-trader.db` (the command queue, the event log, settings).
Locally `DATA_DIR` (default `./data`).

**Why does MT5 show a blank XAUUSD H1 chart, and will it pile up?**
KomutaBridgeEA needs a chart. When no saved chart layout contains it, `start-mt5.sh` opens one default chart of the
default symbol (H1) at start and attaches the EA. `deploy/mt5/chart-tidy.py` runs first: if the EA is in a saved chart
it adds and deletes nothing; otherwise it deletes only blank copies of that default chart (no EA, no indicator, no
object, one window) and then one new chart is opened. Your own charts (other symbols or periods, charts with
indicators or drawings) are never touched. Each start logs one `[mt5] grafik:` line per chart file.

**I opened File → Open an Account and only see a broker list. How do I log in?**
Cancel that window and use **File → Login to Trade Account**: account number, password, server (for example
`Exness-MT5Trial9`). "Open an Account" creates a new account. Or save the account in the panel and switch on **Log in to
the account automatically**.

**Will my charts survive a redeploy? What should I back up?**
Not reliably. On Komuta the platform signals every process at once when it stops the service, so MT5 cannot save its chart
layout. Before a deploy use **File → Profiles → Save As…** and **Template → Save Template…**, and keep your own copy. The
account login, positions, orders, the EA, the bot and the panel settings are not affected. See
[SETUP](SETUP.md#charts-and-redeploys-back-up-your-mt5-layout-first).

**There is a blank XAUUSD chart on top of the others. Can I close it?**
Keep it open: it is KomutaBridgeEA's chart and it is blank until an account is connected. If it is closed, the EA stops and the
watchdog restarts MT5 after about 4 minutes. The other charts are yours to close.

**I saved my account in the panel but MT5 is not connected. Do I need to restart?**
Yes, MT5 reads the account only when it starts. Press **Restart MT5** in the header and confirm. Nothing is closed:
open positions and orders stay at the broker; the EA is offline for about 1-3 minutes.
