"""/ui/vnc/ remote-screen proxy + /ui/api/connection, against a LOCAL fake upstream (no network, no MT5, no noVNC):
a websockets server on an ephemeral 127.0.0.1 port that serves a small file tree over plain HTTP (process_request)
and echoes WebSocket frames, exactly where websockify would sit (VNC_UPSTREAM_PORT)."""

import asyncio
import json
import logging
import socket
import time
from http import HTTPStatus

import pytest
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response as WSResponse

from conftest import run
from test_ui import PASSWORD, UI
from mt5_trader.vnc_proxy import PREFIX, TicketBook, TicketLogFilter, VncProxy, VncSettings

HOST = "panel.test"
ORIGIN = "http://panel.test"
FILES = {
    # like the real noVNC page: one external module AND one inline module (blocked by script-src 'self' unless the
    # proxy moves it into its own file)
    "/vnc.html": (b"<!doctype html><title>noVNC</title><script type=\"module\" src=\"app/ui.js\"></script>\n"
                  b"<script type=\"module\">\nimport UI from \"./app/ui.js\";\nUI.start();\n</script>", "text/html"),
    "/app/ui.js": (b"export const ok = 1;\n", "text/javascript"),
    "/app/styles/base.css": (b"body{margin:0}\n", "text/css"),
    "/big.js": (b"x" * 4096, "text/javascript"),
}


class FakeUpstream:
    """websockify stand-in: static files on GET, echo on WebSocket, both on one port."""

    def __init__(self):
        self.server = None
        self.port = 0
        self.seen_headers: list[dict] = []
        self.ws_paths: list[str] = []

    def process_request(self, connection, request):
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return None
        self.seen_headers.append({k.lower(): v for k, v in request.headers.raw_items()})
        path = request.path.split("?")[0]
        if path not in FILES:
            return connection.respond(HTTPStatus.NOT_FOUND, "nope\n")
        body, ctype = FILES[path]
        headers = Headers([("Content-Type", ctype), ("Content-Length", str(len(body))), ("Connection", "close"),
                           ("Keep-Alive", "timeout=5"), ("Set-Cookie", "upstream=1"), ("X-Upstream-Secret", "zzz"),
                           ("Transfer-Encoding-Hint", "x"), ("Proxy-Authenticate", "Basic")])
        return WSResponse(200, "OK", headers, body)

    async def handler(self, ws):
        self.ws_paths.append(ws.request.path)
        async for msg in ws:
            await ws.send(msg)

    async def __aenter__(self):
        self.server = await serve(self.handler, "127.0.0.1", 0, process_request=self.process_request,
                                  max_size=None, compression=None,
                                  select_subprotocol=lambda conn, subs: "binary" if "binary" in subs else None)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


async def make_ui(tmp_path, port, enabled=True, **kw):
    proxy = VncProxy(VncSettings(enabled=enabled, upstream_port=port, **kw))
    return UI(tmp_path, with_units=False, vnc_proxy=proxy), proxy


class WS:
    """Minimal in-process ASGI WebSocket client (same event loop as the fake upstream)."""

    def __init__(self, app, path, query="", headers=None, subprotocols=()):
        self.inq: asyncio.Queue = asyncio.Queue()
        self.outq: asyncio.Queue = asyncio.Queue()
        hdrs = {"host": HOST, **(headers or {})}
        scope = {"type": "websocket", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "ws",
                 "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
                 "headers": [(k.lower().encode(), v.encode()) for k, v in hdrs.items()],
                 "client": ("127.0.0.1", 50000), "server": (HOST, 80), "subprotocols": list(subprotocols),
                 "state": {}}
        self.task = asyncio.ensure_future(app(scope, self.inq.get, self.outq.put))

    async def connect(self) -> dict:
        await self.inq.put({"type": "websocket.connect"})
        return await asyncio.wait_for(self.outq.get(), 5)

    async def send(self, data):
        key = "bytes" if isinstance(data, bytes) else "text"
        await self.inq.put({"type": "websocket.receive", key: data})

    async def recv(self, timeout=5) -> dict:
        return await asyncio.wait_for(self.outq.get(), timeout)

    async def close(self):
        await self.inq.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(self.task, 5)


