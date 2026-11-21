# The Vault setup tutorial

This guide walks through a local development setup, a Bitcoin regtest deposit,
and a separate production deployment checklist. Follow the local section first;
do not use mainnet funds while learning or while the current custody gaps below
remain.

For code architecture and route behavior, also see
[core.md](./core.md), [crypto.md](./crypto.md),
[config.md](./config.md), [database.md](./database.md), and
[security.md](./security.md). For the complete prioritized list of
mainnet custody blockers, launch requirements, and release gates, see
[mainnet-readiness.md](../todo/mainnet-readiness.md).

## What this repository currently provides

- FastAPI application in `botNapi/main.py`.
- Async SQLAlchemy and PostgreSQL models/migrations.
- Public user registration and login, administrator user creation, and
  authenticated account/crypto routes.
- Bitcoin Core wallet RPC for address generation, wallet transaction scanning,
  and optional withdrawals.
- A ledger for internal transfers and chain deposit/withdrawal accounting.

This repository does not currently include Docker/Compose, a deployment
manifest, an automated Bitcoin watcher, or a full mainnet custody operations
system. The procedures below use manual commands and on-demand deposit
synchronization.

## 1. Local development prerequisites

Use a Linux/macOS shell or adapt commands for Windows PowerShell. Install:

- Python 3.10 or later (use a Python release supported by the pinned packages);
- PostgreSQL;
- Bitcoin Core for regtest;
- `curl`; and
- `jq` for the optional JSON-token shortcuts.

On Debian/Ubuntu, the base tools can be installed with:

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip postgresql postgresql-contrib curl jq
sudo systemctl enable --now postgresql
```

Install Bitcoin Core from the official
[Bitcoin Core download page](https://bitcoincore.org/en/download/). Verify the
release signatures/checksums using the official release instructions before
installing; ensure `bitcoind` and `bitcoin-cli` are from the same release. On
other operating systems, use their supported PostgreSQL/Python installation
methods and adapt the service commands below.

```bash
cd botNapi
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

On Windows PowerShell, activate with:

```powershell
.\.venv\Scripts\Activate.ps1
```

The source uses PostgreSQL-specific UUID and `CITEXT` types; SQLite is not a
drop-in development database. The initial migration creates the PostgreSQL
`citext` extension, so the migration database role must be allowed to create
that extension.

## 2. Create a local PostgreSQL database

Start PostgreSQL using your OS's service manager or package instructions. For
a local development-only database, connect as the PostgreSQL administrator:

```bash
sudo -u postgres psql
```

Then create a role and database (replace the sample password):

```sql
CREATE ROLE vault LOGIN PASSWORD 'replace-with-a-local-password';
CREATE DATABASE thevault OWNER vault;
\q
```

Use URL-encoded characters if the password contains reserved URL characters.
The application uses `postgresql+psycopg://...`.

## 3. Configure the local application

Run commands from `botNapi`; `Configs` reads `.env` relative to the process
working directory. Copy the example:

```bash
cp .env.example .env
```

Edit `.env` and set at least:

```dotenv
ENVIRONMENT=development
DEBUG=true
API_ENABLED=true
BOT_ENABLED=false

DATABASE_URL=postgresql+psycopg://vault:replace-with-a-local-password@127.0.0.1:5432/thevault
SECRET_KEY=replace-this-local-secret-with-a-random-value
ALLOWED_ORIGINS=http://localhost:3000

BITCOIN_NETWORK=regtest
BITCOIN_RPC_URL=http://127.0.0.1:18443
BITCOIN_RPC_WALLET=vault
BITCOIN_RPC_COOKIE_FILE=/run/media/reallystupid/bitcoin/regtest/regtest/.cookie
BITCOIN_MIN_CONFIRMATIONS=6
BITCOIN_BROADCAST_ENABLED=false
```

The cookie path must be readable by the API process. Keep `.env` private; it is
ignored by Git. Do not copy real production secrets into a developer machine.

