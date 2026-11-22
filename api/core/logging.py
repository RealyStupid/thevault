"""
Configurable application logging.

## Quick start
```
    from core.logging import LoggingConfig, configure_logging

    logger = configure_logging(
        LoggingConfig(
            name="Unified Logger",
            directory=".logs",
            filename="api.log",
            error_filename="errors.log",
            level="DEBUG",
            file_level="DEBUG",
            console_level="INFO",
            console=True,
            file=True,
            rotation_type="size",
            max_bytes=10_000_000,
            backup_count=3,
            rotation_when="midnight",
            rotation_interval=1,
            rotation_utc=False,
            rotation_at_time=None,
            delay=False,
            errors=None,
            encoding="utf-8",
            log_format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            date_format="%Y-%m-%d %H:%M:%S",
            console_stream="stderr",
            propagate=False,
            capture_root=True,
        )
    )
    logger.info("API started")
    logger.warning("A warning with context: %s", "details")
    try:
        1 / 0
    except ZeroDivisionError:
        logger.exception("An operation failed")
```
Configure each named logging manager during application startup, before
importing modules that create their loggers. In any other module, get a child
logger like this:
```
    from core.logging import get_logger

    logger = get_logger(__name__)
    logger.info("This message uses the application's configured handlers")
```
``get_logger()`` without a name returns the default application logger.
With a module name, it returns a child logger that propagates messages to the
default application logger. Call ``configure_logging()`` once for each
independently configured logger, not in every module. Set ``set_default=False``
for additional loggers so the default remains unchanged. ``capture_root=True``
also routes otherwise-propagating third-party library logs through those
handlers.

Configuration options
---------------------
* ``name`` (default ``"Unified Logger"``) selects the named Python logger.

* ``directory`` (default ``".logs"``) and ``filename`` (default ``"app.log"``)
  choose the file location. Missing parent directories are created
  automatically, and ``filename`` may itself include subdirectories.
* ``error_filename`` (default ``None``) optionally adds a second file that
  receives only ``ERROR`` and ``CRITICAL`` records, using the same rotation
  and formatting configuration as the general file.

* ``level`` (default ``logging.INFO``) is the logger-wide minimum severity.
  ``file_level`` and ``console_level`` are independent minimum severities for
  the file and console handlers. For example, ``file_level="DEBUG"`` and
  ``console_level="INFO"`` write debug messages to the file while keeping them
  off the terminal. A record must pass both the logger-wide level and its
  handler's level to be emitted. Either handler level may be ``None`` (the
  default) to use ``level``. Levels can be standard names such as
  ``"DEBUG"``, ``"INFO"``, ``"WARNING"``, ``"ERROR"``, ``"CRITICAL"``, or
  their integer values.

* ``file`` and ``console`` (both default ``True``) independently enable file
  and terminal output.

* ``rotation_type`` selects how the file is managed:

  * ``"size"`` rotates at ``max_bytes`` (default ``10_000_000``).

  * ``"time"`` rotates on a schedule controlled by ``rotation_when`` and
    ``rotation_interval``. ``rotation_when`` accepts ``"S"``, ``"M"``, ``"H"``,
    ``"D"``, ``"midnight"``, and weekdays ``"W0"`` through ``"W6"``.
    ``rotation_utc`` selects UTC scheduling; ``rotation_at_time`` optionally
    sets a local/UTC wall-clock time for midnight or weekly rotation.

  * ``"watched"`` uses ``WatchedFileHandler`` for files rotated externally
    (for example by logrotate). It detects a file replacement and reopens it;
    it does not perform rotation or retain backups itself. This mode is for
    Unix-like systems and is not appropriate on Windows.

  * ``"none"`` writes to a regular file without rotating.
  ``backup_count`` (default ``5``) is the number of old files retained by the
  built-in size- and time-based handlers. Zero disables retaining backups.
  ``rotate`` remains as a backwards-compatible boolean: when
  ``rotation_type`` is omitted, ``True`` selects ``"size"`` and ``False``
  selects ``"none"``.

  For example, daily rotation at midnight:
```
    LoggingConfig(rotation_type="time", rotation_when="midnight")
```
  For weekly rotation on Monday at 02:30 UTC, retaining four backups:
```
    from datetime import time
    LoggingConfig(
        rotation_type="time",
        rotation_when="W0",
        rotation_at_time=time(2, 30),
        rotation_utc=True,
        backup_count=4,
    )
```
  To work with an external rotator instead:
```
    LoggingConfig(rotation_type="watched")
```

* ``rotation_interval`` (default ``1``) multiplies the selected time unit;
  for example ``rotation_when="H", rotation_interval=6`` rotates every six
  hours.

* ``max_bytes`` applies to ``"size"`` mode only.

* ``delay`` (default ``False``) postpones opening the file until the first
  message is logged.

* ``errors`` (default ``None``) selects the text encoding error handler used
  when writing the log file.

* ``encoding`` (default ``"utf-8"``) selects the file encoding.

* ``log_format`` and ``date_format`` control the message and timestamp
  formatting. Their defaults are ``"%(asctime)s | %(levelname)s | %(name)s |
  %(message)s"`` and ``"%Y-%m-%d %H:%M:%S"``.

* ``console_stream`` (default ``"stderr"``) chooses ``"stderr"`` or
  ``"stdout"`` for terminal output.

* ``propagate`` (default ``False``) controls whether records are also passed
  to the root logger.

* ``capture_root`` (default ``False``) attaches these handlers to the root
  logger too, so records from other libraries can use the same destinations.
  The configured application logger does not propagate, preventing its own
  records from being handled twice.

Calling ``configure_logging`` again with the same logger name replaces only
handlers created by this module for that logger, so repeated setup does not
duplicate output or replace another named logger's handlers. Handlers owned by
other code are left untouched.
"""

