"""Standalone entry point: ``python -m mt5_trader.main``.

Two listeners in one process:

* bridge / MCP / hooks (stack_kit ``create_app``) on ``HTTP_HOST:HTTP_PORT`` (default 127.0.0.1:8081);
* EA listener (``/ea/sync``) on ``EA_HOST:EA_PORT`` (loopback only, default 127.0.0.1:8080).

The admin UI (``/ui``, docs/ADMIN-UI.md) is mounted on the bridge app, never on the EA listener.
"""

from __future__ import annotations

import logging
import os
import sys

from stack_kit import Stack, create_app, env_bool, env_int, env_str, load_dotenv, set_default_stack

from . import __version__, setup
from .config import ConfigError


def build_stack() -> Stack:
    from .config import Settings
    from .runtime_config import RuntimeConfig, TelegramControl

    stack = Stack("mt5-trader", __version__)
    set_default_stack(stack)  # plugins using module-level @tool register here
    settings = Settings.from_env()
    # The Telegram bot is optional and owned here, so the setup wizard can apply a new token / allow-list live
    # (TelegramControl). Token and chat ids: panel value > environment variable (nothing is copied from env).
    control = TelegramControl(stack, RuntimeConfig(settings.data_dir))
    bot = control.build()
    setup(stack, bot=bot, settings=settings, start_bot=False)
    stack.telegram_control = control  # type: ignore[attr-defined]
    stack.background(control.run)
    stack.on_shutdown(control.aclose)
    return stack


def build_app(stack: Stack):
    """Bridge / MCP / hooks app + the admin UI (``UI_ENABLED=false`` leaves ``/ui`` out entirely)."""
    app = create_app(stack)
    if env_bool("UI_ENABLED", True):
        from .ui_api import mount_admin_ui

        mount_admin_ui(app, stack)
    return app


def main() -> int:
    load_dotenv(".env")
    level = (env_str("LOG_LEVEL", "INFO") or "INFO").upper()
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = env_str("HTTP_HOST", "127.0.0.1") or "127.0.0.1"
    port = env_int("HTTP_PORT", 8081)
    if port == env_int("EA_PORT", 8080):
        print("HTTP_PORT and EA_PORT must differ (the EA listener is a separate loopback-only server)",
              file=sys.stderr)
        return 2
    try:
        stack = build_stack()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    os.environ.setdefault("STACK_NAME", "mt5-trader")
    import uvicorn

    app = build_app(stack)
    uvicorn.run(app, host=host, port=port, log_level=level.lower())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