`BITCOIN_NETWORK` and `BITCOIN_RPC_URL` must match. In particular, the source
default RPC URL is `http://127.0.0.1:8332` (Bitcoin mainnet's default RPC port),
while the source default network is `testnet`; set the URL explicitly for the
network you run. Regtest's usual RPC port is `18443`.

The checked-in `.env.example` includes these Bitcoin settings. Update your
local `.env` to use the same external-drive cookie path.

## 4. Start Bitcoin Core locally in regtest

The commands below use the external-drive layout described, but can easibly used with any other location:

For these examples we will use my directories.
- Bitcoin Core binaries: `/run/media/reallystupid/bitcoin/bitcoin-32.1/bin`
- Regtest data directory: `/run/media/reallystupid/bitcoin/regtest`

Bitcoin Core RPC is provided by `bitcoind`; no separate RPC server program is
needed. With regtest, Core listens on `127.0.0.1:18443` and creates a
cookie-authentication file inside the network data directory. The procedure
below keeps the installation, configuration, chain data, wallets, logs, and
cookie on the external drive; it does not use Core's default data directory in
your home folder. The app repo and its `.env` remain in the repo location.

### 4.1 Prepare and start the regtest node

Open a terminal and set the paths. Keep this terminal open for the later
commands in this tutorial, or repeat these assignments in a new terminal:

```bash
BTC_BIN=/run/media/reallystupid/bitcoin/bitcoin-32.1/bin
BTC_DATA=/run/media/reallystupid/bitcoin/regtest

test -x "$BTC_BIN/bitcoind" && test -x "$BTC_BIN/bitcoin-cli"
mkdir -p "$BTC_DATA"
test -w "$BTC_DATA"
```

The directory is dedicated to regtest, separate from the Bitcoin Core
installation. If `$BTC_DATA/bitcoin.conf` does not exist and you want to make
the RPC binding explicit, create it:

```bash
if [ ! -e "$BTC_DATA/bitcoin.conf" ]; then
  cat > "$BTC_DATA/bitcoin.conf" <<'EOF'
regtest=1
server=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
fallbackfee=0.0002
EOF
else
  printf 'Keep the existing config; verify it does not expose RPC publicly.\n'
fi
```

Do not bind RPC to `0.0.0.0` or expose port `18443` to the internet. Start
Core, explicitly selecting both regtest and the external data directory:

```bash
"$BTC_BIN/bitcoind" \
  -regtest \
  -datadir="$BTC_DATA" \
  -daemon
```

Verify the node:

```bash
"$BTC_BIN/bitcoin-cli" \
  -regtest \
  -datadir="$BTC_DATA" \
  getblockchaininfo
```

The output must include `"chain": "regtest"`. Each Core command below must use
this same `-regtest` and `-datadir="$BTC_DATA"` pair; omitting the data-dir
option may connect to or start a different installation using a directory in
your home folder.

### 4.2 Create the wallet and verify wallet RPC

Check which wallets are saved on disk and which are loaded:

```bash
"$BTC_BIN/bitcoin-cli" -regtest -datadir="$BTC_DATA" listwalletdir
"$BTC_BIN/bitcoin-cli" -regtest -datadir="$BTC_DATA" listwallets
```

If `vault` is not present in `listwalletdir`, create it:

```bash
"$BTC_BIN/bitcoin-cli" -regtest -datadir="$BTC_DATA" createwallet vault
```

If `vault` is in `listwalletdir` but not `listwallets`, load the existing
wallet instead:

```bash
"$BTC_BIN/bitcoin-cli" -regtest -datadir="$BTC_DATA" loadwallet vault
```

The `vault` wallet name must match `BITCOIN_RPC_WALLET=vault`. Verify that
wallet-scoped RPC works by requesting an address:

```bash
"$BTC_BIN/bitcoin-cli" \
  -regtest \
  -datadir="$BTC_DATA" \
  -rpcwallet=vault \
  getnewaddress
```

Find the cookie created by this node:

```bash
find "$BTC_DATA" -type f -name .cookie -print
```

For the paths above, it should be
`/run/media/reallystupid/bitcoin/regtest/regtest/.cookie`: Bitcoin Core puts
regtest network files in a `regtest/` subdirectory beneath the selected
datadir. Configure `botNapi/.env` with the matching values:

```dotenv
BITCOIN_NETWORK=regtest
BITCOIN_RPC_URL=http://127.0.0.1:18443
BITCOIN_RPC_WALLET=vault
BITCOIN_RPC_COOKIE_FILE=/run/media/reallystupid/bitcoin/regtest/regtest/.cookie
BITCOIN_MIN_CONFIRMATIONS=6
BITCOIN_BROADCAST_ENABLED=false
```

Leave `BITCOIN_RPC_USER` and `BITCOIN_RPC_PASSWORD` blank when using the
cookie. The API reads the cookie to authenticate; run the API as the same
Linux user that started Core so it can read that file. Keep the external drive
mounted while Core is running, and do not unplug it or run a second node using
the same datadir.

### 4.3 Use the interactive local Bitcoin manager

From the repository's `botNapi` directory, start the manager with:

```bash
python3 crypto/bitcoin/bitcoin_manager.py
```

The legacy `docs/start-regtest.sh` entry point launches the same manager. It
only uses Bitcoin Core binaries installed under
`crypto/bitcoin/core/`; it does not use external `PATH` or
`BITCOIN_CORE_BIN` installations. If its local binaries are absent or invalid,
it offers to install the latest official Linux release.

The manager uses the host's existing `gpg` executable (it does not install a
system package), but keeps GPG's home, keyring, agent state, temporary files,
and downloaded signer key under `crypto/bitcoin/.gpg/`; it also ignores the
host's GPG configuration. The GPG executable itself must already be available
on the host; the manager does not install or copy it. On first install it
fetches the Bitcoin Core `fanquake` signer key
from the project's `guix.sigs` repository and checks its full fingerprint
against the pin in the manager before importing it. It then verifies the
signed `SHA256SUMS` and archive digest before installation. It does not read
or write `~/.gnupg` or use `BITCOIN_CORE_GPG_KEYRING`. The downloaded Core
release and all installer scratch files remain under
`crypto/bitcoin/core/`; existing external binaries and chain data are never
removed.

