"""Remote screen (noVNC) behind the admin panel: ``/ui/vnc/`` reverse proxy.

Why: the panel manifest publishes ONE port (the bridge port with ``/ui``). noVNC (websockify on ``:3000`` inside
the container, x11vnc on ``127.0.0.1:5900``) is then unreachable, yet logging in to the trade account happens inside
MT5 and needs the remote screen. This module serves the noVNC page and relays its WebSocket under ``/ui/vnc/``.

Security model (nothing is weaker than ``/ui`` itself):

* off by default (``VNC_PROXY_ENABLED=false``): every ``/ui/vnc`` path answers 404, the ticket endpoint too;
* the upstream is FIXED: ``http://127.0.0.1:<VNC_UPSTREAM_PORT>`` (default 3000). Nothing from the request selects
  the host or the port, so the proxy cannot be pointed anywhere else (no SSRF);
* static files (GET/HEAD): the same panel authentication as every ``/ui`` page (``current_user``), an allow-list of
  safe paths and file types inside the noVNC tree (no ``..``, no encoded separators, no directory listing), request
  headers are NOT forwarded (no cookies, no identity header), only a few response headers come back;
* WebSocket (``/ui/vnc/websockify``): browsers cannot attach the Komuta identity header to a WebSocket and
  starlette's ``Request`` does not wrap a websocket scope, so the handshake must carry a short-lived ticket
  (``POST /ui/api/vnc/ticket``, authenticated + CSRF): HMAC-signed with a per-process random key, valid 30 s,
  single use, bound to the user and to the host the panel was opened on; the handshake also needs an ``Origin``
  whose host is that same host. Otherwise the socket is closed with 1008 before it is accepted;
* relay: backpressure (one frame in flight per direction), a max message size, an idle timeout, at most
  ``VNC_MAX_SESSIONS`` (2) concurrent sessions, both sides closed together;
* the VNC password (x11vnc ``-rfbauth``) is still asked by noVNC: the proxy never sees or stores it;
* pages under ``/ui/vnc/`` get their own CSP (noVNC needs ``ws:``/``wss:`` to this host); every other ``/ui``
  page keeps the strict kit CSP;
* logs: session open/close with user id and duration only, never the ticket or header values.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from fastapi import WebSocket
from fastapi.responses import Response
from starlette.requests import Request

from stack_kit import env_bool, env_int
from stack_ui import current_user

log = logging.getLogger("mt5_trader.vnc")

UPSTREAM_HOST = "127.0.0.1"  # never configurable
PREFIX = "/ui/vnc"
WS_PATH = PREFIX + "/websockify"
TICKET_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}\.[0-9]{9,12}\.[A-Za-z0-9_-]{20,64}$")
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")
STATIC_SUFFIXES = {".html", ".js", ".mjs", ".css", ".svg", ".png", ".ico", ".json", ".oga", ".ogg", ".mp3",
                   ".woff", ".woff2", ".ttf", ".map"}
PASS_RESPONSE_HEADERS = {"content-type", "last-modified"}  # everything else (hop-by-hop, cookies...) dropped
IDLE_CHECK_S = 15.0
# noVNC's vnc.html carries an inline <script type="module">; the scoped CSP (script-src 'self') blocks it, so the
# page would stay on its loading spinner forever. The proxy moves each inline script into its own same-origin file.
INLINE_SCRIPT_RE = re.compile(rb"<script(?P<attrs>(?:\s[^>]*)?)>(?P<body>.*?)</script\s*>", re.S | re.I)
INLINE_NAME_RE = re.compile(r"^(?P<stem>[A-Za-z0-9_-]{1,40})-inline-(?P<i>[0-9]{1,2})\.js$")


def split_inline_scripts(html: bytes, stem: str) -> tuple[bytes, list[bytes]]:
    """``(html with every non-empty inline script replaced by <stem>-inline-N.js, the scripts)``."""
    scripts: list[bytes] = []

    def repl(m: "re.Match[bytes]") -> bytes:
        attrs, body = m.group("attrs"), m.group("body")
        if re.search(rb"\ssrc\s*=", attrs, re.I) or not body.strip() or len(scripts) >= 99:
            return m.group(0)
        scripts.append(body)
        return b"<script%s src=\"%s-inline-%d.js\"></script>" % (attrs, stem.encode(), len(scripts) - 1)

    return INLINE_SCRIPT_RE.sub(repl, html), scripts


def _host_only(value: str | None) -> str | None:
    """``Host``/netloc → lower-case host without port (same rule as the kit)."""
    if not value:
        return None
    value = value.split(",")[0].strip().lower()
    if not value or any(c in value for c in " /\\@?#"):
        return None
    if value.startswith("["):
        return value.split("]")[0] + "]"
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def _safe_netloc(value: str | None) -> str | None:
    """A ``Host`` header usable inside a CSP source (host[:port], conservative characters only)."""
    if value and re.fullmatch(r"[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?", value.strip()):
        return value.strip().lower()
    return None


# --------------------------------------------------------------------------- settings


@dataclass
class VncSettings:
    enabled: bool = False
    upstream_port: int = 3000
    max_sessions: int = 2
    idle_timeout_s: float = 900.0
    max_message_bytes: int = 4 * 1024 * 1024
    max_file_bytes: int = 8 * 1024 * 1024
    ticket_ttl_s: float = 30.0
    http_timeout_s: float = 10.0

    @classmethod
    def from_env(cls) -> "VncSettings":
        port = env_int("VNC_UPSTREAM_PORT", 3000)
        if not 1 <= port <= 65535:
            raise ValueError("VNC_UPSTREAM_PORT must be 1-65535")
        return cls(enabled=env_bool("VNC_PROXY_ENABLED", False), upstream_port=port,
                   max_sessions=max(1, min(env_int("VNC_MAX_SESSIONS", 2), 2)),
                   idle_timeout_s=float(max(30, env_int("VNC_IDLE_TIMEOUT_S", 900))))

    @property
    def upstream_http(self) -> str:
        return f"http://{UPSTREAM_HOST}:{self.upstream_port}"

    @property
    def upstream_ws(self) -> str:
        return f"ws://{UPSTREAM_HOST}:{self.upstream_port}/websockify"


# --------------------------------------------------------------------------- tickets


@dataclass
class _Issued:
    user_id: str
    host: str
    expires: float


@dataclass
class TicketBook:
    """Short-lived, single-use, HMAC-signed WebSocket tickets. The key is random per process (never logged,
    never persisted): a restart simply invalidates outstanding tickets, which live 30 s anyway."""

    ttl_s: float = 30.0
    max_outstanding: int = 64
    _key: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    _issued: dict[str, _Issued] = field(default_factory=dict, repr=False)

    def __repr__(self) -> str:  # never print the key or the outstanding tickets
        return f"TicketBook(outstanding={len(self._issued)})"

    def _sig(self, jti: str, exp: int, user_id: str, host: str) -> str:
        msg = "\x1f".join((jti, str(exp), user_id, host)).encode()
        return base64.urlsafe_b64encode(hmac.new(self._key, msg, hashlib.sha256).digest()).decode().rstrip("=")

    def _prune(self, now: float) -> None:
        for jti in [j for j, t in self._issued.items() if t.expires <= now]:
            self._issued.pop(jti, None)
        while len(self._issued) >= self.max_outstanding:  # oldest first
            self._issued.pop(next(iter(self._issued)))

    def issue(self, user_id: str, host: str) -> str:
        now = time.time()
        self._prune(now)
        jti = secrets.token_urlsafe(18)
        exp = int(now + self.ttl_s)
        self._issued[jti] = _Issued(user_id=user_id, host=host, expires=now + self.ttl_s)
        return f"{jti}.{exp}.{self._sig(jti, exp, user_id, host)}"

    def consume(self, ticket: Any, host: str | None, expected_user: str | None = None) -> str | None:
        """The ticket's user id when valid for ``host`` (and ``expected_user`` when given); ``None`` otherwise.
        Any presentation of a known ticket consumes it, valid or not (single use, no retry with tweaks)."""
        if not isinstance(ticket, str) or not TICKET_RE.match(ticket):
            return None
        jti, exp_s, sig = ticket.split(".")
        issued = self._issued.pop(jti, None)
        if issued is None or not host:
            return None
        now = time.time()
        if issued.expires <= now or int(exp_s) <= now - 1:
            return None
        if not hmac.compare_digest(sig, self._sig(jti, int(exp_s), issued.user_id, issued.host)):
            return None
        if not hmac.compare_digest(issued.host, host):
            return None
        if expected_user is not None and not hmac.compare_digest(issued.user_id, expected_user):
            return None
        return issued.user_id


# --------------------------------------------------------------------------- proxy


def scoped_csp(host_header: str | None) -> str:
    """CSP for ``/ui/vnc/`` only: like the kit's strict one plus a WebSocket to this very host (noVNC), images
    from ``data:``/``blob:`` (cursor) and same-origin framing. No ``unsafe-eval``, no inline script/style."""
    netloc = _safe_netloc(host_header)
    ws = f" ws://{netloc} wss://{netloc}" if netloc else ""
    return ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; "
            f"media-src 'self' data:; connect-src 'self'{ws}; worker-src 'self'; object-src 'none'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'self'")


INFO_PAGE = """<!doctype html>
<html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Uzak ekran / Remote screen</title><link rel="stylesheet" href="/ui/_kit/komuta-ui.css"></head>
<body><main class="container">
<h1>Uzak ekran / Remote screen</h1>
<p>Uzak ekranı panelin üst kısmındaki <strong>VNC aç</strong> düğmesiyle açın: düğme 30 saniyelik, tek kullanımlık
bir bağlantı anahtarı alır. Bu adres tek başına bağlanamaz.</p>
<p>Open the remote screen with the <strong>VNC aç</strong> button in the panel header: it fetches a 30-second,
single-use connection ticket. This address cannot connect on its own.</p>
<p><strong>MT5'te hesaba girmek için File → Login to Trade Account menüsünü kullanın. “Open an Account” yeni hesap
açar, var olan hesaba girmez.</strong></p>
<p><strong>To log in to MT5 use File → Login to Trade Account. “Open an Account” creates a new account; it does not
log you in to an existing one.</strong></p>
<p>Üstte açılan boş görünen XAUUSD grafiği EA'nın grafiğidir, kapatmayın. / The blank-looking XAUUSD chart on top is the
EA's chart, do not close it.</p>
<p><a href="/ui/">Panele dön / Back to the panel</a></p>
</main></body></html>
"""


class VncProxy:
    def __init__(self, settings: VncSettings | None = None):
        self.settings = settings or VncSettings.from_env()
        self.tickets = TicketBook(ttl_s=self.settings.ticket_ttl_s)
        self.active = 0
        self.sessions_opened = 0
        self._probe: tuple[float, bool] = (0.0, False)

    # -- status (for /ui/api/connection)
    async def probe(self) -> bool:
        """Quick TCP probe of the fixed upstream, cached ~5 s."""
        now = time.monotonic()
        if now - self._probe[0] < 5.0:
            return self._probe[1]
        ok = False
        try:
            _r, w = await asyncio.wait_for(asyncio.open_connection(UPSTREAM_HOST, self.settings.upstream_port), 0.5)
            w.close()
            try:
                await w.wait_closed()
            except Exception:
                pass
            ok = True
        except (OSError, asyncio.TimeoutError):
            ok = False
        self._probe = (time.monotonic(), ok)
        return ok

    async def status(self) -> dict:
        if not self.settings.enabled:
            return {"available": False, "reason": "disabled", "open_path": PREFIX + "/"}
        ok = await self.probe()
        return {"available": ok, "reason": None if ok else "unreachable", "open_path": PREFIX + "/"}

    # -- tickets
    def ticket_host(self, request: Request) -> str | None:
        """Host the panel is used from: the ``Origin`` host (browsers send it on POST) else ``Host``."""
        origin = request.headers.get("origin")
        if origin and origin != "null":
            return _host_only(urlsplit(origin).netloc)
        return _host_only(request.headers.get("host"))

    def issue(self, user_id: str, host: str) -> dict:
        ticket = self.tickets.issue(user_id, host)
        # noVNC (the image's version) resolves ``path`` RELATIVE to the page (/ui/vnc/vnc.html): "websockify" ->
        # /ui/vnc/websockify. A root-relative "ui/vnc/websockify" ended up at /ui/vnc/ui/vnc/websockify (403).
        path = quote(f"{WS_PATH.rsplit('/', 1)[-1]}?ticket={ticket}", safe="")
        url = f"{PREFIX}/vnc.html?autoconnect=1&resize=scale&reconnect=0&path={path}"
        return {"ticket": ticket, "url": url, "expires_in": int(self.settings.ticket_ttl_s)}

    # -- HTTP (static noVNC files)
    @staticmethod
    def clean_path(path: str, raw_path: bytes) -> str | None:
        raw = raw_path.decode("latin-1").lower()
        if any(bad in raw for bad in ("%2e", "%2f", "%5c", "%00", "%25")):
            return None
        if len(path) > 300 or "\\" in path or "\x00" in path or "//" in path:
            return None
        if path in ("", "index.html"):
            return ""
        parts = path.split("/")
        if any(p in ("", ".", "..") or not SEGMENT_RE.match(p) for p in parts):
            return None
        if parts[-1] == "websockify":
            return None
        suffix = "." + parts[-1].rsplit(".", 1)[-1].lower() if "." in parts[-1] else ""
        if suffix not in STATIC_SUFFIXES:
            return None
        return path

    def _headers(self, request: Request) -> dict[str, str]:
        return {"Content-Security-Policy": scoped_csp(request.headers.get("host")), "X-Frame-Options": "SAMEORIGIN",
                "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "Pragma": "no-cache",
                "X-Content-Type-Options": "nosniff"}

    def _not_found(self) -> Response:
        return Response('{"ok":false,"error":{"code":"not_found","message":"not found"}}', status_code=404,
                        media_type="application/json", headers={"Cache-Control": "no-store"})

    async def http(self, request: Request, path: str = "") -> Response:
        if not self.settings.enabled:
            return self._not_found()
        await current_user(request)  # same panel authentication as /ui (401/403/redirect via the kit handler)
        clean = self.clean_path(path, request.scope.get("raw_path") or request.url.path.encode())
        if clean is None:
            return self._not_found()
        headers = self._headers(request)
        fetch_path, inline_idx = clean, None
        named = INLINE_NAME_RE.match(clean)
        if named:  # a script this proxy cut out of "<stem>.html" (see split_inline_scripts)
            fetch_path, inline_idx = named.group("stem") + ".html", int(named.group("i"))
        if clean == "":
            body = b"" if request.method == "HEAD" else INFO_PAGE.encode()
            return Response(body, media_type="text/html; charset=utf-8", headers=headers)
        cap = self.settings.max_file_bytes
        try:
            async with httpx.AsyncClient(base_url=self.settings.upstream_http, timeout=self.settings.http_timeout_s,
                                         follow_redirects=False, trust_env=False) as client:
                # GET even for HEAD (websockify's file server is the upstream); no client header is forwarded
                async with client.stream("GET", "/" + fetch_path, headers={"Accept-Encoding": "identity",
                                                                      "Accept": "*/*"}) as up:
                    if up.status_code != 200:
                        return self._not_found() if up.status_code in (403, 404) else Response(
                            "upstream error", status_code=502, headers=headers, media_type="text/plain")
                    chunks, size = [], 0
                    async for chunk in up.aiter_raw():
                        size += len(chunk)
                        if size > cap:
                            log.warning("VNC proxy: upstream file over %d bytes refused", cap)
                            return Response("too large", status_code=502, headers=headers, media_type="text/plain")
                        chunks.append(chunk)
                    passed = {k: v for k, v in up.headers.items() if k.lower() in PASS_RESPONSE_HEADERS}
        except httpx.HTTPError:
            return Response("Uzak ekran ulaşılamıyor / remote screen unreachable", status_code=502,
                            headers=headers, media_type="text/plain; charset=utf-8")
        raw = b"".join(chunks)
        if inline_idx is not None:
            _page, scripts = split_inline_scripts(raw, fetch_path[:-5])
            if inline_idx >= len(scripts):
                return self._not_found()
            raw = scripts[inline_idx]
            passed = {"content-type": "text/javascript; charset=utf-8"}
        elif clean.lower().endswith(".html"):
            raw = split_inline_scripts(raw, clean.rsplit("/", 1)[-1][:-5])[0]
        size = len(raw)
        passed.update(headers)
        body = b"" if request.method == "HEAD" else raw
        response = Response(body, headers=passed)
        if request.method == "HEAD":
            response.headers["content-length"] = str(size)
        return response

    # -- WebSocket relay
    async def _ws_user(self, websocket: WebSocket) -> str | None:
        """When the handshake also carries panel credentials (session cookie / identity header), the ticket must
        belong to that user. A handshake without credentials relies on the ticket alone."""
        runtime = getattr(websocket.app.state, "ui", None)
        if runtime is None:
            return None
        try:
            scope = {**websocket.scope, "type": "http", "method": "GET"}
            user = await runtime.authenticate(Request(scope))
        except Exception:
            return None
        return None if user.method in ("off", "unprotected") else user.id

    def _allowed_hosts(self, websocket: WebSocket) -> set[str]:
        hosts = {h for h in (_host_only(websocket.headers.get("host")),) if h}
        runtime = getattr(websocket.app.state, "ui", None)
        if runtime is not None:
            try:
                hosts |= {h for h in runtime.audiences(Request({**websocket.scope, "type": "http", "method": "GET"}))
                          if h}
            except Exception:
                pass
        return hosts

    async def websocket(self, websocket: WebSocket) -> None:
        if not self.settings.enabled:
            await websocket.close(code=1008)
            return
        origin = websocket.headers.get("origin") or ""
        origin_host = _host_only(urlsplit(origin).netloc) if origin and origin != "null" else None
        origin_ok = bool(origin_host) and origin_host in self._allowed_hosts(websocket)
        # the ticket is consumed even when the Origin is wrong: a refused attempt cannot be retried
        user_id = self.tickets.consume(websocket.query_params.get("ticket"), origin_host if origin_ok else None,
                                       await self._ws_user(websocket))
        if not origin_ok:
            log.info("VNC handshake refused: missing or foreign Origin")
            await websocket.close(code=1008)
            return
        if user_id is None:
            log.info("VNC handshake refused: missing, used, expired or foreign ticket")
            await websocket.close(code=1008)
            return
        if self.active >= self.settings.max_sessions:
            log.warning("VNC handshake refused: %d sessions already open", self.active)
            await websocket.close(code=1013)
            return
        self.active += 1  # no await between the check and the increment
        started = time.monotonic()
        reason = "closed"
        try:
            reason = await self._relay(websocket)
        finally:
            self.active -= 1
            log.info("VNC session closed: user=%s duration=%.0fs reason=%s", user_id, time.monotonic() - started,
                     reason)

    async def _relay(self, websocket: WebSocket) -> str:
        import websockets
        from websockets.asyncio.client import connect

        cfg = self.settings
        offered = list(websocket.scope.get("subprotocols") or [])
        try:
            upstream = await connect(cfg.upstream_ws, subprotocols=offered or None, max_size=cfg.max_message_bytes,
                                     max_queue=16, open_timeout=5, compression=None, proxy=None)
        except Exception as exc:
            log.warning("VNC upstream unreachable (%s)", type(exc).__name__)
            await websocket.close(code=1011)
            return "upstream_unreachable"
        selected = upstream.subprotocol if upstream.subprotocol in offered else None
        await websocket.accept(subprotocol=selected)
        log.info("VNC session opened (%d active)", self.active)
        self.sessions_opened += 1
        last = [time.monotonic()]

        async def client_to_upstream() -> str:
            while True:
                msg = await websocket.receive()
                if msg["type"] == "websocket.disconnect":
                    return "client_closed"
                data = msg.get("bytes")
                if data is None:
                    data = msg.get("text")
                if data is None:
                    continue
                size = len(data) if isinstance(data, (bytes, bytearray)) else len(data.encode())
                if size > cfg.max_message_bytes:
                    return "too_big"
                last[0] = time.monotonic()
                await upstream.send(data)  # waits for the upstream to drain: backpressure

        async def upstream_to_client() -> str:
            try:
                async for data in upstream:
                    last[0] = time.monotonic()
                    if isinstance(data, bytes):
                        await websocket.send_bytes(data)
                    else:
                        await websocket.send_text(data)
            except websockets.exceptions.ConnectionClosed as exc:
                return "too_big" if exc.sent is not None and exc.sent.code == 1009 else "upstream_closed"
            sent = getattr(upstream.protocol, "close_sent", None)
            return "too_big" if sent is not None and sent.code == 1009 else "upstream_closed"

        async def idle() -> str:
            while True:
                await asyncio.sleep(min(IDLE_CHECK_S, cfg.idle_timeout_s))
                if time.monotonic() - last[0] >= cfg.idle_timeout_s:
                    return "idle"

        tasks = [asyncio.ensure_future(c()) for c in (client_to_upstream, upstream_to_client, idle)]
        reason = "closed"
        try:
            done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            first = next(iter(done))
            reason = first.result() if not first.cancelled() and first.exception() is None else "error"
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await upstream.close()
            except Exception:
                pass
            if reason != "client_closed":
                code = {"too_big": 1009, "idle": 1000, "upstream_closed": 1000}.get(reason, 1011)
                try:
                    await websocket.close(code=code)
                except Exception:
                    pass
        return reason


def mount_vnc(app, proxy: VncProxy) -> None:
    """Register ``/ui/vnc/*`` BEFORE ``mount_ui`` (its ``/ui/{path}`` catch-all must not win)."""

    async def vnc_root(request: Request):
        return await proxy.http(request, "")

    async def vnc_file(path: str, request: Request):
        return await proxy.http(request, path)

    async def vnc_ws(websocket: WebSocket):
        await proxy.websocket(websocket)

    app.add_api_websocket_route(WS_PATH, vnc_ws)
    app.add_api_route(PREFIX, vnc_root, methods=["GET", "HEAD"], include_in_schema=False)
    app.add_api_route(PREFIX + "/", vnc_root, methods=["GET", "HEAD"], include_in_schema=False)
    app.add_api_route(PREFIX + "/{path:path}", vnc_file, methods=["GET", "HEAD"], include_in_schema=False)
    app.state.vnc_proxy = proxy


class TicketLogFilter(logging.Filter):
    """Masks ``ticket=...`` in log lines (uvicorn logs the WebSocket path with its query string)."""

    _re = re.compile(r"(ticket(?:=|%3D))[A-Za-z0-9._%-]+", re.I)

    def _mask(self, value: Any) -> Any:
        return self._re.sub(r"\1***", value) if isinstance(value, str) and "ticket" in value.lower() else value

    def filter(self, record: logging.LogRecord) -> bool:
        # args are masked one by one: uvicorn's access formatter unpacks the args tuple itself
        record.msg = self._mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._mask(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: self._mask(v) for k, v in record.args.items()}
        return True


def install_log_filter() -> None:
    flt = TicketLogFilter()
    for name in ("uvicorn.error", "uvicorn.access", "uvicorn", "mt5_trader.vnc"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, TicketLogFilter) for f in lg.filters):
            lg.addFilter(flt)


__all__ = ["VncProxy", "VncSettings", "TicketBook", "TicketLogFilter", "mount_vnc", "scoped_csp",
           "install_log_filter"]
