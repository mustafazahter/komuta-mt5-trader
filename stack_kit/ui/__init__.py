"""Small admin UI for stacks, protected by Komuta sign-in (or a password when self-hosted).

    from stack_kit import create_app
    from stack_kit.ui import mount_ui

    app = create_app(stack)
    mount_ui(app, stack, title="My stack", static_dir="ui", api_router=my_router)

* ``/ui/``            the stack's own static pages (plain HTML/CSS/JS, no build step)
* ``/ui/_kit/``       shared design system: ``komuta-ui.css``, ``komuta-ui.js``, ``icons.svg``, ``example/``
* ``/ui/api/*``       protected JSON API (auth + CSRF on state-changing methods, ``Cache-Control: no-store``)
* ``/ui/login``       password mode only

Auth (``UI_AUTH``): ``komuta`` (default; verifies the ``x-komuta-identity`` ES256 JWT),
``password`` (``UI_PASSWORD``, signed session cookie) or ``off`` (only with ``UI_ALLOW_INSECURE=1``).
Anything misconfigured closes the UI (403) instead of opening it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import mimetypes
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qs, quote, urlsplit

import httpx
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from ..app import FailLimiter
from ..redact import register_secret
from ..registry import Stack, get_stack
from ..settings import env_bool, env_int, env_list, env_str
from . import identity as _identity
from .identity import DEFAULT_KEYS_URL, IdentityError, KeySet, KomutaIdentity, verify_identity
from .stores import SecretStore, Setting, SettingsStore, data_dir, mask, secret_store, settings_store

log = logging.getLogger("stack_kit.ui")

ASSETS_DIR = Path(__file__).resolve().parent.parent / "ui_assets"
SESSION_COOKIE = "skui_session"
CSRF_COOKIE = "skui_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}

__all__ = [
    "mount_ui", "UIConfig", "UIUser", "UIRuntime", "UIAuthError", "safe_next", "KOMUTA_SETUP_STEPS", "current_user", "require_csrf", "settings_router",
    "secrets_router", "SecretStore", "SettingsStore", "Setting", "secret_store", "settings_store", "mask",
    "data_dir", "KomutaIdentity", "IdentityError", "verify_identity", "KeySet", "DEFAULT_KEYS_URL",
]


# --------------------------------------------------------------------------- config / user


@dataclass
class UIConfig:
    """UI settings. :meth:`from_env` reads the ``UI_*`` variables."""

    auth: str = "komuta"  # komuta | password | off
    allow_insecure: bool = False
    identity_keys_url: str = DEFAULT_KEYS_URL
    allowed_hosts: list[str] = field(default_factory=list)
    allowed_emails: list[str] = field(default_factory=list)
    password: str | None = None
    session_secret: str | None = None
    session_ttl: int = 12 * 3600
    cookie_secure: str = "auto"  # auto | true | false
    login_fail_limit: int = 5
    login_fail_window: float = 300.0
    key_cache_ttl: float = 300.0
    leeway: int = 60
    keys_transport: httpx.AsyncBaseTransport | None = None  # tests

    @classmethod
    def from_env(cls) -> "UIConfig":
        return cls(
            auth=(env_str("UI_AUTH", "komuta") or "komuta").lower(),
            allow_insecure=env_bool("UI_ALLOW_INSECURE", False),
            identity_keys_url=env_str("UI_IDENTITY_KEYS_URL", DEFAULT_KEYS_URL) or DEFAULT_KEYS_URL,
            allowed_hosts=env_list("UI_ALLOWED_HOSTS"),
            allowed_emails=env_list("UI_ALLOWED_EMAILS"),
            password=env_str("UI_PASSWORD"),
            session_secret=env_str("UI_SESSION_SECRET"),
            session_ttl=env_int("UI_SESSION_TTL", 12 * 3600),
            cookie_secure=(env_str("UI_COOKIE_SECURE", "auto") or "auto").lower(),
        )


@dataclass(frozen=True)
class UIUser:
    """The signed-in UI user. ``method``: ``komuta`` | ``password`` | ``off``."""

    id: str
    email: str | None
    method: str
    session: str | None = None

    @property
    def label(self) -> str:
        return self.email or self.id

    def public(self) -> dict:
        return {"id": self.id, "email": self.email, "method": self.method}


class UIAuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64d(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _host_only(value: str | None) -> str | None:
    if not value:
        return None
    value = value.split(",")[0].strip().lower()
    if value.startswith("["):  # IPv6 literal
        return value.split("]")[0] + "]"
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


# --------------------------------------------------------------------------- runtime


class UIRuntime:
    """State of one mounted UI (``app.state.ui``)."""

    def __init__(self, stack: Stack, config: UIConfig, title: str, static_dir: Path | None, index: str):
        self.stack = stack
        self.config = config
        self.title = title
        self.static_dir = static_dir
        self.index = index
        self.disabled_reason: str | None = None
        self.keys = KeySet(config.identity_keys_url, ttl=config.key_cache_ttl, transport=config.keys_transport)
        self.login_limiter = FailLimiter(config.login_fail_limit, config.login_fail_window)
        self.revoked: dict[str, float] = {}
        self.started = time.time()
        self._warned_hosts = False
        allowed = {e.strip().lower() for e in config.allowed_emails if e.strip()}
        self.allowed_emails = allowed
        self._check_config()
        register_secret(config.password)
        register_secret(config.session_secret)
        secret = config.session_secret or secrets.token_urlsafe(32)
        fingerprint = hashlib.sha256((config.password or "").encode()).hexdigest()
        # changing UI_PASSWORD (or UI_SESSION_SECRET) invalidates every session
        self._session_key = hmac.new(secret.encode(), f"stack-kit-ui-session:{fingerprint}".encode(),
                                     hashlib.sha256).digest()

    def _check_config(self) -> None:
        cfg = self.config
        if cfg.auth not in ("komuta", "password", "off"):
            self.disabled_reason = "UI_AUTH must be komuta, password or off"
        elif cfg.auth == "komuta" and not _identity.HAVE_CRYPTOGRAPHY:
            self.disabled_reason = "UI_AUTH=komuta needs the 'cryptography' package (pip install 'komuta-stack-kit[ui]')"
        elif cfg.auth == "password" and not cfg.password:
            self.disabled_reason = "UI_AUTH=password needs UI_PASSWORD"
        elif cfg.auth == "password" and len(cfg.password or "") < 8:
            self.disabled_reason = "UI_PASSWORD must be at least 8 characters"
        elif cfg.auth == "off" and not cfg.allow_insecure:
            self.disabled_reason = "UI_AUTH=off is refused unless UI_ALLOW_INSECURE=1"
        if self.disabled_reason:
            log.error("admin UI is CLOSED: %s", self.disabled_reason)
        elif cfg.auth == "off":
            log.warning("!" * 72)
            log.warning("!!  ADMIN UI WITHOUT AUTHENTICATION (UI_AUTH=off, UI_ALLOW_INSECURE=1).")
            log.warning("!!  Anyone who can reach /ui can change settings and secrets.")
            log.warning("!!  Use only on localhost / a trusted network.")
            log.warning("!" * 72)
        elif cfg.auth == "komuta" and not cfg.allowed_hosts:
            log.info("UI_ALLOWED_HOSTS not set: the identity token audience is checked against the request host")

    # -- sessions (password mode)
    def make_session(self) -> tuple[str, str, str]:
        sid = secrets.token_urlsafe(16)
        csrf = secrets.token_urlsafe(24)
        payload = _b64e(json.dumps({"sid": sid, "exp": int(time.time()) + self.config.session_ttl}).encode())
        sig = _b64e(hmac.new(self._session_key, payload.encode(), hashlib.sha256).digest())
        return f"{payload}.{sig}", sid, csrf

    def read_session(self, value: str | None) -> str | None:
        if not value or value.count(".") != 1 or len(value) > 1024:
            return None
        payload, sig = value.split(".")
        expected = _b64e(hmac.new(self._session_key, payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected.encode(), sig.encode()):
            return None
        try:
            data = json.loads(_b64d(payload))
        except (ValueError, RecursionError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("exp"), int) or data["exp"] < time.time():
            return None
        sid = data.get("sid")
        if not isinstance(sid, str) or sid in self.revoked:
            return None
        return sid

    def revoke(self, sid: str) -> None:
        now = time.time()
        self.revoked = {k: v for k, v in self.revoked.items() if v > now}
        self.revoked[sid] = now + self.config.session_ttl

    # -- helpers
    def audiences(self, request: Request) -> set[str]:
        if self.config.allowed_hosts:
            return {h.strip().lower() for h in self.config.allowed_hosts if h.strip()}
        host = _host_only(request.headers.get("x-forwarded-host")) or _host_only(request.headers.get("host"))
        return {host} if host else set()

    def secure_cookie(self, request: Request) -> bool:
        mode = self.config.cookie_secure
        if mode in ("true", "1", "yes"):
            return True
        if mode in ("false", "0", "no"):
            return False
        proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        return request.url.scheme == "https" or proto == "https"

    def origin_ok(self, request: Request) -> bool:
        """``Origin`` (or ``Referer``) must name this host when present."""
        source = request.headers.get("origin") or request.headers.get("referer")
        if not source:
            return True
        if source == "null":
            return False
        host = _host_only(urlsplit(source).netloc)
        allowed = self.audiences(request) | {_host_only(request.headers.get("host")) or ""}
        return bool(host) and host in allowed

    # -- authentication
    async def authenticate(self, request: Request) -> UIUser:
        if self.disabled_reason:
            raise UIAuthError(403, "ui_disabled", "admin UI is disabled: " + self.disabled_reason)
        mode = self.config.auth
        if mode == "off":
            return UIUser(id="local", email=None, method="off")
        if mode == "password":
            sid = self.read_session(request.cookies.get(SESSION_COOKIE))
            if sid is None:
                raise UIAuthError(401, "ui_login_required", "sign in at /ui/login")
            return UIUser(id="admin", email=None, method="password", session=sid)
        try:
            ident = await verify_identity(request.headers.get("x-komuta-identity"), keys=self.keys,
                                          audiences=self.audiences(request), leeway=self.config.leeway)
        except IdentityError as exc:
            log.info("UI access denied: %s", exc.reason)
            raise UIAuthError(403, "ui_unauthorized",
                              "Komuta sign-in required (no valid x-komuta-identity)") from None
        if self.allowed_emails and (ident.email or "").lower() not in self.allowed_emails:
            log.info("UI access denied: email not in UI_ALLOWED_EMAILS")
            raise UIAuthError(403, "ui_forbidden", "this account is not allowed to use the admin UI")
        return UIUser(id=ident.sub, email=ident.email, method="komuta", session=ident.sid)


# --------------------------------------------------------------------------- dependencies


async def current_user(request: Request) -> UIUser:
    """FastAPI dependency: the authenticated UI user (raises 401/403 otherwise)."""
    cached = getattr(request.state, "ui_user", None)
    if cached is not None:
        return cached
    runtime: UIRuntime = request.app.state.ui
    user = await runtime.authenticate(request)
    request.state.ui_user = user
    return user


async def require_csrf(request: Request) -> None:
    """FastAPI dependency: on POST/PUT/PATCH/DELETE require ``X-CSRF-Token`` == ``skui_csrf`` cookie
    (double submit) and a same-host ``Origin``/``Referer`` when the browser sends one."""
    if request.method in SAFE_METHODS:
        return
    runtime: UIRuntime = request.app.state.ui
    cookie = request.cookies.get(CSRF_COOKIE) or ""
    header = request.headers.get(CSRF_HEADER) or ""
    if not cookie or not header or not hmac.compare_digest(cookie.encode(), header.encode()):
        raise UIAuthError(403, "csrf_failed", "missing or invalid CSRF token")
    if not runtime.origin_ok(request):
        raise UIAuthError(403, "csrf_failed", "cross-origin request refused")


# --------------------------------------------------------------------------- ready-made routers


async def _json_body(request: Request) -> dict:
    try:
        body = json.loads(await request.body() or b"{}")
    except (ValueError, RecursionError):
        raise UIAuthError(400, "bad_request", "body must be JSON") from None
    if not isinstance(body, dict):
        raise UIAuthError(400, "bad_request", "body must be a JSON object")
    return body


def settings_router(store: SettingsStore, *, prefix: str = "/settings") -> APIRouter:
    """``GET {prefix}``, ``PUT {prefix}/{name}`` ``{"value": ...}``, ``DELETE {prefix}/{name}`` (back to
    env/default), ``GET {prefix}/audit``. Include via ``mount_ui(api_router=...)``."""
    router = APIRouter(prefix=prefix)

    @router.get("")
    async def list_settings(user: UIUser = Depends(current_user)):
        return {"ok": True, "settings": store.all()}

    @router.get("/audit")
    async def audit(limit: int = 100, user: UIUser = Depends(current_user)):
        return {"ok": True, "audit": store.audit(limit)}

    @router.put("/{name}")
    async def put_setting(name: str, request: Request, user: UIUser = Depends(current_user)):
        body = await _json_body(request)
        if name not in store.schema:
            raise UIAuthError(404, "not_found", "unknown setting")
        try:
            value = store.set(name, body.get("value"), actor=user.label)
        except ValueError as exc:
            raise UIAuthError(422, "invalid_value", str(exc)) from None
        return {"ok": True, "setting": {**store.resolve(name), "value": value}}

    @router.delete("/{name}")
    async def reset_setting(name: str, user: UIUser = Depends(current_user)):
        if name not in store.schema:
            raise UIAuthError(404, "not_found", "unknown setting")
        store.reset(name, actor=user.label)
        return {"ok": True, "setting": store.resolve(name)}

    return router


def secrets_router(store: SecretStore, names: Iterable[str], *, prefix: str = "/secrets") -> APIRouter:
    """Write-only secrets: ``GET {prefix}`` (``name, set, preview, source``), ``PUT {prefix}/{name}``
    ``{"value": "..."}``, ``DELETE {prefix}/{name}``. Values are never returned. Only ``names`` are accepted."""
    allowed = list(names)
    router = APIRouter(prefix=prefix)

    @router.get("")
    async def list_secrets(user: UIUser = Depends(current_user)):
        return {"ok": True, "secrets": store.describe(allowed)}

    @router.put("/{name}")
    async def put_secret(name: str, request: Request, user: UIUser = Depends(current_user)):
        if name not in allowed:
            raise UIAuthError(404, "not_found", "unknown secret")
        body = await _json_body(request)
        try:
            store.set(name, body.get("value"))
        except ValueError as exc:
            raise UIAuthError(422, "invalid_value", str(exc)) from None
        log.info("UI secret %s updated by %s", name, user.label)
        return {"ok": True, "secret": store.describe([name])[0]}

    @router.delete("/{name}")
    async def delete_secret(name: str, user: UIUser = Depends(current_user)):
        if name not in allowed:
            raise UIAuthError(404, "not_found", "unknown secret")
        store.delete(name)
        log.info("UI secret %s deleted by %s", name, user.label)
        return {"ok": True, "secret": store.describe([name])[0]}

    return router


# --------------------------------------------------------------------------- mounting


def _safe_file(root: Path, rel: str) -> Path | None:
    """Resolve ``rel`` under ``root``; refuses traversal, dotfiles and missing files."""
    rel = rel.lstrip("/")
    if any(part.startswith(".") for part in Path(rel).parts):
        return None
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    if candidate.is_dir():
        candidate = candidate / "index.html"
    return candidate if candidate.is_file() else None


def _file_response(path: Path) -> Response:
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.suffix == ".js":
        ctype = "text/javascript"
    if ctype.startswith("text/") or ctype in ("application/json", "image/svg+xml"):
        ctype += "; charset=utf-8"
    return Response(path.read_bytes(), media_type=ctype, headers={"Cache-Control": "no-cache"})


KOMUTA_SETUP_STEPS = [
    "Komuta konsolunda (veya Komuta MCP ile) bu servis için girişi açın. / Turn on sign-in for this service.",
    "Kimliği uygulamaya iletmeyi açın (x-komuta-identity). / Turn on identity forwarding.",
    "Makine yollarını girişsiz açın: /health, /bridge/, /mcp, /hook/ (kendi token'ları sürer). "
    "/ Exempt machine paths from sign-in; they keep their own tokens.",
]


def _message_page(title: str, heading: str, message: str, status: int, steps: list[str] | None = None,
                  hint: str | None = None) -> Response:
    template = (ASSETS_DIR / "message.html").read_text(encoding="utf-8")
    details = ""
    if steps:
        items = "".join(f"<li>{html.escape(step)}</li>" for step in steps)
        details += f'<ol class="steps">{items}</ol>'
    if hint:
        details += f'<p class="hint t-center">{html.escape(hint)}</p>'
    body = (template.replace("{{title}}", html.escape(title)).replace("{{heading}}", html.escape(heading))
            .replace("{{message}}", html.escape(message)).replace("{{details}}", details))
    return Response(body, status_code=status, media_type="text/html; charset=utf-8")


def safe_next(value: str | None) -> str:
    """A post-login redirect target limited to this app's own ``/ui/`` paths (no open redirect)."""
    if not value or not isinstance(value, str) or len(value) > 512:
        return "/ui/"
    if not value.startswith("/ui/") or value.startswith("//") or "\\" in value or any(ord(ch) < 32 for ch in value):
        return "/ui/"
    path = value.split("#", 1)[0].split("?", 1)[0]
    if "/../" in path or path.endswith("/..") or "/./" in path or "%2e" in path.lower():
        return "/ui/"
    if value.startswith("/ui/login") or value.startswith("/ui/logout") or value.startswith("/ui/api/"):
        return "/ui/"
    return value