Use **Select or create chain** to set up separate `regtest`, `testnet`,
`mainnet`, or `signet` data directories. By default chain data is stored under
`crypto/bitcoin/chain/<name>`; only when explicitly selected can it use a
custom directory outside `botNapi`. The chain registry always stays at
`crypto/bitcoin/chains.json`. The manager keeps RPC and peer listeners bound
to loopback and assigns non-conflicting RPC and peer ports to each chain. The
selected RPC port is shown in the chain list; use it in `BITCOIN_RPC_URL` when
connecting the API. Nodes use Bitcoin Core's local cookie authentication.

Mainnet creation and startup each require an explicit confirmation.

The menu can start and stop nodes, inspect blockchain status and logs, create,
load, unload, and delete wallets, create addresses, view wallet balances, and
mine blocks on regtest. Chain deletion requires the node to be stopped and
typing `DELETE <chain-name>`; it permanently removes that chain's data
directory, including its wallets and `bitcoin.conf`. This does not edit
`botNapi/.env` or any other chain's configuration. Wallet deletion similarly
unloads the wallet and requires typing its exact name before permanently
removing its on-disk files. The monitor shows wallet RPC balances, recent
on-chain transactions, and a 14-day text graph of received and sent BTC.
Application-only internal ledger transfers are not visible through Bitcoin
Core RPC. This manager does not configure `botNapi/.env`, run migrations, start
FastAPI, or initiate Bitcoin withdrawals; configure the API's matching
network, RPC URL, wallet, and cookie path separately.

Restart Core after adding `fallbackfee=0.0002` to `bitcoin.conf`. Regtest fee
estimation can otherwise fail for a brand-new chain even when the wallet has
funds. The fallback fee is only for the disposable regtest node. For
testnet/mainnet nodes, use an appropriate fee policy and do not copy this
regtest setting as a custody policy.

To stop Core from the command line instead of the menu:

```bash
"$BTC_BIN/bitcoin-cli" -regtest -datadir="$BTC_DATA" stop
```

## 5. Apply database migrations and start the API

With the Python environment active and `.env` configured:

```bash
python -m alembic upgrade head
python main.py
```

Alternatively, run Uvicorn from the `botNapi` directory:

```bash
uvicorn main:app --reload
```

The app must be imported with `API_ENABLED=true`; otherwise `main:app` is
`None`. The development API docs are available at
`http://127.0.0.1:8000/api/docs`; the health endpoint is
`http://127.0.0.1:8000/api/health`.

When `BOT_ENABLED=true`, the FastAPI lifespan also starts the Discord bot as a
background task. Leave it false unless a valid bot token and application ID
are configured. The API can serve without the Discord bot.

