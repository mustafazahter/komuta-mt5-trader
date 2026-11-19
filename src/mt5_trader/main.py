"""Standalone entry point: ``python -m mt5_trader.main``.

Two listeners in one process:

* bridge / MCP / hooks (stack_kit ``create_app``) on ``HTTP_HOST:HTTP_PORT`` (default 127.0.0.1:8081);
* EA listener (``/ea/sync``) on ``EA_HOST:EA_PORT`` (loopback only, default 127.0.0.1:8080).
"""

from __future__ import annotations

import logging
import os
import sys

from stack_kit import Stack, env_int, env_str, load_dotenv, run, set_default_stack

from . import __version__, setup
from .config import ConfigError


def build_stack() -> Stack:
    stack = Stack("mt5-trader", __version__)
    set_default_stack(stack)  # plugins using module-level @tool register here
    setup(stack)
    return stack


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
    run(stack, host=host, port=port, dotenv=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