from dataclasses import dataclass
from datetime import time as datetime_time
import logging
from logging.handlers import (
    RotatingFileHandler,
    TimedRotatingFileHandler,
    WatchedFileHandler,
)
from pathlib import Path
import sys
from typing import Literal


_MANAGED_HANDLER_ATTRIBUTE = "backend_managed"
_DEFAULT_LOGGER_NAME = "Unified Logger"
_DEFAULT_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
_DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_configured_logger_name = _DEFAULT_LOGGER_NAME
_root_original_level: int | None = None
_managed_handlers_by_logger: dict[str, set[logging.Handler]] = {}
_root_capture_logger_names: set[str] = set()
RotationType = Literal["size", "time", "watched", "none"]
_TIMED_ROTATION_WHEN_VALUES = {
    "S",
    "M",
    "H",
    "D",
    "MIDNIGHT",
    *(f"W{weekday}" for weekday in range(7)),
}


@dataclass
class LoggingConfig:
    """Options for :func:`configure_logging`."""

    name: str = _DEFAULT_LOGGER_NAME
    directory: str | Path = ".logs"
    filename: str = "app.log"
    error_filename: str | None = None
    level: int | str = logging.INFO
    file_level: int | str | None = None
    console_level: int | str | None = None
    file: bool = True
    console: bool = True
    rotate: bool = True
    rotation_type: RotationType | None = None
    max_bytes: int = 10_000_000
    backup_count: int = 5
    rotation_when: str = "midnight"
    rotation_interval: int = 1
    rotation_utc: bool = False
    rotation_at_time: datetime_time | None = None
    delay: bool = False
    encoding: str = "utf-8"
    errors: str | None = None
    log_format: str = _DEFAULT_FORMAT
    date_format: str = _DEFAULT_DATE_FORMAT
    console_stream: Literal["stdout", "stderr"] = "stderr"
    propagate: bool = False
    capture_root: bool = False


def _resolve_level(level: int | str) -> int:
    if isinstance(level, int):
        return level
    if isinstance(level, str):
        resolved = logging.getLevelNamesMapping().get(level.upper())
        if isinstance(resolved, int):
            return resolved
    raise ValueError(f"Invalid logging level: {level!r}")


def _create_file_handler(
    config: LoggingConfig, filename: str, rotation_type: RotationType
) -> logging.Handler:
    log_path = Path(config.directory) / filename
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if rotation_type == "size":
        return RotatingFileHandler(
            log_path,
            maxBytes=config.max_bytes,
            backupCount=config.backup_count,
            encoding=config.encoding,
            delay=config.delay,
            errors=config.errors,
        )
    if rotation_type == "time":
        return TimedRotatingFileHandler(
            log_path,
            when=config.rotation_when,
            interval=config.rotation_interval,
            backupCount=config.backup_count,
            encoding=config.encoding,
            delay=config.delay,
            utc=config.rotation_utc,
            atTime=config.rotation_at_time,
            errors=config.errors,
        )
    if rotation_type == "watched":
        return WatchedFileHandler(
            log_path,
            encoding=config.encoding,
            delay=config.delay,
            errors=config.errors,
        )
    return logging.FileHandler(
        log_path,
        encoding=config.encoding,
        delay=config.delay,
        errors=config.errors,
    )