The `main.py` check runs `SELECT 1`; it does not apply or
verify all migrations. Apply migrations explicitly before testing API routes.
Confirm the service responds before continuing:

```bash
curl -sS http://127.0.0.1:8000/api/health | jq
```

Check the Bitcoin RPC server, network, configured `vault` wallet, and wallet
balance using the same settings the application reads:

```bash
python client_test.py rpc-check
```

Run this from `botNapi` with its virtual environment active and `.env` loaded.
The check is read-only. It reports an error if Bitcoin Core is stopped, the
cookie cannot be read, the configured wallet is unavailable, or the node is
not on regtest. This confirms RPC connectivity independently; the lifecycle
test below also verifies the API can use the configured wallet.

The API health endpoint now reports `environment`, `bitcoin_network`, and
`bitcoin_broadcast_enabled` along with service status. The lifecycle utility
compares these values with the local test process before it creates users or
wallet funds. Restart Uvicorn after changing development network or broadcast
settings because `Configs` is cached for the running process.

## 6. Register a user and create a BTC account

The API login endpoint expects a JSON body (not OAuth form data). With `curl`
and `jq` installed:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{
    "handle": "dev_user",
    "email": "dev@example.test",
    "password": "a-long-local-development-password"
  }'
```

Log in and store the returned bearer token for local API calls:

```bash
TOKEN="$(
  curl -sS -X POST http://127.0.0.1:8000/api/auth/token \
    -H 'Content-Type: application/json' \
    -d '{"email":"dev@example.test","password":"a-long-local-development-password"}' \
  | jq -r .access_token
)"
```

Create an account on the configured network:

```bash
ACCOUNT_ID="$(
  curl -sS -X POST http://127.0.0.1:8000/api/accounts \
    -H "Authorization: Bearer $TOKEN" \
    -H 'Content-Type: application/json' \
    -d '{"asset":"BTC"}' \
  | jq -r .id
)"
```

List it and confirm the initial `balance_cache` is zero:

```bash
curl -sS http://127.0.0.1:8000/api/accounts \
  -H "Authorization: Bearer $TOKEN" | jq
```

## 7. Generate a deposit address and test a regtest deposit

Request a fresh Bitcoin Core wallet address assigned to the account:

```bash
DEPOSIT_ADDRESS="$(
  curl -sS -X POST http://127.0.0.1:8000/api/crypto/deposit-addresses \
    -H "Authorization: Bearer $TOKEN" \
    -H 'Content-Type: application/json' \
    -d "{\"account_id\":\"$ACCOUNT_ID\"}" \
  | jq -r .address
)"
printf 'Deposit address: %s\n' "$DEPOSIT_ADDRESS"
```

Fund a second wallet and send a local test payment:

```bash
"$BTC_BIN/bitcoin-cli" -datadir="$BTC_DATA" -regtest createwallet faucet
MINER_ADDRESS="$("$BTC_BIN/bitcoin-cli" -datadir="$BTC_DATA" -regtest -rpcwallet=faucet getnewaddress)"
"$BTC_BIN/bitcoin-cli" -datadir="$BTC_DATA" -regtest generatetoaddress 101 "$MINER_ADDRESS"
"$BTC_BIN/bitcoin-cli" -datadir="$BTC_DATA" -regtest -rpcwallet=faucet sendtoaddress "$DEPOSIT_ADDRESS" 0.01
"$BTC_BIN/bitcoin-cli" -datadir="$BTC_DATA" -regtest generatetoaddress 6 "$MINER_ADDRESS"
```

The 101 generated blocks mature the coinbase funds; the additional six blocks
give the deposit the default confirmation depth. Trigger the current manual
deposit scan:

```bash
curl -sS -X POST \
  'http://127.0.0.1:8000/api/crypto/deposits/sync?asset=BTC' \
  -H "Authorization: Bearer $TOKEN" | jq
```

Check `GET /api/accounts` again; the account should show the credited BTC
amount. Deposit discovery is on-demand, not a background task. The source
wallet must know the deposit address and retain its transaction history.

For shared test coins instead of local regtest, set `BITCOIN_NETWORK=testnet`,
use a testnet node and its RPC endpoint (commonly port `18332`), and obtain
testnet coins from a reputable faucet. Never use mainnet coins for this
walkthrough.

## 8. Try an internal transfer

Create a second user and BTC account using the same signup/login steps. An
internal transfer uses the ledger only; it does not call Bitcoin Core or move
on-chain BTC:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/crypto/transfers \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{
    "source_account_id": "SOURCE_ACCOUNT_UUID",
    "destination_account_id": "DESTINATION_ACCOUNT_UUID",
    "amount": "0.001"
  }' | jq
```

