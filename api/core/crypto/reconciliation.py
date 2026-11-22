"""Build read-only discrepancy reports from wallet and ledger snapshots.

The data classes represent already-collected facts. The report builder is a
pure comparison step: it classifies inconsistencies but never changes wallet
state, ledger rows, account balances, or transaction statuses.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


@dataclass(frozen=True, slots=True)
class LedgerAccountSnapshot:
    """Cached and journal-derived balances for one asset account.

    Comparing these values detects drift in the denormalized balance cache;
    ``ledger_balance`` is derived from the signed journal lines.
    """

    account_id: UUID
    is_system: bool
    cached_balance: Decimal
    ledger_balance: Decimal


@dataclass(frozen=True, slots=True)
class LedgerChainTransaction:
    """Chain-linked amount and metadata recorded by the internal ledger.

    ``amount`` is the customer-facing deposit or withdrawal amount, not the
    sum of all journal lines (which should net to zero).
    """

    transaction_id: UUID
    tx_type: str
    status: str
    blockchain_tx_hash: str | None
    output_index: int | None
    amount: Decimal


class ReconciliationIssue(BaseModel):
    """One classified discrepancy, with optional ledger/chain identifiers.

    ``expected_amount`` and ``observed_amount`` are populated when the
    comparison has meaningful numeric values to show an operator.
    """

    code: str
    severity: Literal["warning", "critical"]
    message: str
    transaction_id: UUID | None = None
    account_id: UUID | None = None
    blockchain_tx_hash: str | None = None
    output_index: int | None = None
    expected_amount: Decimal | None = None
    observed_amount: Decimal | None = None


class ReconciliationReport(BaseModel):
    """Persistable summary of one point-in-time asset reconciliation.

    ``coverage_surplus`` compares trusted wallet BTC to customer liabilities;
    it is a snapshot metric, not by itself proof of solvency or complete wallet
    history.
    """

    run_id: UUID | None = None
    asset: str
    network: str
    status: Literal["clean", "discrepancies"]
    checked_at: datetime
    wallet_balance_trusted: Decimal
    wallet_balance_untrusted_pending: Decimal
    wallet_balance_immature: Decimal
    wallet_balance_total: Decimal
    customer_liabilities: Decimal
    coverage_surplus: Decimal
    accounts_checked: int
    wallet_entries_checked: int
    deposits_checked: int
    withdrawals_checked: int
    pending_deposits: int
    issues: list[ReconciliationIssue]


def _decimal(value: object) -> Decimal | None:
    """Convert a JSON number into a finite Decimal, or report invalid input.

    Booleans are explicitly rejected even though ``bool`` subclasses ``int``.
    Converting through ``str`` avoids importing a float's binary expansion
    into the report's decimal comparisons.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def build_bitcoin_reconciliation_report(
    *,
    network: str,
    minimum_confirmations: int,
    accounts: list[LedgerAccountSnapshot],
    deposit_addresses: dict[str, UUID],
    ledger_transactions: list[LedgerChainTransaction],
    ledger_transaction_totals: dict[UUID, Decimal] | None = None,
    ledger_transaction_line_counts: dict[UUID, int] | None = None,
    wallet_entries: list[dict[str, object]],
    wallet_balances: dict[str, Decimal],
) -> ReconciliationReport:
    """Compare ledger, wallet history, and balances without mutating either.

    The input lists are snapshots gathered by the manager. The builder checks
    account caches, journal balance, recognized deposit outputs, withdrawals,
    wallet fees, and customer-liability coverage. It returns critical issues
    and warnings in a report; persistence and any operator remediation belong
    to the caller.
    """
    issues: list[ReconciliationIssue] = []
    zero = Decimal("0")

    # First verify internal accounting invariants independently of chain data.
    for account in accounts:
        if account.cached_balance != account.ledger_balance:
            issues.append(
                ReconciliationIssue(
                    code="account_balance_cache_mismatch",
                    severity="critical",
                    message="Cached account balance differs from the sum of ledger lines.",
                    account_id=account.account_id,
                    expected_amount=account.ledger_balance,
                    observed_amount=account.cached_balance,
                )
            )
        if not account.is_system and account.ledger_balance < zero:
            issues.append(
                ReconciliationIssue(
                    code="negative_customer_ledger_balance",
                    severity="critical",
                    message="A customer account has a negative ledger balance.",
                    account_id=account.account_id,
                    expected_amount=zero,
                    observed_amount=account.ledger_balance,
                )
            )

    for transaction_id, total in (ledger_transaction_totals or {}).items():
        if total != zero:
            issues.append(
                ReconciliationIssue(
                    code="unbalanced_ledger_transaction",
                    severity="critical",
                    message="Ledger transaction lines do not sum to zero.",
                    transaction_id=transaction_id,
                    expected_amount=zero,
                    observed_amount=total,
                )
            )
    for transaction_id, line_count in (
        ledger_transaction_line_counts or {}
    ).items():
        if line_count < 2:
            issues.append(
                ReconciliationIssue(
                    code="ledger_transaction_invalid_line_count",
                    severity="critical",
                    message="A ledger transaction has fewer than two account lines.",
                    transaction_id=transaction_id,
                    observed_amount=Decimal(line_count),
                )
            )

    # Index wallet-side activity by chain identity so it can be matched to
    # ledger records without depending on the order returned by Bitcoin Core.
    chain_deposits: dict[tuple[str, int], tuple[Decimal, int]] = {}
    chain_withdrawals: dict[str, Decimal] = {}
    wallet_fees: dict[str, Decimal] = {}
    pending_deposits = 0

    for entry in wallet_entries:
        category = entry.get("category")
        tx_hash = entry.get("txid")
        if not isinstance(tx_hash, str) or not tx_hash:
            if category in {"receive", "send"}:
                issues.append(
                    ReconciliationIssue(
                        code="wallet_entry_missing_txid",
                        severity="critical",
                        message="Bitcoin Core returned a wallet entry without a transaction ID.",
                    )
                )
            continue

        if category == "receive":
            # Only receive outputs sent to an address tracked by this vault are
            # customer deposit candidates for this report.
            address = entry.get("address")
            if not isinstance(address, str) or address not in deposit_addresses:
                continue
            output_index = entry.get("vout")
            confirmations = entry.get("confirmations")
            amount = _decimal(entry.get("amount"))
            if (
                not isinstance(output_index, int)
                or isinstance(output_index, bool)
                or output_index < 0
                or not isinstance(confirmations, int)
                or isinstance(confirmations, bool)
                or amount is None
                or amount <= zero
            ):
                issues.append(
                    ReconciliationIssue(
                        code="invalid_wallet_deposit_entry",
                        severity="critical",
                        message="Bitcoin Core returned an invalid entry for a vault deposit address.",
                        blockchain_tx_hash=tx_hash,
                    )
                )
                continue
            key = (tx_hash, output_index)
            existing = chain_deposits.get(key)
            if existing is not None and existing != (amount, confirmations):
                issues.append(
                    ReconciliationIssue(
                        code="duplicate_wallet_deposit_entry",
                        severity="critical",
                        message="Bitcoin Core returned conflicting records for one deposit output.",
                        blockchain_tx_hash=tx_hash,
                        output_index=output_index,
                        expected_amount=existing[0],
                        observed_amount=amount,
                    )
                )
            else:
                chain_deposits[key] = (amount, confirmations)
            continue

        if category == "send":
            # A transaction may have multiple wallet send entries; sum the
            # outgoing amounts by txid before comparing with the ledger.
            amount = _decimal(entry.get("amount"))
            if amount is None or amount >= zero:
                issues.append(
                    ReconciliationIssue(
                        code="invalid_wallet_withdrawal_entry",
                        severity="critical",
                        message="Bitcoin Core returned an invalid outgoing wallet amount.",
                        blockchain_tx_hash=tx_hash,
                    )
                )
                continue
            chain_withdrawals[tx_hash] = (
                chain_withdrawals.get(tx_hash, zero) + abs(amount)
            )
            fee = _decimal(entry.get("fee"))
            if fee is not None and fee != zero:
                wallet_fees.setdefault(tx_hash, abs(fee))

    # Build matching indexes from the persisted ledger snapshot. Deposits are
    # identified by txid/vout; withdrawals are matched by the returned txid.
    ledger_deposits: dict[
        tuple[str, int], list[LedgerChainTransaction]
    ] = {}
    ledger_withdrawals: dict[str, list[LedgerChainTransaction]] = {}
    for transaction in ledger_transactions:
        if transaction.tx_type == "deposit":
            if (
                transaction.blockchain_tx_hash is None
                or transaction.output_index is None
            ):
                issues.append(
                    ReconciliationIssue(
                        code="deposit_missing_chain_reference",
                        severity="critical",
                        message="A credited deposit has no complete chain output reference.",
                        transaction_id=transaction.transaction_id,
                        expected_amount=transaction.amount,
                    )
                )
                continue
            key = (transaction.blockchain_tx_hash, transaction.output_index)
            ledger_deposits.setdefault(key, []).append(transaction)
        elif transaction.tx_type == "withdrawal":
            if transaction.status in {"pending", "needs_review"}:
                issues.append(
                    ReconciliationIssue(
                        code="withdrawal_requires_review",
                        severity="critical",
                        message=(
                            "A withdrawal has reserved customer funds and requires "
                            "operator review."
                        ),
                        transaction_id=transaction.transaction_id,
                        blockchain_tx_hash=transaction.blockchain_tx_hash,
                        expected_amount=transaction.amount,
                    )
                )
            if transaction.blockchain_tx_hash is None:
                continue
            ledger_withdrawals.setdefault(
                transaction.blockchain_tx_hash, []
            ).append(transaction)

    for key, (chain_amount, confirmations) in chain_deposits.items():
        records = ledger_deposits.get(key, [])
        if not records:
            if confirmations < 0:
                issues.append(
                    ReconciliationIssue(
                        code="conflicted_wallet_deposit",
                        severity="critical",
                        message="Bitcoin Core reports a conflicted deposit to a vault address.",
                        blockchain_tx_hash=key[0],
                        output_index=key[1],
                        expected_amount=chain_amount,
                    )
                )
            elif confirmations >= minimum_confirmations:
                issues.append(
                    ReconciliationIssue(
                        code="confirmed_deposit_not_credited",
                        severity="critical",
                        message="A confirmed deposit to a vault address has no ledger credit.",
                        blockchain_tx_hash=key[0],
                        output_index=key[1],
                        expected_amount=chain_amount,
                    )
                )
            else:
                pending_deposits += 1
            continue

        if confirmations < minimum_confirmations:
            issues.append(
                ReconciliationIssue(
                    code="credited_deposit_below_confirmation_threshold",
                    severity="critical",
                    message="A ledger deposit is below the configured confirmation threshold.",
                    transaction_id=records[0].transaction_id,
                    blockchain_tx_hash=key[0],
                    output_index=key[1],
                    expected_amount=chain_amount,
                    observed_amount=records[0].amount,
                )
            )
        if any(record.status not in {"confirmed", "completed"} for record in records):
            issues.append(
                ReconciliationIssue(
                    code="deposit_ledger_status_mismatch",
                    severity="critical",
                    message="A chain-confirmed deposit has a non-final ledger status.",
                    transaction_id=records[0].transaction_id,
                    blockchain_tx_hash=key[0],
                    output_index=key[1],
                )
            )
        if len(records) > 1:
            issues.append(
                ReconciliationIssue(
                    code="duplicate_ledger_deposit_credit",
                    severity="critical",
                    message="More than one ledger deposit credits the same chain output.",
                    transaction_id=records[0].transaction_id,
                    blockchain_tx_hash=key[0],
                    output_index=key[1],
                    expected_amount=chain_amount,
                    observed_amount=sum((item.amount for item in records), zero),
                )
            )
        credited_amount = sum((item.amount for item in records), zero)
        if credited_amount != chain_amount:
            issues.append(
                ReconciliationIssue(
                    code="deposit_amount_mismatch",
                    severity="critical",
                    message="The ledger credit differs from the wallet-reported output amount.",
                    transaction_id=records[0].transaction_id,
                    blockchain_tx_hash=key[0],
                    output_index=key[1],
                    expected_amount=chain_amount,
                    observed_amount=credited_amount,
                )
            )

    for key, records in ledger_deposits.items():
        if key not in chain_deposits:
            for record in records:
                issues.append(
                    ReconciliationIssue(
                        code="ledger_deposit_missing_from_wallet",
                        severity="critical",
                        message="A credited ledger deposit was not found in the Bitcoin wallet history.",
                        transaction_id=record.transaction_id,
                        blockchain_tx_hash=key[0],
                        output_index=key[1],
                        expected_amount=record.amount,
                    )
                )

    for tx_hash, records in ledger_withdrawals.items():
        wallet_amount = chain_withdrawals.get(tx_hash)
        ledger_amount = sum((record.amount for record in records), zero)
        if wallet_amount is None:
            for record in records:
                issues.append(
                    ReconciliationIssue(
                        code="broadcast_withdrawal_missing_from_wallet",
                        severity="critical",
                        message="A ledger withdrawal transaction ID is absent from Bitcoin wallet history.",
                        transaction_id=record.transaction_id,
                        blockchain_tx_hash=tx_hash,
                        expected_amount=record.amount,
                    )
                )
        elif wallet_amount != ledger_amount:
            issues.append(
                ReconciliationIssue(
                    code="withdrawal_amount_mismatch",
                    severity="critical",
                    message="The Bitcoin wallet send amount differs from the ledger withdrawal amount.",
                    transaction_id=records[0].transaction_id,
                    blockchain_tx_hash=tx_hash,
                    expected_amount=ledger_amount,
                    observed_amount=wallet_amount,
                )
            )

    for tx_hash, wallet_amount in chain_withdrawals.items():
        if tx_hash not in ledger_withdrawals:
            issues.append(
                ReconciliationIssue(
                    code="untracked_wallet_withdrawal",
                    severity="critical",
                    message="Bitcoin Core reports an outgoing wallet transaction with no ledger withdrawal.",
                    blockchain_tx_hash=tx_hash,
                    observed_amount=wallet_amount,
                )
            )

    for tx_hash, fee in wallet_fees.items():
        if fee > zero:
            issues.append(
                ReconciliationIssue(
                    code="withdrawal_fee_not_booked",
                    severity="warning",
                    message="A Bitcoin miner fee was found but is not represented by a separate ledger entry.",
                    blockchain_tx_hash=tx_hash,
                    observed_amount=fee,
                )
            )

    # Pending and immature coins are reported but excluded from conservative
    # coverage; only the trusted wallet balance is compared with liabilities.
    trusted = wallet_balances["trusted"]
    pending = wallet_balances["untrusted_pending"]
    immature = wallet_balances["immature"]
    wallet_total = trusted + pending + immature
    liabilities = sum(
        (account.ledger_balance for account in accounts if not account.is_system),
        zero,
    )
    coverage_surplus = trusted - liabilities
    if coverage_surplus < zero:
        issues.append(
            ReconciliationIssue(
                code="trusted_wallet_balance_below_customer_liabilities",
                severity="critical",
                message=(
                    "Trusted Bitcoin Core wallet balance is below customer "
                    "ledger liabilities; untrusted pending and immature funds "
                    "are excluded."
                ),
                expected_amount=liabilities,
                observed_amount=trusted,
            )
        )

    return ReconciliationReport(
        asset="BTC",
        network=network,
        status="discrepancies" if issues else "clean",
        checked_at=datetime.now(timezone.utc),
        wallet_balance_trusted=trusted,
        wallet_balance_untrusted_pending=pending,
        wallet_balance_immature=immature,
        wallet_balance_total=wallet_total,
        customer_liabilities=liabilities,
        coverage_surplus=coverage_surplus,
        accounts_checked=len(accounts),
        wallet_entries_checked=len(wallet_entries),
        deposits_checked=(
            len(chain_deposits.keys() | ledger_deposits.keys())
            + sum(
                transaction.tx_type == "deposit"
                and (
                    transaction.blockchain_tx_hash is None
                    or transaction.output_index is None
                )
                for transaction in ledger_transactions
            )
        ),
        withdrawals_checked=(
            len(chain_withdrawals.keys() | ledger_withdrawals.keys())
            + sum(
                transaction.tx_type == "withdrawal"
                and transaction.blockchain_tx_hash is None
                for transaction in ledger_transactions
            )
        ),
        pending_deposits=pending_deposits,
        issues=issues,
    )
