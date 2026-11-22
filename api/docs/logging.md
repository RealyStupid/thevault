# `core/logging.py` — Named application loggers

This module provides `LoggingConfig`, `configure_logging()`, and
`get_logger()` for setting up named Python loggers with optional console, file,
error-only, rotation, and root-capture handlers.

## Basic use

```python
from core.logging import LoggingConfig, configure_logging, get_logger

configure_logging(
    LoggingConfig(
        name="Application API",
        directory=".logs/api",
        filename="general.log",
        error_filename="errors.log",
        rotation_type="time",
        rotation_when="midnight",
        backup_count=3,
    )
)

logger = get_logger(__name__)
logger.info("Service ready")
```

Configure an application logger once during process startup. Modules should
obtain child loggers with `get_logger(__name__)`, not reconfigure handlers
themselves. Additional independent loggers can be configured with
`set_default=False`.

## Project logging adapters

`api/logging_setup.py` calls `configure_logging()` using the cached app config:

- name: `<APP_NAME> API`;
- files: `.logs/api/general.log` and `.logs/api/errors.log`;
- level: `DEBUG` when `DEBUG=true`, otherwise `INFO`;
- console: enabled only when `ENVIRONMENT=development`;
- rotation: daily at midnight, with three backups;
- propagation: disabled.

It also replaces handlers on `uvicorn`, `uvicorn.error`, and `uvicorn.access`
with the API logger's handlers and disables their propagation.

`bot/logging_setup.py` configures `<APP_NAME> BOT`, writes to
`.logs/bot/general.log` and `.logs/bot/errors.log`, disables console and
propagation, and attaches the bot handlers to the `discord` logger. The bot and
API adapters are outside `core/`; they demonstrate how the generic logging
manager is used in this application.

## `LoggingConfig`

`LoggingConfig` is a dataclass. Current fields and defaults:

| Field | Default | Description |
|---|---|---|
| `name` | `"Unified Logger"` | Python logger name; must not be empty. |
| `directory` | `".logs"` | Base directory for file paths. |
| `filename` | `"app.log"` | General file name; may include subdirectories and is required when `file=True`. |
| `error_filename` | `None` | Optional second file restricted to `ERROR` and `CRITICAL`. |
| `level` | `logging.INFO` | Logger-wide threshold. |
| `file_level` | `None` | File-handler threshold; defaults to `level`. |
| `console_level` | `None` | Console-handler threshold; defaults to `level`. |
| `file` | `True` | Create the general file handler. |
| `console` | `True` | Create the console handler. |
| `rotate` | `True` | Legacy selector; applies only when `rotation_type` is `None`. |
| `rotation_type` | `None` | `"size"`, `"time"`, `"watched"`, or `"none"`; default resolves from `rotate`. |
| `max_bytes` | `10_000_000` | Size-rotation threshold; must be non-negative. |
| `backup_count` | `5` | Number of retained rotated files; must be non-negative. |
| `rotation_when` | `"midnight"` | Timed-rotation interval string; validated for every mode. |
| `rotation_interval` | `1` | Positive multiplier for timed rotation. |
| `rotation_utc` | `False` | Use UTC for timed rotation. |
| `rotation_at_time` | `None` | Optional `datetime.time` for midnight/weekly schedules. |
| `delay` | `False` | Delay opening a file until first log emission. |
| `encoding` | `"utf-8"` | File encoding. |
| `errors` | `None` | File encoding error policy. |
| `log_format` | timestamp/level/name/message | `logging.Formatter` format. |
| `date_format` | `"%Y-%m-%d %H:%M:%S"` | Timestamp format. |
| `console_stream` | `"stderr"` | `"stdout"` or `"stderr"`. |
| `propagate` | `False` | Whether named logger records propagate to ancestors. |
| `capture_root` | `False` | Also attach managed handlers to the root logger. |

Levels accept integer logging levels or case-insensitive standard names such as
`DEBUG`, `INFO`, `WARNING`, `ERROR`, and `CRITICAL`. Invalid names raise
`ValueError`.

### Handler and rotation behavior

- `"size"` uses `RotatingFileHandler` with `max_bytes` and `backup_count`.
- `"time"` uses `TimedRotatingFileHandler`. `rotation_when` accepts `S`, `M`,
  `H`, `D`, `midnight`, or `W0` through `W6`; weekdays are case-insensitive.
  `rotation_interval` must be at least one.
- `"watched"` uses `WatchedFileHandler`, intended for external rotation on
  Unix-like systems. It does not rotate or retain backups itself.
- `"none"` uses an ordinary `FileHandler`.
- If `rotation_type` is omitted, `rotate=True` means `"size"` and `False`
  means `"none"`.
- Parent directories are created automatically. The general and error
  filenames must not resolve to the same file.
- `error_filename` gets only errors and critical messages. It uses the same
  rotation and formatter configuration.
- A record must pass both the logger-level and handler-level filters.

### Validation and setup errors

`configure_logging()` validates names, levels, filenames, rotation settings,
and stream selection before attaching handlers. File and directory errors are
raised to the caller. If handler creation fails partway through, already-created
handlers are closed.

Reconfiguring a logger removes and closes only handlers marked as managed by
this module. Other handlers on that logger are left in place. Root-capture
handlers are tracked across configured loggers; the original root level is
restored when no configured logger still captures root records.

Be careful with `capture_root=True`: a record may be emitted more than once if
it is handled by both a named logger and root, or if other code attaches the
same handler independently. Root capture does not change the named logger's
`propagate` setting.

## `configure_logging(config=None, *, set_default=True)`

Creates handlers and configures the logger named by `config.name`. With no
config it uses `LoggingConfig()` defaults. It returns the `logging.Logger`.

`set_default=True` (the default) makes this logger the base for future
`get_logger()` calls. Set it to `False` for additional destinations so normal
module loggers remain under the application logger.

## `get_logger(name=None)`

- `get_logger()` and `get_logger("")` return the configured application logger.
- A name equal to that logger or prefixed by `<configured-name>.` is used as-is.
- Other names are prefixed by `<configured-name>.`; e.g. `get_logger("core.db")`
  resolves to `Application API.core.db` when that is the configured root.
- A logger name already independently configured by this manager is returned
  as-is.

Logger instances remain Python logger objects if configuration later changes;
their handlers and propagation may change during reconfiguration.