Use an account with enough balance. Amounts are positive decimal BTC values
with at most 18 fractional decimal places at the route boundary. The ledger
requires the signed entries to sum exactly to zero and rejects a customer
balance below zero.

## 9. Try a local-only withdrawal

Withdrawals remain disabled by default. To test a real regtest broadcast only,
set `BITCOIN_BROADCAST_ENABLED=true` in the local `.env`, restart the API, and
submit an idempotency key:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/crypto/withdrawals \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Idempotency-Key: local-regtest-withdrawal-0001' \
  -H 'Content-Type: application/json' \
  -d '{
    "account_id": "ACCOUNT_UUID_WITH_FUNDS",
    "amount": "0.0001",
    "destination": "REGTEST_ADDRESS"
  }' | jq
```

Use only a destination generated by your regtest wallet. The route reserves
the amount in the ledger before it calls Bitcoin Core. A failure after that
reservation may leave the transaction in `needs_review`; do not retry using a
new key. Reconcile it against the wallet before taking further action. Disable
broadcast again after testing.

### Run a reconciliation

Reconciliation is an administrator-only, read-only audit. It compares BTC
account balance caches with ledger lines, credited deposit outputs with the
Bitcoin Core wallet's receive history, withdrawal records with wallet sends,
and Bitcoin Core's trusted wallet balance with customer liabilities. Each run
is saved in `reconciliation_runs`; the check does not change balances, credit
deposits, or reverse transactions.

With an administrator bearer token:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/crypto/reconciliation \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"asset":"BTC"}' | jq

curl -sS 'http://127.0.0.1:8000/api/crypto/reconciliation?asset=BTC&limit=20' \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq
```

Inspect `status`, `coverage_surplus`, and every item in `issues`. Issue codes
identify cases such as a confirmed deposit not credited, a withdrawal needing
review, an untracked wallet spend, a balance-cache mismatch, or an unbooked
miner fee. `pending_deposits` counts recognized deposits below the configured
confirmation threshold. `coverage_surplus` uses Bitcoin Core's trusted wallet
balance, excluding untrusted pending and immature funds. A negative value is a
critical wallet shortfall; a positive value is not proof that all funds are
properly accounted for. Keep the Bitcoin Core wallet dedicated to this
application.

This is an operator-triggered point-in-time check, not a scheduler or automatic
repair workflow. Run it regularly and after ambiguous withdrawals. It depends
on the configured wallet retaining the relevant transaction history and does
not resolve chain reorganizations, restore missing history, or replace
independent node monitoring and custody controls.

## 10. Run the five-user regtest client lifecycle test

`client_test.py` is a manual, serial integration test for the local API and
Bitcoin Core RPC. It is intentionally limited to `ENVIRONMENT=development`,
`BITCOIN_NETWORK=regtest`, and loopback API/RPC URLs. It creates five users
with unique test emails, logs each user in, creates one BTC account and
deposit address per user, funds those addresses from the separate
`BITCOIN_CLIENT_TEST_WALLET`, mines the configured confirmation depth, and
syncs each deposit through the API. It then sends one internal ledger transfer
from each user to the next user in a ring, verifies repeat deposit-sync doestestwall
not credit twice, and checks the final account balances.

The test creates persistent database and wallet history; it does not delete
users, accounts, transactions, or wallets afterward. Use a disposable local
development database and regtest node. Each run creates five new users rather
than reusing previous test identities.

First, make sure:

1. The `vault` wallet is loaded in the regtest node.
2. `BITCOIN_CLIENT_TEST_WALLET=client-test-faucet` is set in `botNapi/.env`.
   The test utility creates this separate wallet on the same regtest node if
   needed and loads it if it already exists.
3. The API is running from `botNapi` with `ENVIRONMENT=development`,
   `BITCOIN_NETWORK=regtest`, and the matching external-drive cookie path.
4. `python client_test.py rpc-check` succeeds.

Then run the no-withdrawal lifecycle first:

```bash
cd botNapi
source .venv/bin/activate
python client_test.py lifecycle
```

