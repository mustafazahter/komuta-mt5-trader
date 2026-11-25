---
name: add-mt5-command
description: Add a Telegram command to mt5-trader (Turkish, no AI) as a plugin that calls an mt5 tool, with confirm buttons for anything that moves money, plus a pytest test. Use when the user wants a new /command in the bot.
---

# Add a Telegram command (mt5-trader)

Commands **call tools**; the business logic stays in the tool. A tool that moves money is `confirm=True` and
the command calls it with `ctx.run_tool(...)`: the kit shows the preview with **Onayla / İptal** (Confirm / Cancel) buttons.

1. `plugins/<name>.py` (example: `plugins/ornek_komut.py`):
   ```python
   from stack_kit.telegram import command

   @command("kar", help="Açık pozisyonların toplam kâr/zararı")
   async def kar(ctx):
       r = await ctx.run_tool("mt5.positions", {})
       if not r.get("ok"):
           return f"⚠️ {r['error']['message']}"
       total = sum(float(p.get("profit") or 0) for p in r["result"]["positions"])
       return f"Toplam K/Z: {total:.2f}"
   ```
   - The name matches `^[a-z0-9_]{1,32}$`; it must not clash with the core's commands (`al`, `sat`, `kapat`, `mod` …) — a clash prevents the plugin from loading (`plugin_errors`).
   - A command that opens/closes orders **always** uses `ctx.run_tool("mt5.buy" | "mt5.close" ...)`; do NOT write `stack.call(..., confirmed=True)` (it skips the confirmation). The core decides on `CONFIRM_TRADES=false`.
   - For argument parsing use `mt5_trader.parser` (`parse_open`, `parse_ticket`, `parse_percent`); on bad input raise `ToolError("…")`, which goes to the user with `⚠️`.
2. Test — `tests/test_<name>.py` (fake Telegram + EA simulator, the `tests/test_telegram.py` pattern):
   ```python
   from conftest import ROOT, Env, run
   from stack_kit import load_plugins
   from test_telegram import FakeTelegram, make, msg

   def test_kar():
       async def go():
           e = Env()
           load_plugins(e.stack, ROOT / "plugins")
           await e.sync()
           fake = FakeTelegram()
           bot = make(e, fake)
           await bot.process_update(msg("/kar"))
           assert fake.texts()[-1].startswith("Toplam K/Z")
           await bot.aclose()
       run(go())
   ```
3. Run:
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. Add the command to the table in `docs/COMMANDS.md`.
5. A new **core** command (in `commands.py` / `algo_ui.py`) also needs its panel twin: a `REGISTRY` entry in
   `src/mt5_trader/actions_api.py` (with `telegram=("<name>",)`) or an entry in `READ_PAGE_EQUIVALENTS` /
   `EXCLUDED_COMMANDS` with the reason, plus a row in the parity matrix of `docs/ADMIN-UI.md` §2a (both languages).
   `tests/test_actions_api.py::test_parity_every_telegram_command_and_tool_has_a_panel_equivalent_or_exclusion` fails
   otherwise. Plugin commands are a developer area and are not part of the registry.

Never: a command that skips the confirm button, a new command that changes the mode (the only one is `/mod dry|demo|live` via `mode_control.py`: confirm button bound to chat + user, live phrase, persisted with HMAC + account fingerprint), a command that prints the token/chat id.
