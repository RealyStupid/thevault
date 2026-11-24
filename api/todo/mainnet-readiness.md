# Mainnet Readiness: Required Work and Release Gates

**Status: NOT READY to custody real mainnet funds.**

This is a codebase-specific readiness checklist for the current repository,
reviewed on 2026-11-21. It is an engineering assessment, not a security
certification, financial audit, or legal opinion. A checked box means the work
has been implemented, tested, documented, and independently reviewed; it does
not mean that a proposal or deployment intention exists.

The application currently provides a FastAPI API, PostgreSQL ledger, Bitcoin
Core wallet RPC adapter, manually triggered deposit synchronization, and
operator-triggered reconciliation. Mainnet withdrawal broadcasting is off by
default, but the current configuration can enable the withdrawal endpoint. Do
not accept customer funds or enable mainnet broadcasting until all **P0**
items and the release gates in this document are closed.

This checklist is deliberately broader than code changes. A custodial service
also needs secure infrastructure, trained operators, tested recovery
procedures, independent review, and jurisdiction-specific legal/compliance
decisions. Do not treat this document as a substitute for any of those.

## What was reviewed

The review covered tracked application source, API routes, config and
environment example, SQLAlchemy models, Alembic migrations, tests, regtest
client test, and the existing developer/security/setup documentation. Relevant
starting points include [the application entry point](../main.py),
[configuration](../core/config.py), [the crypto API](../api/router/crypto.py),
[the Bitcoin manager](../core/crypto/bitcoin.py), [the Bitcoin Core
adapter](../core/crypto/providers/bitcoin_core.py), [the ledger
service](../core/crypto/service/ledger_service.py), [the model
definitions](../models/__init__.py), and [production setup
guidance](./setup.md).

No local `.env`, wallet files, database contents, or log files were opened for
this review. Deployment infrastructure that is not checked into the repository
cannot be certified from source inspection. Items that depend on the target
operator, jurisdiction, or production topology are explicitly called out below.

## Severity and completion rules

- **P0 — custody blocker:** must be complete before accepting mainnet customer
  deposits or allowing customer withdrawals.
- **P1 — production-launch blocker:** must be complete before the public
  production service handles customer accounts or funds.
- **P2 — ongoing assurance:** must be operational before launch and maintained
  throughout service life.

For each item, retain evidence: merged change, automated test, configuration or
runbook, and named reviewer/approver as appropriate. Do not mark an item done
because a regtest happy-path test passed.

## P0 — custody blockers

### 1. Fail closed on production configuration

The current validator enforces a minimum JWT-secret length and rejects remote
plain-HTTP Bitcoin RPC, but it does not enforce a safe production profile.
Production startup must fail before serving routes unless all required
conditions are met.

- [X] Require an explicit production environment and reject `DEBUG=true`.
- [X] Require `API_ENABLED=true`; require
  `BOT_ENABLED=false` unless the bot is separately designed, deployed, and
  reviewed.
- [X] Require `BITCOIN_NETWORK=mainnet` in the mainnet release. Verify the
  connected node reports Bitcoin Core chain `"main"` before any address,
  deposit, withdrawal, or reconciliation operation. Check node synchronization
  and tip freshness as well; the adapter currently checks the network name but
  not whether the node is fully synchronized.
- [ ] Keep `BITCOIN_BROADCAST_ENABLED=false` as an enforced production
  safeguard until the withdrawal design below is approved. Enabling it must
  require a deliberate, audited operational change—not just an environment
  typo.
- [X] Reject source-code defaults and placeholders for the database URL,
  JWT secret, RPC configuration, wallet name, and allowed origins. The current
  config has a built-in local database URL and development JWT secret.
- [X/!] Require a high-entropy secret from an approved secrets manager. A
  character-count check alone does not establish entropy. Define a rotation
  procedure and a safe way to invalidate affected sessions.

  **rotation is defined just need a way to make the session key switching!**

- [X] Require exactly one valid Bitcoin RPC authentication method: readable,
  correctly permissioned cookie file, or a complete RPC credential pair. Fail
  at startup rather than waiting for the first customer request.
- [X] Validate that the configured production wallet is the approved dedicated
  wallet and that `BITCOIN_CLIENT_TEST_WALLET` cannot be used in production.
- [ ] Validate CORS input as a list of explicit production origins; reject
  localhost, malformed JSON values, and wildcard origins in production.
- [ ] Require HTTPS at the public edge, configure proxy trust narrowly, and
  ensure the application cannot be reached around the TLS-terminating proxy.
- [ ] Add production configuration tests that prove each unsafe setting causes
  a startup failure.

**Evidence in this repository:** see [the config model](../core/config.py),
[startup and health behavior](../main.py), and [.env.example](../.env.example).
The public API health route currently returns `"ok"` without checking database
or Bitcoin readiness, and a failed optional startup database probe is logged
but does not stop startup.

### 2. Replace the single-process hot-wallet signing trust model

The API process can call Bitcoin Core wallet RPC, including `sendtoaddress`.
Compromise of that process, its host, or its RPC credentials can therefore
become a loss of wallet funds.

