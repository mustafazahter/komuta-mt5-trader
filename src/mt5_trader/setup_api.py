"""First-run setup wizard API (``/ui/api/wizard*``), mounted by :func:`mt5_trader.ui_api.mount_admin_ui`.

Ported from ai-bot's panel (``ai_bot/panel.py`` + ``runtime_config.py``) with its review fixes: values from the
environment show as filled but are never copied into the panel store, secrets are write-only (only ``…last4`` /
masked previews ever leave the server), the getMe test never echoes the token and never puts it into an error or a
log line, and nothing that guards money can be written (:data:`mt5_trader.runtime_config.NEVER_EDITABLE`).

The router sits under ``mount_ui``'s ``/ui/api`` prefix, so every route needs a signed-in user and every write the
CSRF double-submit token (added by the kit, not here).

Contract (keys are stable; user-visible strings come as ``{key, text}`` with a Turkish default ``text``):

* ``GET    /ui/api/wizard``                 state, auth summary, fields, bot status, notes
* ``PUT    /ui/api/wizard/{name}``          ``{"value": ...}`` -> save a panel value (404 for anything not in the schema)
* ``DELETE /ui/api/wizard/{name}``          drop the panel value (falls back to env, then default)
* ``POST   /ui/api/wizard/test-bot``        ``{"token"?: "..."}`` -> getMe -> ``{ok, username}``
* ``POST   /ui/api/wizard/complete``        mark the wizard done (persisted in ``DATA_DIR/ui-setup.json``)
* ``POST   /ui/api/wizard/reopen``          open it again
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from stack_kit import env_str, redact, register_secret
from stack_ui import UIUser, current_user

from . import runtime_config as rc
from .actions_api import ActionEngine
from .config import parse_aliases

log = logging.getLogger("mt5_trader.setup")


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": {"code": code, "message": redact(message)[:300]}}, status_code=status)


async def _body(request: Request) -> dict | JSONResponse:
    raw = await request.body()
    if len(raw) > 16 * 1024:
        return _error(413, "payload_too_large", "body too large")
    try:
        data = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        return _error(400, "bad_request", "body must be JSON")
    if not isinstance(data, dict):
        return _error(400, "bad_request", "body must be a JSON object")
    return data


def _refuse_unprotected(user: UIUser) -> JSONResponse | None:
    """Every wizard write needs an identified user (Komuta identity or panel password), like ``mode.set``:
    with ``UI_AUTH=off`` or protection switched off anyone who reaches /ui could otherwise plant their own bot,
    chat ids or MT5 account."""
    if ActionEngine.protected(user):
        return None
    return _error(403, "unprotected", "Panel korumasız (kimliksiz kullanıcı): kurulum değerleri değiştirilemez / "
                                      "panel is unprotected: setup values cannot be changed")


def build_setup_router(stack, trader, *, config: rc.RuntimeConfig, prefs, http_transport=None,
                       telegram_api_base: str = "https://api.telegram.org") -> APIRouter:
    s = trader.settings
    api_base = telegram_api_base.rstrip("/")
    router = APIRouter()

    def control() -> rc.TelegramControl | None:
        return getattr(stack, "telegram_control", None)

    def telegram_live() -> tuple[bool, str | None]:
        c = control()
        if c is None:
            return False, "restart.telegram_not_owned"
        return c.live_status()

    # ------------------------------------------------------------------ views (no secret ever)
    def field_view(f: rc.Field, can_edit: bool = True) -> dict:
        out: dict[str, Any] = {"name": f.name, "can_edit": can_edit, "kind": f.kind, "group": f.group, "label_key": f.label_key,
                               "label": rc.TEXT.get(f.label_key, f.name), "help_key": f.help_key,
                               "help": rc.TEXT.get(f.help_key, ""), "env_set": bool(env_str(f.name))}
        if f.store == "pref":
            info = prefs.resolve(f.name)
            value = info["value"]
            out.update(source=info["source"], filled=value not in (None, ""), preview=None, value=value)
        else:
            info = config.resolve(f.name)
            value = info["value"]
            out.update(source=info["source"], filled=value not in (None, ""))
            if f.name == "ALLOWED_CHAT_IDS":
                ids = config.chat_ids() if value else []
                out.update(preview=rc.mask_chat_ids(ids) or None, count=len(ids))
            elif f.name in ("MT5_LOGIN", "MT5_DEMO_LOGIN", "MT5_LIVE_LOGIN"):
                out["preview"] = rc.mask_login(value)
            elif f.name in ("MT5_PASSWORD", "MT5_DEMO_PASSWORD", "MT5_LIVE_PASSWORD"):
                out["preview"] = "…" if value else None  # a password never shows any of its characters
            elif f.kind == "secret":
                out["preview"] = ("…" + value[-4:]) if value and len(value) >= 12 else ("…" if value else None)
            else:
                out.update(preview=None, value=value)
        if f.choices:
            out["choices"] = list(f.choices)
        if f.restart:
            out.update(restart_required=True, restart_reason=rc.text(f.restart))
        elif f.live == "telegram":
            ok, reason = telegram_live()
            out.update(restart_required=not ok, restart_reason=rc.text(reason) if reason else None)
        else:
            out.update(restart_required=False, restart_reason=None)
        out["overridden"] = out["source"] == "ui"
        return out

    def auth_view(request: Request, user: UIUser) -> dict:
        ui = getattr(request.app.state, "ui", None)
        if ui is None:
            return {"mode": None, "protection": True, "password_set": False, "setup_required": False,
                    "password_source": None, "signed_in_with": user.method, "protection_can_be_off": False}
        return {"mode": ui.config.auth, "protection": ui.protection_enabled,
                "password_set": ui.password_source != "none", "password_source": ui.password_source,
                "setup_required": ui.setup_required, "signed_in_with": user.method,
                "protection_can_be_off": not ui.config.force_protection}

    def bot_view() -> dict:
        token = config.telegram_token()
        bot = getattr(stack, "telegram_bot", None)
        st = config.setup.read().get("telegram") or {}
        ok, _ = telegram_live()
        return {"configured": bool(token), "running": bool(bot is not None and getattr(bot, "running", False)),
                "username": st.get("username") if token and st.get("fp") == rc.fingerprint(token) else None,
                "allowed_chats": len(config.chat_ids()), "live_apply": ok}

    def wizard_state(request: Request, user: UIUser) -> dict:
        st = config.setup.read()
        can_edit = ActionEngine.protected(user)
        fields = [field_view(f, can_edit) for f in rc.FIELDS]
        by = {f["name"]: f for f in fields}
        done = bool(st.get("completed_at"))
        if done:
            hint = "done"
        elif not st.get("language_at") and by["UI_LANGUAGE"]["source"] == "default":
            hint = "language"
        elif not by["TELEGRAM_BOT_TOKEN"]["filled"]:
            hint = "telegram"
        elif not by["ALLOWED_CHAT_IDS"]["filled"]:
            hint = "chat_ids"
        else:
            hint = "summary"
        notes = [rc.text("note.bot_optional"), rc.text("note.never_editable"), rc.text("note.password_optional")]
        if not can_edit:
            notes.insert(0, rc.text("note.unprotected_read_only"))
        if by["TELEGRAM_BOT_TOKEN"]["filled"] and not by["ALLOWED_CHAT_IDS"]["filled"]:
            notes.append(rc.text("note.allowlist_empty"))
        mt5 = [by[n]["filled"] for n in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER")]
        auto_on = config.auto_login()
        if auto_on and any(mt5) and not all(mt5):
            notes.append(rc.text("note.mt5_autologin_incomplete"))
        notes.append(rc.text("note.mt5_profiles"))
        for prof in rc.PROFILES:
            got = [by[f"MT5_{prof.upper()}_{k}"]["filled"] for k in (("LOGIN", "PASSWORD", "SERVER") if auto_on else ("LOGIN", "SERVER"))]
            if any(got) and not all(got):
                notes.append(rc.text("note.mt5_profile_incomplete"))
                break
        return {"ok": True, "done": done, "completed_at": st.get("completed_at"), "step_hint": hint,
                "language": config.language(), "can_edit": can_edit, "auth": auth_view(request, user), "fields": fields,
                "bot": bot_view(), "notes": notes, "never_editable": sorted(rc.NEVER_EDITABLE)}

    # ------------------------------------------------------------------ apply
    def apply_pref(name: str) -> None:
        value = prefs.get(name)
        if name == "DEFAULT_SYMBOL":
            s.default_symbol = str(value)
        elif name == "DEFAULT_LOT":
            lot = float(value)
            if 0 < lot <= s.max_lot:
                s.default_lot = lot
        elif name == "SYMBOL_ALIASES":
            s.symbol_aliases = parse_aliases(str(value))

    async def apply(f: rc.Field) -> dict:
        if f.restart:
            return {"live": False, "restart_required": True, "reason": rc.text(f.restart),
                    "notes": [rc.text("applied.saved")]}
        if f.live == "telegram":
            c = control()
            if c is None:
                return {"live": False, "restart_required": True, "reason": rc.text("restart.telegram_not_owned"),
                        "notes": [rc.text("applied.saved")]}
            return await c.apply()
        if f.live == "pref":
            apply_pref(f.name)
            return {"live": True, "restart_required": False, "reason": None, "notes": [rc.text("applied.pref_updated")]}
        return {"live": True, "restart_required": False, "reason": None, "notes": [rc.text("applied.saved")]}

    # ------------------------------------------------------------------ routes
    @router.get("/wizard")
    async def wizard(request: Request, user: UIUser = Depends(current_user)):
        return wizard_state(request, user)

    @router.post("/wizard/test-bot")
    async def test_bot(request: Request, user: UIUser = Depends(current_user)):
        if refused := _refuse_unprotected(user):
            return refused
        body = await _body(request)
        if isinstance(body, JSONResponse):
            return body
        typed = body.get("token")
        if typed is not None and (not isinstance(typed, str) or len(typed) > 128):
            return _error(422, "invalid_value", "token: metin bekleniyor / text expected")
        token = (typed or "").strip() or config.telegram_token()
        if not token:
            return _error(422, "missing", "Önce bir bot token'ı girin / enter a bot token first")
        if not rc.TELEGRAM_TOKEN_RE.match(token):
            return _error(422, "invalid_value", "Bu bir Telegram bot token'ına benzemiyor (123456:ABC… biçimi) / "
                                                "this does not look like a Telegram bot token")
        register_secret(token)
        try:
            async with httpx.AsyncClient(timeout=12.0, transport=http_transport) as client:
                resp = await client.post(f"{api_base}/bot{token}/getMe")
        except httpx.TimeoutException:
            return _error(424, "telegram_unreachable", "Telegram'a ulaşılamadı (zaman aşımı) / Telegram timed out")
        except httpx.HTTPError as exc:
            return _error(424, "telegram_unreachable", f"Telegram'a ulaşılamadı ({type(exc).__name__})")
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if resp.status_code in (401, 404) or data.get("error_code") in (401, 404):
            return _error(422, "telegram_rejected", "Telegram bu token'ı reddetti; BotFather'dan yeniden kopyalayın / "
                                                    "Telegram rejected this token")
        result = data.get("result")
        if resp.status_code >= 400 or not data.get("ok") or not isinstance(result, dict):
            return _error(424, "telegram_error", f"Telegram beklenmeyen yanıt verdi (HTTP {resp.status_code})")
        username = result.get("username") if isinstance(result.get("username"), str) else None
        config.setup.update(telegram={"fp": rc.fingerprint(token), "username": username, "at": time.time()})
        log.info("Telegram token tested from the admin panel by %s (getMe ok)", user.label)
        return {"ok": True, "username": username, "saved": token == config.telegram_token()}

    @router.post("/wizard/complete")
    async def complete(request: Request, user: UIUser = Depends(current_user)):
        if refused := _refuse_unprotected(user):
            return refused
        config.setup.update(completed_at=time.time())
        log.info("setup wizard completed by %s", user.label)
        return wizard_state(request, user)

    @router.post("/wizard/reopen")
    async def reopen(request: Request, user: UIUser = Depends(current_user)):
        if refused := _refuse_unprotected(user):
            return refused
        config.setup.update(completed_at=None)
        return wizard_state(request, user)

    @router.put("/wizard/{name}")
    async def put_field(name: str, request: Request, user: UIUser = Depends(current_user)):
        if refused := _refuse_unprotected(user):
            return refused
        f = rc.BY_NAME.get(name)
        if f is None:
            return _error(404, "not_found", "bu ayar panelden değiştirilemez / not editable in the panel")
        body = await _body(request)
        if isinstance(body, JSONResponse):
            return body
        try:
            value = rc.validate(name, body.get("value"), max_lot=float(s.max_lot))
            if f.store == "pref":
                value = prefs.schema[name].coerce(value)
                if name == "SYMBOL_ALIASES":
                    parse_aliases(value)
                prefs.set(name, value, actor=user.label)
            else:
                config.save(name, value)
        except Exception as exc:  # ValueError / ConfigError: messages never carry the value
            return _error(422, "invalid_value", str(exc) if isinstance(exc, ValueError) else "invalid value")
        if name == "UI_LANGUAGE":
            config.setup.update(language_at=time.time())
        log.info("wizard field %s set by %s", name, user.label)
        applied = await apply(f)
        return {"ok": True, "field": field_view(f), "applied": applied, "restart_required": applied["restart_required"]}

    @router.delete("/wizard/{name}")
    async def reset_field(name: str, request: Request, user: UIUser = Depends(current_user)):
        if refused := _refuse_unprotected(user):
            return refused
        f = rc.BY_NAME.get(name)
        if f is None:
            return _error(404, "not_found", "bu ayar panelden değiştirilemez / not editable in the panel")
        if f.store == "pref":
            prefs.reset(name, actor=user.label)
        else:
            config.reset(name)
        log.info("wizard field %s reset to environment/default by %s", name, user.label)
        applied = await apply(f)
        return {"ok": True, "field": field_view(f), "applied": applied, "restart_required": applied["restart_required"]}

    return router


__all__ = ["build_setup_router"]
