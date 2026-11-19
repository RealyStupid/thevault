import logging

from core.config import get_config
from core.logging import LoggingConfig, configure_logging


_UVICORN_LOGGER_NAMES = ("uvicorn", "uvicorn.error", "uvicorn.access")


def _forward_uvicorn_logs(api_logger: logging.Logger) -> None:
    for name in _UVICORN_LOGGER_NAMES:
        uvicorn_logger = logging.getLogger(name)
        for handler in uvicorn_logger.handlers[:]:
            uvicorn_logger.removeHandler(handler)
            handler.close()
        for handler in api_logger.handlers:
            uvicorn_logger.addHandler(handler)
        uvicorn_logger.setLevel("WARNING")
        uvicorn_logger.propagate = False


def configure_api_logging(*, set_default: bool = False) -> logging.Logger:
    config = get_config()
    level = "DEBUG" if config.DEBUG else "INFO"
    api_logger = configure_logging(
        LoggingConfig(
            name=f"{config.APP_NAME} API",
            directory=".logs/api",
            filename="general.log",
            error_filename="errors.log",
            level=level,
            file_level=level,
            console_level=level,
            console=config.ENVIRONMENT == "development",
            rotation_type="time",
            rotation_when="midnight",
            backup_count=3,
            log_format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
            propagate=False,
        ),
        set_default=set_default,
    )
    _forward_uvicorn_logs(api_logger)
    return api_logger
