"""First-run setup wizard (/ui/api/wizard*): shape, panel > env > default, write-only secrets, validation, getMe
test through a fake transport, live Telegram apply, restart_required flags, never-editable locks, auth/CSRF,
persistence, the start-script helper and that no secret reaches a response or a log line. No network."""

import asyncio
import json
import logging
import os
import stat

import httpx

from conftest import Env, run
from mt5_trader import runtime_config as rc
from mt5_trader.ui_api import mount_admin_ui
from stack_ui import UIConfig

PASSWORD = "ui-test-password-123"
TOKEN_A = "123456789:AAEnvTelegramTokenForWizardTests_abWXYZ"
TOKEN_B = "987654321:BBPanelTelegramTokenForWizardTest_cdQRST"
BAD_TOKEN = "987654321:BBRejectedTelegramTokenForWizard_efLMNO"
CHAT_A, GROUP_A = "555123456", "-1009876543210"
MT5_LOGIN, MT5_PASSWORD = "98765432", "Sup3r-Secret-Pass!"
SECRETS = [TOKEN_A, TOKEN_B, BAD_TOKEN, CHAT_A, GROUP_A, MT5_LOGIN, MT5_PASSWORD]
ENV_NAMES = ["TELEGRAM_BOT_TOKEN", "ALLOWED_CHAT_IDS", "MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER", "UI_LANGUAGE",
             "AI_BOT_ENABLED", "DEFAULT_SYMBOL", "UI_AUTH", "UI_PASSWORD", "UI_SETUP_CODE"]