async def ticket(ui) -> dict:
    r = await ui.post("/ui/api/vnc/ticket")
    assert r.status_code == 200, r.text
    return r.json()


def ws_open(ui, t, origin=ORIGIN, **kw):
    headers = {"origin": origin} if origin else {}
    return WS(ui.env.bridge_app, PREFIX + "/websockify", f"ticket={t}" if t else "", headers, **kw)


async def asgi_get(ui, raw: str) -> int:
    """GET with an exact raw path (session cookie of the logged-in client), returns the status code."""
    path = raw.split("?")[0]
    from urllib.parse import unquote
    cookie = "; ".join(f"{k}={v}" for k, v in ui.client.cookies.items())
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": unquote(path), "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", HOST.encode()), (b"cookie", cookie.encode())], "client": ("127.0.0.1", 1),
             "server": (HOST, 80), "state": {}}
    status = []
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.sleep(3600)

    async def send(msg):
        if msg["type"] == "http.response.start":
            status.append(msg["status"])

    await ui.env.bridge_app(scope, receive, send)
    return status[0]


# ------------------------------------------------------------------ HTTP


def test_disabled_answers_404_everywhere(tmp_path):
    async def go():
        ui, proxy = await make_ui(tmp_path, free_port(), enabled=False)
        await ui.login()
        for path in ("/ui/vnc/", "/ui/vnc", "/ui/vnc/vnc.html", "/ui/vnc/app/ui.js"):
            r = await ui.client.get(path)
            assert r.status_code == 404, path
        r = await ui.post("/ui/api/vnc/ticket")
        assert r.status_code == 404
        msg = await ws_open(ui, "x" * 20).connect()
        assert msg == {"type": "websocket.close", "code": 1008, "reason": ""}
        c = (await ui.client.get("/ui/api/connection")).json()
        assert c["vnc"] == {"available": False, "reason": "disabled", "open_path": "/ui/vnc/"}
        await ui.aclose()
    run(go())


def test_unauthenticated_is_refused(tmp_path):
    async def go():
        async with FakeUpstream() as up:
            ui, _ = await make_ui(tmp_path, up.port)
            r = await ui.client.get("/ui/vnc/vnc.html")
            assert r.status_code in (303, 401, 403)
            if r.status_code == 303:
                assert r.headers["location"].startswith("/ui/login")
            r = await ui.client.get("/ui/vnc/app/ui.js", headers={"accept": "application/json"})
            assert r.status_code != 200
            r = await ui.client.post("/ui/api/vnc/ticket", headers={"Origin": ORIGIN})
            assert r.status_code == 401
            assert up.seen_headers == []  # nothing reached the upstream
            await ui.aclose()
    run(go())