def mount_ui(
    app: FastAPI,
    stack: Stack | None = None,
    *,
    title: str | None = None,
    static_dir: str | Path | None = None,
    api_router: APIRouter | Iterable[APIRouter] | None = None,
    config: UIConfig | None = None,
    index: str = "index.html",
    no_access_page: Any = None,
    setup_hint: str | None = None,
    root_redirect: bool = True,
) -> UIRuntime:
    """Mount the admin UI on ``app`` (call once, after ``create_app``).

    Args:
        app: the FastAPI app from :func:`stack_kit.create_app`.
        stack: stack shown in ``/ui/api/status`` (default: current stack).
        title: product name shown in the UI (default: stack name).
        static_dir: folder with the stack's own pages, served at ``/ui/``. ``None`` serves the kit's
            example page (``stack_kit/ui_assets/example``).
        api_router: one or more ``APIRouter`` mounted under ``/ui/api`` with authentication and CSRF
            protection added automatically.
        config: :class:`UIConfig` (default :meth:`UIConfig.from_env`).
        index: file served for ``/ui/``.
        no_access_page: replaces the 403 "no access" page. Either an HTML string with the
            placeholders ``{{title}}``, ``{{message}}``, ``{{code}}`` and ``{{hint}}`` (values are
            HTML-escaped), or a callable ``(request, error) -> Response | str`` (sync or async;
            ``error`` has ``status``, ``code``, ``message``).
        setup_hint: one extra line shown on the default no-access page (e.g. how to enable this stack's UI).
        root_redirect: answer ``GET``/``HEAD /`` with a 303 to ``/ui/`` (no auth needed; ``/ui/``
            checks identity itself). A ``/`` route registered before ``mount_ui`` always wins.
    Returns the :class:`UIRuntime` (also ``app.state.ui``). Raises ``RuntimeError`` if the app
    already has a UI (mount once; see "birleşik servis" in docs/UI.md).
    """
    if getattr(app.state, "ui", None) is not None:
        raise RuntimeError("mount_ui was already called for this app; mount once and pass every "
                           "stack's router via api_router")
    stack = stack or get_stack()
    config = config or UIConfig.from_env()
    root = Path(static_dir).resolve() if static_dir else ASSETS_DIR / "example"
    runtime = UIRuntime(stack, config, title or stack.name, root, index)
    app.state.ui = runtime

    async def _no_access(request: Request, exc: UIAuthError) -> Response:
        if callable(no_access_page):
            result = no_access_page(request, exc)
            if hasattr(result, "__await__"):
                result = await result
            if isinstance(result, Response):
                return result
            return Response(str(result), status_code=exc.status, media_type="text/html; charset=utf-8")
        if isinstance(no_access_page, str):
            body = (no_access_page.replace("{{title}}", html.escape(runtime.title))
                    .replace("{{message}}", html.escape(exc.message)).replace("{{code}}", html.escape(exc.code))
                    .replace("{{hint}}", html.escape(setup_hint or "")))
            return Response(body, status_code=exc.status, media_type="text/html; charset=utf-8")
        steps = KOMUTA_SETUP_STEPS if config.auth == "komuta" and exc.code == "ui_unauthorized" else None
        return _message_page(runtime.title, "Erişim yok / No access", exc.message, exc.status, steps, setup_hint)

    async def _ui_error(request: Request, exc: UIAuthError):
        wants_html = request.method == "GET" and not request.url.path.startswith("/ui/api/")
        if wants_html:
            if exc.code == "ui_login_required":
                target = safe_next(request.url.path + (f"?{request.url.query}" if request.url.query else ""))
                location = "/ui/login" if target == "/ui/" else f"/ui/login?next={quote(target, safe='/')}"
                return RedirectResponse(location, status_code=303)
            return await _no_access(request, exc)
        return JSONResponse({"ok": False, "error": {"code": exc.code, "message": exc.message}},
                            status_code=exc.status)

    app.add_exception_handler(UIAuthError, _ui_error)  # type: ignore[arg-type]

    @app.middleware("http")
    async def _ui_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path == "/ui" or path.startswith("/ui/"):
            for key, value in SECURITY_HEADERS.items():
                response.headers.setdefault(key, value)
            if path.startswith("/ui/api/") or path.startswith("/ui/login") or path == "/ui/logout":
                response.headers["Cache-Control"] = "no-store"
                response.headers["Pragma"] = "no-cache"
            if runtime.secure_cookie(request):
                response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    def _set_csrf_cookie(request: Request, response: Response, value: str | None = None) -> None:
        if value is None and request.cookies.get(CSRF_COOKIE):
            return
        response.set_cookie(CSRF_COOKIE, value or secrets.token_urlsafe(24), path="/ui", samesite="strict",
                            secure=runtime.secure_cookie(request), httponly=False, max_age=config.session_ttl)

    # -- built-in API
    api = APIRouter(prefix="/ui/api", dependencies=[Depends(current_user), Depends(require_csrf)])

    @api.get("/me")
    async def me(user: UIUser = Depends(current_user)):
        return {"ok": True, "user": user.public(), "title": runtime.title, "auth": config.auth,
                "stack": {"name": stack.name, "version": stack.version}}

    @api.get("/status")
    async def status(user: UIUser = Depends(current_user)):
        events = stack.event_log.since(max(0, stack.event_log.last_id - 20), 20)
        return {
            "ok": True,
            "stack": {"name": stack.name, "version": stack.version, "uptime": int(time.time() - runtime.started)},
            "tools": [{"name": t.name, "description": t.description, "scope": t.scope, "confirm": t.confirm}
                      for t in stack.tools.values()],
            "hooks": list(stack.hooks),
            "commands": [{"name": c.name, "help": c.help} for c in stack.commands.values()],
            "plugin_errors": list(stack.plugin_errors),
            "events": events[::-1],
            "webhooks": {"targets": len(stack.webhooks.targets), **stack.webhooks.stats},
        }

    routers = [api_router] if isinstance(api_router, APIRouter) else list(api_router or [])
    for router in routers:
        api.include_router(router)
    app.include_router(api)

    # -- login (password mode)
    @app.get("/ui/login", include_in_schema=False)
    async def login_page(request: Request):
        if config.auth != "password" or runtime.disabled_reason:
            return RedirectResponse("/ui/", status_code=303)
        response = _file_response(ASSETS_DIR / "login.html")
        _set_csrf_cookie(request, response)
        return response

    @app.post("/ui/login", include_in_schema=False)
    async def login(request: Request):
        is_json = (request.headers.get("content-type") or "").startswith("application/json")

        def fail(status: int, code: str, message: str, headers: dict | None = None) -> Response:
            if is_json:
                return JSONResponse({"ok": False, "error": {"code": code, "message": message}},
                                    status_code=status, headers=headers)
            return RedirectResponse(f"/ui/login?error={code}", status_code=303)

        if config.auth != "password" or runtime.disabled_reason:
            return fail(403, "ui_disabled", "password sign-in is not enabled")
        if not runtime.origin_ok(request):
            return fail(403, "csrf_failed", "cross-origin request refused")
        key = request.client.host if request.client else "unknown"
        if wait := runtime.login_limiter.retry_after(key):
            return fail(429, "rate_limited", "too many failed attempts; try again later",
                        {"Retry-After": str(wait)})
        raw = await request.body()
        if len(raw) > 4096:
            return fail(413, "payload_too_large", "body too large")
        password, next_url = "", None
        try:
            if is_json:
                data = json.loads(raw or b"{}")
                password = data.get("password", "") if isinstance(data, dict) else ""
                next_url = data.get("next") if isinstance(data, dict) else None
            else:
                form = parse_qs(raw.decode("utf-8", "replace"))
                password = (form.get("password") or [""])[0]
                next_url = (form.get("next") or [None])[0]
        except (ValueError, RecursionError):
            password = ""
        target = safe_next(next_url if isinstance(next_url, str) else None)
        if not isinstance(password, str) or not hmac.compare_digest(
            hashlib.sha256(password.encode()).digest(), hashlib.sha256((config.password or "").encode()).digest()
        ):
            runtime.login_limiter.fail(key)
            log.info("UI login failed")
            return fail(401, "invalid_password", "wrong password")
        token, _sid, csrf = runtime.make_session()
        response: Response = (JSONResponse({"ok": True, "next": target}) if is_json
                              else RedirectResponse(target, status_code=303))
        response.set_cookie(SESSION_COOKIE, token, path="/ui", httponly=True, samesite="strict",
                            secure=runtime.secure_cookie(request), max_age=config.session_ttl)
        _set_csrf_cookie(request, response, csrf)
        log.info("UI login succeeded")
        return response

    @app.post("/ui/logout", include_in_schema=False, dependencies=[Depends(require_csrf)])
    async def logout(request: Request, user: UIUser = Depends(current_user)):
        if user.method == "password" and user.session:
            runtime.revoke(user.session)
        response = JSONResponse({"ok": True})
        response.delete_cookie(SESSION_COOKIE, path="/ui")
        response.delete_cookie(CSRF_COOKIE, path="/ui")
        return response

    # -- static files
    @app.get("/ui", include_in_schema=False)
    async def ui_root():
        return RedirectResponse("/ui/", status_code=307)

    @app.get("/ui/_kit/{path:path}", include_in_schema=False)
    async def kit_asset(path: str):
        # the shared design system is public (it is open source); pages and APIs are not
        file = _safe_file(ASSETS_DIR, path)
        if file is None or file.suffix not in (".css", ".js", ".svg", ".html", ".png", ".ico", ".woff2"):
            return JSONResponse({"ok": False, "error": {"code": "not_found", "message": "not found"}},
                                status_code=404)
        return _file_response(file)

    @app.get("/ui/{path:path}", include_in_schema=False)
    async def ui_page(path: str, request: Request):
        if path.startswith("api/"):
            return JSONResponse({"ok": False, "error": {"code": "not_found", "message": "not found"}},
                                status_code=404)
        await current_user(request)
        file = _safe_file(root, path or index)
        if file is None:
            return _message_page(runtime.title, "Bulunamadı / Not found",
                                 "Bu sayfa yok. / This page does not exist.", 404)
        response = _file_response(file)
        if file.suffix == ".html":
            _set_csrf_cookie(request, response)
        return response

    if root_redirect:
        # appended last: any "/" route the app already has keeps precedence
        async def _root_to_ui():
            return RedirectResponse("/ui/", status_code=303)

        app.add_api_route("/", _root_to_ui, methods=["GET", "HEAD"], include_in_schema=False)

    log.info("admin UI mounted at /ui (auth=%s)", config.auth)
    return runtime
