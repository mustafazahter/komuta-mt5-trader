import json
"""Admin UI (/ui): auth, CSRF, no secret leaks, data schema, risk-reducing actions through the core guards,
and the ABSENCE of order-opening / mode-changing / lock-removing endpoints."""

import logging
import re

import httpx
import pytest

from conftest import BRIDGE_TOKEN, EA_TOKEN, ROOT, Env, run
from mt5_trader.algo import BotSpec, StrategyDef
from mt5_trader.ui_api import UI_DIR, mount_admin_ui
from stack_kit import register_secret
from stack_ui import UIConfig

PASSWORD = "ui-test-password-123"
TG_TOKEN = "123456789:AAFakeTelegramTokenForTests_abcdefWXYZ"
BOT_MAGIC = 910001
STRAT_MAGIC = 820001
PAGES = ["index.html", "islemler.html", "botlar.html", "baglanti.html", "gecmis.html", "ayarlar.html", "kurulum.html",
         "gunluk.html"]
READ_APIS = ["/ui/api/me", "/ui/api/status", "/ui/api/overview", "/ui/api/trading", "/ui/api/units",
             "/ui/api/history", "/ui/api/config", "/ui/api/setup", "/ui/api/logs"]


def bot() -> dict:
    return {"demo-bot": BotSpec(name="demo-bot", ea_file="DemoEA.ex5", symbol="XAUUSD", timeframe="H1", magic=BOT_MAGIC,
                                limits={"max_lot": 0.05, "max_positions": 2, "daily_loss_percent": 1}, folder="demo-bot")}


def strat() -> dict:
    async def on_bar(ctx, bars):
        return None
    return {"s1": StrategyDef(name="s1", symbols=["XAUUSD"], timeframe="H1", func=on_bar, magic=STRAT_MAGIC, bars=50,
                              limits={"max_lot": 0.02, "max_positions": 1, "daily_loss_percent": 1})}


class UI:
    """An Env with /ui mounted on its bridge app and a browser-like client."""

    def __init__(self, tmp_path, auth="password", with_units=True, vnc_proxy=None, **env_kw):
        kw = dict(algo_bots=bot(), strategies=strat()) if with_units else {}
        kw.update(env_kw)
        self.env = Env(**kw)
        cfg = UIConfig(auth=auth, password=PASSWORD if auth == "password" else None)
        mount_admin_ui(self.env.bridge_app, self.env.stack, config=cfg, data_path=tmp_path / "ui", vnc_proxy=vnc_proxy)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.env.bridge_app), base_url="http://panel.test")

    async def login(self):
        r = await self.client.post("/ui/login", json={"password": PASSWORD})
        assert r.status_code == 200, r.text
        return self

    def csrf(self) -> dict:
        return {"X-CSRF-Token": self.client.cookies.get("skui_csrf"), "Origin": "http://panel.test"}

    async def post(self, path, body=None, **kw):
        return await self.client.post(path, json=body or {}, headers=self.csrf(), **kw)

    async def action(self, path):
        """Two-step: preview -> confirm_id -> run, with the EA syncing in the background."""
        first = await self.post(path)
        assert first.status_code == 200, first.text
        data = first.json()
        assert data["needs_confirmation"] is True and data["confirm_id"]
        return await self.env.run(self.post(path, {"confirm_id": data["confirm_id"]}))

    async def aclose(self):
        await self.client.aclose()
        await self.env.aclose()


# ------------------------------------------------------------------ authentication

def test_no_identity_no_access_password_mode(tmp_path):
    async def go():
        ui = UI(tmp_path)
        for path in READ_APIS:
            r = await ui.client.get(path)
            assert r.status_code == 401, path
            assert r.json()["error"]["code"] == "ui_login_required"
        r = await ui.client.get("/ui/")
        assert r.status_code == 303 and r.headers["location"] == "/ui/login"
        r = await ui.client.post("/ui/api/positions/1/close", json={})
        assert r.status_code in (401, 403)
        r = await ui.client.post("/ui/login", json={"password": "wrong-password"})
        assert r.status_code == 401
        await ui.aclose()
    run(go())