The utility asks the faucet wallet for an address, mines 101 regtest blocks
for mature test coins, sends `0.1 BTC` to each test deposit address, and mines
at least `BITCOIN_MIN_CONFIRMATIONS` blocks. It then calls the API to sync the
five deposits, makes five `0.01 BTC` internal transfers, and checks each user
has `0.1 BTC` after the transfer ring (each user sends and receives the same
amount). The script prints the created account IDs and verified balances.

### Optional: test external withdrawals

Withdrawals broadcast actual transactions on the configured network. Only
enable this for your disposable regtest node—not testnet or mainnet. Set this
in the app's local `.env`:

```dotenv
BITCOIN_BROADCAST_ENABLED=true
```

Restart the API so it loads the setting, then run:

```bash
python client_test.py lifecycle --with-withdrawals
```

The script sends `0.005 BTC` from each user's account to a fresh address in
the faucet wallet, retries each API request with the same idempotency key to
verify that it does not create a second withdrawal, mines confirmation
blocks, and checks the withdrawal txids and resulting `0.095 BTC` user
balances. Set `BITCOIN_BROADCAST_ENABLED=false` and restart the API when done.
Do not use a new idempotency key to retry an ambiguous withdrawal; inspect its
status and reconcile it first.

To also save a reconciliation report, provide an administrator token through
the environment (the token is not printed or passed as a command-line
argument):

```bash
CLIENT_TEST_ADMIN_TOKEN="$ADMIN_TOKEN" \
  python client_test.py lifecycle --with-withdrawals
```

The report is useful for surfacing unbooked miner fees and other wallet/ledger
differences. Current withdrawal accounting does not book fees separately, so a
fee-related discrepancy is expected; the test does not claim that a
reconciliation report must be clean.

This is a deterministic functional lifecycle test, not a concurrent load
benchmark and not proof of “zero issues” or production custody readiness.
Trading/exchange orders are not implemented in the application yet; the
scenario tests internal account-to-account transfers only.

## 11. Creating the first administrator

Public registration always creates a regular user. `POST /api/users` is
administrator-only, and this repository has no public admin-bootstrap route.
For local development only, promote a test user through a controlled
PostgreSQL session:

```sql
UPDATE users
SET role = 'admin'
WHERE email = 'dev@example.test';
```

Do not leave a database administration interface or SQL console exposed in
production. Production bootstrap should be a one-time operator-controlled
procedure with an audit trail and should be removed/disabled after use.

## 12. Production deployment

### Before deploying

The current application is **not ready to custody real customer mainnet
funds**. In particular, the repository does not yet provide:

- a background deposit watcher or robust chain reorganization/reversal flow;
- scheduled reconciliation, automatic discrepancy remediation, or
  reorganization recovery (an administrator-triggered read-only reconciliation
  endpoint is available);
- withdrawal approval, velocity limits, fee accounting, or a mature recovery
  process;
- robust handling for every ambiguous broadcast/network outcome;
- a hardware security module, multisignature policy, or separate signer; or
- a tested production backup/restore and incident-response procedure.

Mainnet deposits can be credited after the confirmation threshold, but the
current code does not reverse a credit if chain history changes afterward.
Withdrawal broadcasting uses a float at the JSON-RPC boundary and does not
account for miner fees as a separate ledger amount. Keep
`BITCOIN_BROADCAST_ENABLED=false` and do not accept customer funds until these
risks have been addressed and independently reviewed.

### Isolate production services

Use separate production infrastructure and secrets for:

1. A PostgreSQL database with restricted network access, encrypted backups,
   tested restore procedures, and monitoring.
2. A fully synchronized Bitcoin mainnet node with a dedicated wallet. Keep RPC
   bound to loopback or a private network accessible only to the API; never
   expose wallet RPC to the public internet.
3. An API process behind a TLS-terminating reverse proxy/WAF, with inbound
   access restricted to expected clients and administrative paths.
4. A secret store for the database URL, high-entropy JWT secret, and Bitcoin
   RPC cookie/credentials. Limit file and service-account access.
5. Centralized monitoring/alerting for API errors, DB health, node sync state,
   ledger balances, deposit backlogs, and unresolved withdrawals.

Prefer a separately controlled signer or multisignature custody design for
mainnet rather than granting the API process unrestricted wallet-spend access.
The current adapter only calls Bitcoin Core's wallet RPC; a different signer
requires a new adapter and reviewed workflow.

