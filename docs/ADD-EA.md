English · [Türkçe](tr/ADD-EA.md)

# Add your own EA as a bot

> Put your Expert Advisor in `experts/<name>/` with a `bot.yaml`, rebuild (or copy to the persistent disk),
> then `/botbaslat <name>`. The core generates a chart template and the bridge EA opens a chart and applies it.
> Check the template format and ChartApplyTemplate behaviour on the first start (they are yet to be tried on a live terminal).

## 1. File layout

```
experts/
  my-bot/
    bot.yaml            required
    MyEA.ex5            or MyEA.mq5 (compiled in the container); helper .mqh files go here too
    my.set              optional MT5 preset: the values are written into the template's inputs (bot.yaml inputs win)
```

Example placeholder: [`experts/ornek/`](../experts/ornek/) (no real EA, `enabled: false`).

Two ways:
- **Put it in the repo** (fork): the image copies it to `/app/experts`; installed after deploying.
- **Upload it by hand to the persistent disk:** `/config/mt5-trader/experts/<name>/` (the same structure). The install script (in the repo
  `deploy/mt5/install-bots.sh`, in the image `/komuta/install-bots.sh`) copies both to
  `MQL5/Experts/KomutaBots/<name>/` on every MT5 start; by hand: `docker exec <container> /komuta/install-bots.sh`.
  The folder name may contain only `A-Z a-z 0-9 _ -` (the script and the core apply the same rule).
  The core reads the bot definitions at start: restart the service for a new bot.

> Keep licensed/purchased `.ex5` files on the persistent disk path, out of a **public** repo.

## 2. `bot.yaml`

```yaml
name: my-bot                 # a-z 0-9 _ - (at most 32); the name in Telegram
ea_file: MyEA.ex5             # the file in this folder
symbol: XAUUSD                # default symbol (changed with /botbaslat)
timeframe: H1                 # M1 M5 M15 M30 H1 H4 D1 W1 MN1
magic: 910001                 # the EA's OWN magic number
inputs:                       # EA inputs (written into the template); a single value only (text/number/true-false),
  MagicNumber: 910001         # cannot contain a line break, '<' or '>'
  Lots: 0.01
preset: my.set                # optional; the "Name=value||..." lines in the .set are written into the template, inputs override the same name
limits:                       # optional; only LOWER (the ceilings are the BOT_* environment variables)
  max_lot: 0.05
  max_positions: 2
  daily_loss_percent: 2
description: Short description
# enabled: false              # hides it from the list
```

The service keeps running with a broken `bot.yaml`; the bot appears with ⚠️ under `/botlar` (`mt5.bots` → `errors`).

## 3. Choosing a magic

- The core tracks the bot's positions, closes and the kill-switch **by magic**. Your EA must open its orders with this magic:
  set the EA's magic input to the same value in `inputs`.
- It must be unique: a definition that collides with the bridge EA (`EA_MAGIC`, default 770088), other bots and strategies (the `@strategy` magic, derived
  from the name by default in the 800000–899999 range) is rejected. 900000+ is recommended for bots.

## 4. Compiling

If you provide `.mq5` the container compiles it with MetaEditor; log: `[komuta-bots] my-bot/MyEA.mq5 derlendi` (compiled) or
`DERLENEMEDİ` (could not compile) + the MetaEditor output. If you provide `.ex5` it is used as is (compile it for your MT5 version).

## 5. Start / stop

```
/botbaslat my-bot                    (symbol and timeframe from bot.yaml)
/botbaslat my-bot XAUUSDm M15
/botdurum my-bot
/botdurdur my-bot                    closes the chart (positions stay)
/botdurdur my-bot kapat              + closes its positions
```

Starting: a preview (EA, symbol, timeframe, magic, limits) + Confirm. Then the bridge EA opens a new chart
(`ChartOpen`), writes the template the core generated to `MQL5\Files\kb_bot_<name>.tpl` and applies `ChartApplyTemplate(id, "\Files\kb_bot_<name>.tpl")`.

States: `starting` (the template was applied, waiting for verification — **the limits and the kill-switch apply in this state too**) →
`running`. `ChartApplyTemplate` is asynchronous and may return `true` and leave an empty chart even if the EA file does not exist; that is why
the bridge EA verifies within 20 s that the EA is really running on the chart (`CHART_EXPERT_NAME`): if so, `running`, if not
it closes the chart and the state becomes `failed` (reported to Telegram). If the core sees no verification within 60 s it closes the chart.

## First-install check

The template format and `ChartApplyTemplate` behaviour are **yet to be tried on a live terminal**; check them on the first bot:

1. `/botbaslat <name>` → `✅ Tamam` (done). In the service log the line `[mt5-experts] … bot <name> attached on chart …`.
2. On the remote screen the new chart should show the EA's name and a smiley/hat icon at the top right. If not, look at the EA's init line
   and error code in the **Experts** tab.
3. `/botdurum <name>` → `chart_open` / is the chart in the list.
4. Are the EA inputs right: right-click the EA on the chart → Properties → Inputs.
5. If there is a problem: add the EA to a chart by hand in MT5, set the inputs, save a `.tpl` with **Charts → Template → Save Template**
   and compare it with the output of `src/mt5_trader/algo.py` → `build_template()` (open an issue). Meanwhile, add the bot by hand
   to a chart; the core keeps tracking it by magic and the kill-switch (no `/botbaslat` needed; close that chart by hand in MT5, since `/botdurdur` handles the charts it opened).

## 6. Test (without MT5)

The EA simulator imitates the bot commands (`tests/ea_sim.py`: `ATTACH_EA`, `DETACH_EA`, `bot_open(magic)`, `set_profit`):

```python
from conftest import Env, run
from mt5_trader.algo import BotSpec

def test_my_bot():
    async def go():
        b = BotSpec(name="my-bot", ea_file="MyEA.ex5", symbol="XAUUSD", timeframe="H1", magic=910001,
                    folder="my-bot", limits={"daily_loss_percent": 1})
        e = Env(algo_bots={"my-bot": b})
        await e.sync()
        first = await e.stack.call("mt5.bot_start", {"name": "my-bot"})
        await e.run(e.stack.call("mt5.bot_start", {"name": "my-bot"}, confirm_id=first["confirm_id"]))
        assert e.sim.charts
        p = e.sim.bot_open(910001)
        e.sim.set_profit(p["ticket"], -200)          # exceeds the 1% limit
        await e.sync(3)
        assert e.algo.state["my-bot"]["state"] == "killed" and not e.sim.positions
    run(go())
```

```bash
.venv/bin/python -m pytest -q
```

## Risks

- The EA opens its own orders: the kill-switch reaction time is ≈ one sync (1 s) + the closing time; in a gap or a fast market the loss limit can be exceeded.
- The core does not know the EA's strategy; it only applies the limits. Try it for days on a demo account first.
- Use `.ex5` only from a source you trust: an EA that calls DLLs has DLL permission in the container (it is on for WinINet).
