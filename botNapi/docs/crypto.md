# `core/crypto/` — Ledger and chain managers

The crypto package separates double-entry bookkeeping from asset-specific
chain operations:

```text
API request
  -> CryptoManager.for_asset(asset)
  -> asset manager (BitcoinManager for BTC)
  -> ChainAdapter (BitcoinCoreAdapter for Bitcoin RPC)
  -> LedgerService (balanced account entries and cached balances)
```

`CryptoManager` currently registers BTC only. The interfaces are designed to
allow another asset module and provider adapter to be added without making the
shared ledger Bitcoin-specific.

## Package modules

### `core/crypto/__init__.py`

Marks and describes the package that contains ledger types, validation, and
transaction operations. It does not import or re-export crypto implementations.

### `core/crypto/schema.py`

Defines two slotted dataclasses used between API/asset managers and the ledger:

- `LedgerLine(account_id: UUID, amount: Decimal)` is one signed account
  balance change. Positive amounts credit an account; negative amounts debit
  it.
- `LedgerTransaction(lines: list[LedgerLine])` is the set of lines for one
  journal event.

These are internal domain data objects, not Pydantic HTTP request models and
not SQLAlchemy database rows. Route request/response models live in the
top-level `schema` package; persisted entities live in `models`.

All monetary amounts use `Decimal`; avoid binary floating point in ledger
calculations.

### `core/crypto/exceptions.py`

Defines domain errors, all derived from `LedgerError`:

| Exception | Meaning |
|---|---|
| `LedgerUnbalancedError` | Sum of ledger-line amounts is not exactly zero. |
| `InvalidLedgerTransactionError` | Too few lines or a transaction crosses asset/network boundaries. |
| `AccountNotFoundError` | A referenced ledger account does not exist. |
| `InsufficientFundsError` | A customer account's balance would become negative. |
| `UnsupportedAssetError` | No manager is registered for the requested asset code. |
| `BitcoinBackendError` | A Bitcoin Core RPC operation failed or returned unusable data. |

Services raise domain exceptions; route functions map selected failures to
HTTP status codes. Database exceptions remain SQLAlchemy errors and are not
reclassified as these domain errors.

### `core/crypto/ledger.py`

`create_transaction(session, tx_type, tx, *, asset, network, ...)` is the
public async function for creating a ledger event. Optional metadata includes
`status`, `blockchain_tx_hash`, `output_index`, `idempotency_key`, and
`destination`. It delegates to `LedgerService` and returns a `Transactions`
ORM instance after flushing it into the supplied session.

It does not commit the session. The caller or `get_db()` owns the transaction
boundary. Withdrawal reservation is an exception in that Bitcoin manager
explicitly commits before making an external RPC call.

### `core/crypto/service/ledger_service.py`

`LedgerService(session)` owns common database-backed ledger rules:

- `validate(tx)` requires at least two lines and a sum exactly equal to
  `Decimal("0")`.
- `get_system_account(asset, network)` finds or stages one system clearing
  account for an asset/network.
- `create_transaction(...)` locks referenced accounts ordered by ID, checks
  account existence and consistent asset/network, nets repeated lines for
  balance calculations, rejects negative non-system balances, updates
  `balance_cache`, creates a transaction header and line rows, and flushes.

The database row locks prevent concurrent ledger writes from making balance
checks from the same stale value when backed by the intended PostgreSQL
transaction. The method does not commit.

System accounts can become negative because they represent the clearing side
of external chain activity. Customer accounts cannot. Transaction lines remain
the durable accounting record; `balance_cache` is a query convenience and
should match the sum of ledger lines.

### `core/crypto/manager.py`

`CryptoManager(session, config=None, asset_managers=None)` is the asset
registry and shared internal-payment router:

- `for_asset(asset)` normalizes the code to uppercase and constructs its
  registered `AssetManager`. Default registry maps `BTC` to `BitcoinManager`.
- `get_account(account_id, user_id)` only returns an account belonging to the
  specified user; it raises `AccountNotFoundError` otherwise.
- `internal_transfer(source, destination, amount)` requires the same asset and
  network and customer accounts, then creates a balanced pair of ledger lines.
  It does not call a chain provider.
- `reconcile(asset, initiated_by_user_id)` delegates an operator-triggered
  reconciliation to the selected asset manager.

Applications can inject a mapping of asset codes to manager factories. A new
asset still needs its own `AssetManager` implementation and chain-specific
validation/accounting rules.

### `core/crypto/providers/base.py`

