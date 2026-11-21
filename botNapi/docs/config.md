# `core/config.py` — Application settings

`Configs` is the application's Pydantic Settings model. `get_config()` is the
cached accessor used by core services, API logging, and application startup.
Configuration is read when `Configs` is constructed, so set environment
variables before starting the process.

## Loading and caching

- `SettingsConfigDict(env_file=".env", extra="ignore")` loads dotenv values
  from the process's working-directory context and ignores unrecognized keys.
- Environment variables override the `.env` file and declared defaults.
- `get_config()` uses `functools.lru_cache`; a process normally reuses one
  settings instance. Later environment changes do not reload it.
- Tests that change environment values can call `get_config.cache_clear()`
  before requesting a fresh configuration. Module-level objects created
  earlier may still hold the previous settings instance.
- Invalid typed values fail model construction; there is no silent fallback
  for declared setting values.

## Settings reference

| Name | Default | Purpose |
|---|---|---|
| `BOT_TOKEN` | `NO TOKEN HERE` | Discord bot token. |
| `APP_ID` | `123456` | Discord application ID. |
| `DATABASE_URL` | local PostgreSQL URL | SQLAlchemy async-engine URL. Replace it for the target environment. |
| `SECRET_KEY` | `insecure-dev-secret-change-me` | Signs and verifies access JWTs. Unsafe outside development. |
| `ALGORITHM` | `HS256` | JWT algorithm passed to `python-jose`. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Default access-token lifetime. |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `30` | Reserved; refresh-token flows are not implemented. |
| `ENVIRONMENT` | `development` | Environment label used for docs URLs, logging, and other startup behavior. |
| `DEBUG` | `false` | Enables diagnostic route logging and debug-level logging. |
| `APP_NAME` | `The Vault` | Application title and prefix for API/bot logger names. |
| `APP_VERSION` | `1.0.0` | FastAPI metadata and health response version. |
| `BITCOIN_NETWORK` | `testnet` | Active Bitcoin network: `testnet`, `mainnet`, `signet`, or `regtest`. |
| `BITCOIN_RPC_URL` | `http://127.0.0.1:8332` | Bitcoin Core RPC base URL. |
| `BITCOIN_RPC_USER` | empty | Bitcoin Core RPC username; use with a non-empty password. |
| `BITCOIN_RPC_PASSWORD` | empty | Bitcoin Core RPC password. |
| `BITCOIN_RPC_COOKIE_FILE` | `None` | Optional path to Bitcoin Core's RPC cookie. Takes precedence over user/password. |
| `BITCOIN_RPC_WALLET` | `vault` | Wallet path component used for wallet-scoped RPC calls. |
| `BITCOIN_CLIENT_TEST_WALLET` | `client-test-faucet` | Separate regtest wallet used by the manual five-user client lifecycle test to fund test deposits. |
| `BITCOIN_MIN_CONFIRMATIONS` | `6` | Minimum confirmations accepted by the manual deposit-sync operation; must be at least one. |
| `BITCOIN_BROADCAST_ENABLED` | `false` | Explicit opt-in required before BTC withdrawals can broadcast. |
| `ALLOWED_ORIGINS` | `http://localhost:3000` | CORS origins, as comma-separated text or JSON-array text. |
| `BOT_ENABLED` | `false` | Starts the Discord bot alongside the API, or alone when the API is disabled. |
| `API_ENABLED` | `false` | Creates and serves the FastAPI application. |
| `DATABASE_ENABLED` | `false` | Enables the startup database connectivity probe. |

The database URL default and JWT secret are development conveniences, not
production values. Use deployment secrets rather than source defaults, and
never print database URLs, bot tokens, or RPC credentials to logs.

In `ENVIRONMENT=production`, `Configs` rejects the built-in JWT secret and any
`SECRET_KEY` shorter than 32 characters. `BITCOIN_RPC_URL` is also checked:
plain HTTP is permitted only for loopback hosts (`localhost`, `127.0.0.1`, or
`::1`); remote RPC URLs must use HTTPS. These checks do not prove that the
remote certificate, Bitcoin node, wallet, or credentials are valid.

## `allowed_origins_list`

This property converts `ALLOWED_ORIGINS` to a list:

1. Trims the complete string.
2. Uses `["http://localhost:3000"]` if it is blank.
3. If the string begins with `[`, attempts `json.loads`.
4. If JSON parsing fails, falls back to comma-separated values.
5. Strips comma-separated entries and omits empty entries.

Use either:

```dotenv
ALLOWED_ORIGINS=http://localhost:3000,https://example.com
```

or:

```dotenv
ALLOWED_ORIGINS=["http://localhost:3000","https://example.com"]
```

The property returns successfully parsed JSON as-is and does not ensure that it
is a list of strings. Supply a JSON string array. A malformed bracket-prefixed
value falls back to comma splitting instead of raising a validation error.

## Network deployment switch

Choose the Bitcoin chain with one setting:

```dotenv
BITCOIN_NETWORK=testnet
```

Use `mainnet` in production and configure an isolated Bitcoin Core wallet/node
for each environment. The RPC adapter checks the node's reported chain before
wallet actions. This setting does not automatically change the RPC endpoint,
wallet, secrets, or database; deploy those separately for each environment.
See [crypto.md](./crypto.md) for node setup and custody behavior.

## Startup and usage

`core.database` builds its engine at import time from `get_config()`. API and
bot logging setup also reads the settings during application initialization.
Consequently, configure the process before importing `main`.

From `botNapi`, enable services as needed and run `python main.py`, or run
`uvicorn main:app` when serving the API. `BOT_ENABLED` and `API_ENABLED` are
independent. If both are false, the process logs a warning and exits its service
runner.

## Boundaries

`Configs` validates declared types and the production secret/RPC URL rules. It
does not:

- connect to the database or Bitcoin Core;
- verify credentials, wallet availability, or that migrations have run;
- create or rotate secrets;
- implement refresh tokens;
- ensure network/environment combinations are operationally isolated; or
- reload settings dynamically after startup.