def test_komuta_mode_without_identity_is_closed(tmp_path):
    async def go():
        ui = UI(tmp_path, auth="komuta")
        forged = {"x-komuta-user-id": "u1", "x-komuta-user-email": "admin@example.com",
                  "x-komuta-identity": "not.a.jwt"}
        for path in READ_APIS:
            r = await ui.client.get(path, headers=forged)
            assert r.status_code == 403, path
        r = await ui.client.get("/ui/", headers=forged)
        assert r.status_code == 403
        assert "Komuta" in r.text and "<script" not in r.text.split("</head>")[1]  # redirect/message page, no app
        await ui.aclose()
    run(go())


def test_unknown_auth_mode_closes_ui(tmp_path):
    async def go():
        ui = UI(tmp_path, auth="nonsense")
        r = await ui.client.get("/ui/api/overview")
        assert r.status_code == 403 and r.json()["error"]["code"] == "ui_disabled"
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ CSRF

def test_writes_need_csrf_and_same_origin(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        writes = [("POST", "/ui/api/positions/1/close"), ("POST", "/ui/api/positions/close-all"),
                  ("POST", "/ui/api/orders/1/cancel"), ("POST", "/ui/api/units/s1/stop"),
                  ("PUT", "/ui/api/prefs/DEFAULT_SYMBOL"), ("DELETE", "/ui/api/prefs/DEFAULT_SYMBOL")]
        for method, path in writes:
            r = await ui.client.request(method, path, json={"value": "XAUUSDm"})
            assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed", (method, path)
            r = await ui.client.request(method, path, json={"value": "XAUUSDm"},
                                        headers={"X-CSRF-Token": "forged-token-value"})
            assert r.status_code == 403, (method, path)
            r = await ui.client.request(method, path, json={"value": "XAUUSDm"},
                                        headers={**ui.csrf(), "Origin": "https://evil.example"})
            assert r.status_code == 403, (method, path)
        assert ui.env.trader.settings.default_symbol == "XAUUSD"
        assert ui.env.trader.store.recent_commands(5) == []  # nothing reached the queue
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ secrets never leak

def test_secrets_never_leak(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TG_TOKEN)
    monkeypatch.setenv("BRIDGE_TOKEN", BRIDGE_TOKEN)
    monkeypatch.setenv("EA_TOKEN", EA_TOKEN)
    monkeypatch.setenv("PASSWORD", "vnc-password-secret-1")
    register_secret(TG_TOKEN)

    async def go():
        ui = await UI(tmp_path).login()
        await ui.env.sync(2)
        logging.getLogger("mt5_trader.test").warning("telegram failed with token %s", TG_TOKEN)
        secrets = [TG_TOKEN, BRIDGE_TOKEN, EA_TOKEN, PASSWORD, "vnc-password-secret-1", TG_TOKEN[:-4]]
        bodies = []
        for path in READ_APIS:
            r = await ui.client.get(path)
            assert r.status_code == 200, path
            bodies.append(r.text)
        for page in PAGES + ["app.js", "app.css", "overview.js", "setup.js", "settings.js", "actions.js", "wizard.js",
                             "connection.js", "i18n-en.js", "lang.js"]:
            r = await ui.client.get(f"/ui/{page}")
            assert r.status_code == 200, page
            bodies.append(r.text)
        joined = "\n".join(bodies)
        for s in secrets:
            assert s not in joined, s[:6]
        setup = (await ui.client.get("/ui/api/setup")).json()
        tg = next(x for x in setup["secrets"] if x["name"] == "TELEGRAM_BOT_TOKEN")
        assert tg["set"] is True and tg["preview"] == "…" + TG_TOKEN[-4:]
        logs = (await ui.client.get("/ui/api/logs")).json()["log"]
        assert any("***" in rec["message"] for rec in logs)
        # error messages are redacted too
        r = await ui.client.put("/ui/api/prefs/DEFAULT_SYMBOL", json={"value": TG_TOKEN}, headers=ui.csrf())
        assert r.status_code == 422 and TG_TOKEN not in r.text
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ data schema

def test_trading_schema_and_owner_labels(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        e = ui.env
        e.sim.bot_open(e.settings.magic, "buy", 0.02)
        e.sim.bot_open(BOT_MAGIC, "sell", 0.01)
        e.sim.bot_open(STRAT_MAGIC, "buy", 0.01)
        e.sim.orders.append({"ticket": 700001, "symbol": "XAUUSD", "type": "buy_limit", "volume": 0.01, "price": 1990.0,
                             "sl": 0.0, "tp": 0.0, "magic": e.settings.magic, "time": 0})
        await e.sync(2)
        t = (await ui.client.get("/ui/api/trading")).json()
        assert t["ok"] and t["mode"] == "demo" and t["ea_online"] is True
        keys = {"ticket", "symbol", "type", "volume", "price_open", "price_current", "sl", "tp", "profit", "swap",
                "magic", "time", "owner"}
        assert len(t["positions"]) == 3
        for p in t["positions"]:
            assert keys <= set(p), set(p) ^ keys
            assert isinstance(p["ticket"], int) and set(p["owner"]) == {"kind", "name"}
        kinds = {p["owner"]["kind"]: p["owner"]["name"] for p in t["positions"]}
        assert kinds == {"manual": "elle / köprü", "bot": "demo-bot", "strategy": "s1"}
        o = t["orders"][0]
        assert {"ticket", "symbol", "type", "volume", "price", "sl", "tp", "owner"} <= set(o)
        assert o["owner"]["kind"] == "manual"

        ov = (await ui.client.get("/ui/api/overview")).json()
        assert ov["mode"]["effective"] == "demo" and ov["mode"]["confirm_trades"] is True
        assert ov["account"]["trade_mode"] == "demo" and ov["account"]["balance"] == 10000.0
        assert ov["account"]["login"] == "…567"  # account number is masked
        assert ov["ea"]["online"] is True and ov["kill_switch"]["triggered"] is False
        assert set(ov["pnl_today"]) == {"realized", "floating", "total", "closed_deals"}

        u = (await ui.client.get("/ui/api/units")).json()
        names = {x["name"]: x for x in u["units"]}
        assert set(names) == {"demo-bot", "s1"}
        assert set(names["demo-bot"]["usage"]) == {"loss_pct", "positions_pct", "lot_pct"}
        assert names["demo-bot"]["positions"] == 1 and names["demo-bot"]["usage"]["positions_pct"] == 50.0

        h = (await ui.client.get("/ui/api/history")).json()
        assert {"commands", "events", "counts"} <= set(h)
        await ui.aclose()
    run(go())


def test_command_status_mapping(tmp_path):
    async def go():
        ui = await UI(tmp_path, mode="dry", with_units=False).login()
        ui.env.trader.store.add_command("CLOSE", {"ticket": 1}, ttl_s=30, source="t")
        cmd = ui.env.trader.store.add_command("CLOSE", {"ticket": 2}, ttl_s=30, source="t")
        ui.env.trader.store.finish(cmd["cmd_id"], "done", "ok")
        statuses = {c["status"] for c in (await ui.client.get("/ui/api/history")).json()["commands"]}
        assert statuses == {"queued", "acked"}
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ risk-reducing actions go through the core

def test_close_is_two_step_and_runs_the_core_tool(tmp_path):
    async def go():
        ui = await UI(tmp_path, with_units=False).login()
        e = ui.env
        p = e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        first = await ui.post(f"/ui/api/positions/{p['ticket']}/close")
        data = first.json()
        assert data["needs_confirmation"] and "KAPAT" in data["preview"]
        await e.sync(2)
        assert len(e.sim.positions) == 1  # preview alone never executes
        # a confirm_id cannot be reused for another ticket
        r = await ui.post("/ui/api/positions/999/close", {"confirm_id": data["confirm_id"]})
        assert r.status_code == 409
        res = await ui.action(f"/ui/api/positions/{p['ticket']}/close")
        assert res.status_code == 200 and res.json()["result"]["status"] == "done", res.text
        await e.sync(2)
        assert e.sim.positions == []
        await ui.aclose()
    run(go())


def test_actions_respect_mode_guard_real_account_in_demo(tmp_path):
    async def go():
        ui = await UI(tmp_path, account="real", with_units=False).login()
        e = ui.env
        p = e.sim.bot_open(e.settings.magic, "buy", 0.02)
        await e.sync(2)
        r = await ui.post(f"/ui/api/positions/{p['ticket']}/close")
        assert r.status_code == 409 and r.json()["error"]["code"] == "not_demo_account"
        r = await ui.post("/ui/api/positions/close-all")
        assert r.status_code == 409 and r.json()["error"]["code"] == "not_demo_account"
        assert len(e.sim.positions) == 1
        await ui.aclose()
    run(go())


def test_actions_respect_locked_live_mode(tmp_path):
    async def go():
        ui = await UI(tmp_path, mode="live", with_units=False).login()  # no LIVE_ACK -> locked
        r = await ui.post("/ui/api/orders/5/cancel")
        assert r.status_code == 409 and r.json()["error"]["code"] == "live_not_acknowledged"
        await ui.aclose()
    run(go())


def test_dry_mode_cancel_is_recorded_not_sent(tmp_path):
    async def go():
        ui = await UI(tmp_path, mode="dry", with_units=False).login()
        res = await ui.action("/ui/api/orders/700001/cancel")
        assert res.json()["result"]["status"] == "dry"
        cmds = ui.env.trader.store.recent_commands(5)
        assert cmds[0]["type"] == "CANCEL_PENDING" and cmds[0]["status"] == "dry"
        await ui.aclose()
    run(go())


def test_stop_units_two_step(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        ui.env.algo.set_state("s1", "running", kind="strategy")
        res = await ui.action("/ui/api/units/s1/stop")
        assert res.status_code == 200 and ui.env.algo.state["s1"]["state"] == "stopped"
        await ui.env.sync(1)
        res = await ui.action("/ui/api/units/demo-bot/stop")
        assert res.status_code == 200, res.text
        assert ui.env.algo.state["demo-bot"]["state"] == "stopped"
        assert any(c["type"] == "DETACH_EA" for c in ui.env.trader.store.recent_commands(5))
        r = await ui.post("/ui/api/units/nope/stop")
        assert r.status_code == 404
        r = await ui.post("/ui/api/units/Bad%20Name/stop")
        assert r.status_code == 422
        await ui.aclose()
    run(go())


# ------------------------------------------------------------------ what must NOT exist

def test_write_surface_is_known_and_money_only_through_the_registry(tmp_path):
    """Invariant (CLAUDE.md "Never do"): the exact write routes are known; none can set MODE / LIVE_ACK /
    CONFIRM_TRADES / limits; money moves only through the fixed two-step action registry, never a generic tool call."""
    from mt5_trader.actions_api import FORBIDDEN_NAMES, REGISTRY

    async def go():
        ui = await UI(tmp_path).login()
        await ui.env.sync(2)
        # every panel endpoint lives on this one router (the kit adds only GET /me and GET /status)
        api_routes = [(sorted(r.methods), "/ui/api" + r.path) for r in ui.env.bridge_app.state.ui_router.routes]
        assert len(api_routes) == 18  # 15 + GET /actions, POST /actions/{id}, POST /actions/{id}/confirm
        bad = re.compile(r"buy|sell|open|mode|start|live|tool|call|limit|kill|secret|token|setting", re.I)
        offenders = [p for m, p in api_routes if bad.search(p)]
        assert offenders == [], offenders
        writes = sorted(p for m, p in api_routes if set(m) & {"POST", "PUT", "PATCH", "DELETE"})
        assert writes == ["/ui/api/actions/{action_id}", "/ui/api/actions/{action_id}/confirm",
                          "/ui/api/orders/{ticket}/cancel", "/ui/api/positions/close-all",
                          "/ui/api/positions/{ticket}/close", "/ui/api/prefs/{name}", "/ui/api/prefs/{name}",
                          "/ui/api/units/{name}/stop", "/ui/api/vnc/ticket"], writes
        # money / automation tools are reachable ONLY through registry entries (two-step, live phrase)
        stack = ui.env.stack
        money = {a.tool for a in REGISTRY.values() if a.risk == "money" and a.tool is not None}
        assert money == {"mt5.buy", "mt5.sell", "mt5.modify", "mt5.breakeven", "mt5.bot_start", "mt5.strategy_start"}
        # the only tool-less money entry is the runtime mode switch (no stack tool may change the mode)
        assert [a.id for a in REGISTRY.values() if a.risk == "money" and a.tool is None] == ["mode.set"]
        for a in REGISTRY.values():
            if a.tool is not None:
                tool = stack.tools[a.tool]
                assert tool.confirm == a.needs_confirm, a.id  # every state change is a confirm=True core tool
                assert tool.scope == ("read" if a.risk == "read" else "trade"), a.id
        # the safe prefs are the only panel-editable values; none is a lock
        assert set(ui.env.bridge_app.state.ui_prefs.schema) == {"DEFAULT_SYMBOL", "DEFAULT_LOT", "SYMBOL_ALIASES"}
        # environment-only names can never be passed to any action
        ui.env.bridge_app.state.ui_actions.rate_per_min = 10_000  # this loop alone exceeds the per-user limit
        for name in FORBIDDEN_NAMES:
            for action in ("order.buy", "position.modify", "bot.start", "positions.close_all"):
                r = await ui.post(f"/ui/api/actions/{action}", {"params": {name: "live"}})
                assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_params", (name, action)
        r = await ui.post("/ui/api/actions/order.buy", {"params": {}, "MODE": "live"})
        assert r.status_code == 422
        # GET never executes; no generic tool route; no one-step shortcut
        r = await ui.client.get("/ui/api/actions/order.buy")
        assert r.status_code in (404, 405)
        r = await ui.post("/ui/api/actions/order.buy/confirm", {"confirm_id": "cf_forged", "typed": "x"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "confirm_unknown"
        for path in ("/ui/api/mode", "/ui/api/buy", "/ui/api/sell", "/ui/api/orders", "/ui/api/units/s1/start",
                     "/ui/api/settings/MODE", "/ui/api/secrets/TELEGRAM_BOT_TOKEN", "/ui/api/tools/mt5.buy",
                     "/ui/api/actions/mt5.buy", "/ui/api/actions/MODE", "/ui/api/call"):
            r = await ui.post(path, {"value": "live", "symbol": "XAUUSD", "params": {}})
            assert r.status_code in (404, 405), (path, r.status_code)
        assert ui.env.trader.settings.mode == "demo" and ui.env.trader.settings.confirm_trades is True
        assert [c for c in ui.env.trader.store.recent_commands(20) if c["type"] == "OPEN"] == []
        await ui.aclose()
    run(go())


def test_locks_cannot_be_changed(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        s = ui.env.trader.settings
        for name, value in (("CONFIRM_TRADES", False), ("MODE", "live"), ("LIVE_ACK", "I-ACCEPT-THE-RISK"),
                            ("MAX_LOT", 100), ("BOT_MAX_LOT", 100), ("BOT_DAILY_LOSS_PERCENT", 99), ("EA_HOST", "0.0.0.0")):
            r = await ui.client.put(f"/ui/api/prefs/{name}", json={"value": value}, headers=ui.csrf())
            assert r.status_code == 404, name
            r = await ui.client.delete(f"/ui/api/prefs/{name}", headers=ui.csrf())
            assert r.status_code == 404, name
        assert s.confirm_trades is True and s.mode == "demo" and s.max_lot == 1.0 and not s.live_acknowledged
        # DEFAULT_LOT can never exceed MAX_LOT
        r = await ui.client.put("/ui/api/prefs/DEFAULT_LOT", json={"value": 5}, headers=ui.csrf())
        assert r.status_code == 422 and s.default_lot == 0.01
        cfg = (await ui.client.get("/ui/api/config")).json()
        assert next(x for x in cfg["locked"] if x["name"] == "CONFIRM_TRADES")["value"] is True
        assert {p["name"] for p in cfg["prefs"]} == {"DEFAULT_SYMBOL", "DEFAULT_LOT", "SYMBOL_ALIASES"}
        await ui.aclose()
    run(go())


def test_safe_prefs_apply_audit_and_reset(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        s = ui.env.trader.settings
        r = await ui.client.put("/ui/api/prefs/DEFAULT_SYMBOL", json={"value": "XAUUSDm"}, headers=ui.csrf())
        assert r.status_code == 200 and s.default_symbol == "XAUUSDm"
        r = await ui.client.put("/ui/api/prefs/SYMBOL_ALIASES", json={"value": "altin=XAUUSDm, btc=BTCUSDm"}, headers=ui.csrf())
        assert r.status_code == 200 and s.symbol_aliases == {"ALTIN": "XAUUSDm", "BTC": "BTCUSDm"}
        r = await ui.client.put("/ui/api/prefs/SYMBOL_ALIASES", json={"value": "altin"}, headers=ui.csrf())
        assert r.status_code == 422
        r = await ui.client.put("/ui/api/prefs/DEFAULT_LOT", json={"value": 0.05}, headers=ui.csrf())
        assert r.status_code == 200 and s.default_lot == 0.05
        audit = (await ui.client.get("/ui/api/config")).json()["audit"]
        assert audit[0]["name"] == "DEFAULT_LOT" and audit[0]["actor"] == "admin"
        r = await ui.client.delete("/ui/api/prefs/DEFAULT_SYMBOL", headers=ui.csrf())
        assert r.status_code == 200 and s.default_symbol == "XAUUSD"
        await ui.aclose()
    run(go())


def test_stored_prefs_survive_restart(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        await ui.client.put("/ui/api/prefs/DEFAULT_SYMBOL", json={"value": "XAUUSDm"}, headers=ui.csrf())
        await ui.aclose()
        ui2 = UI(tmp_path)
        assert ui2.env.trader.settings.default_symbol == "XAUUSDm"
        await ui2.aclose()
    run(go())


# ------------------------------------------------------------------ static pages

def test_pages_served_without_inline_code(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()
        for page in PAGES:
            r = await ui.client.get(f"/ui/{page}")
            assert r.status_code == 200 and "Content-Security-Policy" in r.headers
            html = r.text
            assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), page
            assert ' style="' not in html and "<style" not in html, page
            assert 'src="app.js"' in html and "/ui/_kit/komuta-ui.css" in html
            assert not re.search(r"(src|href)=\"https?://", html), page  # no CDN / external fonts
            for target in re.findall(r'href="/ui/([a-z]+\.html)"', html):
                assert target in PAGES, target
        for f in UI_DIR.glob("*.js"):
            text = f.read_text()
            assert "innerHTML" not in text and "eval(" not in text, f.name
        await ui.aclose()
    run(go())


def test_main_mounts_ui_on_bridge_not_on_ea(monkeypatch, tmp_path):
    monkeypatch.setenv("UI_AUTH", "password")
    monkeypatch.setenv("UI_PASSWORD", PASSWORD)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BRIDGE_TOKEN", BRIDGE_TOKEN)
    monkeypatch.setenv("EA_TOKEN", EA_TOKEN)
    monkeypatch.setenv("MODE", "dry")
    monkeypatch.setenv("PLUGINS_DIR", str(tmp_path / "noplugins"))
    from stack_kit import Stack
    from mt5_trader import setup
    from mt5_trader.ea_app import create_ea_app
    from mt5_trader.main import build_app

    stack = Stack("mt5-trader", "test")
    setup(stack, serve_ea=False, start_bot=False, run_algo=False, algo_bots={}, strategies={})
    app = build_app(stack)
    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/ui/login" in paths and hasattr(app.state, "ui_router")
    assert not any(p.startswith("/ea") for p in paths)
    ea_paths = {getattr(r, "path", "") for r in create_ea_app(stack.trader).routes}
    assert not any(p.startswith("/ui") for p in ea_paths)
    monkeypatch.setenv("UI_ENABLED", "false")
    stack2 = Stack("mt5-trader", "test")
    setup(stack2, serve_ea=False, start_bot=False, run_algo=False, algo_bots={}, strategies={})
    assert not any(getattr(r, "path", "").startswith("/ui") for r in build_app(stack2).routes)


def test_package_ships_ui_files():
    text = (ROOT / "pyproject.toml").read_text()
    assert 'mt5_trader = ["ui/*"' in text and 'stack_ui = ["assets/*"' in text
    assert "cryptography" in text and "cryptography" in (ROOT / "requirements.txt").read_text()
    for page in PAGES:
        assert (UI_DIR / page).is_file()


MCP_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


async def mcp_call(client, token, name, args):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    return await client.post("/mcp", json=body, headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"})


def test_panel_mints_mcp_token_that_stays_two_step(tmp_path, monkeypatch):
    """Owner's decision (2026-12-01): the panel manages the bridge/MCP token (bridge_panel=True). A panel token is
    shown once, works on /mcp, keeps money tools two-step and stops working when revoked."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))  # the gate state file lives here, not in the repo

    async def go():
        ui = await UI(tmp_path).login()
        await ui.env.sync()
        r = await ui.client.get("/ui/api/bridge")
        assert r.status_code == 200, r.text
        assert r.json()["panel_token"]["set"] is False and r.json()["env_token"] is True

        r = await ui.post("/ui/api/bridge", {"action": "rotate_token"})
        assert r.status_code == 200, r.text
        token = r.json()["token"]
        assert len(token) >= 20
        status = (await ui.client.get("/ui/api/bridge")).json()
        assert status["panel_token"]["set"] is True and token not in json.dumps(status)  # never shown again

        raw = httpx.AsyncClient(transport=httpx.ASGITransport(app=ui.env.bridge_app), base_url="http://bridge")
        r = await mcp_call(raw, token, "mt5_account", {})
        assert r.status_code == 200 and not r.json()["result"].get("isError"), r.text
        # money tools stay two-step for a panel token too: the first call is only a preview
        r = await mcp_call(raw, token, "mt5_buy", {"symbol": "XAUUSD", "volume": 0.01, "sl": 1900})
        text = r.json()["result"]["content"][0]["text"]
        assert "CONFIRMATION REQUIRED" in text and "_confirm_id" in text
        assert ui.env.trader.positions == [] or len(ui.env.trader.positions) == 0

        r = await ui.client.get("/ui/api/bridge/quickstart?client=claude-code")
        assert r.status_code == 200 and "/mcp" in r.json()["prompt"] and token not in r.json()["prompt"]

        r = await ui.post("/ui/api/bridge", {"action": "revoke_token"})
        assert r.status_code == 200, r.text
        r = await mcp_call(raw, token, "mt5_account", {})
        assert r.status_code == 401
        await raw.aclose()
        await ui.aclose()
    run(go())


def test_bridge_panel_needs_sign_in_and_csrf(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    async def go():
        ui = UI(tmp_path)
        r = await ui.client.get("/ui/api/bridge")
        assert r.status_code == 401
        r = await ui.client.post("/ui/api/bridge", json={"action": "rotate_token"})
        assert r.status_code in (401, 403)
        await ui.login()
        r = await ui.client.post("/ui/api/bridge", json={"action": "rotate_token"})  # signed in, no CSRF header
        assert r.status_code == 403
        await ui.aclose()
    run(go())


def test_password_mode_first_setup_with_code(tmp_path):
    async def go():
        env = Env(algo_bots={}, strategies={})
        cfg = UIConfig(auth="password", setup_code="ABCD-EFGH-JKLM", auth_path=str(tmp_path / "ui-auth.json"))
        mount_admin_ui(env.bridge_app, env.stack, config=cfg, data_path=tmp_path / "ui")
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=env.bridge_app), base_url="http://panel.test")
        r = await c.get("/ui/api/overview")
        assert r.status_code in (401, 403)
        r = await c.post("/ui/setup", json={"code": "WRONG-CODE-XX", "password": "a-long-password-1"})
        assert r.status_code == 401
        r = await c.post("/ui/setup", json={"code": "abcd efgh jklm", "password": "a-long-password-1"})
        assert r.status_code == 200, r.text
        r = await c.get("/ui/api/overview")
        assert r.status_code == 200 and r.json()["mode"]["effective"] == "demo"
        r = await c.post("/ui/setup", json={"code": "ABCD-EFGH-JKLM", "password": "another-password-2"})
        assert r.status_code == 409  # single use
        await c.aclose()
        await env.aclose()
    run(go())


def test_protection_cannot_be_turned_off(tmp_path):
    async def go():
        ui = await UI(tmp_path).login()  # no UI_FORCE_PROTECTION given: mt5 forces it anyway
        r = await ui.post("/ui/api/auth/protection", {"enabled": False, "password": PASSWORD, "confirm": "KORUMAYI KAPAT"})
        assert r.status_code in (403, 404)
        r = await UI_anon(ui).get("/ui/api/overview")
        assert r.status_code == 401
        await ui.aclose()
    run(go())


def UI_anon(ui):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=ui.env.bridge_app), base_url="http://panel.test")


def test_ui_shell_language_vnc_and_no_telegram_only_notice():
    """Every page: TR|EN switch, header VNC button, the shared action + wizard scripts, lang.js before the kit;
    no text claims that something is possible only through Telegram; every MT5.fmt template has an English entry."""
    for page in PAGES:
        html = (UI_DIR / page).read_text()
        assert html.index('src="lang.js"') < html.index('src="/ui/_kit/komuta-ui.js"'), page
        for needle in ('src="i18n-en.js"', 'src="actions.js"', 'src="wizard.js"', "data-lang-switch", "data-vnc",
                       "data-open-wizard", 'href="/ui/baglanti.html"'):
            assert needle in html, (page, needle)
        assert "bu panelde yok" not in html and "Telegram onayıyla yapılır" not in html, page
    scripts = "\n".join(f.read_text() for f in UI_DIR.glob("*.js") if f.name != "i18n-en.js")
    assert "Telegram'dan /al" not in scripts and "start goes through Telegram" not in scripts
    dictionary = (UI_DIR / "i18n-en.js").read_text()
    templates = set(re.findall(r'MT5\.fmt\("((?:[^"\\]|\\.)*)"', scripts))
    assert templates, "no MT5.fmt templates found"
    missing = [t for t in templates if f'"{t}":' not in dictionary]
    assert not missing, missing