- [ ] Decide and document the custody architecture, threat model, hot-wallet
  exposure limit, cold-storage policy, key ownership, and recovery authority.
- [ ] Prefer a separately controlled signer or multisignature policy with
  independent approval/signing controls. Do not give the public API process
  unrestricted spend authority.
- [ ] If any hot wallet remains, set a strict maximum balance and sweep/
  replenishment policy; define who may change those limits and require
  independent approval.
- [ ] Restrict wallet RPC to the minimum required hosts and operations. Keep it
  off the public internet; use host/network firewall rules, least-privilege
  service accounts, protected cookie/credential files, and auditable access.
- [ ] Separate production node, wallet, credentials, database, and secrets
  from all development, test, and regtest environments.
- [ ] Document encrypted key/wallet backups, restoration drills, key rotation,
  lost-key response, compromised-host response, and emergency fund movement.
- [ ] Independently review the signer integration and conduct a witnessed
  recovery exercise before funding the wallet.

**Evidence in this repository:** [the Bitcoin Core adapter](../core/crypto/providers/bitcoin_core.py)
uses wallet RPC. No separate signer, HSM, multisignature policy, or key
recovery implementation is present in the tracked application.

### 3. Complete and constrain the withdrawal lifecycle

At present an authenticated user who owns an account can request a withdrawal;
when broadcasting is enabled, the application reserves the amount and calls
the wallet. Idempotency helps with a repeated request but is not a full
withdrawal control or recovery system.

- [ ] Add configurable per-transaction, daily, and rolling-period limits,
  account risk checks, destination policies, velocity checks, and appropriate
  fraud/abuse review.
- [ ] Require step-up authentication and a separately authorized approval for
  risky or high-value withdrawals. Enforce separation of duties for
  administrators and operators.
- [ ] Define how the customer amount, network fee, service fee, change, and
  wallet accounting are represented. Book miner fees explicitly and reconcile
  them; do not silently absorb them in the system account.
- [ ] Replace the `float` amount at the RPC boundary with an exact,
  satoshi-based representation and test smallest/largest supported values.
- [ ] Implement a durable state machine with documented allowed transitions,
  including reservation, approval, signing, broadcast, confirmation, failure,
  cancellation, replacement, and manual-review states. Enforce state
  transitions in code and database constraints.
- [ ] Make withdrawal creation and idempotency concurrency-safe. Scope keys
  appropriately, persist a request fingerprint, and handle simultaneous
  submissions without an unhandled database error or duplicate spend.
- [ ] Make external side effects recoverable across crashes. Persist an
  outbox/job or equivalent state before broadcast and safely resume work after
  restart.
- [ ] Resolve ambiguous timeouts by querying the wallet/node and matching the
  persisted operation; never tell an operator to retry with a new key until
  the original outcome is known.
- [ ] Track transaction confirmation depth and canonical-chain status. Define
  handling for mempool eviction, replacement-by-fee, conflicts, reorgs, and
  transactions that remain unconfirmed.
- [ ] Add an operator queue and audited tools to review, resolve, release, or
  reverse stuck reservations. No manual database edits should be required for
  ordinary recovery.
- [ ] Test approved, rejected, duplicate, concurrent, insufficient-funds,
  fee-change, signer failure, RPC timeout-before-send, timeout-after-send,
  process crash, replacement, reorg, and recovery cases against regtest and
  testnet.

**Evidence in this repository:** see [withdrawal routing](../api/router/crypto.py),
[intent and broadcast handling](../core/crypto/bitcoin.py),
[provider broadcast behavior](../core/crypto/providers/bitcoin_core.py), and
[withdrawal request validation](../schema/__init__.py). Current unresolved
intents are marked `needs_review`; no automated resolver or confirmation
worker is present.

### 4. Build a durable deposit watcher and reorganization-safe crediting

Deposits are currently discovered only when a user calls the sync endpoint;
the application scans Bitcoin Core wallet transaction history and credits
known outputs after a configured confirmation threshold. The code does not
reverse a credited deposit after a chain reorganization.

- [ ] Add a continuously running, restartable scanner with durable cursor/checkpoint
  state, backfill, retry, and operational backlog metrics. Do not rescan all
  wallet history from the beginning on every user request.
- [ ] Persist transaction output identity and canonical-chain evidence such as
  block hash/height, confirmation state, and observation time; validate the
  output amount, address ownership, network, and outpoint before crediting.
- [ ] Define deposit confirmation policy by risk and value. Treat unconfirmed
  funds as unavailable unless an explicitly approved risk policy says
  otherwise.
- [ ] Detect conflicting transactions and reorganizations. Reverse/hold
  affected credits using new balanced, append-only ledger events; never edit
  or delete the original journal entries.
- [ ] Make synchronization safe under concurrent requests, worker retries,
  process restarts, wallet rescans, and duplicate/out-of-order observations.
  Translate uniqueness races into idempotent outcomes.
- [ ] Define dust/minimum-deposit treatment, unsupported script/address
  handling, misdirected deposits, abandoned deposits, and customer
  notification.
