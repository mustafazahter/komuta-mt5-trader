"""mt5-trader — MetaTrader 5 + Telegram command bot core (Komuta stack, no AI).

Public API:

* :func:`setup(stack, bot=None)` registers every tool, Telegram command and the loopback EA
  listener on a stack_kit ``Stack`` (used by the standalone service and by a combined service).
* :func:`get_trader` returns the running :class:`~mt5_trader.core.Trader` (for plugins).
"""

from __future__ import annotations

import asyncio
import logging
import secrets as _secrets
from typing import Any

from stack_kit import Stack, register_secret

__version__ = "0.1.0"

log = logging.getLogger("mt5_trader")
_trader = None


def get_trader():
    """The :class:`Trader` created by :func:`setup` (``None`` before setup)."""
    return _trader


def setup(stack: Stack, bot: Any = None, *, settings=None, store=None, serve_ea: bool = True,
          start_bot: bool = True, algo_bots=None, strategies=None, run_algo: bool = True):
    """Register mt5-trader on ``stack``.

    Args:
        stack: the stack_kit ``Stack`` to register tools, commands and events on.
        bot: an existing ``TelegramBot`` (combined service: the caller owns and runs it).
            ``None`` -> a bot is created and started here when ``TELEGRAM_BOT_TOKEN`` is set.
        settings / store: injected in tests; default from the environment.
        serve_ea: run the loopback-only EA listener (``EA_HOST``/``EA_PORT``) as a background task.
        start_bot: create a bot when ``bot`` is ``None`` (tests pass ``False``).

    Returns the :class:`Trader`.
    """
    global _trader
    from .commands import register_commands
    from .config import Settings
    from .core import Trader
    from .ea_app import serve_ea as _serve_ea
    from .tools import register_tools

    settings = settings or Settings.from_env()
    if not settings.ea_token:
        settings.ea_token = _secrets.token_urlsafe(24)
        log.warning("EA_TOKEN is not set; generated a random one. The EA cannot authenticate unless the same "
                    "value is written to its token file (the container entrypoint does this).")
    register_secret(settings.ea_token)
    trader = Trader(settings, store=store, stack=stack)
    # runtime mode switch (panel mode.set / Telegram /mod <mode> only; never a tool): in memory, epoch-bound confirms
    from .mode_control import install as _install_modes

    _install_modes(stack, trader)
    register_tools(stack, trader)
    register_commands(stack, trader)
    stack.trader = trader  # type: ignore[attr-defined]

    # --- algo layer (design §8b): hosted EA bots + Python strategies behind one guard
    from .algo import AlgoManager, load_bots, load_strategies
    from .algo_ui import register_algo

    strat_errors: list = []
    if strategies is None:
        _, strat_errors = load_strategies()
    bots, bot_errors = (algo_bots, []) if algo_bots is not None else load_bots()

    async def _notify(text: str) -> None:
        tg = getattr(stack, "telegram_bot", None)
        if tg is None:
            return
        for chat in sorted(getattr(tg, "allowed_chat_ids", ()) or ()):
            try:
                await tg.send(chat, text)
            except Exception:
                log.warning("could not notify chat about an algo event")

    algo = AlgoManager(trader, bots=bots, bot_errors=bot_errors + strat_errors, strategies=strategies,
                       notifier=_notify)
    register_algo(stack, algo)
    stack.algo = algo  # type: ignore[attr-defined]
    # crash/restart recovery (read-only): restart report at the first EA sync, reconcile of unknown commands,
    # alerts for stopped units over a limit. Registered after the algo hook so it sees the restored mode/units.
    from .recovery import Recovery

    _modes = getattr(stack, "mode_control", None)
    stack.recovery = Recovery(trader, algo, algo.notify,  # type: ignore[attr-defined]
                              mode_info=_modes.info if _modes is not None else None)
    if run_algo:
        stack.background(algo.loop)

    if serve_ea:
        async def _ea_listener() -> None:
            await _serve_ea(trader)

        stack.background(_ea_listener)

    async def _housekeeping() -> None:
        while True:
            await asyncio.sleep(6 * 3600)
            await asyncio.to_thread(trader.store.prune)

    stack.background(_housekeeping)

    if bot is None and start_bot:
        from stack_kit import env_str

        if env_str("TELEGRAM_BOT_TOKEN"):
            from stack_kit.telegram import TelegramBot

            bot = TelegramBot(stack=stack)
            stack.background(bot.run)
            stack.on_shutdown(bot.aclose)
        else:
            log.info("TELEGRAM_BOT_TOKEN is not set; Telegram bot disabled (bridge/MCP still work)")

    stack.telegram_bot = bot  # type: ignore[attr-defined]  # plugins (e.g. ai_bot_local.py) reuse the same bot
    log.info("mt5-trader %s ready: MODE=%s (effective %s)", __version__, settings.mode, settings.effective_mode)
    _trader = trader
    return trader


__all__ = ["__version__", "setup", "get_trader"]
