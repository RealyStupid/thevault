"""Focused tests for read-only wallet and ledger discrepancy detection."""

import unittest
from decimal import Decimal
from uuid import uuid4

from core.crypto.reconciliation import (
    LedgerAccountSnapshot,
    LedgerChainTransaction,
    ReconciliationReport,
    build_bitcoin_reconciliation_report,
)


class BitcoinReconciliationTests(unittest.TestCase):
    """Verify reconciliation status and key discrepancy classifications."""

    def test_matching_deposit_withdrawal_and_balances_are_clean(self) -> None:
        account_id = uuid4()
        deposit_id = uuid4()
        withdrawal_id = uuid4()
        deposit_txid = "deposit-tx"
        withdrawal_txid = "withdrawal-tx"
        report = build_bitcoin_reconciliation_report(
            network="regtest",
            minimum_confirmations=2,
            accounts=[
                LedgerAccountSnapshot(
                    account_id=account_id,
                    is_system=False,
                    cached_balance=Decimal("0.08"),
                    ledger_balance=Decimal("0.08"),
                )
            ],
            deposit_addresses={"deposit-address": account_id},
            ledger_transactions=[
                LedgerChainTransaction(
                    transaction_id=deposit_id,
                    tx_type="deposit",
                    status="confirmed",
                    blockchain_tx_hash=deposit_txid,
                    output_index=0,
                    amount=Decimal("0.1"),
                ),
                LedgerChainTransaction(
                    transaction_id=withdrawal_id,
                    tx_type="withdrawal",
                    status="broadcast",
                    blockchain_tx_hash=withdrawal_txid,
                    output_index=None,
                    amount=Decimal("0.02"),
                ),
            ],
            wallet_entries=[
                {
                    "category": "receive",
                    "txid": deposit_txid,
                    "vout": 0,
                    "address": "deposit-address",
                    "amount": 0.1,
                    "confirmations": 2,
                },
                {
                    "category": "send",
                    "txid": withdrawal_txid,
                    "amount": -0.02,
                },
            ],
            wallet_balances={
                "trusted": Decimal("0.08"),
                "untrusted_pending": Decimal("0"),
                "immature": Decimal("0"),
            },
        )

        self.assertEqual(report.status, "clean")
        self.assertEqual(report.customer_liabilities, Decimal("0.08"))
        self.assertEqual(report.coverage_surplus, Decimal("0.00"))
        self.assertEqual(report.issues, [])
        restored = ReconciliationReport.model_validate(
            report.model_dump(mode="json")
        )
        self.assertEqual(restored.status, report.status)
        self.assertEqual(restored.coverage_surplus, report.coverage_surplus)

    def test_missing_confirmed_credit_and_shortfall_are_critical(self) -> None:
        account_id = uuid4()
        ledger_transaction_id = uuid4()
        report = build_bitcoin_reconciliation_report(
            network="regtest",
            minimum_confirmations=2,
            accounts=[
                LedgerAccountSnapshot(
                    account_id=account_id,
                    is_system=False,
                    cached_balance=Decimal("0.5"),
                    ledger_balance=Decimal("0.5"),
                )
            ],
            deposit_addresses={"deposit-address": account_id},
            ledger_transactions=[],
            ledger_transaction_totals={
                ledger_transaction_id: Decimal("0.01"),
            },
            wallet_entries=[
                {
                    "category": "receive",
                    "txid": "uncredited-tx",
                    "vout": 1,
                    "address": "deposit-address",
                    "amount": 0.5,
                    "confirmations": 2,
                }
            ],
            wallet_balances={
                "trusted": Decimal("0.1"),
                "untrusted_pending": Decimal("0"),
                "immature": Decimal("0"),
            },
        )

        issue_codes = {issue.code for issue in report.issues}
        self.assertEqual(report.status, "discrepancies")
        self.assertIn("confirmed_deposit_not_credited", issue_codes)
        self.assertIn("unbalanced_ledger_transaction", issue_codes)
        self.assertIn(
            "trusted_wallet_balance_below_customer_liabilities",
            issue_codes,
        )

    def test_pending_withdrawal_and_unbooked_fee_are_reported(self) -> None:
        account_id = uuid4()
        report = build_bitcoin_reconciliation_report(
            network="regtest",
            minimum_confirmations=2,
            accounts=[
                LedgerAccountSnapshot(
                    account_id=account_id,
                    is_system=False,
                    cached_balance=Decimal("0.01"),
                    ledger_balance=Decimal("0.01"),
                )
            ],
            deposit_addresses={},
            ledger_transactions=[
                LedgerChainTransaction(
                    transaction_id=uuid4(),
                    tx_type="withdrawal",
                    status="needs_review",
                    blockchain_tx_hash=None,
                    output_index=None,
                    amount=Decimal("0.01"),
                )
            ],
            wallet_entries=[
                {
                    "category": "send",
                    "txid": "fee-tx",
                    "amount": -0.01,
                    "fee": -0.00001,
                }
            ],
            wallet_balances={
                "trusted": Decimal("0.01"),
                "untrusted_pending": Decimal("0"),
                "immature": Decimal("0"),
            },
        )

        issue_codes = {issue.code for issue in report.issues}
        self.assertIn("withdrawal_requires_review", issue_codes)
        self.assertIn("untracked_wallet_withdrawal", issue_codes)
        self.assertIn("withdrawal_fee_not_booked", issue_codes)


if __name__ == "__main__":
    unittest.main()
