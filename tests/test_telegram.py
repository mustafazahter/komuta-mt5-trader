"""Telegram commands with a fake Bot API: parsing, confirm buttons, refusal, CONFIRM_TRADES=false."""

import asyncio
import json

import httpx

from stack_kit.telegram import TelegramBot

from conftest import Env, run

BOT_TOKEN = "123456:FAKE-token-for-tests"
CHAT = 4242


class FakeTelegram:
    def __init__(self):
        self.sent: list[dict] = []
        self.mid = 0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        payload = json.loads(request.content or b"{}")
        if method == "sendMessage":
            self.mid += 1
            self.sent.append(payload)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.mid, "chat": {"id": CHAT}}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def texts(self):
        return [m["text"] for m in self.sent]

    def last_buttons(self):
        for m in reversed(self.sent):
            if "reply_markup" in m and m["reply_markup"].get("inline_keyboard"):
                return [b["callback_data"] for b in m["reply_markup"]["inline_keyboard"][0]]
        return None


def msg(text, uid=1):
    return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": CHAT}, "from": {"id": CHAT}, "text": text}}


def press(data, uid=99, user=CHAT):
    return {"update_id": uid, "callback_query": {"id": "cq", "data": data, "from": {"id": user},
                                                 "message": {"message_id": 1, "chat": {"id": CHAT}}}}


def make(e: Env, fake: FakeTelegram) -> TelegramBot:
    return TelegramBot(BOT_TOKEN, allowed_chat_ids=[CHAT], stack=e.stack, transport=httpx.MockTransport(fake.handler),
                       confirm_timeout=2.0)


async def wait_buttons(fake, timeout=3.0):
    for _ in range(int(timeout / 0.02)):
        b = fake.last_buttons()
        if b:
            return b
        await asyncio.sleep(0.02)
    raise AssertionError(f"no confirm buttons; sent: {fake.texts()}")


def test_al_with_confirm_button_executes():
    async def go():
        e = Env(symbol_aliases={"ALTIN": "XAUUSD"})
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        handler = asyncio.ensure_future(bot.process_update(msg("/al altin lot 0.02 sl 1990 tp 2050")))
        buttons = await wait_buttons(fake)
        assert "0.02 lot" in fake.texts()[-1] and "SL: 1990" in fake.texts()[-1]
        assert e.sim.positions == []                  # nothing before the press
        await bot.process_update(press(buttons[0]))    # Onayla
        await e.run(handler)
        assert len(e.sim.positions) == 1 and e.sim.positions[0]["sl"] == 1990
        assert fake.texts()[-1].startswith("✅ Açıldı")
        await bot.aclose()
    run(go())


def test_al_cancel_button_does_nothing():
    async def go():
        e = Env()
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        handler = asyncio.ensure_future(bot.process_update(msg("/sat 0.1x")))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[1]))    # İptal
        await handler
        assert e.sim.positions == [] and "İptal" in fake.texts()[-1]
        await bot.aclose()
    run(go())


def test_bare_price_becomes_pending_with_fixed_type():
    async def go():
        e = Env(symbol_aliases={"ALTIN": "XAUUSD"})
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        handler = asyncio.ensure_future(bot.process_update(msg("/al 1995")))
        buttons = await wait_buttons(fake)
        assert "limit (bekleyen)" in fake.texts()[-1]
        await bot.process_update(press(buttons[0]))
        await e.run(handler)
        assert e.sim.orders[0]["type"] == "buy_limit" and e.sim.orders[0]["price"] == 1995
        await bot.aclose()
    run(go())


def test_confirm_trades_false_runs_immediately():
    async def go():
        e = Env(confirm_trades=False)
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        await e.run(bot.process_update(msg("/al lot 0.01")))
        assert len(e.sim.positions) == 1 and fake.last_buttons() is None
        await bot.aclose()
    run(go())


def test_parse_error_and_info_commands():
    async def go():
        e = Env()
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        await bot.process_update(msg("/al lot abc"))
        assert fake.texts()[-1].startswith("lot sayı") and "lot" in fake.texts()[-1]
        await bot.process_update(msg("/mod", 2))
        assert "DEMO" in fake.texts()[-1] and "EA: bağlı" in fake.texts()[-1]
        await bot.process_update(msg("/bakiye", 3))
        assert "10000" in fake.texts()[-1]
        await e.run(bot.process_update(msg("/fiyat XAUUSD", 4)))
        assert "2000.0" in fake.texts()[-1] or "2000" in fake.texts()[-1]
        await e.run(bot.process_update(msg("/risk sl 1990 risk 1%", 5)))
        assert "lot" in fake.texts()[-1]
        await bot.process_update(msg("/pozisyonlar", 6))
        assert "Açık pozisyon yok" in fake.texts()[-1]
        await bot.process_update(msg("/kapat", 7))
        assert "kullanım" in fake.texts()[-1]
        await e.run(bot.process_update(msg("/al EURUSD lot 0.01", 9)))
        assert "EURUSD için fiyat yok" in fake.texts()[-1]
        await bot.process_update(msg("/yardim", 8))
        assert "/al" in fake.texts()[-1]
        await bot.aclose()
    run(go())


def test_unauthorized_chat_is_ignored():
    async def go():
        e = Env()
        await e.sync()
        fake = FakeTelegram()
        bot = TelegramBot(BOT_TOKEN, allowed_chat_ids=[], stack=e.stack, transport=httpx.MockTransport(fake.handler))
        await bot.process_update(msg("/al lot 0.01"))
        assert fake.sent == [] and e.sim.positions == []
        await bot.aclose()
    run(go())


def test_other_users_button_press_does_not_execute():
    async def go():
        e = Env()
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        handler = asyncio.ensure_future(bot.process_update(msg("/al lot 0.01")))
        buttons = await wait_buttons(fake)
        await bot.process_update(press(buttons[0], uid=98, user=777))   # someone else in the group presses Confirm
        await asyncio.sleep(0.1)
        assert e.sim.positions == [] and not handler.done()
        await e.run(handler, max_syncs=5)                                  # confirmation times out
        assert e.sim.positions == []
        assert e.trader.store.recent_commands(5) == []
        await bot.aclose()
    run(go())


def test_edited_message_does_not_open_order():
    async def go():
        e = Env(confirm_trades=False)
        await e.sync()
        fake = FakeTelegram()
        bot = make(e, fake)
        edited = {"update_id": 5, "edited_message": msg("/al lot 0.01")["message"]}
        await e.run(bot.process_update(edited), max_syncs=3)
        assert e.sim.positions == [] and e.trader.store.recent_commands(5) == []
        await bot.aclose()
    run(go())
