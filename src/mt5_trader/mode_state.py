"""The saved mode selection file ``DATA_DIR/mode-state.json``: format constants and READ-ONLY verification.

Written only by the mode switch of the two human channels (panel ``mode.set`` / Telegram ``/mod``). This module never
writes or changes anything; the MT5 start-up helper (``runtime_config.py mt5-ini``) uses :func:`read_selection` to
pick the account profile, the restore at boot uses :func:`_record_problem`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Any

TARGETS = ("dry", "demo", "live")
PROFILES = ("demo", "live")
STATE_FILE = "mode-state.json"
KEY_FILE = "mode-state.key"
STATE_VERSION = 1


def _canonical(rec: dict) -> bytes:
    return json.dumps({k: v for k, v in rec.items() if k != "hmac"}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode()


ENV_CHANGED = "MODE in the environment changed"


def env_mode_problem(rec: dict, env_mode: str | None) -> str | None:
    """A MODE set on purpose in the environment wins over the saved file: the record's ``boot_mode`` (env MODE at
    switch time) must equal today's env MODE. Legacy records without ``boot_mode``: a saved live is honoured only
    while env MODE is live."""
    if env_mode is None:
        return None
    env_mode = str(env_mode).strip().lower()
    if "boot_mode" not in rec:
        return ENV_CHANGED if rec.get("mode") == "live" and env_mode != "live" else None
    bm = rec.get("boot_mode")
    return None if isinstance(bm, str) and bm == env_mode else ENV_CHANGED


def _record_problem(rec: Any, key: bytes | None, now: float, *, env_mode: str | None = None) -> str | None:
    """Why a saved selection must be ignored, or ``None`` when it is valid (version, HMAC, mode, expiry, the
    optional ``profile`` / ``account_switch`` fields, and with ``env_mode`` the env-wins rule). Shared by the restore
    and the MT5 start-up helper, so both always agree."""
    if not isinstance(rec, dict):
        return "unreadable"
    if rec.get("version") != STATE_VERSION:
        return "wrong version"
    sig = rec.get("hmac")
    if key is None or not isinstance(sig, str) or \
            not hmac.compare_digest(sig, hmac.new(key, _canonical(rec), hashlib.sha256).hexdigest()):
        return "tampered or key missing"
    if rec.get("mode") not in TARGETS:
        return "invalid mode"
    exp = rec.get("expires_at")
    if exp is not None and (not isinstance(exp, (int, float)) or now >= exp):
        return "expired"
    if rec.get("profile") not in (None, *PROFILES):
        return "invalid profile"
    sw = rec.get("account_switch")
    if sw is not None:
        ok = (isinstance(sw, dict) and sw.get("target") in PROFILES and sw.get("target") == rec.get("mode")
              and isinstance(sw.get("requested_at"), (int, float)) and not isinstance(sw.get("requested_at"), bool)
              and sw.get("from_profile") in (None, *PROFILES) and sw.get("from_mode") in (*TARGETS, "locked")
              and isinstance(rec.get("account_fp"), str))
        if not ok:
            return "invalid account switch"
    return env_mode_problem(rec, env_mode)


def read_selection(data_dir: str | os.PathLike[str], *, now: float | None = None,
                   env_mode: str | None = None) -> dict | None:
    """The valid saved selection or ``None`` (no side effects; used by the ``mt5-ini`` start-up helper)."""
    d = Path(data_dir)
    try:
        rec = json.loads((d / STATE_FILE).read_text(encoding="utf-8"))
        key = bytes.fromhex((d / KEY_FILE).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if len(key) != 32 or _record_problem(rec, key, time.time() if now is None else now, env_mode=env_mode):
        return None
    if rec["mode"] == "live" and rec.get("live_ack_by_switch") is not True:
        return None
    return rec


__all__ = ["TARGETS", "PROFILES", "STATE_FILE", "KEY_FILE", "STATE_VERSION", "read_selection"]
