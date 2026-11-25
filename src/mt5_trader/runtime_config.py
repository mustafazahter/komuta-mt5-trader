"""Settings the admin-panel setup wizard may change, layered over the environment.

Precedence (docs/ADMIN-UI.md, "Setup wizard")::

    value saved in the panel  >  environment variable  >  built-in default

* :data:`FIELDS` is the ONLY list of names the wizard can write. Everything that guards money is deliberately
  absent and can never enter it: ``MODE``, ``LIVE_ACK``, ``CONFIRM_TRADES``, ``MAX_LOT``, ``MAX_RISK_PERCENT``,
  the ``BOT_*`` ceilings, ``EA_TOKEN``, ``BRIDGE_TOKEN``, ``HOOK_SECRET``, ``PASSWORD`` (VNC), every ``UI_*``
  auth/session variable (``UI_LANGUAGE`` is the one plain display preference), ``HTTP_*``/``EA_*`` host and
  ports (:data:`NEVER_EDITABLE`, asserted at import time and by the tests).
* Write-only and "secret-ish" values (``TELEGRAM_BOT_TOKEN``, ``MT5_PASSWORD``, ``ALLOWED_CHAT_IDS``,
  ``MT5_LOGIN``) live in the kit ``SecretStore`` (``DATA_DIR/ui-secrets.json``, mode 600): they are registered
  for log redaction and never leave the server (chat ids and the login only as masked previews). Keeping the
  chat ids and the login out of ``ui-settings.db`` also keeps them out of its audit table, which the
  settings page lists.
* Plain values (``UI_LANGUAGE``, ``MT5_SERVER``) live in the kit ``SettingsStore`` (``DATA_DIR/ui-settings.db``).
  The safe trading preferences (``DEFAULT_SYMBOL``, ``DEFAULT_LOT``, ``SYMBOL_ALIASES``) stay in the existing
  prefs store of :func:`mt5_trader.ui_api.make_prefs` (same file).
* Nothing from the environment is ever copied into a store; an env value is only reported (``source: "env"``).

Live apply: :class:`TelegramControl` owns the Telegram bot of the standalone service (``main.py``) and can
replace it while the process runs (old bot stopped first, its pending confirmations cancelled). When the bot is
owned by someone else (combined service with ai-bot, a caller-supplied bot) it refuses and the API answers
``restart_required``. ``MT5_LOGIN``/``MT5_PASSWORD``/``MT5_SERVER`` are read by the image start script
(``deploy/mt5/start-mt5.sh`` -> ``python -m mt5_trader.runtime_config mt5-ini``) when MetaTrader starts, so
they always need a service restart.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stack_kit import env_str, register_secret
from stack_ui import SecretStore, Setting, SettingsStore, secret_store, settings_store

log = logging.getLogger("mt5_trader.runtime_config")

LANGUAGES = ("tr", "en")
TELEGRAM_TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,64}$")
CHAT_ID_RE = re.compile(r"^-?\d{1,20}$")
MT5_LOGIN_RE = re.compile(r"^\d{1,20}$")
MT5_SERVER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()\-]{0,63}$")
MAX_CHAT_IDS = 50
MAX_MT5_PASSWORD = 128

# names that must never be writable from the panel (asserted below and in tests/test_setup_api.py)
NEVER_EDITABLE = frozenset({
    "MODE", "LIVE_ACK", "CONFIRM_TRADES", "MAX_LOT", "MAX_RISK_PERCENT", "MAX_DEVIATION_POINTS", "CMD_TTL_S",
    "BOT_MAX_LOT", "BOT_MAX_POSITIONS", "BOT_DAILY_LOSS_PERCENT", "EA_TOKEN", "EA_HOST", "EA_PORT", "EA_MAGIC",
    "BRIDGE_TOKEN", "HOOK_SECRET", "PASSWORD", "HTTP_HOST", "HTTP_PORT", "DATA_DIR", "VNC_PROXY_ENABLED",
    "VNC_UPSTREAM_PORT", "UI_AUTH", "UI_PASSWORD", "UI_SETUP_CODE", "UI_SESSION_SECRET", "UI_FORCE_PROTECTION",
    "UI_ALLOW_INSECURE", "UI_ALLOWED_HOSTS", "UI_ALLOWED_EMAILS", "UI_PUBLIC_URL", "UI_ENABLED",
    "UI_COOKIE_SECURE", "AI_BOT_ENABLED",
})

# Turkish defaults for the user-visible keys (the front end translates the keys; keys are stable API)
TEXT = {
    "field.UI_LANGUAGE": "Panel dili",
    "field.UI_LANGUAGE.help": "Panelin dili (tr / en). Sunucuda saklanır; yeni tarayıcı aynı dille açılır.",
    "field.TELEGRAM_BOT_TOKEN": "Telegram bot token'ı",
    "field.TELEGRAM_BOT_TOKEN.help": "BotFather'dan aldığınız token (123456:ABC… biçimi). Yalnız yazılır, geri gösterilmez.",
    "field.ALLOWED_CHAT_IDS": "İzinli sohbet kimlikleri",
    "field.ALLOWED_CHAT_IDS.help": "Botta /id yazınca çıkan sayılar, virgülle (grup kimlikleri eksiyle başlar). "
                                   "Liste boşken bot hiçbir komutu çalıştırmaz.",
    "field.MT5_LOGIN": "MT5 hesap numarası (otomatik giriş)",
    "field.MT5_LOGIN.help": "İsteğe bağlı. Üçü birlikte verilirse MT5 her açılışta bu hesaba girer.",
    "field.MT5_SERVER": "MT5 sunucusu (otomatik giriş)",
    "field.MT5_SERVER.help": "Aracı kurumun sunucu adı, örn. Exness-MT5Trial9.",
    "field.MT5_PASSWORD": "MT5 hesap şifresi (otomatik giriş)",
    "field.MT5_PASSWORD.help": "Yalnız yazılır, geri gösterilmez. Başlangıç dosyasına yazılır ve 60 sn sonra silinir.",
    "field.DEFAULT_SYMBOL": "Varsayılan sembol",
    "field.DEFAULT_SYMBOL.help": "Sembolsüz /al ve /sat için. Exness'te genelde XAUUSDm.",
    "field.DEFAULT_LOT": "Varsayılan lot",
    "field.DEFAULT_LOT.help": "Lotsuz emirlerde. MAX_LOT üstüne çıkamaz.",
    "field.SYMBOL_ALIASES": "Sembol takma adları",
    "field.SYMBOL_ALIASES.help": "altin=XAUUSD,gold=XAUUSD biçiminde.",
    "restart.mt5_start_script": "MT5 otomatik giriş bilgileri MetaTrader açılırken okunur: servisi yeniden başlatın.",
    "restart.telegram_not_owned": "Telegram botu bu serviste başka bir modüle ait (birleşik servis / ai-bot): "
                                  "değişiklik için servisi yeniden başlatın.",
    "applied.telegram_restarted": "Telegram botu yeni token'la yeniden başlatıldı.",
    "applied.telegram_started": "Telegram botu başlatıldı.",
    "applied.telegram_stopped": "Telegram token'ı yok: bot durduruldu.",
    "applied.allowlist_updated": "İzinli sohbet listesi hemen uygulandı.",
    "applied.pref_updated": "Ayar hemen uygulandı.",
    "applied.saved": "Kaydedildi.",
    "note.allowlist_empty": "İzinli sohbet listesi boş: bot hiçbir komutu (para hareketi dahil) çalıştırmaz.",
    "note.bot_optional": "Telegram botu isteğe bağlıdır; MT5 ve uzak ekran onsuz da çalışır.",
    "note.mt5_autologin_incomplete": "Otomatik giriş için hesap numarası, şifre ve sunucunun üçü de gerekli.",
    "note.never_editable": "MODE, LIVE_ACK, CONFIRM_TRADES, limitler ve tokenlar panelden değiştirilemez.",
    "note.unprotected_read_only": "Panel korumasız (UI_AUTH=off ya da kimliksiz kullanıcı): kurulum değerleri yalnız "
                                  "okunur. Komuta girişi veya panel parolasıyla girin.",
    "note.password_optional": "Komuta girişi iletiliyorsa parola sorulmaz; yoksa panel parolası zorunludur "
                              "(koruma kapatılamaz).",
}


def text(key: str) -> dict:
    return {"key": key, "text": TEXT.get(key, key)}


@dataclass(frozen=True)
class Field:
    """One wizard field. ``store``: ``secret`` (SecretStore), ``setting`` (SettingsStore) or ``pref`` (prefs)."""

    name: str
    kind: str  # text | secret | list | choice | number
    store: str
    group: str
    restart: str | None = None  # restart reason key when a change never applies live
    live: str | None = None  # "telegram" | "pref"
    choices: tuple[str, ...] = field(default_factory=tuple)

    @property
    def label_key(self) -> str:
        return f"field.{self.name}"

    @property
    def help_key(self) -> str:
        return f"field.{self.name}.help"


FIELDS: list[Field] = [
    Field("UI_LANGUAGE", "choice", "setting", "panel", choices=LANGUAGES),
    Field("TELEGRAM_BOT_TOKEN", "secret", "secret", "telegram", live="telegram"),
    Field("ALLOWED_CHAT_IDS", "list", "secret", "telegram", live="telegram"),
    Field("MT5_LOGIN", "text", "secret", "mt5", restart="restart.mt5_start_script"),
    Field("MT5_SERVER", "text", "setting", "mt5", restart="restart.mt5_start_script"),
    Field("MT5_PASSWORD", "secret", "secret", "mt5", restart="restart.mt5_start_script"),
    Field("DEFAULT_SYMBOL", "text", "pref", "trading", live="pref"),
    Field("DEFAULT_LOT", "number", "pref", "trading", live="pref"),
    Field("SYMBOL_ALIASES", "text", "pref", "trading", live="pref"),
]
BY_NAME = {f.name: f for f in FIELDS}
SECRET_NAMES = [f.name for f in FIELDS if f.store == "secret"]
SETTING_SCHEMA = [
    Setting("UI_LANGUAGE", "choice", "tr", "Panel dili", choices=list(LANGUAGES)),
    Setting("MT5_SERVER", "str", "", "MT5 sunucusu", pattern=MT5_SERVER_RE.pattern[1:-1], max_length=64),
]
assert not (set(BY_NAME) & NEVER_EDITABLE), "a money/security lock entered the wizard schema"
assert {s.name for s in SETTING_SCHEMA} == {f.name for f in FIELDS if f.store == "setting"}


# --------------------------------------------------------------------------- validation


def parse_chat_ids(value: Any) -> list[int]:
    """``"1, -100"`` or ``[1, -100]`` -> ``[1, -100]`` (ints, negative = group, no 0, no duplicates)."""
    if isinstance(value, list):
        parts = [str(v).strip() if not isinstance(v, bool) else "x" for v in value]
    elif isinstance(value, str):
        parts = [p.strip() for p in value.split(",") if p.strip()]
    else:
        raise ValueError("ALLOWED_CHAT_IDS: tam sayı listesi bekleniyor / list of integers expected")
    out: list[int] = []
    for p in parts:
        if not CHAT_ID_RE.match(p):
            raise ValueError("ALLOWED_CHAT_IDS: yalnız tam sayılar (grup için eksi) / integers only")
        n = int(p)
        if n == 0:
            raise ValueError("ALLOWED_CHAT_IDS: 0 geçerli bir sohbet kimliği değil / 0 is not a chat id")
        if n not in out:
            out.append(n)
    if not out:
        raise ValueError("ALLOWED_CHAT_IDS: en az bir kimlik girin; listeyi kaldırmak için sıfırlayın / "
                         "enter at least one id; reset the field to remove the list")
    if len(out) > MAX_CHAT_IDS:
        raise ValueError(f"ALLOWED_CHAT_IDS: en fazla {MAX_CHAT_IDS} kimlik / at most {MAX_CHAT_IDS} ids")
    return out


def _no_controls(value: str) -> bool:
    return not any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def validate(name: str, value: Any, *, max_lot: float | None = None) -> Any:
    """Validate and normalise a wizard value. Raises ``ValueError`` (message never contains the value)."""
    f = BY_NAME.get(name)
    if f is None:
        raise KeyError(name)
    if name == "ALLOWED_CHAT_IDS":
        return ",".join(str(c) for c in parse_chat_ids(value))
    if name == "DEFAULT_LOT":
        if isinstance(value, bool):
            raise ValueError("DEFAULT_LOT: sayı bekleniyor / number expected")
        try:
            lot = float(value)
        except (TypeError, ValueError):
            raise ValueError("DEFAULT_LOT: sayı bekleniyor / number expected") from None
        if not (lot == lot) or lot <= 0 or (max_lot is not None and lot > max_lot):
            raise ValueError(f"DEFAULT_LOT: 0 < lot ≤ MAX_LOT ({max_lot:g})" if max_lot is not None
                             else "DEFAULT_LOT: 0'dan büyük olmalı / must be > 0")
        return lot
    if not isinstance(value, str):
        raise ValueError(f"{name}: metin bekleniyor / text expected")
    v = value.strip()
    if name == "UI_LANGUAGE":
        if v not in LANGUAGES:
            raise ValueError("UI_LANGUAGE: tr veya en / tr or en")
        return v
    if name == "TELEGRAM_BOT_TOKEN":
        if not TELEGRAM_TOKEN_RE.match(v):
            raise ValueError("TELEGRAM_BOT_TOKEN: Telegram bot token'ına benzemiyor (123456:ABC… biçimi) / "
                             "does not look like a Telegram bot token")
        return v
    if name == "MT5_LOGIN":
        if not MT5_LOGIN_RE.match(v):
            raise ValueError("MT5_LOGIN: yalnız rakam / digits only")
        return v
    if name == "MT5_SERVER":
        if not MT5_SERVER_RE.match(v):
            raise ValueError("MT5_SERVER: geçersiz sunucu adı / invalid server name")
        return v
    if name == "MT5_PASSWORD":
        if not v or len(v) > MAX_MT5_PASSWORD or not _no_controls(v):
            raise ValueError(f"MT5_PASSWORD: 1-{MAX_MT5_PASSWORD} karakter, satır sonu yok / "
                             f"1-{MAX_MT5_PASSWORD} characters, no line breaks")
        return v
    return v  # DEFAULT_SYMBOL / SYMBOL_ALIASES: checked by the prefs store schema


def mask_chat_ids(ids: list[int]) -> str:
    return ", ".join("…" + str(abs(c))[-4:] for c in ids)


def mask_login(login: str | None) -> str | None:
    s = str(login or "")
    return ("…" + s[-3:]) if s else None


def fingerprint(*parts: str | None) -> str:
    """Short one-way tag (used to know whether a getMe result still matches the token in use)."""
    h = hashlib.sha256()
    for p in parts:
        h.update(b"\0" + (p or "").encode())
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------- stores


def default_data_dir() -> Path:
    from .config import _default_data_dir

    return Path(env_str("DATA_DIR", _default_data_dir()) or "data")


class SetupState:
    """Wizard progress in ``DATA_DIR/ui-setup.json`` (no secrets: timestamps, a token fingerprint, a bot name)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}

    def update(self, **values: Any) -> dict:
        with self._lock:
            data = self.read()
            for k, v in values.items():
                if v is None:
                    data.pop(k, None)
                else:
                    data[k] = v
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ui-setup.", dir=self.path.parent)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return data


