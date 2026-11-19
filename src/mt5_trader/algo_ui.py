"""Tools and Telegram commands of the algo layer (bots + strategies). Starting anything needs confirmation."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from stack_kit import Stack, ToolError
from stack_kit.telegram import CommandContext

from .algo import TIMEFRAMES, AlgoManager

Name = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]


def register_algo(stack: Stack, algo: AlgoManager) -> None:
    trader = algo.trader
    for event in ("bot.killed", "strategy.error"):
        stack.declare_event(event)

    # ------------------------------------------------------------------ tools
    @stack.tool("mt5.bots", "Barındırılan EA botları ve Python stratejileri / hosted EA bots and strategies", scope="read")
    def bots() -> dict:
        return algo.status()

    @stack.tool("mt5.bot_status", "Bir botun/stratejinin durumu, sınırları, bugünkü K/Z / status of one unit", scope="read")
    def bot_status(name: Name) -> dict:
        algo.unit(name)
        return next(u for u in algo.status()["units"] if u["name"] == name)

    @stack.tool("mt5.autotrading", "MT5 algo trading (AutoTrading) durumu; programatik açılıp kapatılamaz", scope="read")
    def autotrading() -> dict:
        a = trader.account
        return {"ea_online": trader.ea_online(), "terminal_trade_allowed": a.get("terminal_trade_allowed"),
                "trade_allowed": a.get("trade_allowed"), "reason": a.get("trade_block_reason", ""),
                "note": "MQL5 AutoTrading'i açıp kapatamaz; konteyner açılışta common.ini/başlangıç ayarıyla açar."}

    def bot_start_preview(name: str, symbol: str | None = None, timeframe: str | None = None) -> str:
        return algo.preview_bot_start(name, symbol, timeframe)

    @stack.tool("mt5.bot_start", "EA botunu kendi grafiğinde başlat (sınırlar + kill-switch) / start a hosted EA",
                confirm=True, scope="trade", preview=bot_start_preview)
    async def bot_start(name: Name, symbol: str | None = None, timeframe: str | None = None) -> dict:
        return await algo.start_bot(name, symbol, timeframe)

    def bot_stop_preview(name: str, close_positions: bool = False) -> str:
        algo.unit(name)
        return f"BOT DURDUR / STOP {name}" + (" + pozisyonlarını KAPAT" if close_positions else " (pozisyonlar açık kalır)")

    @stack.tool("mt5.bot_stop", "EA botunu durdur (grafiği kapat), isteğe bağlı pozisyonlarını kapat / stop a bot",
                confirm=True, scope="trade", preview=bot_stop_preview)
    async def bot_stop(name: Name, close_positions: bool = False) -> dict:
        return await algo.stop_bot(name, close_positions)

    @stack.tool("mt5.strategies", "Python stratejileri / Python strategies", scope="read")
    def strategies() -> dict:
        return {"strategies": [u for u in algo.status()["units"] if u["kind"] == "strategy"]}

    def strategy_start_preview(name: str) -> str:
        return algo.preview_strategy_start(name)

    @stack.tool("mt5.strategy_start", "Python stratejisini aç (sınırlar + kill-switch) / enable a strategy",
                confirm=True, scope="trade", preview=strategy_start_preview)
    def strategy_start(name: Name) -> dict:
        return algo.start_strategy(name)

    def strategy_stop_preview(name: str) -> str:
        algo.unit(name)
        return f"STRATEJİ KAPAT / STOP {name} (açık pozisyonlar kalır)"

    @stack.tool("mt5.strategy_stop", "Python stratejisini kapat / disable a strategy", confirm=True, scope="trade",
                preview=strategy_stop_preview)
    def strategy_stop(name: Name) -> dict:
        return algo.stop_strategy(name)

    # ------------------------------------------------------------------ Telegram
    async def run(ctx: CommandContext, tool: str, args: dict) -> str:
        r = await ctx.run_tool(tool, args)  # always with buttons: starting a bot/strategy never skips confirmation
        if r.get("ok"):
            return "✅ Tamam."
        err = r.get("error") or {}
        return "❌ İptal edildi." if err.get("code") == "cancelled" else f"⚠️ {err.get('message', 'hata')}"

    def unit_line(u: dict) -> str:
        icon = {"running": "🟢", "stopped": "⚪", "killed": "🛑"}.get(u["state"], "⚪")
        where = f"{u.get('symbol', '')} {u['timeframe']}" if u["kind"] == "bot" else f"{','.join(u['symbols'])} {u['timeframe']}"
        extra = f" — {u['reason']}" if u.get("reason") else ""
        return (f"{icon} {u['name']} ({'EA' if u['kind'] == 'bot' else 'strateji'}) {where} magic {u['magic']} · "
                f"{u['state']}{extra} · poz {u['positions']} · bugün K/Z {-u['loss_today']:g}")

    @stack.command("botlar", help="EA botları ve stratejiler")
    async def botlar(ctx: CommandContext):
        st = algo.status()
        lines = ["Botlar / stratejiler:"] + [unit_line(u) for u in st["units"]]
        if len(lines) == 1:
            lines.append("(yok — experts/<ad>/bot.yaml veya strategies/*.py ekle)")
        for e in st["errors"]:
            lines.append(f"⚠️ {e.get('bot')}: {e.get('error')}")
        return "\n".join(lines)

    @stack.command("botbaslat", help="EA botu başlat: /botbaslat <ad> [sembol] [tf]")
    async def botbaslat(ctx: CommandContext):
        if not 1 <= len(ctx.args) <= 3:
            raise ToolError(f"kullanım: /botbaslat <ad> [sembol] [{'|'.join(TIMEFRAMES)}]")
        args: dict = {"name": ctx.args[0].lower()}
        for a in ctx.args[1:]:
            if a.upper() in TIMEFRAMES:
                args["timeframe"] = a.upper()
            else:
                args["symbol"] = a
        return await run(ctx, "mt5.bot_start", args)

    @stack.command("botdurdur", help="EA botu durdur: /botdurdur <ad> [kapat]")
    async def botdurdur(ctx: CommandContext):
        if not 1 <= len(ctx.args) <= 2:
            raise ToolError("kullanım: /botdurdur <ad> [kapat]   (kapat = pozisyonlarını da kapat)")
        close = len(ctx.args) == 2 and ctx.args[1].lower() in ("kapat", "close")
        return await run(ctx, "mt5.bot_stop", {"name": ctx.args[0].lower(), "close_positions": close})

    @stack.command("botdurum", help="Bot/strateji ayrıntısı: /botdurum [ad]")
    async def botdurum(ctx: CommandContext):
        st = algo.status()
        units = [u for u in st["units"] if not ctx.args or u["name"] == ctx.args[0].lower()]
        if not units:
            return "Böyle bir bot/strateji yok. /botlar"
        out = []
        for u in units:
            lim = u["limits"]
            out.append(unit_line(u) + f"\n  sınırlar: lot ≤ {lim['max_lot']:g}, pozisyon ≤ {lim['max_positions']}, "
                       f"günlük zarar ≤ %{lim['daily_loss_percent']:g} ({u['loss_limit']})")
        out.append(f"EA: {'bağlı' if st['ea_online'] else 'BAĞLI DEĞİL (botlar durmuş sayılır)'}")
        return "\n".join(out)

    @stack.command("otoislem", help="MT5 AutoTrading durumu")
    async def otoislem(ctx: CommandContext):
        a = trader.account
        if not trader.ea_online():
            return "EA bağlı değil; AutoTrading durumu bilinmiyor."
        term = a.get("terminal_trade_allowed")
        ok = a.get("trade_allowed")
        return (f"Terminal AutoTrading: {'AÇIK' if term else 'KAPALI' if term is not None else '?'}\n"
                f"Algo işlem izni (terminal+EA+hesap): {'var' if ok else 'YOK'} {a.get('trade_block_reason') or ''}\n"
                "Not: MQL5 AutoTrading'i programatik açıp kapatamaz. Konteyner açılışta common.ini/başlangıç ayarıyla "
                "açar; kapalıysa uzak ekrandan 'Algo Trading' düğmesine bas.")

    @stack.command("strateji", help="Python stratejileri: /strateji liste|ac <ad>|kapat <ad>|durum")
    async def strateji(ctx: CommandContext):
        sub = ctx.args[0].lower() if ctx.args else "liste"
        if sub in ("liste", "durum"):
            units = [u for u in algo.status()["units"] if u["kind"] == "strategy"]
            if not units:
                return "Strateji yok (strategies/*.py)."
            lines = [unit_line(u) + (f" · hata {u['errors']}" if u.get("errors") else "") for u in units]
            return "Stratejiler:\n" + "\n".join(lines)
        if sub in ("ac", "aç", "kapat") and len(ctx.args) == 2:
            tool = "mt5.strategy_start" if sub != "kapat" else "mt5.strategy_stop"
            return await run(ctx, tool, {"name": ctx.args[1].lower()})
        raise ToolError("kullanım: /strateji liste | ac <ad> | kapat <ad> | durum")