def test_static_fetch_strips_headers_and_sets_scoped_csp(tmp_path):
    async def go():
        async with FakeUpstream() as up:
            ui, _ = await make_ui(tmp_path, up.port)
            await ui.login()
            r = await ui.client.get("/ui/vnc/app/ui.js", headers={"X-Komuta-Identity": "jwt", "Authorization": "Bearer x"})
            assert r.status_code == 200 and r.content == FILES["/app/ui.js"][0]
            assert r.headers["content-type"].startswith("text/javascript")
            for h in ("set-cookie", "keep-alive", "x-upstream-secret", "proxy-authenticate", "transfer-encoding-hint"):
                assert h not in r.headers, h
            assert r.headers.get("connection") is None
            csp = r.headers["content-security-policy"]
            assert "connect-src 'self' ws://panel.test wss://panel.test" in csp
            assert "unsafe-eval" not in csp and "unsafe-inline" not in csp and "frame-ancestors 'self'" in csp
            assert r.headers["x-frame-options"] == "SAMEORIGIN"
            assert r.headers["referrer-policy"] == "no-referrer"
            assert r.headers["cache-control"] == "no-store"
            # no client header reached the upstream (no cookies, no identity)
            sent = up.seen_headers[-1]
            assert "cookie" not in sent and "x-komuta-identity" not in sent and "authorization" not in sent
            r = await ui.client.get("/ui/vnc/vnc.html")
            assert r.status_code == 200 and b"noVNC" in r.content
            r = await ui.client.head("/ui/vnc/app/styles/base.css")
            assert r.status_code == 200 and r.content == b"" and r.headers["content-length"] == "15"
            # the info page (no ticket = no connection) for the bare prefix
            r = await ui.client.get("/ui/vnc/")
            assert r.status_code == 200 and "VNC aç" in r.text and "<script" not in r.text
            # everything else under /ui keeps the strict kit CSP
            r = await ui.client.get("/ui/api/overview")
            assert r.headers["content-security-policy"].startswith("default-src 'self'; script-src 'self'")
            assert "ws:" not in r.headers["content-security-policy"]
            assert r.headers["x-frame-options"] == "DENY"
            r = await ui.client.get("/ui/")
            assert "ws:" not in r.headers["content-security-policy"] and r.headers["x-frame-options"] == "DENY"
            # missing upstream file -> 404, oversized file -> 502
            assert (await ui.client.get("/ui/vnc/app/missing.js")).status_code == 404
            await ui.aclose()
            ui, _ = await make_ui(tmp_path / "small", up.port, max_file_bytes=1024)
            await ui.login()
            assert (await ui.client.get("/ui/vnc/big.js")).status_code == 502
            await ui.aclose()
    run(go())


def test_inline_module_script_is_served_as_a_file(tmp_path):
    """Regression: noVNC's vnc.html has an inline module script; with script-src 'self' the browser blocked it and
    the page stayed on its loading spinner. No inline script may remain; the code comes from a same-origin file."""
    async def go():
        async with FakeUpstream() as up:
            ui, _ = await make_ui(tmp_path, up.port)
            await ui.login()
            page = await ui.client.get("/ui/vnc/vnc.html")
            assert page.status_code == 200
            assert b'src="app/ui.js"' in page.content  # untouched external script
            assert b'src="vnc-inline-0.js"' in page.content and b"UI.start()" not in page.content
            assert b"<script type=\"module\" src=\"vnc-inline-0.js\"></script>" in page.content
            js = await ui.client.get("/ui/vnc/vnc-inline-0.js")
            assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
            assert js.content.strip().endswith(b"UI.start();") and b"<script" not in js.content
            assert "unsafe-inline" not in js.headers["content-security-policy"]
            assert (await ui.client.get("/ui/vnc/vnc-inline-1.js")).status_code == 404  # only one inline script
            assert (await ui.client.get("/ui/vnc/nope-inline-0.js")).status_code == 404  # no such page upstream
            await ui.aclose()
    run(go())


def test_split_inline_scripts_unit():
    from mt5_trader.vnc_proxy import split_inline_scripts

    html = b'<script src="a.js"></script><script>one()</script><SCRIPT type="module">two()</SCRIPT><script> </script>'
    out, scripts = split_inline_scripts(html, "vnc")
    assert scripts == [b"one()", b"two()"]
    assert out == (b'<script src="a.js"></script><script src="vnc-inline-0.js"></script>'
                   b'<script type="module" src="vnc-inline-1.js"></script><script> </script>')


def test_path_traversal_and_foreign_paths_refused(tmp_path):
    async def go():
        async with FakeUpstream() as up:
            ui, _ = await make_ui(tmp_path, up.port)
            await ui.login()
            before = len(up.seen_headers)
            # raw paths straight to the ASGI app (httpx would normalise "..")
            for raw in ("/ui/vnc/../api/overview", "/ui/vnc/app/../../etc/passwd.js", "/ui/vnc/./vnc.html",
                        "/ui/vnc/app/..%2f..%2fx.js"):
                assert await asgi_get(ui, raw) == 404, raw
            for path in ("/ui/vnc/%2e%2e/secret.js",
                         "/ui/vnc/app%2fui.js", "/ui/vnc/app/%252e%252e/x.js", "/ui/vnc/.git/config",
                         "/ui/vnc/app/", "/ui/vnc/app", "/ui/vnc/websockify", "/ui/vnc/app/ui.exe",
                         "/ui/vnc/app\\ui.js", "/ui/vnc//etc/passwd.js"):
                r = await ui.client.get(path)
                assert r.status_code == 404, path
            assert len(up.seen_headers) == before  # none of them reached the upstream
            await ui.aclose()
    run(go())