class RuntimeConfig:
    """The panel layer over the environment for :data:`FIELDS` (prefs excluded: they keep their own store)."""

    def __init__(self, data_path: str | os.PathLike[str] | None = None):
        base = Path(data_path) if data_path else default_data_dir()
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.base = base
        self.secrets: SecretStore = secret_store(base / "ui-secrets.json")
        self.store: SettingsStore = settings_store(SETTING_SCHEMA, base / "ui-settings.db")
        self.setup = SetupState(base / "ui-setup.json")

    # -- reads (server side only; never return these from an API)
    def resolve(self, name: str) -> dict:
        """``{value, source}`` with ``source`` ui | env | default (prefs are not handled here)."""
        f = BY_NAME[name]
        if f.store == "secret":
            stored = self.secrets.get(name)
            if stored:
                return {"value": stored, "source": "ui"}
            env_value = env_str(name)
            if env_value:
                register_secret(env_value)
                return {"value": env_value, "source": "env"}
            return {"value": None, "source": "default"}
        if f.store == "setting":
            info = self.store.resolve(name)
            return {"value": info["value"], "source": info["source"]}
        raise KeyError(name)

    def value(self, name: str) -> Any:
        return self.resolve(name)["value"]

    def telegram_token(self) -> str | None:
        return self.value("TELEGRAM_BOT_TOKEN") or None

    def chat_ids(self) -> list[int]:
        raw = self.value("ALLOWED_CHAT_IDS") or ""
        try:
            return parse_chat_ids(raw)
        except ValueError:
            return []  # an invalid env value never opens the bot to anyone

    def language(self) -> str:
        v = self.value("UI_LANGUAGE")
        return v if v in LANGUAGES else "tr"

    def mt5_login(self) -> tuple[str | None, str | None, str | None, str]:
        """``(login, password, server, source)`` for the start script; source ``ui`` if any value is a panel one."""
        rs = [self.resolve(n) for n in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER")]
        src = "ui" if any(r["source"] == "ui" for r in rs) else "env"
        return (rs[0]["value"] or None, rs[1]["value"] or None, rs[2]["value"] or None, src)

    # -- writes
    def save(self, name: str, value: Any) -> None:
        f = BY_NAME[name]
        if f.store == "secret":
            self.secrets.set(name, str(value))
        elif f.store == "setting":
            self.store.set(name, value, actor="ui")
        else:
            raise KeyError(name)

    def reset(self, name: str) -> None:
        f = BY_NAME[name]
        if f.store == "secret":
            self.secrets.delete(name)
        elif f.store == "setting":
            self.store.reset(name, actor="ui")
        else:
            raise KeyError(name)


# --------------------------------------------------------------------------- Telegram bot lifecycle


class TelegramControl:
    """Owns the standalone service's Telegram bot so the wizard can apply token / allow-list changes live.

    Safety rules (same as ai-bot's LiveConfig, plus mt5 specifics):

    * the old bot is stopped BEFORE a new one starts (one poller per token, no overlap);
    * stopping cancels the old bot's handler tasks and every pending confirmation future, so a button pressed
      on an old prompt can never run a tool;
    * the allow-list is replaced as a whole set; an empty list means nothing runs (the kit only answers /id and
      /start to chats outside the list), so money tools stay unreachable while it is empty;
    * it refuses (``restart_required``) when the bot is not its own: combined service (``AI_BOT_ENABLED``, a
      message handler attached by ai-bot) or ``stack.telegram_bot`` replaced by someone else.
    """

    def __init__(self, stack, config: RuntimeConfig, *, transport=None, api_base: str = "https://api.telegram.org"):
        self.stack = stack
        self.config = config
        self.transport = transport
        self.api_base = api_base
        self.bot = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def _new_bot(self, token: str, chat_ids: list[int]):
        from stack_kit.telegram import TelegramBot

        register_secret(token)
        return TelegramBot(token, allowed_chat_ids=chat_ids, stack=self.stack, transport=self.transport,
                           api_base=self.api_base)

    def build(self):
        """Create the start-up bot from panel > env values (``None`` without a token). Does not start it."""
        token = self.config.telegram_token()
        self.bot = self._new_bot(token, self.config.chat_ids()) if token else None
        if self.bot is None:
            log.info("Telegram bot disabled: no token (panel setup wizard or TELEGRAM_BOT_TOKEN); bridge/MCP still work")
        return self.bot

    async def run(self) -> None:
        """Background task (``stack.background``): runs the start-up bot."""
        bot = self.bot
        if bot is not None:
            await bot.run()

    async def aclose(self) -> None:
        if self.bot is not None:
            await self._stop(self.bot)

    def live_status(self) -> tuple[bool, str | None]:
        """``(can_apply_live, reason_key)``."""
        from stack_kit import env_bool

        if env_bool("AI_BOT_ENABLED", False):
            return False, "restart.telegram_not_owned"
        current = getattr(self.stack, "telegram_bot", None)
        if current is not self.bot:
            return False, "restart.telegram_not_owned"
        if current is not None and getattr(current, "_message_handler", None) is not None:
            return False, "restart.telegram_not_owned"
        return True, None

    @staticmethod
    async def _stop(bot) -> None:
        for fut, *_ in list(getattr(bot, "_pending", {}).values()):
            if not fut.done():
                fut.cancel()
        await bot.aclose()

    async def apply(self) -> dict:
        """Bring the running bot in line with the stored values. Returns ``{live, restart_required, reason, notes}``."""
        async with self._lock:
            ok, reason = self.live_status()
            if not ok:
                return {"live": False, "restart_required": True, "reason": text(reason), "notes": []}
            token = self.config.telegram_token()
            ids = self.config.chat_ids()
            cur = self.bot
            notes: list[dict] = []
            if cur is not None and token and cur.token == token:
                cur.allowed_chat_ids = set(ids)
                notes.append(text("applied.allowlist_updated"))
            else:
                if cur is not None:
                    await self._stop(cur)
                    if self._task is not None and not self._task.done():
                        self._task.cancel()
                self.bot = None
                self.stack.telegram_bot = None
                if token:
                    new = self._new_bot(token, ids)
                    self.bot = new
                    self.stack.telegram_bot = new
                    self._task = asyncio.create_task(new.run(), name="telegram-bot")
                    notes.append(text("applied.telegram_restarted" if cur is not None else "applied.telegram_started"))
                    log.info("Telegram bot (re)started from the admin panel")
                elif cur is not None:
                    notes.append(text("applied.telegram_stopped"))
                    log.info("Telegram bot stopped from the admin panel (no token)")
            if not ids:
                notes.append(text("note.allowlist_empty"))
            return {"live": True, "restart_required": False, "reason": None, "notes": notes}


# --------------------------------------------------------------------------- start-script helper


def write_mt5_ini(path: str | os.PathLike[str], config: RuntimeConfig | None = None) -> int:
    """Append ``[Common] Login/Password/Server`` (panel > env) to the MT5 start-up ini. Exit codes: 0 written,
    3 incomplete (nothing written). The password is written to the file only (mode 600), never printed."""
    cfg = config or RuntimeConfig()
    login, password, server, source = cfg.mt5_login()
    if not (login and password and server):
        print("[mt5] MT5_LOGIN / MT5_PASSWORD / MT5_SERVER eksik (panel ve ortam): MT5 kayıtlı girişi kullanacak "
              "(VNC ile giriş yap)")
        return 3
    for v in (login, password, server):
        if not _no_controls(v):
            print("[mt5] UYARI: otomatik giriş değerinde geçersiz karakter; atlandı")
            return 3
    p = Path(path)
    fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8", newline="") as fh:
        fh.write(f"[Common]\r\nLogin={login}\r\nPassword={password}\r\nServer={server}\r\n")
    os.chmod(p, 0o600)
    print(f"[mt5] hesap bilgileri başlangıç dosyasında ({'panel' if source == 'ui' else 'ortam'}): "
          f"{mask_login(login)} @ {server}")
    return 0


def _main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "mt5-ini":
        try:
            return write_mt5_ini(argv[1])
        except Exception as exc:  # never print a value; the script falls back to the environment
            print(f"[mt5] UYARI: panel ayarları okunamadı ({type(exc).__name__})")
            return 1
    print("usage: python -m mt5_trader.runtime_config mt5-ini <startup.ini>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