- [ ] Verify Bitcoin Core wallet history coverage and recovery behavior after
  restore or rescan. Define node pruning/indexing requirements based on the
  implementation.
- [ ] Test late discovery, repeated discovery, pagination, database outage,
  worker crash, rescan, conflicting spend, RBF, confirmation threshold, and
  shallow/deep reorg scenarios.

**Evidence in this repository:** see [deposit syncing](../core/crypto/bitcoin.py)
and [the manual deposit endpoint](../api/router/crypto.py). Deposit
synchronization is on-demand, and a reorg reversal workflow is not present.

### 5. Make the ledger and transaction records production-grade

The ledger has useful foundations: balanced signed lines, PostgreSQL row
locking, asset/network checks, and prevention of negative customer balances.
Those application-level checks alone are not sufficient for a durable custody
ledger.

- [ ] Define a single BTC unit policy (integer satoshis or exact decimals) and
  enforce it consistently on deposits, internal transfers, withdrawals, fees,
  reversals, and persistence. Internal-transfer input currently permits more
  decimal places than a satoshi.
- [ ] Add database constraints for allowed transaction types/statuses,
  positive/negative amount rules where applicable, asset/network consistency,
  system/customer account invariants, and address/account/user ownership.
- [ ] Make journal headers and lines append-only for the runtime database role.
  Correct mistakes with balanced compensating entries; prevent routine
  updates/deletes and retain an auditable administrative exception process.
- [ ] Define account lifecycle (open, frozen, closed), user closure/deletion,
  dormant balances, legal retention, and how historical ledger integrity is
  preserved. Do not let ORM cascade behavior erase financial records.
- [ ] Record the initiating customer, approving operator(s), request source,
  idempotency key/fingerprint, and relevant policy decision on every
  money-moving event.
- [ ] Handle duplicate account/user creation and system clearing-account
  creation races. Return safe conflict outcomes instead of uncaught database
  errors.
- [ ] Add explicit transaction-level idempotency and uniqueness handling for
  deposits and withdrawals; test behavior under concurrent PostgreSQL
  transactions.
- [ ] Establish a policy for system clearing-account balances and reconcile
  them to chain assets, liabilities, fees, and operational reserves.
- [ ] Keep `balance_cache` derived from journal rows and run an independent
  periodic check. Restrict direct SQL access and alert on any mismatch.
- [ ] Test accounting invariants after every transaction class, including
  internal transfers, deposit credits, withdrawals, fees, reversals, and
  failed/aborted operations.

**Evidence in this repository:** see [ledger validation and row locking](../core/crypto/service/ledger_service.py),
[internal transfer logic](../core/crypto/manager.py), [request
schemas](../schema/__init__.py), and [database models](../models/__init__.py).
For example, the service locks affected account rows, but account creation
and first-time system-account creation still need explicit concurrent-failure
handling and production tests.

### 6. Upgrade reconciliation into an independent, actionable control

The current reconciliation is an administrator-triggered snapshot. It compares
ledger data with the configured wallet's history and balances; it does not
repair balances, run on a schedule, or prove that wallet history is complete.

- [ ] Schedule automatic reconciliation and alert on missed runs, provider
  errors, critical discrepancies, shortfalls, unresolved withdrawals, and
  growing deposit backlog.
- [ ] Verify chain data against a fully synchronized, monitored node and
  independently validate critical balances/transactions. Do not rely on one
  application wallet-history response as the only evidence.
- [ ] Detect and classify reorgs, stale node tips, missing/pruned history,
  untracked wallet spends, replacement transactions, fee outputs, and
  migrations that changed historical representations.
- [ ] Make report status/severity policy explicit; warnings must not be
  mistaken for a clean run. Record who reviewed and resolved each issue,
  evidence, decision, and compensating ledger action.
- [ ] Preserve reports and operator decisions in tamper-evident audit storage
  with retention controls. Protect reconciliation endpoints and reports as
  sensitive operational data.
- [ ] Test clean and discrepant balances, fees, missing history, unknown
  spends, wallet shortfall, reorgs, duplicate entries, bad provider responses,
  and report persistence/review.

**Evidence in this repository:** see [reconciliation routes](../api/router/crypto.py),
[snapshot construction](../core/crypto/bitcoin.py), [report
rules](../core/crypto/reconciliation.py), and [the documented
limitations](./crypto.md).

## P1 — required before public production launch

### 7. Harden identity, authorization, and account lifecycle

- [ ] Add rate limiting, credential-stuffing protection, abuse monitoring, and
  safe lockout/backoff to registration and login.
- [ ] Add verified email/contact methods, secure password reset/change, and
  account recovery. Define account suspension/freeze behavior.
- [ ] Add MFA or equivalent step-up authentication for administrators and
  sensitive customer operations; require re-authentication for security
  changes.
- [ ] Add logout/revocation and refresh-token/session management if needed.
  Define token lifetime, device/session inventory, compromise response, and
  signing-key rotation. Use stable user IDs as token subjects and validate
  issuer/audience/expiry claims and a fixed allowed algorithm policy.
