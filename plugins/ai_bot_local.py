"""Birleşik servis kabuğu: ai-bot'u mt5-trader ile AYNI süreçte çalıştırır (docs/COMBINED.md).

Yalnız ``AI_BOT_ENABLED=true`` ise ve ``ai_bot`` paketi kuruluysa etkinleşir (birleşik imaj
``deploy/combined/Dockerfile`` ikisini de sağlar). Aksi halde hiçbir şey yapmaz.

Sözleşme: ``ai_bot.setup(stack, bot)`` — ai-bot araçlarını, komutlarını ve sohbet işleyicisini
verilen stack'e ve mt5-trader'ın oluşturduğu TelegramBot'a kaydeder. ai-bot, mt5 araçlarını
``BRIDGE_MT5_URL=local`` ile aynı süreçten çağırır; para hareketi yapan araçlar yine Telegram'da
düğmeli onay ister (confirm=True).
"""
import logging

from stack_kit import env_bool, get_stack

log = logging.getLogger("plugins.ai_bot_local")

if env_bool("AI_BOT_ENABLED", False):
    try:
        import ai_bot  # noqa: F401
    except ImportError:
        log.warning("AI_BOT_ENABLED=true but the ai_bot package is not installed; use deploy/combined/Dockerfile")
    else:
        stack = get_stack()
        ai_bot.setup(stack, getattr(stack, "telegram_bot", None))
        log.info("ai-bot attached to the mt5-trader stack (combined service)")
