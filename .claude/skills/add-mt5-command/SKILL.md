---
name: add-mt5-command
description: Add a Telegram command to mt5-trader (Turkish, no AI) as a plugin that calls an mt5 tool, with confirm buttons for anything that moves money, plus a pytest test. Use when the user wants a new /komut in the bot.
---

# Telegram komutu ekle (mt5-trader)

Komutlar **araç çağırır**; iş mantığı araçta durur. Para hareketi yapan araç `confirm=True`'dur ve
komut onu `ctx.run_tool(...)` ile çağırır: kit önizlemeyi **Onayla / İptal** düğmeleriyle gösterir.

1. `plugins/<ad>.py` (örnek: `plugins/ornek_komut.py`):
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
   - Ad `^[a-z0-9_]{1,32}$`; çekirdeğin komutlarıyla (`al`, `sat`, `kapat`, `mod` …) çakışmasın — çakışma plugin'i yüklemez (`plugin_errors`).
   - Emir açan/kapatan komut **daima** `ctx.run_tool("mt5.buy" | "mt5.close" ...)`; `stack.call(..., confirmed=True)` YAZMA (onayı atlar). `CONFIRM_TRADES=false` kararını çekirdek verir.
   - Argüman ayrıştırma için `mt5_trader.parser` (`parse_open`, `parse_ticket`, `parse_percent`) kullan; hatalı girdide `ToolError("…")` fırlat, kullanıcıya `⚠️` ile gider.
2. Test — `tests/test_<ad>.py` (sahte Telegram + EA simülatörü, `tests/test_telegram.py` kalıbı):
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
3. Çalıştır:
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. `docs/KOMUTLAR.md` tablosuna komutu ekle.

Asla: onay düğmesini atlayan komut, MODE'u değiştiren komut, token/chat id yazdıran komut.