- [ ] Remove identity-existence, password-length, or password-verification
  diagnostics from responses and logs in any shared environment. The current
  login route includes these in debug output, and `DEBUG=true` also raises the
  SQLAlchemy engine log level.
- [ ] Define an audited, one-time initial-admin bootstrap. Add least-privilege
  roles for support, finance, security, and system administration; avoid
  shared administrator accounts.
- [ ] Apply authorization tests to every route and object identifier. Keep
  cross-user data inaccessible except for explicitly approved payment flows
  and operator roles.
- [ ] Maintain immutable admin/audit events for login/security changes,
  account freezes, user administration, reconciliation, approvals, and
  operational configuration changes.

**Evidence in this repository:** see [auth routes](../api/router/auth.py),
[token and role dependencies](../core/security.py), [user
routes](../api/router/users.py), and [the current security
reference](./security.md). Refresh-token duration is configured but refresh
flows are not implemented.

### 8. Harden the HTTP service and prevent unsafe exposure

- [ ] Deploy behind a maintained TLS reverse proxy/WAF with restricted
  ingress, explicit trusted-proxy settings, request and connection timeouts,
  request-size limits, and rate limits.
- [ ] Add production Host validation and a reviewed security-header policy.
  Confirm HSTS is sent only under the intended HTTPS deployment and that
  proxies cannot be bypassed.
- [ ] Keep docs/OpenAPI disabled in production regardless of `DEBUG`; fail
  startup if debug mode is enabled. Avoid returning internal/provider error
  details to clients.
- [ ] Validate CORS origins strictly and use the minimum required methods and
  headers. Do not rely on CORS as authorization.
- [ ] Review all request/response fields for secrets, personal data, balances,
  and operational information. Keep authorization headers, passwords,
  cookies, RPC credentials, and full database URLs out of logs.
- [ ] Verify debug configuration cannot emit SQL statements or bound
  parameters in production; currently `main.py` sets the SQLAlchemy engine
  logger to INFO when `DEBUG` is true.
- [ ] Separate liveness from readiness. Readiness must reflect migrations,
  DB connectivity, Bitcoin node chain/sync/wallet state, and required workers;
  do not expose sensitive internal details in a public health response.
- [ ] Test error handling, malformed input, overload, dependency outages,
  authentication failures, and graceful shutdown.

**Evidence in this repository:** see [middleware, startup, and health
route](../main.py), [CORS parsing](../core/config.py), and [HTTP
request schemas](../schema/__init__.py).

### 9. Secure and operate PostgreSQL

- [ ] Use a managed or hardened PostgreSQL deployment on a private network
  with TLS, encryption at rest, firewall rules, monitored storage, and
  tested point-in-time recovery.
- [ ] Use a least-privilege runtime database role separate from the migration
  role. The runtime role must not own the schema or be able to alter/drop
  financial tables.
- [ ] Decide and enforce data retention, customer-data encryption, backup
  encryption/key custody, and restoration objectives. Exercise a restore into
  an isolated environment before launch.
- [ ] Test all migrations against an empty database and representative
  historical data. Review locks, duration, table rewrites, extension
  privileges, compatibility with rolling deployment, and rollback/forward
  recovery before production use.
- [ ] Treat financial migrations as forward-only unless a tested, safe
  rollback exists. The initial downgrade drops tables; do not use it as a
  production rollback plan.
- [ ] Add database connection/TLS validation and fail startup on a missing
  schema or unexpected migration revision.
- [ ] Size connection pools for the number of workers and replicas; the
  current engine has fixed pool settings. Dispose the engine on application
  shutdown and test worker restart behavior.
- [ ] Establish data-access audit logging and alerting. Restrict production
  shell, SQL consoles, backups, and support access.

**Evidence in this repository:** see [database engine/session
setup](../core/database.py), [Alembic environment](../alembic/env.py), and
[migration revisions](../alembic/versions/).

### 10. Create reproducible builds and automated delivery checks

- [ ] Add a maintained lockfile with hashes or an equivalent reproducible
  dependency lock, including the actual runtime/migration drivers. The current
  [requirements file](../requirements.txt) omits Alembic and `psycopg`, which
  the [setup guide](./setup.md) says must be installed separately.
- [ ] Remove unused or duplicate dependencies after import/use review; scan
  the resolved dependency tree for known vulnerabilities and define an update
  cadence.
- [ ] Declare and test supported Python versions. The setup guide says Python
  3.10+ while the repository does not include a CI version matrix.
- [ ] Add CI for formatting/linting, typing, unit tests, API tests, migrations,
  dependency/security scanning, and a clean PostgreSQL + regtest integration
  run.
- [ ] Build an immutable artifact from a reviewed commit; generate an SBOM,
  sign/provenance the artifact, and define promotion/rollback procedures.
- [ ] Add staging that mirrors production topology but uses isolated
  testnet/regtest keys, wallets, database, secrets, and limits.
- [ ] Require a documented release checklist, peer review, operational
  approval, and custody/security signoff for changes that affect balances,
  authorization, signing, or production configuration.