class FakeTelegram:
    """Answers getMe / getUpdates / setMyCommands; records every request URL host and method."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = path.rsplit("/", 1)[-1]
        self.calls.append((request.url.host, method))
        if BAD_TOKEN in path:
            return httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 1, "first_name": "Bot", "username": "komuta_test_bot"}})
        if method == "getUpdates":
            await asyncio.sleep(0.05)
            return httpx.Response(200, json={"ok": True, "result": []})
        return httpx.Response(200, json={"ok": True, "result": True})


class Wizard:
    def __init__(self, tmp_path, *, control=False, fake=None, auth="password"):
        self.env = Env(algo_bots={}, strategies={})
        self.fake = fake or FakeTelegram()
        transport = httpx.MockTransport(self.fake.handler)
        self.data = tmp_path / "ui"
        if control:
            self.control = rc.TelegramControl(self.env.stack, rc.RuntimeConfig(self.data), transport=transport)
            self.env.stack.telegram_control = self.control
            self.env.stack.telegram_bot = self.control.build()
        cfg = UIConfig(auth=auth, password=PASSWORD if auth == "password" else None, allow_insecure=auth == "off")
        mount_admin_ui(self.env.bridge_app, self.env.stack, config=cfg, data_path=self.data, http_transport=transport)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.env.bridge_app), base_url="http://panel.test")

    async def login(self):
        r = await self.client.post("/ui/login", json={"password": PASSWORD})
        assert r.status_code == 200, r.text
        return self

    def csrf(self):
        return {"X-CSRF-Token": self.client.cookies.get("skui_csrf"), "Origin": "http://panel.test"}

    async def get(self):
        r = await self.client.get("/ui/api/wizard")
        assert r.status_code == 200, r.text
        return r

    async def put(self, name, value):
        return await self.client.put(f"/ui/api/wizard/{name}", json={"value": value}, headers=self.csrf())

    async def delete(self, name):
        return await self.client.delete(f"/ui/api/wizard/{name}", headers=self.csrf())

    async def post(self, path, body=None):
        return await self.client.post(path, json=body or {}, headers=self.csrf())

    async def aclose(self):
        bot = getattr(self.env.stack, "telegram_control", None)
        if bot is not None:
            await bot.aclose()
        await self.client.aclose()
        await self.env.aclose()


def clean_env(monkeypatch):
    for n in ENV_NAMES:
        monkeypatch.delenv(n, raising=False)


def no_secret(text: str):
    for s in SECRETS:
        assert s not in text, "secret leaked"


def fields(r) -> dict:
    return {f["name"]: f for f in r.json()["fields"]}


# ------------------------------------------------------------------ shape


def test_get_shape(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        w = await Wizard(tmp_path).login()
        d = (await w.get()).json()
        assert set(d) == {"ok", "done", "completed_at", "step_hint", "language", "can_edit", "auth", "fields", "bot",
                          "notes", "never_editable"}
        assert d["can_edit"] is True and all(f["can_edit"] is True for f in d["fields"])
        assert d["ok"] is True and d["done"] is False and d["step_hint"] == "language" and d["language"] == "tr"
        assert set(d["auth"]) == {"mode", "protection", "password_set", "password_source", "setup_required",
                                  "signed_in_with", "protection_can_be_off"}
        assert d["auth"]["protection"] is True and d["auth"]["protection_can_be_off"] is False
        assert d["auth"]["password_set"] is True and d["auth"]["setup_required"] is False
        names = [f["name"] for f in d["fields"]]
        assert names == ["UI_LANGUAGE", "TELEGRAM_BOT_TOKEN", "ALLOWED_CHAT_IDS", "MT5_LOGIN", "MT5_SERVER",
                         "MT5_PASSWORD", "MT5_AUTO_LOGIN", "MT5_DEMO_LOGIN", "MT5_DEMO_SERVER", "MT5_DEMO_PASSWORD", "MT5_LIVE_LOGIN",
                         "MT5_LIVE_SERVER", "MT5_LIVE_PASSWORD", "DEFAULT_SYMBOL", "DEFAULT_LOT", "SYMBOL_ALIASES"]
        for f in d["fields"]:
            assert {"name", "kind", "label_key", "label", "filled", "source", "preview", "restart_required",
                    "help_key", "help"} <= set(f), f
            assert f["kind"] in ("text", "secret", "list", "choice", "number", "switch")
            assert f["source"] in ("ui", "env", "default")
            assert f["label_key"] == "field." + f["name"] and f["label_key"] in rc.TEXT
            assert f["help_key"] in rc.TEXT
        by = fields(await w.get())
        assert by["UI_LANGUAGE"]["choices"] == ["tr", "en"] and by["UI_LANGUAGE"]["value"] == "tr"
        assert by["TELEGRAM_BOT_TOKEN"]["filled"] is False and "value" not in by["TELEGRAM_BOT_TOKEN"]
        assert by["MT5_PASSWORD"]["kind"] == "secret" and "value" not in by["MT5_PASSWORD"]
        assert by["MT5_LOGIN"]["restart_required"] is True
        assert by["MT5_LOGIN"]["restart_reason"]["key"] == "restart.mt5_start_script"
        assert by["DEFAULT_SYMBOL"]["restart_required"] is False
        assert set(d["bot"]) == {"configured", "running", "username", "allowed_chats", "live_apply"}
        assert d["bot"]["configured"] is False and d["bot"]["username"] is None
        for n in d["notes"]:
            assert set(n) == {"key", "text"} and n["key"] in rc.TEXT
        assert "MODE" in d["never_editable"] and "CONFIRM_TRADES" in d["never_editable"]
        await w.aclose()
    run(go())


def test_wizard_endpoint_list_is_exact(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        w = Wizard(tmp_path)
        routes = sorted((m, "/ui/api" + r.path) for r in w.env.bridge_app.state.ui_setup_router.routes
                        for m in r.methods)
        assert routes == [("DELETE", "/ui/api/wizard/{name}"), ("GET", "/ui/api/wizard"),
                          ("POST", "/ui/api/wizard/complete"), ("POST", "/ui/api/wizard/reopen"),
                          ("POST", "/ui/api/wizard/test-bot"), ("PUT", "/ui/api/wizard/{name}")]
        await w.aclose()
    run(go())


# ------------------------------------------------------------------ env values: filled, masked, never copied


def test_env_values_reported_filled_masked_and_absent(tmp_path, monkeypatch, caplog):
    clean_env(monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN_A)
    monkeypatch.setenv("ALLOWED_CHAT_IDS", f"{CHAT_A},{GROUP_A}")
    monkeypatch.setenv("MT5_LOGIN", MT5_LOGIN)
    monkeypatch.setenv("MT5_PASSWORD", MT5_PASSWORD)
    monkeypatch.setenv("MT5_SERVER", "Exness-MT5Trial9")
    caplog.set_level(logging.DEBUG)

    async def go():
        w = await Wizard(tmp_path).login()
        r = await w.get()
        no_secret(r.text)
        by = fields(r)
        tok = by["TELEGRAM_BOT_TOKEN"]
        assert tok["source"] == "env" and tok["filled"] is True and tok["preview"] == "…WXYZ" and tok["env_set"]
        chats = by["ALLOWED_CHAT_IDS"]
        assert chats["source"] == "env" and chats["filled"] and chats["count"] == 2
        assert chats["preview"] == "…3456, …3210"
        assert by["MT5_LOGIN"]["preview"] == "…432" and by["MT5_LOGIN"]["source"] == "env"
        assert by["MT5_PASSWORD"]["filled"] and by["MT5_PASSWORD"]["preview"] == "…"  # < 12 chars: no tail shown
        assert by["MT5_SERVER"]["value"] == "Exness-MT5Trial9" and by["MT5_SERVER"]["source"] == "env"
        assert r.json()["step_hint"] == "language"
        # nothing from the environment was copied into a panel store
        secrets_file = w.data / "ui-secrets.json"
        assert not secrets_file.exists() or not set(json.loads(secrets_file.read_text())) & set(rc.SECRET_NAMES)
        assert rc.RuntimeConfig(w.data).store.resolve("MT5_SERVER")["source"] == "env"
        await w.aclose()
    run(go())
    no_secret(caplog.text)


# ------------------------------------------------------------------ PUT / DELETE and precedence


def test_put_delete_precedence_and_write_only(tmp_path, monkeypatch, caplog):
    clean_env(monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN_A)
    caplog.set_level(logging.DEBUG)

    async def go():
        w = await Wizard(tmp_path).login()
        r = await w.put("TELEGRAM_BOT_TOKEN", TOKEN_B)
        assert r.status_code == 200, r.text
        no_secret(r.text)
        d = r.json()
        assert d["field"]["source"] == "ui" and d["field"]["preview"] == "…QRST" and d["field"]["overridden"]
        assert d["restart_required"] is True  # no TelegramControl here: bot belongs to someone else
        assert d["applied"]["reason"]["key"] == "restart.telegram_not_owned"
        stored = json.loads((w.data / "ui-secrets.json").read_text())
        assert stored == {"TELEGRAM_BOT_TOKEN": TOKEN_B}  # panel value only; the env value was never copied
        assert stat.S_IMODE(os.stat(w.data / "ui-secrets.json").st_mode) == 0o600
        r = await w.delete("TELEGRAM_BOT_TOKEN")
        assert r.status_code == 200
        assert r.json()["field"]["source"] == "env" and r.json()["field"]["preview"] == "…WXYZ"
        # list + plain values
        r = await w.put("ALLOWED_CHAT_IDS", f" {CHAT_A} , {GROUP_A}, {CHAT_A}")
        assert r.status_code == 200 and r.json()["field"]["count"] == 2
        no_secret(r.text)
        r = await w.put("ALLOWED_CHAT_IDS", [int(CHAT_A)])
        assert r.status_code == 200 and r.json()["field"]["count"] == 1
        r = await w.put("UI_LANGUAGE", "en")
        assert r.status_code == 200 and r.json()["restart_required"] is False
        d = (await w.get()).json()
        assert d["language"] == "en" and d["step_hint"] == "summary"
        r = await w.put("DEFAULT_SYMBOL", "XAUUSDm")
        assert r.status_code == 200 and w.env.trader.settings.default_symbol == "XAUUSDm"
        r = await w.put("DEFAULT_LOT", 0.05)
        assert r.status_code == 200 and w.env.trader.settings.default_lot == 0.05
        r = await w.delete("DEFAULT_SYMBOL")
        assert r.status_code == 200 and w.env.trader.settings.default_symbol == "XAUUSD"
        r = await w.delete("UI_LANGUAGE")
        assert r.json()["field"]["source"] == "default" and (await w.get()).json()["language"] == "tr"
        await w.aclose()
    run(go())
    no_secret(caplog.text)


def test_validation_errors(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        w = await Wizard(tmp_path).login()
        bad = [("TELEGRAM_BOT_TOKEN", "not-a-token-" + MT5_PASSWORD), ("TELEGRAM_BOT_TOKEN", 12345),
               ("ALLOWED_CHAT_IDS", "abc"), ("ALLOWED_CHAT_IDS", "0"), ("ALLOWED_CHAT_IDS", "1.5"),
               ("ALLOWED_CHAT_IDS", ""), ("ALLOWED_CHAT_IDS", [True]), ("ALLOWED_CHAT_IDS", ",".join(str(i) for i in range(1, 60))),
               ("UI_LANGUAGE", "de"), ("MT5_LOGIN", "abc123"), ("MT5_SERVER", "Exness\nLogin=1"),
               ("MT5_PASSWORD", "pass\r\nLogin=1"), ("MT5_PASSWORD", ""), ("MT5_PASSWORD", "x" * 200),
               ("DEFAULT_LOT", 99), ("DEFAULT_LOT", "x"), ("DEFAULT_SYMBOL", "bad symbol!"),
               ("SYMBOL_ALIASES", "altin")]
        for name, value in bad:
            r = await w.put(name, value)
            assert r.status_code == 422, (name, value, r.text)
            assert r.json()["error"]["code"] == "invalid_value"
            assert MT5_PASSWORD not in r.text
        r = await w.client.put("/ui/api/wizard/UI_LANGUAGE", content=b"not json", headers=w.csrf())
        assert r.status_code == 400
        assert not (w.data / "ui-secrets.json").exists()
        await w.aclose()
    run(go())


def test_never_editable_names_are_rejected(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        w = await Wizard(tmp_path).login()
        s = w.env.trader.settings
        before = (s.mode, s.live_ack, s.confirm_trades, s.max_lot, s.max_risk_percent, s.ea_token)
        for name in sorted(rc.NEVER_EDITABLE) + ["ui_language", "SECRETS", "complete2", "TELEGRAM_BOT_TOKEN.x"]:
            r = await w.put(name, "live")
            assert r.status_code in (404, 405), name
            r = await w.delete(name)
            assert r.status_code in (404, 405), name
        assert (s.mode, s.live_ack, s.confirm_trades, s.max_lot, s.max_risk_percent, s.ea_token) == before
        assert not set(rc.BY_NAME) & rc.NEVER_EDITABLE
        await w.aclose()
    run(go())


# ------------------------------------------------------------------ auth + CSRF


def test_auth_and_csrf_required(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        w = Wizard(tmp_path)
        assert (await w.client.get("/ui/api/wizard")).status_code == 401
        r = await w.client.put("/ui/api/wizard/UI_LANGUAGE", json={"value": "en"})
        assert r.status_code in (401, 403)
        await w.login()
        for method, path in (("PUT", "/ui/api/wizard/UI_LANGUAGE"), ("DELETE", "/ui/api/wizard/UI_LANGUAGE"),
                             ("POST", "/ui/api/wizard/test-bot"), ("POST", "/ui/api/wizard/complete"),
                             ("POST", "/ui/api/wizard/reopen")):
            r = await w.client.request(method, path, json={"value": "en"})
            assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed", (method, path)
            r = await w.client.request(method, path, json={"value": "en"}, headers={**w.csrf(), "Origin": "https://evil.example"})
            assert r.status_code == 403, (method, path)
        assert (await w.get()).json()["language"] == "tr" and (await w.get()).json()["done"] is False
        await w.aclose()
    run(go())


def test_default_auth_is_auto_with_setup_code_in_log(tmp_path, monkeypatch, caplog):
    clean_env(monkeypatch)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    caplog.set_level(logging.WARNING)

    async def go():
        env = Env(algo_bots={}, strategies={})
        runtime = mount_admin_ui(env.bridge_app, env.stack, data_path=tmp_path / "ui")  # UIConfig.from_env()
        assert runtime.config.auth == "auto" and runtime.config.force_protection is True
        assert runtime.setup_required and runtime.setup_code
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=env.bridge_app), base_url="http://panel.test")
        r = await c.get("/ui/api/wizard")
        assert r.status_code == 401 and r.json()["error"]["code"] == "ui_setup_required"
        assert runtime.setup_code in caplog.text  # printed once to the startup log (kit), never in a response
        assert runtime.setup_code not in r.text
        await c.aclose()
        await env.aclose()
    run(go())


# ------------------------------------------------------------------ getMe test


def test_test_bot_fake_transport(tmp_path, monkeypatch, caplog):
    clean_env(monkeypatch)
    caplog.set_level(logging.DEBUG)

    async def go():
        w = await Wizard(tmp_path).login()
        r = await w.post("/ui/api/wizard/test-bot")
        assert r.status_code == 422 and r.json()["error"]["code"] == "missing"
        r = await w.post("/ui/api/wizard/test-bot", {"token": "nope"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_value"
        r = await w.post("/ui/api/wizard/test-bot", {"token": BAD_TOKEN})
        assert r.status_code == 422 and r.json()["error"]["code"] == "telegram_rejected"
        no_secret(r.text)
        r = await w.post("/ui/api/wizard/test-bot", {"token": TOKEN_B})
        assert r.status_code == 200 and r.json() == {"ok": True, "username": "komuta_test_bot", "saved": False}
        no_secret(r.text)
        assert (await w.get()).json()["bot"]["username"] is None  # tested token is not the saved one
        await w.put("TELEGRAM_BOT_TOKEN", TOKEN_B)
        assert (await w.get()).json()["bot"]["username"] == "komuta_test_bot"
        r = await w.post("/ui/api/wizard/test-bot")  # the saved token
        assert r.status_code == 200 and r.json()["saved"] is True
        assert {h for h, _ in w.fake.calls} == {"api.telegram.org"}  # the token went to Telegram only
        assert {m for _, m in w.fake.calls} == {"getMe"}
        setup_file = (w.data / "ui-setup.json").read_text()
        no_secret(setup_file)
        await w.aclose()
    run(go())
    no_secret(caplog.text)


# ------------------------------------------------------------------ complete / reopen persistence


def test_complete_persists_across_instances(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        w = await Wizard(tmp_path).login()
        r = await w.post("/ui/api/wizard/complete")
        assert r.status_code == 200 and r.json()["done"] is True and r.json()["step_hint"] == "done"
        await w.aclose()
        w2 = await Wizard(tmp_path).login()  # new app, same DATA_DIR
        assert (await w2.get()).json()["done"] is True
        r = await w2.post("/ui/api/wizard/reopen")
        assert r.json()["done"] is False
        await w2.aclose()
        w3 = await Wizard(tmp_path).login()
        assert (await w3.get()).json()["done"] is False
        await w3.aclose()
    run(go())


# ------------------------------------------------------------------ restart_required + live Telegram apply


def test_mt5_autologin_requires_restart(tmp_path, monkeypatch, caplog):
    clean_env(monkeypatch)
    caplog.set_level(logging.DEBUG)

    async def go():
        w = await Wizard(tmp_path, control=True).login()
        r = await w.put("MT5_LOGIN", MT5_LOGIN)
        assert r.status_code == 200 and r.json()["restart_required"] is True
        assert r.json()["applied"]["reason"]["key"] == "restart.mt5_start_script"
        assert r.json()["field"]["preview"] == "…432"
        no_secret(r.text)
        r = await w.put("MT5_PASSWORD", MT5_PASSWORD)
        assert r.status_code == 200 and r.json()["restart_required"] is True
        no_secret(r.text)
        notes = [n["key"] for n in (await w.get()).json()["notes"]]
        assert "note.mt5_autologin_incomplete" in notes
        r = await w.put("MT5_SERVER", "Exness-MT5Trial9")
        assert r.json()["restart_required"] is True and r.json()["field"]["value"] == "Exness-MT5Trial9"
        no_secret((w.data / "ui-settings.db").read_bytes().decode("latin-1"))  # login/password not in settings db
        await w.aclose()
    run(go())
    no_secret(caplog.text)


def test_live_telegram_apply_and_old_confirmations_cancelled(tmp_path, monkeypatch, caplog):
    clean_env(monkeypatch)
    caplog.set_level(logging.DEBUG)

    async def go():
        w = await Wizard(tmp_path, control=True).login()
        stack = w.env.stack
        assert stack.telegram_bot is None
        by = fields(await w.get())
        assert by["TELEGRAM_BOT_TOKEN"]["restart_required"] is False
        r = await w.put("TELEGRAM_BOT_TOKEN", TOKEN_A)
        d = r.json()
        assert r.status_code == 200 and d["restart_required"] is False and d["applied"]["live"] is True
        keys = [n["key"] for n in d["applied"]["notes"]]
        assert "applied.telegram_started" in keys and "note.allowlist_empty" in keys
        bot1 = stack.telegram_bot
        assert bot1 is not None and bot1.token == TOKEN_A and bot1.allowed_chat_ids == set()
        await asyncio.sleep(0.1)
        assert bot1.running
        # allow-list: applied in place on the same bot
        r = await w.put("ALLOWED_CHAT_IDS", f"{CHAT_A},{GROUP_A}")
        assert r.json()["restart_required"] is False
        assert stack.telegram_bot is bot1 and bot1.allowed_chat_ids == {int(CHAT_A), int(GROUP_A)}
        # a pending confirmation on the old bot must be cancelled by a token change
        fut = asyncio.get_running_loop().create_future()
        bot1._pending["n1"] = (fut, int(CHAT_A), None)
        r = await w.put("TELEGRAM_BOT_TOKEN", TOKEN_B)
        assert r.json()["restart_required"] is False
        assert "applied.telegram_restarted" in [n["key"] for n in r.json()["applied"]["notes"]]
        bot2 = stack.telegram_bot
        assert bot2 is not bot1 and bot2.token == TOKEN_B and bot2.allowed_chat_ids == {int(CHAT_A), int(GROUP_A)}
        assert fut.cancelled() and bot1._stop.is_set()
        await asyncio.sleep(0.1)
        assert not bot1.running and bot2.running
        assert (await w.get()).json()["bot"]["running"] is True
        # removing the allow-list override (no env): empty list, nothing runs
        r = await w.delete("ALLOWED_CHAT_IDS")
        assert stack.telegram_bot is bot2 and bot2.allowed_chat_ids == set()
        assert not bot2.is_allowed(int(CHAT_A))
        # removing the token: bot stopped
        r = await w.delete("TELEGRAM_BOT_TOKEN")
        assert "applied.telegram_stopped" in [n["key"] for n in r.json()["applied"]["notes"]]
        assert stack.telegram_bot is None
        await asyncio.sleep(0.1)
        assert not bot2.running
        await w.aclose()
    run(go())
    no_secret(caplog.text)


def test_combined_service_requires_restart(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        monkeypatch.setenv("AI_BOT_ENABLED", "true")
        w = await Wizard(tmp_path, control=True).login()
        assert fields(await w.get())["TELEGRAM_BOT_TOKEN"]["restart_required"] is True
        r = await w.put("TELEGRAM_BOT_TOKEN", TOKEN_A)
        assert r.json()["restart_required"] is True and w.env.stack.telegram_bot is None
        monkeypatch.delenv("AI_BOT_ENABLED")
        w.env.stack.telegram_bot = object()  # someone else replaced the bot
        r = await w.put("ALLOWED_CHAT_IDS", CHAT_A)
        assert r.json()["restart_required"] is True
        w.env.stack.telegram_bot = None
        await w.aclose()
    run(go())


def test_main_owns_bot_from_panel_token(tmp_path, monkeypatch):
    clean_env(monkeypatch)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EA_TOKEN", "ea-test-token-0123456789")
    monkeypatch.setenv("MODE", "dry")
    monkeypatch.setenv("PLUGINS_DIR", str(tmp_path / "noplugins"))
    monkeypatch.setenv("EXPERTS_DIRS", str(tmp_path / "noexperts"))
    monkeypatch.setenv("STRATEGIES_DIR", str(tmp_path / "nostrategies"))
    from mt5_trader.main import build_stack

    stack = build_stack()
    assert stack.telegram_bot is None and stack.telegram_control.live_status() == (True, None)
    rc.RuntimeConfig(tmp_path / "data").save("TELEGRAM_BOT_TOKEN", TOKEN_B)
    rc.RuntimeConfig(tmp_path / "data").save("ALLOWED_CHAT_IDS", CHAT_A)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN_A)
    stack2 = build_stack()
    assert stack2.telegram_bot.token == TOKEN_B  # panel > env
    assert stack2.telegram_bot.allowed_chat_ids == {int(CHAT_A)}


# ------------------------------------------------------------------ start-script helper


def test_mt5_ini_helper(tmp_path, monkeypatch, capsys):
    clean_env(monkeypatch)
    cfg = rc.RuntimeConfig(tmp_path / "data")
    ini = tmp_path / "startup.ini"
    assert rc.write_mt5_ini(ini, cfg) == 3 and not ini.exists()
    monkeypatch.setenv("MT5_LOGIN", "11112222")
    monkeypatch.setenv("MT5_PASSWORD", "env-password-1")
    monkeypatch.setenv("MT5_SERVER", "Env-Server")
    cfg.save("MT5_LOGIN", MT5_LOGIN)
    cfg.save("MT5_PASSWORD", MT5_PASSWORD)
    assert rc.write_mt5_ini(ini, cfg) == 0
    body = ini.read_bytes().decode()
    assert body == f"[Common]\r\nLogin={MT5_LOGIN}\r\nPassword={MT5_PASSWORD}\r\nServer=Env-Server\r\n"
    assert stat.S_IMODE(os.stat(ini).st_mode) == 0o600
    out = capsys.readouterr().out
    assert MT5_PASSWORD not in out and MT5_LOGIN not in out and "…432" in out and "panel" in out


# ------------------------------------------------------------------ unprotected users are read-only


def test_unprotected_user_cannot_write(tmp_path, monkeypatch):
    clean_env(monkeypatch)
    monkeypatch.setenv("UI_ALLOW_INSECURE", "1")

    async def go():
        w = Wizard(tmp_path, control=True, auth="off")
        assert w.env.bridge_app.state.ui.disabled_reason is None  # UI_AUTH=off + UI_ALLOW_INSECURE=1: UI open
        w.client.cookies.set("skui_csrf", "csrf-test-value-123", path="/ui")  # valid double-submit pair
        r = await w.get()
        d = r.json()
        assert d["can_edit"] is False and all(f["can_edit"] is False for f in d["fields"])
        assert d["notes"][0]["key"] == "note.unprotected_read_only"
        writes = [("PUT", "/ui/api/wizard/TELEGRAM_BOT_TOKEN", {"value": TOKEN_A}),
                  ("PUT", "/ui/api/wizard/ALLOWED_CHAT_IDS", {"value": CHAT_A}),
                  ("PUT", "/ui/api/wizard/MT5_LOGIN", {"value": MT5_LOGIN}),
                  ("PUT", "/ui/api/wizard/MT5_PASSWORD", {"value": MT5_PASSWORD}),
                  ("PUT", "/ui/api/wizard/MT5_SERVER", {"value": "Evil-Server"}),
                  ("PUT", "/ui/api/wizard/UI_LANGUAGE", {"value": "en"}),
                  ("PUT", "/ui/api/wizard/DEFAULT_SYMBOL", {"value": "BTCUSD"}),
                  ("DELETE", "/ui/api/wizard/DEFAULT_SYMBOL", None),
                  ("POST", "/ui/api/wizard/test-bot", {"token": TOKEN_A}),
                  ("POST", "/ui/api/wizard/complete", {}), ("POST", "/ui/api/wizard/reopen", {})]
        for method, path, body in writes:
            r = await w.client.request(method, path, json=body, headers=w.csrf())
            assert r.status_code == 403 and r.json()["error"]["code"] == "unprotected", (method, path, r.text)
        assert w.env.stack.telegram_bot is None and w.fake.calls == []
        assert not (w.data / "ui-secrets.json").exists()
        d = (await w.get()).json()
        assert d["done"] is False and d["language"] == "tr"
        assert {f["name"]: f["source"] for f in d["fields"]}["MT5_SERVER"] == "default"
        assert w.env.trader.settings.default_symbol == "XAUUSD"
        await w.aclose()
    run(go())


def test_unprotected_method_user_refused_and_password_user_allowed(tmp_path, monkeypatch):
    from mt5_trader.setup_api import _refuse_unprotected
    from stack_ui import UIUser

    for method in ("off", "unprotected"):
        r = _refuse_unprotected(UIUser(id="x", email=None, method=method))
        assert r is not None and r.status_code == 403 and b'"unprotected"' in r.body
    for method in ("password", "komuta"):
        assert _refuse_unprotected(UIUser(id="x", email=None, method=method)) is None
    clean_env(monkeypatch)

    async def go():
        w = await Wizard(tmp_path).login()  # password user
        d = (await w.get()).json()
        assert d["can_edit"] is True and "note.unprotected_read_only" not in [n["key"] for n in d["notes"]]
        assert (await w.put("UI_LANGUAGE", "en")).status_code == 200
        await w.aclose()
    run(go())


# ------------------------------------------------------------------ /connection sees wizard auto-login


def test_connection_autologin_reads_wizard_values(tmp_path, monkeypatch):
    clean_env(monkeypatch)

    async def go():
        w = await Wizard(tmp_path).login()
        c = (await w.client.get("/ui/api/connection")).json()["autologin"]
        assert c == {"configured": False, "login_masked": None, "server": None, "source": None}
        await w.put("MT5_LOGIN", MT5_LOGIN)
        await w.put("MT5_PASSWORD", MT5_PASSWORD)
        await w.put("MT5_SERVER", "Exness-MT5Trial9")
        r = await w.client.get("/ui/api/connection")
        no_secret(r.text)
        assert r.json()["autologin"] == {"configured": True, "login_masked": "…432", "server": "Exness-MT5Trial9",
                                         "source": "ui"}
        await w.delete("MT5_LOGIN")
        monkeypatch.setenv("MT5_LOGIN", "11112222")
        c = (await w.client.get("/ui/api/connection")).json()["autologin"]
        assert c["login_masked"] == "…222" and c["source"] == "ui"  # server still from the panel
        await w.aclose()
    run(go())