# ------------------------------------------------------------------ tickets + WebSocket


def test_ticket_requires_csrf_and_has_url(tmp_path):
    async def go():
        async with FakeUpstream() as up:
            ui, _ = await make_ui(tmp_path, up.port)
            await ui.login()
            r = await ui.client.post("/ui/api/vnc/ticket", headers={"Origin": ORIGIN})
            assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
            r = await ui.client.post("/ui/api/vnc/ticket", headers={**ui.csrf(), "Origin": "http://evil.test"})
            assert r.status_code == 403
            t = await ticket(ui)
            assert t["url"].startswith("/ui/vnc/vnc.html?") and "reconnect=0" in t["url"]
            assert "&path=websockify%3Fticket%3D" + t["ticket"] in t["url"] and "ui%2Fvnc" not in t["url"]   # relative to the page
            assert t["expires_in"] == 30
            await ui.aclose()
    run(go())


def test_frames_relayed_both_ways_and_ticket_single_use(tmp_path, caplog):
    async def go():
        async with FakeUpstream() as up:
            ui, proxy = await make_ui(tmp_path, up.port)
            await ui.login()
            t = (await ticket(ui))["ticket"]
            ws = ws_open(ui, t, subprotocols=["binary"])
            with caplog.at_level(logging.INFO, logger="mt5_trader.vnc"):
                acc = await ws.connect()
                assert acc["type"] == "websocket.accept" and acc.get("subprotocol") == "binary"
                await ws.send(b"\x00\x01RFB")
                assert (await ws.recv())["bytes"] == b"\x00\x01RFB"
                await ws.send("text-frame")
                assert (await ws.recv())["text"] == "text-frame"
                assert proxy.active == 1
                await ws.close()
            assert proxy.active == 0
            assert up.ws_paths == ["/websockify"]  # fixed upstream path, the ticket is not forwarded
            logs = caplog.text
            assert "VNC session closed: user=admin" in logs and "duration=" in logs and t not in logs
            # second use of the same ticket is refused
            msg = await ws_open(ui, t).connect()
            assert msg["type"] == "websocket.close" and msg["code"] == 1008
            await ui.aclose()
    run(go())


def test_handshake_refusals(tmp_path):
    async def go():
        async with FakeUpstream() as up:
            ui, _ = await make_ui(tmp_path, up.port)
            await ui.login()
            # missing ticket
            msg = await ws_open(ui, None).connect()
            assert msg["code"] == 1008
            # wrong Origin (the attempt also burns the ticket)
            t = (await ticket(ui))["ticket"]
            assert (await ws_open(ui, t, origin="http://evil.test").connect())["code"] == 1008
            assert (await ws_open(ui, t).connect())["code"] == 1008
            # missing Origin
            t = (await ticket(ui))["ticket"]
            assert (await ws_open(ui, t, origin=None).connect())["code"] == 1008
            # forged / tampered ticket
            t = (await ticket(ui))["ticket"]
            jti, exp, sig = t.split(".")
            assert (await ws_open(ui, f"{jti}.{exp}.{'A' * len(sig)}").connect())["code"] == 1008
            assert up.ws_paths == []  # nothing was relayed
            await ui.aclose()
    run(go())