**Evidence in this repository:** tracked files include focused unit tests and
a manual client test, but no tracked CI workflow, container image, deployment
manifest, or service unit was found. The manual [five-user client
test](../client_test.py) is sequential, leaves data behind, and is not a load
or production-readiness test.

### 11. Build production deployment and operator runbooks

- [ ] Create reviewed deployment definitions for API, node, database, scanner,
  reconciliation worker, and signer, with clear process boundaries and
  resource/network policies.
- [ ] Run as dedicated unprivileged service identities. Set filesystem
  permissions, read-only application filesystems where practical, limits,
  restart policy, secret injection, patch process, and host hardening.
- [ ] Keep production API ingress, database ingress, node P2P, Bitcoin RPC,
  signer interface, and admin access on distinct, documented network paths.
- [ ] Run a dedicated, fully synchronized Bitcoin mainnet node. Monitor
  reported chain, tip age, IBD/sync progress, peer count, disk, wallet
  availability, RPC errors, and software version. Define safe upgrade and
  emergency rollback processes.
- [ ] Document wallet initialization, backup/restore, address generation,
  deposit scanning, fee handling, withdrawal approvals, emergency stop,
  node/database recovery, and customer communications as runbooks.
- [ ] Define on-call ownership, severity levels, escalation paths, incident
  commander, evidence preservation, breach notification, and post-incident
  review.
- [ ] Set service-level objectives and alert thresholds for API latency,
  authentication failures, queue/backlog age, RPC availability, reconciliation
  age/discrepancies, database health, and wallet coverage.
- [ ] Centralize protected, structured logs and metrics; set retention,
  access, redaction, clock synchronization, and audit requirements. The
  current log adapters write local rotating files and do not implement
  monitoring/alert delivery.
- [ ] Test backup restore, node rebuild/rescan, database failover, signer
  outage, loss of a host/region, and emergency withdrawal freeze.

**Evidence in this repository:** [production setup guidance](./setup.md)
describes expected infrastructure but explicitly notes that deployment
definitions are not included.

### 12. Prove behavior with production-relevant tests and independent review

- [ ] Add API integration tests for registration/login, ownership, admin
  authorization, accounts, deposits, transfers, withdrawals, idempotency, and
  transaction visibility using real PostgreSQL semantics.
- [ ] Add provider contract tests with mocked RPC for every malformed response,
  HTTP/RPC error, timeout, auth failure, wrong network, stale node, missing
  wallet, and concurrent/retried call.
- [ ] Add automated migration upgrade tests, including populated old schema,
  migration failure recovery, and forward-compatible rollout.
- [ ] Add ledger property/invariant tests: every journal balances; customer
  balances never become negative; caches equal journal sums; cross-asset and
  cross-network entries are rejected; reversals preserve history.
- [ ] Add concurrent tests for account creation, system-account creation,
  deposit sync, idempotency keys, competing withdrawals, and balance
  contention. Run them on supported PostgreSQL.
- [ ] Expand regtest end-to-end testing to cover restarts, reorgs, ambiguous
  broadcasts, fee accounting, confirmations, duplicates, wallet restoration,
  and stuck-operation recovery. Keep mutating tests confined to local
  development/regtest.
- [ ] Run load, soak, rate-limit, fault-injection, and disaster-recovery tests
  against a staging topology.
- [ ] Commission independent application-security, Bitcoin-custody, and
  financial-ledger reviews. Scope the review to the API, authorization,
  database and ledger invariants, signing path, wallet/RPC permissions,
  deployment environment, operational procedures, and customer-facing
  frontend when it exists.
- [ ] Commission an external penetration test before launch and repeat it
  after material changes to authentication, signing, wallet access, or
  deployment. Set a risk-based recurring assessment schedule and meet any
  stricter regulator, insurer, or customer-contract schedule.
- [ ] Have auditors independently review custody/key controls and financial
  statements or client-asset liabilities as applicable. A proof-of-reserves
  statement alone is not proof that all customer liabilities are complete or
  that assets are legally available to customers.
- [ ] Establish a coordinated vulnerability disclosure process and a
  carefully scoped bug-bounty program only when the team can triage and
  remediate reports. Define severity levels, remediation deadlines, retesting,
  and who can approve residual risk.
- [ ] Resolve all critical/high findings and retest fixes before launch.
  Record the independent assessor, scope, date, limitations, findings,
  remediation evidence, and formal risk acceptance. A test report is not a
  guarantee that the system has no vulnerabilities.

**Evidence in this repository:** the tracked suite currently consists of
[reconciliation unit tests](../tests/test_reconciliation.py) and
[client-test safety/auth tests](../tests/test_client_test_safety.py). The
client lifecycle tool tests a useful regtest happy path, but it does not cover
the failure, concurrency, recovery, or security cases above.

## P1 — product and legal launch blockers

### 13. Decide what product is actually being launched

- [ ] Define the launch feature set and explicitly disable/remove unimplemented
  features from user-facing promises. The README lists trading, escrow,
  swapping, tipping, scheduled payments, and other features; the reviewed API
  currently implements BTC accounts, ledger transfers, deposits,
  withdrawals, and reconciliation. The setup documentation states exchange
  orders are not implemented.
