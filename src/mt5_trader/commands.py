"""Telegram commands (Turkish, no AI). They call the same tools as the bridge/MCP.

Money-moving commands go through ``ctx.run_tool`` which shows the tool preview with
Onayla/İptal buttons (``CONFIRM_TRADES=true``, default). With ``CONFIRM_TRADES=false``
the tool runs at once (still respecting MODE guards).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from stack_kit import Stack, ToolError
from stack_kit.telegram import CommandContext, TelegramBot

from .core import Trader
from .origin import human_channel
from .parser import parse_open, parse_percent, parse_ticket, to_float
from .sizing import SymbolSpec, risk_lot

HELP = """mt5-trader komutları

İşlem (onay düğmesiyle):
/al [sembol] [@fiyat|fiyat] [lot 0.1|0.1x] [sl N] [tp N] [risk 1%]
/sat ... (aynı biçim)
  • fiyatsız = piyasa emri; çıplak sayı veya @fiyat = bekleyen emir
  • fiyat piyasanın altında/üstünde → limit/stop otomatik seçilir
  örn: /al altin lot 0.02 sl 1990 tp 2050
       /al 2004            (varsayılan sembol, 2004'ten bekleyen)
       /sat XAUUSD @2100 risk 1% sl 2110
/kapat <ticket|sembol> [50%]   kapat (kısmi: yüzde)
/hepsinikapat [sembol]         bot'un tüm pozisyonları
/sl <ticket> <fiyat>           SL değiştir (0 = kaldır)
/tp <ticket> <fiyat>           TP değiştir (0 = kaldır)
/be <ticket|hepsi> [point]     SL'yi girişe çek (başa baş)
/iptal <ticket>                bekleyen emri iptal et

Bilgi:
/pozisyonlar  /bekleyen  /bakiye  /fiyat [sembol]
/risk [sembol] sl <fiyat> [risk 1%] [@fiyat]   lot hesapla (emir açmaz)
/mod     mod ve EA durumu
/mod dry|demo|live   modu değiştir (onay düğmesi; live için ayrıca ifade; hesap profili değişirken açık
                     pozisyon varsa ayrıca ACIK)
/yardim  bu liste   ·   /id  sohbet kimliği"""


def _fmt_result(r: dict) -> str:
    if r.get("ok"):
        res = r.get("result") or {}
        if isinstance(res, dict) and res.get("status") == "multi":
            return "\n".join(_fmt_one(x) for x in res.get("results", []))
        return _fmt_one(res)
    err = r.get("error") or {}
    if err.get("code") == "cancelled":
        return "❌ İptal edildi, işlem yapılmadı."
    return f"⚠️ {err.get('message', 'hata')}"


def _fmt_one(res: Any) -> str:
    if not isinstance(res, dict):
        return f"✅ {res}"
    status = res.get("status")
    if status == "dry":
        return f"🧪 DRY: kaydedildi, MT5'e gönderilmedi (cmd {res.get('cmd_id')})."
    if status == "pending":
        return f"⏳ Komut kuyrukta (cmd {res.get('cmd_id')}); EA henüz yanıt vermedi, sonuç bildirilecek."
    info = res.get("result") or {}
    if res.get("type") == "OPEN" and isinstance(info, dict) and info.get("ticket"):
        kind = "bekleyen emir" if info.get("kind") == "pending" else "pozisyon"
        return (f"✅ Açıldı ({kind}) #{info.get('ticket')} {info.get('symbol', '')} {info.get('volume', '')} lot "
                f"@ {info.get('price', '')}")
    msg = res.get("message") or ""
    return f"✅ Tamam: {res.get('type', '')} (cmd {res.get('cmd_id')}) {msg}".rstrip()


async def risk_plan(trader: Trader, symbol: str | None, sl: float, risk_percent: float | None = None,
                    price: float | None = None) -> dict:
    """Lot for a risk percentage (opens nothing). Shared by ``/risk`` and the panel's ``risk.calc`` action."""
    sym = trader.resolve_symbol(symbol)
    q = await trader.get_quote(sym)
    if not q:
        raise ToolError(f"{sym} fiyatı yok; EA bağlı mı?", code="no_price")
    spec = SymbolSpec.from_quote(q)
    entry = price or (spec.ask if sl < spec.bid else spec.bid)
    pct = risk_percent or 1.0
    lot = risk_lot(float(trader.account.get("balance") or 0), pct, entry, sl, spec)
    side = "buy" if sl < entry else "sell"
    return {"symbol": sym, "side": side, "side_tr": "alış" if side == "buy" else "satış", "entry": entry, "sl": sl,
            "distance": abs(entry - sl), "risk_percent": pct, "lot": lot, "balance": trader.account.get("balance")}


async def wait_text(bot: TelegramBot, chat_id: int, user_id: int, timeout: float) -> str | None:
    """Next plain-text message from exactly this chat AND user within ``timeout`` (``None`` on timeout).

    The kit routes plain text only to ``bot._message_handler``; a dispatcher is installed while somebody waits and
    the previous handler (e.g. ai-bot) is restored afterwards. Other chats/users keep going to the previous handler;
    chats outside ``ALLOWED_CHAT_IDS`` never reach any handler."""
    waiters: dict = bot.__dict__.setdefault("_mt5_text_waiters", {})
    key = (chat_id, user_id)
    if key in waiters:
        return None
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    if not waiters:
        previous = bot._message_handler
        bot.__dict__["_mt5_prev_handler"] = previous

        async def dispatch(ctx: CommandContext):
            w = waiters.get((ctx.chat_id, ctx.user_id))
            if w is not None and not w.done():
                w.set_result(ctx.text)
                return None
            if previous is not None:
                res = previous(ctx)
                return await res if asyncio.iscoroutine(res) else res
            return None

        bot.on_message(dispatch)
        bot.__dict__["_mt5_dispatch"] = dispatch
    waiters[key] = fut
    try:
        return await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError:
        return None
    finally:
        waiters.pop(key, None)
        if not waiters:
            previous = bot.__dict__.pop("_mt5_prev_handler", None)
            dispatch = bot.__dict__.pop("_mt5_dispatch", None)
            if bot._message_handler is dispatch:  # never overwrite a handler someone registered meanwhile
                bot._message_handler = previous


def register_commands(stack: Stack, trader: Trader) -> None:
    modes = getattr(stack, "mode_control", None)

    async def run(ctx: CommandContext, tool: str, args: dict) -> str:
        with human_channel("telegram"):  # a person's own order: no SL requirement (origin.py)
            if trader.settings.confirm_trades:
                result = await ctx.run_tool(tool, args)
            else:
                result = await stack.call(tool, args, confirmed=True, allow_shortcut=True)
        return _fmt_result(result)

    async def open_cmd(ctx: CommandContext, tool: str) -> str:
        req = parse_open(ctx.args)
        args = req.tool_args()
        if req.price is not None:
            # Fix limit/stop now, so the confirmed order cannot flip type if the market moves meanwhile.
            planned = await trader.plan_open("buy" if tool == "mt5.buy" else "sell", req.symbol, req.price,
                                             req.volume, req.sl, req.tp, req.risk_percent)
            args["order_type"] = planned["payload"]["order"]
        return await run(ctx, tool, args)

    @stack.command("al", help="Alış: /al [sembol] [@fiyat] [lot 0.1] [sl N] [tp N] [risk 1%]")
    async def al(ctx: CommandContext):
        return await open_cmd(ctx, "mt5.buy")

    @stack.command("sat", help="Satış: /sat [sembol] [@fiyat] [lot 0.1] [sl N] [tp N] [risk 1%]")
    async def sat(ctx: CommandContext):
        return await open_cmd(ctx, "mt5.sell")

    @stack.command("kapat", help="Kapat: /kapat <ticket|sembol> [50%]")
    async def kapat(ctx: CommandContext):
        if not ctx.args:
            raise ToolError("kullanım: /kapat <ticket|sembol> [50%]")
        target = ctx.args[0]
        percent = parse_percent(ctx.args[1]) if len(ctx.args) > 1 else 100.0
        if len(ctx.args) > 2:
            raise ToolError("kullanım: /kapat <ticket|sembol> [50%]")
        args: dict = {"percent": percent}
        if target.lstrip("#").isdigit():
            args["ticket"] = parse_ticket(target)
        else:
            args["symbol"] = target
        return await run(ctx, "mt5.close", args)

    @stack.command("hepsinikapat", help="Bot'un tüm pozisyonlarını kapat: /hepsinikapat [sembol]")
    async def hepsinikapat(ctx: CommandContext):
        args = {"symbol": ctx.args[0]} if ctx.args else {}
        return await run(ctx, "mt5.close_all", args)

    async def set_level(ctx: CommandContext, which: str) -> str:
        if len(ctx.args) != 2:
            raise ToolError(f"kullanım: /{which} <ticket> <fiyat>  (0 = kaldır)")
        ticket = parse_ticket(ctx.args[0])
        raw = ctx.args[1].replace(",", ".")
        value = 0.0 if raw in ("0", "0.0") else to_float(raw, which.upper())
        return await run(ctx, "mt5.modify", {"ticket": ticket, which: value})

    @stack.command("sl", help="SL değiştir: /sl <ticket> <fiyat>")
    async def sl(ctx: CommandContext):
        return await set_level(ctx, "sl")

    @stack.command("tp", help="TP değiştir: /tp <ticket> <fiyat>")
    async def tp(ctx: CommandContext):
        return await set_level(ctx, "tp")

    @stack.command("be", help="Başa baş: /be <ticket|hepsi> [point]")
    async def be(ctx: CommandContext):
        if not ctx.args:
            raise ToolError("kullanım: /be <ticket|hepsi> [point]")
        args: dict = {}
        if ctx.args[0].lower() not in ("hepsi", "all", "tum", "tüm"):
            args["ticket"] = parse_ticket(ctx.args[0])
        if len(ctx.args) > 1:
            if not ctx.args[1].isdigit():
                raise ToolError("point tam sayı olmalı (ör. /be 123 20)")
            args["buffer_points"] = int(ctx.args[1])
        return await run(ctx, "mt5.breakeven", args)

    @stack.command("iptal", help="Bekleyen emri iptal: /iptal <ticket>")
    async def iptal(ctx: CommandContext):
        if len(ctx.args) != 1:
            raise ToolError("kullanım: /iptal <ticket>")
        return await run(ctx, "mt5.cancel", {"ticket": parse_ticket(ctx.args[0])})

    # ------------------------------------------------------------------ info
    @stack.command("pozisyonlar", help="Açık pozisyonlar")
    async def pozisyonlar(ctx: CommandContext):
        if not trader.positions:
            return "Açık pozisyon yok." + ("" if trader.ea_online() else " (EA bağlı değil)")
        lines = ["Açık pozisyonlar:"]
        for p in trader.positions:
            lines.append(f"#{p.get('ticket')} {p.get('symbol')} {p.get('type')} {p.get('volume')} @ "
                         f"{p.get('price_open')} SL {p.get('sl') or '-'} TP {p.get('tp') or '-'} "
                         f"K/Z {p.get('profit')}")
        return "\n".join(lines)

    @stack.command("bekleyen", help="Bekleyen emirler")
    async def bekleyen(ctx: CommandContext):
        if not trader.orders:
            return "Bekleyen emir yok." + ("" if trader.ea_online() else " (EA bağlı değil)")
        lines = ["Bekleyen emirler:"]
        for o in trader.orders:
            lines.append(f"#{o.get('ticket')} {o.get('symbol')} {o.get('type')} {o.get('volume')} @ "
                         f"{o.get('price')} SL {o.get('sl') or '-'} TP {o.get('tp') or '-'}")
        return "\n".join(lines)

    @stack.command("bakiye", help="Bakiye ve varlık")
    async def bakiye(ctx: CommandContext):
        a = trader.account
        if not a:
            return "Hesap bilgisi yok; EA bağlı mı? (/mod)"
        return (f"Hesap {a.get('login')} @ {a.get('server')} ({a.get('trade_mode')})\n"
                f"Bakiye: {a.get('balance')} {a.get('currency')}\nVarlık: {a.get('equity')}\n"
                f"Serbest marjin: {a.get('margin_free')}\nKaldıraç: 1:{a.get('leverage')}")

    @stack.command("fiyat", help="Fiyat: /fiyat [sembol]")
    async def fiyat(ctx: CommandContext):
        r = await stack.call("mt5.price", {"symbol": ctx.args[0]} if ctx.args else {})
        if not r.get("ok"):
            return f"⚠️ {r['error']['message']}"
        p = r["result"]
        return f"{p['symbol']}  alış(bid) {p['bid']}  satış(ask) {p['ask']}  spread {p['spread']:g}"

    @stack.command("risk", help="Lot hesapla: /risk [sembol] sl <fiyat> [risk 1%] [@fiyat]")
    async def risk_cmd(ctx: CommandContext):
        req = parse_open(ctx.args)
        if not req.sl:
            raise ToolError("kullanım: /risk [sembol] sl <fiyat> [risk 1%] [@giriş]")
        r = await risk_plan(trader, req.symbol, req.sl, req.risk_percent, req.price)
        return (f"{r['symbol']} {r['side_tr']}: giriş {r['entry']:g}, SL {r['sl']:g} (mesafe {r['distance']:g})\n"
                f"%{r['risk_percent']:g} risk → {r['lot']:g} lot (bakiye {r['balance']})")

    @stack.command("mod", help="Mod ve EA durumu; değiştir: /mod dry|demo|live")
    async def mod(ctx: CommandContext):
        if ctx.args:
            return await switch_mode(ctx)
        s = trader.status()
        mode = s["effective_mode"]
        badge = {"demo": "🟢 DEMO", "dry": "🧪 DRY (emir gönderilmez)", "live": "🔴 CANLI (gerçek para)",
                 "locked": "🔒 KİLİTLİ (MODE=live ama LIVE_ACK yok veya MODE geçersiz)"}[mode]
        ea = "bağlı" if s["ea_online"] else "BAĞLI DEĞİL"
        info = modes.info() if modes is not None else {"boot_value": mode, "override": False}
        if info.get("override"):
            until = info.get("override_expires_at")
            boot = (f"Açılış modu (MODE): {info['boot_value']} · çalışma anı değişikliği "
                    f"{'— ' + until + ' (UTC) açılış moduna döner' if until else '(süresiz; yeniden başlatınca döner)'}")
        else:
            boot = f"Açılış modu (MODE): {info['boot_value']} · değişiklik yok"
        return (f"Mod: {badge}\n{boot}\nEA: {ea} (son senkron {s['last_sync_age_s']} sn önce, sürüm {s['ea_version'] or '-'})\n"
                f"Hesap türü: {s['account_trade_mode'] or '-'}  Sunucu: {s['account_server'] or '-'}\n"
                f"Onay düğmesi: {'açık' if s['confirm_trades'] else 'KAPALI'}  Varsayılan: {s['default_symbol']} "
                f"{s['default_lot']:g} lot  MAX_LOT {s['max_lot']:g}  MAX_RISK %{s['max_risk_percent']:g}\n"
                "Değiştir: /mod dry | /mod demo | /mod live (onay düğmesi; live için ifade). Seçim kaydedilir ve "
                "yeniden başlatmadan sonra da geçerlidir (canlı yalnız aynı hesap için); ortamda MODE değişirse kayıt "
                "yok sayılır. / The choice is saved and survives restarts (live only for the same account); a changed "
                "MODE in the environment wins.")

    async def switch_mode(ctx: CommandContext) -> str:
        """``/mod <dry|demo|live>``: Telegram only, confirm button bound to this chat + user, live phrase reply."""
        from .mode_control import LIVE_PHRASE, OPEN_POSITIONS_ACK_WORD, PHRASE_TIMEOUT_S, normalize_phrase

        if len(ctx.args) != 1:
            raise ToolError("kullanım: /mod  ya da  /mod dry|demo|live")
        target = ctx.args[0].lower()
        if modes is None or not isinstance(ctx, CommandContext) or not isinstance(ctx.bot, TelegramBot) \
                or ctx.user_id is None:
            return "⚠️ Mod yalnız Telegram'dan (ya da panelden) değiştirilebilir / mode switch: Telegram or panel only."
        if not ctx.bot.allowed_chat_ids or not ctx.bot.is_allowed(ctx.chat_id):
            return "⚠️ Mod değişmedi: ALLOWED_CHAT_IDS boş ya da bu sohbet izinli değil."
        ref = modes.check(target, channel="telegram")
        if ref:
            return f"⚠️ Mod değişmedi: {ref[1]}"
        epoch = modes.epoch_key()
        prev = modes.preview(target)
        if not await ctx.confirm(prev["text"]):
            return "❌ İptal edildi, mod değişmedi."
        actor = f"telegram:{ctx.user_id}@{ctx.chat_id}"
        if target == "live":
            await ctx.reply(f"Canlıya geçmek için {PHRASE_TIMEOUT_S} sn içinde bu sohbette şunu yazın:\n{LIVE_PHRASE}")
            typed = await wait_text(ctx.bot, ctx.chat_id, ctx.user_id, PHRASE_TIMEOUT_S)
            if typed is None:
                return "⌛ İfade süresinde yazılmadı; mod değişmedi. / Phrase timed out, mode unchanged."
            if normalize_phrase(typed) != normalize_phrase(LIVE_PHRASE):
                modes_log_refusal(actor, target, "phrase_mismatch")
                return "⚠️ İfade eşleşmedi; mod değişmedi (yeniden /mod live). / Phrase mismatch, mode unchanged."
        acked = False
        sw = prev.get("account_switch") or {}
        if (sw.get("open_positions") or {}).get("ack_required"):
            # leaving a non-demo account with open positions / pending orders: a second typed word, in this chat
            op = sw["open_positions"]
            await ctx.reply(f"⚠️ Ayrılan hesapta {op['count']} açık pozisyon ve {op['orders']} bekleyen emir var; hesap "
                            f"değişince bunlar KAPANMAZ ve bu sistemce yönetilmez. Onaylamak için {PHRASE_TIMEOUT_S} sn "
                            f"içinde bu sohbette {OPEN_POSITIONS_ACK_WORD} yazın.")
            typed = await wait_text(ctx.bot, ctx.chat_id, ctx.user_id, PHRASE_TIMEOUT_S)
            if typed is None or normalize_phrase(typed) != OPEN_POSITIONS_ACK_WORD:
                modes_log_refusal(actor, target, "open_positions_ack_required")
                return (f"⚠️ Mod değişmedi: açık pozisyon onayı ({OPEN_POSITIONS_ACK_WORD}) verilmedi. / "
                        "open_positions_ack_required, mode unchanged.")
            acked = True
        if not ctx.bot.allowed_chat_ids or not ctx.bot.is_allowed(ctx.chat_id):  # allow-list may change meanwhile
            modes_log_refusal(actor, target, "chat_not_allowed")
            return "⚠️ Mod değişmedi: ALLOWED_CHAT_IDS boş ya da bu sohbet artık izinli değil."
        try:
            info = modes.apply(target, actor=actor, channel="telegram", expect_epoch=epoch, ack_open_positions=acked)
        except ToolError as exc:
            return f"⚠️ Mod değişmedi: {exc.message}"
        if info.get("pending"):
            sv = info.get("account_switch") or {}
            return ("🔄 Canlı hesap profiline geçiliyor: MT5 yeniden başlatıldı. Mod şimdilik "
                    f"{info['value']}; canlı hesap EA'da görülünce CANLI olur (en geç {sv.get('timeout_at')} UTC, "
                    "yoksa iptal edilir). Sonuç ayrıca bildirilir."
                    + (f"\nDurdurulan birimler: {', '.join(info['stopped_units'])}." if info.get("stopped_units") else ""))
        until = info.get("override_expires_at")
        return (f"✅ Mod: {info['value']} (açılış modu {info['boot_value']}"
                + (f"; {until} UTC'de açılış moduna döner" if until else "") + ").\n"
                + (f"Durdurulan birimler: {', '.join(info['stopped_units'])} (pozisyonları kapanmadı; yeniden "
                   "başlatmak onay ister).\n" if info.get("stopped_units") else "")
                + "Açık pozisyonlar kapatılmadı; bekleyen onaylar geçersiz. Yeniden başlatınca MODE'a döner.")

    def modes_log_refusal(actor: str, target: str, code: str) -> None:
        from .mode_control import _mask_actor

        logging.getLogger("mt5_trader.mode").warning("MODE SWITCH refused actor=%s channel=telegram -> %s: %s",
                                                     _mask_actor(actor), target, code)

    @stack.command("yardim", help="Komut listesi")
    async def yardim(ctx: CommandContext):
        return HELP