def test_ticket_expires_and_is_bound_to_user_and_host(monkeypatch):
    book = TicketBook(ttl_s=30)
    t = book.issue("user-a", "panel.test")
    assert book.consume(t, "panel.test", "user-b") is None  # another user
    t = book.issue("user-a", "panel.test")
    assert book.consume(t, "other.test") is None  # another host
    t = book.issue("user-a", "panel.test")
    assert book.consume(t, "panel.test", "user-a") == "user-a"
    assert book.consume(t, "panel.test", "user-a") is None  # single use
    t = book.issue("user-a", "panel.test")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 31)
    assert book.consume(t, "panel.test") is None  # expired
    monkeypatch.setattr(time, "time", real)
    assert book.consume("not-a-ticket", "panel.test") is None and book.consume(None, "panel.test") is None
    assert "user-a" not in repr(book) and "key" not in repr(book).lower()
    # tickets from another process (another key) are worthless
    other = TicketBook()
    assert other.consume(book.issue("user-a", "panel.test"), "panel.test") is None


def test_max_sessions_and_message_size(tmp_path):
    async def go():
        async with FakeUpstream() as up:
            ui, proxy = await make_ui(tmp_path, up.port, max_message_bytes=1000)
            await ui.login()
            a = ws_open(ui, (await ticket(ui))["ticket"])
            b = ws_open(ui, (await ticket(ui))["ticket"])
            assert (await a.connect())["type"] == "websocket.accept"
            assert (await b.connect())["type"] == "websocket.accept"
            c = ws_open(ui, (await ticket(ui))["ticket"])
            msg = await c.connect()
            assert msg["type"] == "websocket.close" and msg["code"] == 1013
            assert proxy.active == 2
            # client -> upstream over the cap closes with 1009
            await a.send(b"y" * 1001)
            msg = await a.recv()
            assert msg["type"] == "websocket.close" and msg["code"] == 1009
            await asyncio.wait_for(a.task, 5)
            assert proxy.active == 1
            await b.close()
            assert proxy.active == 0
            await ui.aclose()
    run(go())


def test_upstream_down_closes_1011_and_frees_slot(tmp_path):
    async def go():
        ui, proxy = await make_ui(tmp_path, free_port())
        await ui.login()
        msg = await ws_open(ui, (await ticket(ui))["ticket"]).connect()
        assert msg["type"] == "websocket.close" and msg["code"] == 1011
        assert proxy.active == 0
        assert (await ui.client.get("/ui/vnc/app/ui.js")).status_code == 502
        await ui.aclose()
    run(go())


def test_ticket_masked_in_logs():
    flt = TicketLogFilter()
    rec = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, '%s - "WebSocket %s" %s',
                            ("127.0.0.1:1", "/ui/vnc/websockify?ticket=abc.123.def", "[accepted]"), None)
    flt.filter(rec)
    assert "abc.123.def" not in rec.getMessage() and "ticket=***" in rec.getMessage()
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "GET", "/ui/vnc/vnc.html?path=websockify%3Fticket%3Dsecret1", "1.1", 200),
                            None)
    flt.filter(rec)
    assert "secret1" not in rec.getMessage() and len(rec.args) == 5


# ------------------------------------------------------------------ /ui/api/connection


