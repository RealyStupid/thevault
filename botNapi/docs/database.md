# `core/database.py` — Async SQLAlchemy database

This module owns the process-wide async SQLAlchemy engine, session factory,
declarative model base, and request-scoped FastAPI database dependency.

## Import-time setup

Importing the module:

1. Calls the cached `get_config()` accessor and stores the result as `settings`.
2. Creates `engine` using `settings.DATABASE_URL`.
3. Creates `AsyncSessionLocal` bound to that engine.
4. Defines `Base`, the shared `DeclarativeBase` used by ORM models.

The engine uses `echo=False`, `pool_size=10`, `max_overflow=20`, and
`pool_pre_ping=True`. SQL statements are not echoed automatically; the pool can
grow beyond its base size under load, and pre-ping helps detect stale pooled
connections. The URL and installed database driver must work with SQLAlchemy's
async engine. Constructing the engine does not establish a connection or prove
the database is reachable.

## Public objects

### `engine`

The application-wide `AsyncEngine`. `main.py` optionally uses it for a startup
`SELECT 1` probe when `DATABASE_ENABLED=true`. The application lifespan
currently does not dispose the engine on shutdown; a long-running process
reuses its pool for its lifetime.

Do not create a new engine per request. A separate process, such as Alembic,
owns and disposes its own migration engine.

### `AsyncSessionLocal`

An `async_sessionmaker` configured with:

- `class_=AsyncSession`;
- `expire_on_commit=False`;
- `autocommit=False`; and
- `autoflush=False`.

Pending ORM changes are not automatically flushed before every query. Explicit
`flush()` calls are used by ledger and create operations where database
generated identifiers or constraints are needed. Constraints and SQL errors
may still be raised by `flush()` or `commit()`.

### `Base`

All application ORM models inherit from this declarative base. Alembic reads
`Base.metadata`; it imports `models` in its environment so the model tables are
registered before migration comparison.

### `get_db()`

An async-generator dependency for route sessions:

```python
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db

async def route(session: AsyncSession = Depends(get_db)):
    ...
```

For each request using the dependency, it:

1. Opens `AsyncSessionLocal()` in an async context manager.
2. Yields that session to the route.
3. Commits after normal completion.
4. Rolls back and re-raises if an `Exception` propagates through the yield.
5. Closes the session when the context exits.

The dependency doesn't catch `BaseException` subclasses such as process
interrupts, retry database operations, or translate SQL errors to HTTP errors.
If route code catches and suppresses a write error, the dependency may see
normal completion. Do not report a write as successful after suppressing such
an error.

Some crypto operations explicitly commit because an external Bitcoin RPC call
must happen only after a withdrawal reservation has been persisted. A later
dependency commit does not undo that already committed reservation.

## Transaction and concurrency notes

- Each dependency use gets a distinct session. A session must not be used by
  concurrent async tasks.
- Ledger writes lock affected account rows in UUID order, validate the
  resulting balances, update `balance_cache`, and add transaction lines before
  flushing.
- These row locks require an active database transaction and appropriate
  database support. The code targets PostgreSQL.
- Balance caches are derived from ledger entries; do not edit them directly
  outside a properly balanced ledger transaction.
- `get_db()` does not run Alembic migrations or call `metadata.create_all()`.
- A successful startup `SELECT 1` proves connectivity for that query only; it
  does not prove that the expected schema or migration revision exists.

## Troubleshooting

1. Set `DATABASE_URL` before importing application modules.
2. Check async dialect and driver availability for the selected database URL.
3. Verify host, port, credentials, database existence, and network access
   without printing the URL (it may contain secrets).
4. Run Alembic migrations and inspect the recorded revision.
5. Inspect the original flush/commit exception; this module deliberately lets
   database errors propagate.

See [config.md](./config.md) for URL configuration and
[crypto.md](./crypto.md) for ledger transaction behavior.