- [ ] Define customer balance statements, transaction history, deposit/withdrawal
  statuses, fee disclosures, limits, and how reversals or outages are
  communicated.
- [ ] Create a support workflow for mistaken addresses, wrong-network
  deposits, delayed transactions, account takeover, frozen funds, disputes,
  and deceased/inaccessible accounts.

### 14. Complete jurisdiction-specific compliance and governance

**This is a launch gate, not a later enhancement.** Do not solicit customers,
open customer accounts, accept deposits, or enable customer withdrawals in a
jurisdiction until qualified counsel has analyzed the actual legal entity,
product, customer location, asset flow, and operating model and documented
what is permitted. A general statement that the product is "only a wallet" or
"only software" is not a legal classification.

- [ ] Form the legal operating entity, identify owners/controllers and
  responsible officers, and obtain written advice on the legal perimeter for
  every feature and target market. Analyze custody, accepting/transmitting
  BTC for customers, internal customer-to-customer transfers, exchange,
  fiat on/off ramps, merchant settlement, escrow, staking, and any future
  service separately. The README advertises features beyond those implemented
  in the API; do not offer an unreviewed feature.
- [ ] For the United States, obtain a written FinCEN/BSA analysis of whether
  the actual business is an MSB/money transmitter or qualifies for a
  limitation or exemption. FinCEN's virtual-currency guidance describes
  administrators/exchangers that accept and transmit convertible virtual
  currency as money transmitters unless an applicable limitation or
  exemption applies; application to this service must be determined by
  counsel, not inferred from that summary.
- [ ] If the business is an MSB, determine and complete applicable FinCEN
  registration and renewal obligations, BSA/AML program requirements,
  responsible-person appointments, independent testing, training, and
  required records/reports. FinCEN's current registration page describes
  Form 107 and its filing/renewal timing; confirm the latest rule and the
  entity's applicability with counsel.
- [ ] Obtain a state-by-state and territory-by-territory money-transmission
  licensing analysis for where the company operates and where customers
  reside. Map exemptions, virtual-currency-specific rules, application
  sequencing, permitted activities, change-of-control rules, reporting,
  examinations, capital/net-worth requirements, surety bonds, and ongoing
  fees. Federal MSB registration is not a substitute for state licensing.
- [ ] Review special state regimes before accepting residents there. For
  example, New York DFS describes licensing/chartering routes for virtual
  currency business activity that includes custody, payments/transmission,
  and trading. Obtain a written New York determination before serving New
  York customers.
- [ ] For every non-U.S. market, obtain local counsel's written market-entry
  analysis. At minimum, assess authorization and custody rules, AML/CFT,
  sanctions, travel-rule/data-sharing obligations, consumer disclosures,
  privacy/data localization, tax, and marketing restrictions. Examples
  include EU MiCA crypto-asset service provider authorization and the UK
  FCA's evolving cryptoasset authorization and financial-promotion regimes;
  verify current commencement, transition, and registration rules before
  relying on any existing status.
- [ ] Establish a risk-based AML/CFT program where required: appoint a
  qualified compliance officer, document the risk assessment, customer
  identification/due diligence and beneficial ownership procedures, ongoing
  monitoring, wallet/transaction screening, escalation and investigation,
  suspicious-activity reporting, record retention, employee training,
  independent testing, and regulator/exam response. Build the operational
  workflow and staffing before onboarding, not just a policy document.
- [ ] Establish sanctions controls applicable to the company and its
  customers: screening and rescreening, address/transaction risk analysis,
  geographic controls, escalation, blocking/rejecting and reporting
  procedures where required, record retention, and testing against the
  applicable lists and obligations. Get specialist advice on attribution,
  indirect exposure, false positives, and when a wallet/address match is
  actionable.
- [ ] Determine applicable privacy, cybersecurity, breach-notification,
  consumer-protection, records-retention, unclaimed-property, tax, and
  financial-reporting duties. Decide which regimes apply to the entity and
  its data; do not assume one privacy or security law covers all markets.
- [ ] Obtain counsel-approved customer terms, privacy notices, custody and
  insolvency disclosures, fee schedule, limits, transaction-finality and
  reorg disclosures, complaints process, account-freeze/termination rules,
  error-resolution process, and incident/customer-notification procedures.
  Explain clearly that confirmed on-chain transfers may be irreversible and
  that a password reset cannot recover stolen or misdirected BTC.
- [ ] Define the legal and accounting treatment of customer assets: beneficial
  ownership, segregation or omnibus custody, records mapping each customer
  claim to assets, treatment of forks/airdrops (if any), insolvency/remedies,
  liens/rehypothecation (prohibit unless explicitly authorized), and
  withdrawal/deposit holds. Have qualified accounting and legal professionals
  approve the model.
- [ ] Build a regulator and auditor evidence room: entity documents,
  licenses/registrations, policies, risk assessments, training, independent
  tests, transaction records, customer-asset reconciliations, complaints,
  security incidents, vendor reviews, and approval logs.