def test_connection_shape_and_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("MT5_LOGIN", "98765432")
    monkeypatch.setenv("MT5_PASSWORD", "Sup3r-Secret-Pass")
    monkeypatch.setenv("MT5_SERVER", "Exness-MT5Trial9")

    async def go():
        async with FakeUpstream() as up:
            ui, proxy = await make_ui(tmp_path, up.port)
            await ui.login()
            r = await ui.client.get("/ui/api/connection")
            assert r.status_code == 200
            c = r.json()
            assert c["account"]["connected"] is False and c["account"]["login_masked"] is None
            assert c["vnc"] == {"available": True, "reason": None, "open_path": "/ui/vnc/"}
            await ui.env.sync(2)  # simulated EA: demo account 1234567
            c = (await ui.client.get("/ui/api/connection")).json()
            assert set(c) == {"ok", "mode", "account", "ea", "vnc", "autologin", "steps", "restart_report", "profiles"}
            m = c["mode"]
            assert m["value"] == "demo" and m["boot_value"] == "demo" and m["can_change_in_panel"] is True
            assert m["override"] is False and m["override_expires_at"] is None
            assert isinstance(m["how_to_change"], list) and any("MODE" in x for x in m["how_to_change"])
            assert any("mode.set" in x for x in m["how_to_change"]) and any("/mod" in x for x in m["how_to_change"])
            assert any("LIVE_ACK" in x for x in m["how_to_change"]) and "LIVE I-ACCEPT-THE-RISK" in m["live_requires"]
            a = c["account"]
            assert a["connected"] is True and a["login_masked"] == "…567" and a["kind"] == "demo"
            assert set(a) == {"connected", "login_masked", "server", "kind", "currency", "leverage", "profile"}
            assert c["ea"]["connected"] is True and c["ea"]["last_sync_seconds"] is not None
            assert c["autologin"] == {"configured": True, "login_masked": "…432", "server": "Exness-MT5Trial9",
                                      "source": "env"}
            assert [s["id"] for s in c["steps"]] == ["vnc", "login", "algo", "ea"]
            done = {s["id"]: s["done"] for s in c["steps"]}
            assert done["login"] is True and done["ea"] is True and done["vnc"] is True
            assert all(s["title"] and s["hint"] for s in c["steps"])
            text = json.dumps(c, ensure_ascii=False)
            assert "Sup3r-Secret-Pass" not in text and "98765432" not in text and "1234567" not in text
            await ui.aclose()
    run(go())


def test_connection_reports_unreachable_upstream(tmp_path):
    async def go():
        ui, _ = await make_ui(tmp_path, free_port())
        await ui.login()
        c = (await ui.client.get("/ui/api/connection")).json()
        assert c["vnc"] == {"available": False, "reason": "unreachable", "open_path": "/ui/vnc/"}
        assert c["autologin"]["configured"] is False or c["autologin"]["login_masked"]
        assert c["mode"]["can_change_in_panel"] is True
        await ui.aclose()
    run(go())


def test_connection_requires_auth(tmp_path):
    async def go():
        ui, _ = await make_ui(tmp_path, free_port())
        r = await ui.client.get("/ui/api/connection")
        assert r.status_code == 401
        await ui.aclose()
    run(go())


def test_settings_from_env_default_off(monkeypatch):
    for k in ("VNC_PROXY_ENABLED", "VNC_UPSTREAM_PORT", "VNC_MAX_SESSIONS"):
        monkeypatch.delenv(k, raising=False)
    s = VncSettings.from_env()
    assert s.enabled is False and s.upstream_port == 3000 and s.max_sessions == 2
    assert s.upstream_http == "http://127.0.0.1:3000" and s.upstream_ws == "ws://127.0.0.1:3000/websockify"
    monkeypatch.setenv("VNC_PROXY_ENABLED", "true")
    monkeypatch.setenv("VNC_UPSTREAM_PORT", "3999")
    monkeypatch.setenv("VNC_MAX_SESSIONS", "50")
    s = VncSettings.from_env()
    assert s.enabled and s.upstream_port == 3999 and s.max_sessions == 2  # never above 2
    monkeypatch.setenv("VNC_UPSTREAM_PORT", "70000")
    with pytest.raises(ValueError):
        VncSettings.from_env()


def test_idle_session_is_closed(tmp_path):
    async def go():
        async with FakeUpstream() as up:
            ui, proxy = await make_ui(tmp_path, up.port, idle_timeout_s=0.2)
            await ui.login()
            ws = ws_open(ui, (await ticket(ui))["ticket"])
            assert (await ws.connect())["type"] == "websocket.accept"
            msg = await ws.recv(timeout=3)
            assert msg["type"] == "websocket.close" and msg["code"] == 1000
            await asyncio.wait_for(ws.task, 5)
            assert proxy.active == 0
            await ui.aclose()
    run(go())


def test_many_inline_scripts_are_all_split_out():
    from mt5_trader.vnc_proxy import INLINE_NAME_RE, split_inline_scripts
    html = b"".join(b"<script>var a%d=1</script>" % i for i in range(12))
    page, scripts = split_inline_scripts(html, "vnc")
    assert len(scripts) == 12 and b"<script>" not in page
    assert INLINE_NAME_RE.match("vnc-inline-11.js")
