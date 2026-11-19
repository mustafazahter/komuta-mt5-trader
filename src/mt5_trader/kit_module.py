"""Lets the stack_kit CLI see mt5-trader's tools without starting servers.

    .venv/bin/python -m stack_kit tools  --module mt5_trader.kit_module
    .venv/bin/python -m stack_kit call mt5.status '{}' --module mt5_trader.kit_module
    .venv/bin/python -m stack_kit doctor --module mt5_trader.kit_module

No EA listener and no Telegram bot are started; trade tools answer ``ea_offline`` (or record
in ``MODE=dry``). The SQLite file goes to ``DATA_DIR`` (default ./data).
"""
from stack_kit import get_stack

from . import setup

trader = setup(get_stack(), serve_ea=False, start_bot=False)
