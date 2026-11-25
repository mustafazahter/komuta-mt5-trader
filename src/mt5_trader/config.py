"""Settings of the mt5-trader core, read from the environment (see .env.example)."""

from __future__ import annotations

import ipaddress
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from stack_kit import env_bool, env_float, env_int, env_str, secret

LIVE_ACK_PHRASE = "I-ACCEPT-THE-RISK"
MODES = ("demo", "dry", "live")


class ConfigError(ValueError):
    """Invalid configuration (message never contains secret values)."""


def parse_aliases(text: str | None) -> dict[str, str]:
    """``"altin=XAUUSD, gold=XAUUSD"`` -> ``{"ALTIN": "XAUUSD", "GOLD": "XAUUSD"}`` (keys upper-cased)."""
    out: dict[str, str] = {}
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ConfigError(f"SYMBOL_ALIASES entry without '=': {part[:40]!r}")
        key, _, value = part.partition("=")
        key, value = key.strip().upper(), value.strip()
        if not key or not value:
            raise ConfigError(f"SYMBOL_ALIASES entry is incomplete: {part[:40]!r}")
        out[key] = value
    return out


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass
class Settings:
    mode: str = "demo"
    live_ack: str = ""
    ea_token: str = ""
    ea_host: str = "127.0.0.1"
    ea_port: int = 8080
    data_dir: str = "data"
    default_symbol: str = "XAUUSD"
    default_lot: float = 0.01
    max_lot: float = 1.0
    max_risk_percent: float = 2.0
    max_deviation_points: int = 200
    symbol_aliases: dict[str, str] = field(default_factory=dict)
    confirm_trades: bool = True
    cmd_ttl_s: int = 30
    ack_grace_s: int = 300
    result_wait_s: float = 15.0
    price_wait_s: float = 3.0
    ea_offline_s: float = 10.0
    quote_fresh_s: float = 10.0
    magic: int = 770088
    mode_override_ttl_h: float = 0.0    # MODE_OVERRIDE_TTL_HOURS: a live override reverts after this (0 = never)
    # Stop-loss rule for AUTOMATION only (origin.py): Python strategies (BOT_REQUIRE_SL) and bridge/MCP/plugin/AI
    # callers of mt5.buy/mt5.sell (BRIDGE_REQUIRE_SL). Human orders (panel registry, Telegram commands) never need one.
    bot_require_sl: bool = True
    bridge_require_sl: bool = True
    limit_breach_reminder_min: float = 60.0  # LIMIT_BREACH_REMINDER_MIN: stopped unit over a limit (0 = no reminder)
    sl_max_distance_percent: float = 20.0    # SL_MAX_DISTANCE_PERCENT: automation SL farther than this from entry -> sl_invalid
    # ACCOUNT_SWITCH_TIMEOUT_MIN: a mode switch that changes the MT5 account profile (mode_control.py) is cancelled
    # (live) or reported as failed (demo) when the target account has not synced within this many minutes
    account_switch_timeout_min: float = 10.0
    # Runtime mode override, written ONLY by mode_control.ModeControl (panel ``mode.set`` / Telegram ``/mod <mode>``,
    # both two-step + preconditions; restored at boot from the HMAC-checked DATA_DIR/mode-state.json). Never read
    # from the environment. An override to ``live`` is the runtime LIVE_ACK (granted by that switch only).
    mode_override: str | None = field(default=None, repr=False)
    mode_override_expires_at: float | None = field(default=None, repr=False)
    # Live account binding (mode_control._check_live_account): set while the effective mode would be live but the
    # account the EA reports does not match the expected fingerprint. Live is then "locked" (no trading, no live grant
    # to the EA) until the account matches again. Memory only.
    account_lock: str | None = field(default=None, repr=False)
    clock: Callable[[], float] = field(default=time.time, repr=False, compare=False)

    # ------------------------------------------------------------------ derived
    def active_override(self) -> str | None:
        """The runtime override while it is valid (not expired), else ``None``."""
        ov = self.mode_override
        if ov not in MODES:
            return None
        if self.mode_override_expires_at is not None and self.clock() >= self.mode_override_expires_at:
            return None
        return ov

    @property
    def live_acknowledged(self) -> bool:
        ov = self.active_override()
        if ov is not None:
            return ov == "live"
        return self.live_ack == LIVE_ACK_PHRASE

    @property
    def boot_effective_mode(self) -> str:
        """The mode from the environment alone (MODE + LIVE_ACK), ignoring any runtime override."""
        if self.mode not in MODES:
            return "locked"
        if self.mode == "live" and self.live_ack != LIVE_ACK_PHRASE:
            return "locked"
        return self.mode

    @property
    def effective_mode(self) -> str:
        """``demo`` | ``dry`` | ``live`` | ``locked`` (live without LIVE_ACK, or an unknown MODE)."""
        ov = self.active_override()
        mode = ov if ov is not None else self.boot_effective_mode
        return "locked" if mode == "live" and self.account_lock else mode

    @property
    def db_path(self) -> Path:
        return Path(self.data_dir) / "mt5-trader.db"

    # ------------------------------------------------------------------ env
    @classmethod
    def from_env(cls) -> "Settings":
        mode = (env_str("MODE", "demo") or "demo").lower()
        s = cls(
            mode=mode,
            live_ack=env_str("LIVE_ACK", "") or "",
            ea_token=secret("EA_TOKEN", "") or "",
            ea_host=env_str("EA_HOST", "127.0.0.1") or "127.0.0.1",
            ea_port=env_int("EA_PORT", 8080),
            data_dir=env_str("DATA_DIR", _default_data_dir()) or "data",
            default_symbol=env_str("DEFAULT_SYMBOL", "XAUUSD") or "XAUUSD",
            default_lot=env_float("DEFAULT_LOT", 0.01),
            max_lot=env_float("MAX_LOT", 1.0),
            max_risk_percent=env_float("MAX_RISK_PERCENT", 2.0),
            max_deviation_points=env_int("MAX_DEVIATION_POINTS", 200),
            symbol_aliases=parse_aliases(env_str("SYMBOL_ALIASES", "")),
            confirm_trades=env_bool("CONFIRM_TRADES", True),
            cmd_ttl_s=env_int("CMD_TTL_S", 30),
            result_wait_s=env_float("RESULT_WAIT_S", 15.0),
            price_wait_s=env_float("PRICE_WAIT_S", 3.0),
            ea_offline_s=env_float("EA_OFFLINE_S", 10.0),
            magic=env_int("EA_MAGIC", 770088),
            mode_override_ttl_h=env_float("MODE_OVERRIDE_TTL_HOURS", 0.0),
            bot_require_sl=env_bool("BOT_REQUIRE_SL", True),
            bridge_require_sl=env_bool("BRIDGE_REQUIRE_SL", True),
            limit_breach_reminder_min=env_float("LIMIT_BREACH_REMINDER_MIN", 60.0),
            sl_max_distance_percent=env_float("SL_MAX_DISTANCE_PERCENT", 20.0),
            account_switch_timeout_min=env_float("ACCOUNT_SWITCH_TIMEOUT_MIN", 10.0),
        )
        s.validate()
        return s

    def validate(self) -> None:
        if not _is_loopback(self.ea_host):
            # /ea/sync must never be reachable from outside the container.
            raise ConfigError("EA_HOST must be a loopback address (127.0.0.1, ::1 or localhost)")
        if not (0 < self.default_lot <= self.max_lot):
            raise ConfigError("DEFAULT_LOT must be > 0 and <= MAX_LOT")
        if not (0 < self.max_risk_percent <= 100):
            raise ConfigError("MAX_RISK_PERCENT must be in (0, 100]")
        if not (0 < self.max_deviation_points <= 200):
            # the EA refuses an OPEN whose max_deviation exceeds 200 points (MAX_OPEN_DEVIATION_PTS)
            raise ConfigError("MAX_DEVIATION_POINTS must be in 1..200")
        if not (math.isfinite(self.mode_override_ttl_h) and 0 <= self.mode_override_ttl_h <= 24 * 30):
            raise ConfigError("MODE_OVERRIDE_TTL_HOURS must be in 0..720 (0 = no expiry)")
        if not (math.isfinite(self.sl_max_distance_percent) and 0 < self.sl_max_distance_percent <= 100):
            raise ConfigError("SL_MAX_DISTANCE_PERCENT must be in (0, 100]")
        if not (math.isfinite(self.limit_breach_reminder_min) and 0 <= self.limit_breach_reminder_min <= 7 * 24 * 60):
            raise ConfigError("LIMIT_BREACH_REMINDER_MIN must be in 0..10080 (0 = no reminder)")
        if not (math.isfinite(self.account_switch_timeout_min) and 1 <= self.account_switch_timeout_min <= 120):
            raise ConfigError("ACCOUNT_SWITCH_TIMEOUT_MIN must be in 1..120 (minutes)")
        if self.cmd_ttl_s < 5:
            raise ConfigError("CMD_TTL_S must be >= 5")
        if self.ea_token and len(self.ea_token) < 8:
            raise ConfigError("EA_TOKEN must be at least 8 characters")
        for ch in self.ea_token:
            if not (0x21 <= ord(ch) <= 0x7E):
                raise ConfigError("EA_TOKEN must be printable ASCII without spaces")


def _default_data_dir() -> str:
    # Inside the image HOME=/config (persistent disk); locally ./data.
    home = os.environ.get("HOME", "")
    if home == "/config":
        return "/config/mt5-trader"
    return "data"
