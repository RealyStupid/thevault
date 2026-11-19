import logging

from core.config import get_config
from core.logging import LoggingConfig, configure_logging


def configure_bot_logging() -> logging.Logger:
    config = get_config()
    level = "DEBUG" if config.DEBUG else "INFO"
    logger_name = f"{config.APP_NAME} BOT"
    bot_logger = logging.getLogger(logger_name)
    discord_logger = logging.getLogger("discord")

    for handler in bot_logger.handlers[:]:
        if handler in discord_logger.handlers:
            discord_logger.removeHandler(handler)

    bot_logger = configure_logging(
        LoggingConfig(
            name=logger_name,
            directory=".logs/bot",
            filename="general.log",
            error_filename="errors.log",
            level=level,
            file_level=level,
            console_level=level,
            console=False,
            rotation_type="time",
            rotation_when="midnight",
            backup_count=3,
            log_format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
            propagate=False,
        )
    )

    for handler in bot_logger.handlers:
        if handler not in discord_logger.handlers:
            discord_logger.addHandler(handler)
    discord_logger.setLevel(bot_logger.level)
    discord_logger.propagate = False

    return bot_logger