Defines structural `Protocol` interfaces:

- `AssetManager` describes per-asset behavior: validate a destination, create
  addresses, sync confirmed deposits, stage withdrawals, broadcast them, and
  reconcile provider state with the ledger.
- `ChainAdapter` describes lower-level provider behavior: create addresses,
  validate destinations, list wallet transactions, report wallet balances, and
  broadcast.

Protocols are not concrete services and make no network calls. Implementations
are checked structurally by Python type tooling rather than by inheriting a
base class.

### `core/crypto/providers/bitcoin_core.py`

`BitcoinCoreAdapter` implements the chain boundary using Bitcoin Core's
wallet-scoped JSON-RPC endpoint:

- Reads cookie-file authentication when `BITCOIN_RPC_COOKIE_FILE` is set;
  otherwise requires both `BITCOIN_RPC_USER` and `BITCOIN_RPC_PASSWORD`.
- Posts JSON-RPC with a 30-second timeout, validates response shape, and
  raises `BitcoinBackendError` on network, HTTP, or RPC errors.
- Calls `getblockchaininfo` before wallet operations and refuses a node whose
  reported chain does not match `BITCOIN_NETWORK`.
- Uses `getnewaddress` with `bech32`, `validateaddress`, paginated
  `listtransactions`, `getbalances`, and `sendtoaddress`.
- Requires `BITCOIN_BROADCAST_ENABLED=true` before `sendtoaddress`.

The adapter does not store or receive private keys; Bitcoin Core controls
signing. Configure RPC to be reachable only by the application, use a dedicated
wallet, and keep credentials/cookie files out of source control. The config
model rejects plain HTTP for non-loopback RPC hosts, but network isolation and
RPC authorization remain deployment responsibilities.

### `core/crypto/bitcoin.py`

`BitcoinManager` combines Bitcoin-specific chain behavior with the shared
ledger:

- Validates account asset/network against `BITCOIN_NETWORK`.
- Generates a fresh Core wallet address and persists a `CryptoAddresses` row.
- Scans wallet transaction entries for `category="receive"` entries with at
  least `BITCOIN_MIN_CONFIRMATIONS`, a known user address, a transaction ID,
  output index, and positive amount.
- Skips already-recorded `(asset, network, txid, vout)` outputs.
- Credits a user account and debits the system clearing account using the
  shared ledger.
- Validates withdrawal amounts as positive whole satoshis no greater than the
  total 21-million-BTC supply.
- Creates and commits a pending withdrawal intent (debiting the customer and
  crediting the clearing account) before broadcasting.
- Marks a successful broadcast with its returned txid. If the RPC raises
  `BitcoinBackendError`, marks the intent `needs_review` and keeps the reserved
  funds for reconciliation.
- `reconcile(initiated_by_user_id)` fetches wallet activity/balances, compares
  customer account caches to their journal lines, checks known deposit
  outpoints and withdrawals against wallet history, compares wallet BTC with
  customer liabilities, and persists the report without changing balances.

Deposit scanning is explicit/on-demand; this package does not run a background
block watcher or webhook processor. The wallet transaction list is the current
source for discovery, so the node must have the relevant wallet/address history.
An output unique constraint is the final duplicate guard; concurrent sync
requests can still race and one may surface a database uniqueness error.

The current withdrawal implementation passes BTC as a Python `float` to
Bitcoin Core RPC, while the ledger retains `Decimal`. It does not separately
account for miner fees, use an approval workflow, or resolve ambiguous RPC
timeouts automatically. Reconciliation is a manual, point-in-time check; it
does not schedule itself, repair discrepancies, or reverse deposits after a
chain reorganization. These are important production follow-ups; keep
broadcast disabled until an operational policy and reconciliation process are
ready.

### Reconciliation reports

`core/crypto/reconciliation.py` defines the account and transaction snapshots,
report/issue types, and the read-only BTC comparison logic. Every completed run
is persisted in `ReconciliationRuns` with its administrator, status, timestamp,
and JSON report. Critical discrepancies include cached balance differences,
unbalanced journal transactions, negative customer balances, confirmed
deposits not credited, credited deposits absent from wallet history,
unresolved withdrawals, wallet sends with no matching ledger withdrawal, and
trusted wallet BTC below customer liabilities. Miner fees not represented in
the ledger are reported as warnings.