### Production configuration

Create a production secret-store entry or protected environment file; do not
reuse local `.env`, testnet wallets, or credentials. A starting configuration
shape is:

```dotenv
ENVIRONMENT=production
DEBUG=false
API_ENABLED=true
BOT_ENABLED=false

APP_NAME=The Vault
APP_VERSION=1.0.0
DATABASE_URL=postgresql+psycopg://vault:URL_ENCODED_PASSWORD@DB_PRIVATE_HOST:5432/thevault
SECRET_KEY=REPLACE_WITH_A_RANDOM_SECRET_OF_AT_LEAST_32_CHARACTERS
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
ALLOWED_ORIGINS=http://localhost:3000

BITCOIN_NETWORK=mainnet
BITCOIN_RPC_URL=http://127.0.0.1:8332
BITCOIN_RPC_WALLET=vault
BITCOIN_RPC_COOKIE_FILE=/secure/path/to/bitcoin/.cookie
BITCOIN_MIN_CONFIRMATIONS=6
BITCOIN_BROADCAST_ENABLED=false
```

The production config validator rejects the built-in JWT secret or secrets
shorter than 32 characters. It also rejects remote Bitcoin RPC using plain
HTTP; loopback HTTP is allowed. Keeping Core on the same host and using its
cookie file avoids remote RPC transport. The validator does not verify that
the DB, node, or wallet is ready.

The `BITCOIN_NETWORK` switch is one setting, but the network must match the
specific node, wallet, and generated addresses. Run independent processes and
databases for testnet/regtest and mainnet. Do not reuse an account or deposit
address across networks.

### Deploy and start

1. Build an immutable application artifact from a reviewed commit.
2. Install a locked dependency set. The current requirements omit Alembic and
   psycopg; include pinned compatible versions of both in the production
   deployment lockfile before rollout.
3. Start the mainnet Bitcoin node and confirm `getblockchaininfo` reports
   `"chain": "main"`, the wallet is loaded, and the node is fully synchronized.
4. Create/verify the production database, take a backup, and run migrations
   from the release artifact:

   ```bash
   cd botNapi
   python -m alembic upgrade head
   python -m alembic current
   ```

5. Start exactly the approved service command under a dedicated unprivileged
   service account. For example, behind a local TLS reverse proxy:

   ```bash
   cd botNapi
   uvicorn main:app --host 127.0.0.1 --port 8000
   ```

6. Confirm `/api/health`, API logs, DB connectivity, and node chain/network
   state without logging secrets. In production, the built-in interactive API
   docs/OpenAPI routes are disabled by the application configuration.
7. Leave withdrawal broadcasting disabled until the security, fee,
   scheduled-reconciliation, alerting, and approval controls are implemented
   and exercised in testnet. The current reconciliation endpoint is manual,
   read-only, and not a complete custody policy. Turning broadcasting on
   permits the current API path to call `sendtoaddress`.
8. Provision the initial administrator through a documented, audited
   operator-only procedure. Public signup cannot grant admin privileges.

Use your platform's service manager (for example systemd or a container
orchestrator) to restart on failure, manage environment secrets, collect logs,
and apply resource limits. No service unit or container definition is included
in this repository. Do not run debug/reload mode in production.

## 13. Release and operational checklist

- [ ] `.env` and wallet/RPC credentials are not committed or logged.
- [ ] DB and Bitcoin RPC are private, authenticated, and reachable only by
  required processes.
- [ ] `BITCOIN_NETWORK` matches the node's reported chain and deployment.
- [ ] The database is backed up; restore has been tested; migrations are current.
- [ ] The mainnet wallet is dedicated, secured, backed up, and monitored.
- [ ] Signup/admin bootstrap, authorization, rate limits, and account ownership
  have been reviewed.
- [ ] Chain deposits, duplicates, confirmations, reorg behavior, and the
  administrator-triggered reconciliation report have been tested.
- [ ] Withdrawals have approval/limits, fee treatment, idempotency/retry
  handling, signer controls, alerting, and recovery runbooks.
- [ ] Mainnet withdrawals remain disabled until a separate custody review
  explicitly approves them.

For current settings and implementation limits, see
[config.md](./config.md) and [crypto.md](./crypto.md).