- [ ] Produce a jurisdiction matrix naming each target market, legal entity,
  permitted activity, authorization/registration, pre-launch dependencies,
  responsible owner, reporting calendar, and evidence location. Geofence or
  refuse onboarding where authorization is absent; monitor location and
  regulatory changes over time.
- [ ] Obtain a written, jurisdiction-specific budget and timeline from
  qualified counsel and compliance providers. Include legal analysis and
  applications, regulator fees, possible capital/net-worth and surety-bond
  collateral, compliance staff and screening vendors, independent audits,
  security testing/remediation, insurance, infrastructure, and ongoing
  examinations/reporting. Costs and lead times vary materially; do not rely
  on a generic online estimate or assume approval is automatic.

FinCEN's guidance is U.S.-specific and business-model dependent. A state
example is not a nationwide rule. EU/UK examples are not a complete list of
international requirements. These source links are starting points for
counsel, not a legal opinion or a determination that a particular license is
required or sufficient.

## P2 — security liability, financial resilience, and ongoing governance

### 15. Plan for irreversible loss, insurance, and accountability

In Bitcoin, a broadcast transaction generally cannot be reversed by a
password reset, customer-support action, or database rollback. A compromised
signing path or accounting defect can cause a permanent customer loss. No
security control, audit, insurance policy, or proof-of-reserves statement
eliminates this risk.

- [ ] Document a business-level risk appetite, maximum customer exposure,
  hot-wallet cap, per-customer limits, concentration limits, and conditions
  that automatically pause deposits or withdrawals.
- [ ] Maintain dual control and separation of duties for key ceremonies,
  production releases, wallet policy changes, withdrawal approvals, emergency
  fund movement, database administration, reconciliation resolution, and
  access to backups. Review and recertify privileged access regularly.
- [ ] Perform threat modeling for account takeover, API compromise, malicious
  insider, signer compromise, RPC credential theft, dependency compromise,
  database tampering, cloud/host takeover, phishing/social engineering,
  ransomware, denial of service, vendor failure, and Bitcoin reorgs. Track
  mitigations and accepted residual risks.
- [ ] Use a secure development lifecycle: reviewed design, protected
  branches, mandatory peer review, least-privilege CI, secrets scanning,
  dependency/SBOM review, static and dynamic testing, reproducible releases,
  signed artifacts, and an emergency patch/rollback procedure.
- [ ] Establish security incident playbooks for suspected key compromise,
  unauthorized withdrawal, balance mismatch, data breach, sanctions alert,
  RPC/node compromise, insider activity, and lost backups. Include immediate
  withdrawal freeze, evidence preservation, legal/compliance escalation,
  customer/regulator notification decisions, fund movement authority, and
  post-incident review.
- [ ] Run tabletop exercises and technical recovery drills. Verify that staff
  can pause the service, revoke credentials, rotate keys, restore the database
  and wallet, reconcile liabilities, and communicate with affected customers.
- [ ] Obtain insurance advice from a broker experienced in digital-asset
  custody. Evaluate cyber liability, crime/fidelity, specie or digital-asset
  custody, professional liability/errors and omissions, directors and
  officers, and privacy/breach coverage as appropriate.
- [ ] Do not assume a generic cyber policy covers Bitcoin theft. Obtain
  written confirmation of covered assets and custody arrangements, hot and
  cold wallets, key compromise, insider collusion, social engineering,
  third-party custodians, incident response, aggregate limits, sublimits,
  exclusions, deductibles, required controls, and claims conditions. Compare
  coverage with worst-case exposure and operational limits.
- [ ] Treat insurance as risk transfer, not a replacement for licensing,
  reserves, secure custody, or a functioning recovery plan. Do not describe
  customer assets as insured unless the policy and legal structure actually
  cover them and the disclosure has been approved.
- [ ] Determine whether any license, regulator, banking partner, institutional
  customer, or contract requires a surety bond, minimum capital, audit, or
  particular insurance. These are distinct obligations; do not assume that
  an insurance policy satisfies a bond or licensing requirement.
- [ ] Budget for ongoing premiums, security and compliance staff, counsel,
  external assessments, remediation, audits, licensing renewals, incident
  response, and uninsured losses. Obtain actual quotes and regulator/counsel
  estimates before committing to a launch schedule.

### 16. Maintain compliance and independent oversight after launch

- [ ] Assign named owners for each license, registration, filing, exam,
  training cycle, policy review, incident notification, and regulatory change.
- [ ] Reassess the legal perimeter before adding assets, fiat rails, exchange,
  escrow, lending, staking, merchant settlement, new countries/states, or
  material custody changes.
- [ ] Reconcile customer liabilities and on-chain assets on a defined
  risk-based schedule, retain signed reviews, investigate exceptions, and
  track compensating entries to closure.
- [ ] Perform recurring independent financial-control and security reviews.
  Track penetration-test findings through verified remediation and repeat
  assessments when material systems change.
- [ ] Conduct vendor due diligence and ongoing reviews for cloud providers,
  screening vendors, custodians/signers, payment partners, insurers, and
  incident responders; document subcontractors, data access, outage plans,
  and exit/portability paths.
- [ ] Review customer complaints, fraud trends, sanctions/AML alerts,
  account-takeover incidents, withdrawal delays, and control exceptions with
  accountable leadership.
