"""Örnek Telegram komutu (plugin): /spread [sembol].

Komutlar bir aracı çağırır; para hareketi yapan bir araç çağırıyorsan ctx.run_tool(...)
kullan: önizlemeyi Onayla/İptal düğmeleriyle gösterir.
"""
from stack_kit.telegram import command


@command("spread", help="Anlık spread: /spread [sembol]")
async def spread_cmd(ctx):
    args = {"symbol": ctx.args[0]} if ctx.args else {}
    r = await ctx.run_tool("mt5x.spread", args)
    if not r.get("ok"):
        return f"⚠️ {r['error']['message']}"
    return f"{r['result']['symbol']} spread: {r['result']['spread_points']} point"
