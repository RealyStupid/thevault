# `core/` — Core module guide

This guide inventories the application code under `botNapi/core/` and links to
the detailed reference pages. The core layer owns configuration, database
sessions, logging primitives, authentication helpers, and asset-independent
ledger rules plus the current Bitcoin implementation.

## Module inventory

| Module | Responsibility | Detailed reference |
|---|---|---|
| `core/config.py` | Pydantic `Configs`, environment loading, cached `get_config()`, network/RPC settings, and production validation. | [config.md](./config.md) |
| `core/database.py` | Process-wide async SQLAlchemy engine, session factory, model base, and request session dependency. | [database.md](./database.md) |
| `core/logging.py` | Reusable Python logger setup, format/handler options, rotation, and root capture. | [logging.md](./logging.md) |
| `core/security.py` | Password hashes, signed access JWTs, bearer user lookup, and admin dependency. | [security.md](./security.md) |
| `core/crypto/__init__.py` | Package marker for ledger types, rules, and operations; no re-exports. | [crypto.md](./crypto.md) |
| `core/crypto/schema.py` | Slotted `LedgerLine` and `LedgerTransaction` domain data classes. | [crypto.md](./crypto.md) |
| `core/crypto/exceptions.py` | Domain errors for ledger, account, asset-manager, and Bitcoin backend failures. | [crypto.md](./crypto.md) |
| `core/crypto/ledger.py` | Public `create_transaction()` facade over `LedgerService`. | [crypto.md](./crypto.md) |
| `core/crypto/service/ledger_service.py` | Balanced-ledger validation, account locking, balance cache updates, and transaction row creation. | [crypto.md](./crypto.md) |
| `core/crypto/manager.py` | Asset-manager registry, account ownership lookup, and ledger-only internal transfers. | [crypto.md](./crypto.md) |
| `core/crypto/bitcoin.py` | Bitcoin deposit-address, confirmed-deposit, and withdrawal orchestration. | [crypto.md](./crypto.md) |
| `core/crypto/reconciliation.py` | Snapshot types, report schema, and read-only Bitcoin wallet/ledger discrepancy checks. | [crypto.md](./crypto.md) |
| `core/crypto/providers/__init__.py` | Package marker for chain-provider adapters. | [crypto.md](./crypto.md) |
| `core/crypto/providers/base.py` | Structural `AssetManager` and `ChainAdapter` protocols. | [crypto.md](./crypto.md) |
| `core/crypto/providers/bitcoin_core.py` | Bitcoin Core wallet JSON-RPC adapter and active-network guard. | [crypto.md](./crypto.md) |

There is no `core/__init__.py`; `core` is imported as a namespace package in
this repository. Generated `__pycache__` files are not source modules and are
not part of the documented API.

## Request and transaction lifecycle

```text
Configs/get_config
     |                  API route
     v                     |
database engine <---- get_db() session
                           |
             +-------------+-------------------+
             |                                 |
       auth/security                    CryptoManager
                                               |
                                     per-asset manager
                                       (BitcoinManager)
                                               |
                                      ChainAdapter/RPC
                                               |
                                      LedgerService
                                               |
                                  Accounts + Transactions
                                  + TransactionLines
```

`get_db()` owns the ordinary request commit/rollback boundary. Core crypto
methods flush but generally do not commit. Bitcoin withdrawal intent is
explicitly committed before the external RPC call so the balance reservation
survives an RPC failure or timeout.

## Data and design boundaries

- Core ledger amounts are `Decimal`; lines must sum exactly to zero.
- Ledger updates lock account rows and maintain `balance_cache`, while
  transaction lines represent the accounting record.
- A system clearing account balances external chain entries; customer accounts
  are prevented from becoming negative by the ledger service.
- `CryptoManager` currently registers only `BTC`. Adding an asset requires an
  `AssetManager`, a provider adapter implementing `ChainAdapter`, supported
  account configuration, and any needed migrations.
- The Bitcoin adapter calls Bitcoin Core. Private keys remain with that wallet;
  withdrawal broadcast is disabled by default.
- Administrator-triggered reconciliation reports compare wallet history,
  cached balances, journal lines, and customer liabilities; reports are saved
  for later review and do not repair ledger data.
- Core modules do not serve HTTP themselves. Route schemas and endpoint
  behavior live in `schema/` and `api/router/`.

## Reading order

1. [setup.md](./setup.md) for a local development and production deployment
   walkthrough.
2. [config.md](./config.md) for process settings and network selection.
3. [database.md](./database.md) for session, commit, and lock behavior.
4. [security.md](./security.md) for authentication and authorization helpers.
5. [logging.md](./logging.md) for application logging setup.
6. [crypto.md](./crypto.md) for ledger operations, asset/provider interfaces,
   Bitcoin behavior, route mapping, and custody limitations.