def configure_logging(
    config: LoggingConfig | None = None, *, set_default: bool = True
) -> logging.Logger:
    """Create or configure a named logger and return it for application use.

    Configure additional named loggers with ``set_default=False`` to keep
    :func:`get_logger` resolving module names under the application logger.
    """
    global _configured_logger_name, _root_original_level

    if config is None:
        config = LoggingConfig()

    if not config.name:
        raise ValueError("Logger name must not be empty")
    if config.max_bytes < 0:
        raise ValueError("max_bytes must be zero or greater")
    if config.backup_count < 0:
        raise ValueError("backup_count must be zero or greater")
    if config.rotation_interval < 1:
        raise ValueError("rotation_interval must be greater than zero")
    if config.file and not config.filename:
        raise ValueError("filename must not be empty when file logging is enabled")
    if config.error_filename == "":
        raise ValueError("error_filename must not be empty when provided")
    if (
        config.file
        and config.error_filename is not None
        and (Path(config.directory) / config.filename).resolve()
        == (Path(config.directory) / config.error_filename).resolve()
    ):
        raise ValueError("filename and error_filename must refer to different files")
    if config.console_stream not in ("stdout", "stderr"):
        raise ValueError("console_stream must be either 'stdout' or 'stderr'")

    rotation_type = config.rotation_type
    if rotation_type is None:
        rotation_type = "size" if config.rotate else "none"
    if rotation_type not in ("size", "time", "watched", "none"):
        raise ValueError(f"Invalid rotation type: {rotation_type!r}")
    if config.rotation_when.upper() not in _TIMED_ROTATION_WHEN_VALUES:
        raise ValueError(f"Invalid time rotation interval: {config.rotation_when!r}")
    if config.rotation_at_time is not None and not isinstance(
        config.rotation_at_time, datetime_time
    ):
        raise ValueError("rotation_at_time must be a datetime.time or None")

    logger_level = _resolve_level(config.level)
    file_level = _resolve_level(
        config.level if config.file_level is None else config.file_level
    )
    console_level = _resolve_level(
        config.level if config.console_level is None else config.console_level
    )
    formatter = logging.Formatter(config.log_format, datefmt=config.date_format)
    new_handlers: list[logging.Handler] = []

    try:
        if config.file:
            file_handler = _create_file_handler(
                config, config.filename, rotation_type
            )
            file_handler.setLevel(file_level)
            file_handler.setFormatter(formatter)
            setattr(file_handler, _MANAGED_HANDLER_ATTRIBUTE, True)
            new_handlers.append(file_handler)

        if config.error_filename is not None:
            error_handler = _create_file_handler(
                config, config.error_filename, rotation_type
            )
            error_handler.setLevel(logging.ERROR)
            error_handler.setFormatter(formatter)
            setattr(error_handler, _MANAGED_HANDLER_ATTRIBUTE, True)
            new_handlers.append(error_handler)

        if config.console:
            stream = sys.stdout if config.console_stream == "stdout" else sys.stderr
            console_handler = logging.StreamHandler(stream)
            console_handler.setLevel(console_level)
            console_handler.setFormatter(formatter)
            setattr(console_handler, _MANAGED_HANDLER_ATTRIBUTE, True)
            new_handlers.append(console_handler)
    except Exception:
        for handler in new_handlers:
            handler.close()
        raise

    root_logger = logging.getLogger()
    logger = logging.getLogger(config.name)
    old_handlers = _managed_handlers_by_logger.pop(config.name, set())
    old_handlers.update(
        handler
        for handler in logger.handlers
        if getattr(handler, _MANAGED_HANDLER_ATTRIBUTE, False)
    )
    for handler in old_handlers:
        if handler in root_logger.handlers:
            root_logger.removeHandler(handler)
        if handler in logger.handlers:
            logger.removeHandler(handler)
        handler.close()

    logger.setLevel(logger_level)
    logger.propagate = config.propagate
    for handler in new_handlers:
        logger.addHandler(handler)

    if config.capture_root:
        if _root_original_level is None:
            _root_original_level = root_logger.level
        _root_capture_logger_names.add(config.name)
    else:
        _root_capture_logger_names.discard(config.name)

    _managed_handlers_by_logger[config.name] = set(new_handlers)
    active_root_handlers = {
        handler
        for logger_name in _root_capture_logger_names
        for handler in _managed_handlers_by_logger.get(logger_name, set())
    }
    for handler in root_logger.handlers[:]:
        if (
            getattr(handler, _MANAGED_HANDLER_ATTRIBUTE, False)
            and handler not in active_root_handlers
        ):
            root_logger.removeHandler(handler)
    for handler in active_root_handlers:
        if handler not in root_logger.handlers:
            root_logger.addHandler(handler)

    if _root_capture_logger_names:
        root_logger.setLevel(
            min(logging.getLogger(name).level for name in _root_capture_logger_names)
        )
    elif _root_original_level is not None:
        root_logger.setLevel(_root_original_level)
        _root_original_level = None

    if set_default:
        _configured_logger_name = config.name
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """Return the configured application logger or one of its child loggers.

    Call :func:`configure_logging` once during application startup before
    obtaining module loggers with this function.
    """
    if not name:
        return logging.getLogger(_configured_logger_name)
    if name in _managed_handlers_by_logger:
        return logging.getLogger(name)
    if name == _configured_logger_name or name.startswith(
        f"{_configured_logger_name}."
    ):
        return logging.getLogger(name)
    return logging.getLogger(f"{_configured_logger_name}.{name}")