- [ ] Maintain a continuous regulatory watch and update the jurisdiction
  matrix, customer terms, controls, staff training, and product availability
  when laws, regulator guidance, or licensing status change.

## Research sources and interpretation

Sources were reviewed on 2026-11-21. Regulatory pages and requirements can
change; re-check the live rule and obtain qualified advice before relying on
them.

- [FinCEN, Application of FinCEN's Regulations to Persons Administering,
  Exchanging, or Using Virtual Currencies (FIN-2013-G001)](https://www.fincen.gov/resources/statutes-regulations/guidance/application-fincens-regulations-persons-administering)
  explains the U.S. federal BSA treatment of users, administrators, and
  exchangers of convertible virtual currency, including the money-transmitter
  analysis and its limitations/exemptions.
- [FinCEN, Money Services Business (MSB) Registration](https://www.fincen.gov/resources/money-services-business-msb-registration)
  describes MSB registration responsibilities, Form 107, and renewal. It
  states the general 180-day filing deadline and biennial renewal; applicability
  and any current exceptions must be confirmed for the actual entity.
- [New York Department of Financial Services, Virtual Currency Business
  Licensing](https://www.dfs.ny.gov/apps_and_licensing/virtual_currency_businesses)
  illustrates a state-specific regime covering activity such as custody,
  payments/transmission, and trading; it is not a proxy for other states.
- [U.S. Treasury OFAC, Publication of Sanctions Compliance Guidance for the
  Virtual Currency Industry](https://ofac.treasury.gov/recent-actions/20211015)
  links to OFAC's industry-specific sanctions compliance guidance.
- [ESMA, Markets in Crypto-Assets Regulation (MiCA)](https://www.esma.europa.eu/esmas-activities/digital-finance-and-innovation/markets-crypto-assets-regulation-mica)
  provides the EU crypto-asset regulatory framework and links to current
  measures/registers. Determine authorization with the relevant national
  competent authority and counsel.
- [UK FCA, Cryptoassets: our work](https://www.fca.org.uk/firms/cryptoassets)
  summarizes UK cryptoasset supervision, AML/CTF, promotions, and the FCA's
  evolving regime. Verify current permission and transition requirements
  before offering service.
- [NIST Cybersecurity Framework 2.0](https://www.nist.gov/cyberframework)
  provides a risk-management framework; it is not by itself a license or
  custody certification.
- [NIST Secure Software Development Framework (SP 800-218)](https://csrc.nist.gov/pubs/sp/800/218/final)
  recommends secure software-development practices.
- [NIST Technical Guide to Information Security Testing and Assessment
  (SP 800-115)](https://csrc.nist.gov/pubs/sp/800/115/final) describes
  planning and conducting technical security assessments.
- [OWASP Application Security Verification Standard](https://asvs.owasp.org/)
  provides testable application-security requirements; use a version and
  verification level agreed with the independent assessor.
- [CISA Secure by Design](https://www.cisa.gov/securebydesign) encourages
  building security into products, including MFA and logging as core
  capabilities.

These are authoritative starting references, not an exhaustive source list.
This checklist does not claim that every cited framework is legally mandatory
for this business. Counsel and qualified auditors must determine which
requirements apply, what evidence is required, and whether the business is
authorized to operate.

## Final no-go / go-live gate

Do not declare mainnet-ready until every P0 and P1 item has evidence and the
authorized reviewers have signed off.

- [ ] Production startup rejects unsafe configuration and proves the correct,
  synchronized mainnet node, database schema, wallet, and signer are ready.
- [ ] No customer funds are exposed to an unapproved hot wallet; key backup
  and restoration have been witnessed.
- [ ] Deposit, withdrawal, fee, reorg, reversal, and retry lifecycles pass
  automated failure/concurrency tests and independent review.
- [ ] Scheduled reconciliation and alerts are live; every discrepancy has an
  owner, severity, and audited resolution process.
- [ ] Authentication, admin approvals, rate limits, API/network controls,
  database privilege separation, and audit trails are verified in staging.
- [ ] Migrations, release artifact, backups, disaster recovery, incident
  response, and support runbooks are exercised.
- [ ] Legal/compliance requirements and customer disclosures are approved for
  the launch jurisdictions.
- [ ] Launch is staged with conservative customer/fund limits, monitored
  operations, a tested withdrawal freeze, and explicit approval to raise
  limits.
- [ ] Keep `BITCOIN_BROADCAST_ENABLED=false` until the withdrawal-specific
  go/no-go review is complete. A successful regtest lifecycle is not that
  approval.

## Immediate secret hygiene

If any real credential values were included in prior local diagnostic output,
rotate the affected credentials and review their access logs. Do not paste
secrets into tickets, documentation, chat, shell history, or logs. Store
production secrets only in the approved secret-management system.

## Existing project references

- [Local and production setup tutorial](./setup.md)
- [Configuration reference](./config.md)
- [Authentication and security reference](./security.md)
- [Database reference](./database.md)
- [Crypto and reconciliation behavior](./crypto.md)