`POST /api/crypto/reconciliation` runs a check, and
`GET /api/crypto/reconciliation` lists recent saved reports. Both routes require
administrator authentication. Reports include trusted, unconfirmed, and
immature wallet balances; `coverage_surplus` is the trusted BTC wallet balance
less customer ledger liabilities. Untrusted pending and immature funds are
excluded from this conservative coverage comparison. A positive surplus is not
proof of correct accounting: operational reserves, unrelated wallet funds,
fee accounting, and wallet history completeness must be considered separately.
Reconciliation never credits deposits or changes transaction status.

For local development, `python client_test.py rpc-check` verifies direct
Bitcoin Core connectivity and access to the configured wallet.
`python client_test.py lifecycle` runs a five-user sequential regtest test
using `BITCOIN_CLIENT_TEST_WALLET` as its separate funding wallet. The
lifecycle utility refuses non-development, non-regtest, or non-loopback
targets. See [setup.md](./setup.md) for what it creates and the optional
withdrawal test.

## Persistent data model

The manager uses SQLAlchemy models in `models`:

- `Accounts`: customer and system balances, asset, network, and `is_system`.
- `CryptoAddresses`: address-to-account assignment.
- `Transactions`: type, asset/network, status, chain hash/output index,
  idempotency key, destination, and timestamp.
- `TransactionLines`: signed account balance changes.
- `ReconciliationRuns`: persisted reports from administrative asset checks.

The Alembic revision
`alembic/versions/91d2a4c7e6bf_generalize_crypto_accounts_and_ledger.py`
converts the previous BTC enum columns to extensible string codes, adds
network/system-account fields, and adds transaction metadata/uniqueness
constraints. Run migrations before enabling API operations that use these
columns.

## API routes and operation routing

The routers are registered in `main.py` when `API_ENABLED=true`. All protected
routes use bearer authentication.

| Route | Behavior |
|---|---|
| `POST /api/crypto/transactions` | Unified tagged dispatcher for `deposit_address`, `deposit_sync`, `internal_transfer`, or `withdrawal`. |
| `POST /api/crypto/deposit-addresses` | Create an address for an account owned by the caller. |
| `POST /api/crypto/deposits/sync` | Manually scan and credit the caller's confirmed BTC deposits. |
| `POST /api/crypto/transfers` | Transfer between customer accounts using only ledger lines. |
| `POST /api/crypto/withdrawals` | Reserve BTC, then broadcast if enabled; requires `Idempotency-Key`. |
| `GET /api/crypto/transactions/{transaction_id}` | Read a transaction involving one of the caller's accounts. |
| `POST /api/crypto/reconciliation` | Administrator-only, read-only BTC wallet/ledger reconciliation; persists its report. |
| `GET /api/crypto/reconciliation` | Administrator-only list of recent persisted reports; accepts `asset` and `limit`. |

The generic operation body uses an `operation` discriminator. Its payloads are
documented by `DepositAddressOperation`, `DepositSyncOperation`,
`InternalTransferOperation`, and `WithdrawalOperation` in `schema`.
Asset account creation is `POST /api/accounts`; only registered manager assets
are accepted.

Routes map common domain errors to HTTP errors: invalid/unbalanced data to
422, missing or unauthorized resources to 404/403, insufficient balances and
idempotency conflicts to 409, and unavailable Bitcoin RPC to 503. Other
database errors propagate to the application's generic error handler.

## Configuration and safe operation

Set one network selector per deployment:

```dotenv
BITCOIN_NETWORK=testnet
```

Use `mainnet` in production and separate its node, wallet, credentials, and
database from development. `signet` and `regtest` are supported by the adapter.
The default is `testnet`, six confirmations, and disabled withdrawals.

Example local RPC settings:

```dotenv
BITCOIN_NETWORK=regtest
BITCOIN_RPC_URL=http://127.0.0.1:18443
BITCOIN_RPC_COOKIE_FILE=/path/to/bitcoin/.cookie
BITCOIN_RPC_WALLET=vault
BITCOIN_MIN_CONFIRMATIONS=6
BITCOIN_BROADCAST_ENABLED=false
```

For an external-drive installation, set `BITCOIN_RPC_COOKIE_FILE` to the
cookie inside the same explicit `-datadir` used by Bitcoin Core, for example
`/run/media/reallystupid/bitcoin/regtest/regtest/.cookie`. Pass `-datadir` to
both `bitcoind` and `bitcoin-cli`; otherwise Core may use its default data
directory under the current user's home directory. See [setup.md](./setup.md)
for the commands and loopback-only RPC configuration.

See [config.md](./config.md) for all settings and
[database.md](./database.md) for SQLAlchemy transaction ownership.
