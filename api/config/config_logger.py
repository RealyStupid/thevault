import logging

from core.logging import LoggingConfig, configure_logging

def configure_config_logging(*, set_default: bool = False) -> logging.Logger:
    config_logger = configure_logging(
        LoggingConfig(
            name=f"Config logs",
            directory=".logs/config",
            filename="config.log",
            error_filename=None,
            level="INFO",
            console=False,
            log_format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
            propagate=False,
        ),
    )
    return config_logger
