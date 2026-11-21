"""Bitcoin deposit-address, confirmed-deposit, and withdrawal operations."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import Configs, get_config
from core.crypto.exceptions import (
    BitcoinBackendError,
    InvalidLedgerTransactionError,
)
from core.crypto.ledger import create_transaction
from core.crypto.providers.base import ChainAdapter
from core.crypto.providers.bitcoin_core import BitcoinCoreAdapter
from core.crypto.reconciliation import (
    LedgerAccountSnapshot,
    LedgerChainTransaction,
    ReconciliationReport,
    build_bitcoin_reconciliation_report,
)
from core.crypto.schema import LedgerLine, LedgerTransaction
from core.crypto.service.ledger_service import LedgerService
from models import (
    Accounts,
    CryptoAddresses,
    ReconciliationRuns,
    TransactionLines,
    TransactionTypeEnum,
    Transactions,
)


_SATOSHI = Decimal("0.00000001")


class BitcoinManager:
    """Coordinate Bitcoin Core operations with the shared accounting ledger.

    The manager owns Bitcoin-specific validation and translates chain events
    into ledger transactions. It does not own HTTP concerns; API routes control
    authentication and request/response formatting.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        config: Configs | None = None,
        adapter: ChainAdapter | None = None,
    ):
        """Create a manager for one request and one configured Bitcoin network.

        ``adapter`` is a protocol-based seam: production defaults to a
        ``BitcoinCoreAdapter``, while tests may inject a fake chain provider.
        The same SQLAlchemy session is shared with the ledger service so
        related database writes participate in the caller's transaction.
        """
        self.session = session
        self.config = config or get_config()
        # Depend on the provider contract rather than a concrete RPC class so
        # chain behavior can be substituted in tests without changing policy.
        self.adapter = adapter or BitcoinCoreAdapter(self.config)
        self.ledger = LedgerService(session)

    def _validate_account(self, account: Accounts) -> None:
        """Ensure an account belongs to the configured Bitcoin network."""
        if account.asset != "BTC" or account.network != self.config.BITCOIN_NETWORK:
            raise InvalidLedgerTransactionError(
                "The account is not a BTC account on the configured network"
            )

    async def create_deposit_address(self, account: Accounts) -> CryptoAddresses:
        """Generate a fresh wallet address and associate it with an account.

        The account must be BTC on the configured network. Bitcoin Core creates
        the address first; the database row then records its user, account,
        asset, and network. The caller commits the flushed row.
        """
        self._validate_account(account)
        address = await self.adapter.new_deposit_address(
            f"vault-account-{account.id}"
        )
        record = CryptoAddresses(
            user_id=account.user_id,
            account_id=account.id,
            asset="BTC",
            network=self.config.BITCOIN_NETWORK,
            address=address,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def validate_destination(self, address: str) -> bool:
        """Delegate destination validation to the configured Bitcoin node."""
        return await self.adapter.validate_address(address)

    async def sync_confirmed_deposits(self, user_id: UUID) -> list[Transactions]:
        """Credit known receive outputs after the configured confirmation depth.

        This method scans the provider's wallet history, selects receive entries
        for addresses owned by ``user_id``, validates the required chain
        metadata, and skips outpoints already present in the ledger. Each new
        output creates a balanced user-credit/system-clearing debit. The caller
        commits the resulting database work.
        """
        entries = await self.adapter.list_transactions()
        # Restrict the address map to this user and the currently configured
        # network so wallet history cannot credit an unrelated account.
        address_result = await self.session.execute(
            select(CryptoAddresses).where(
                CryptoAddresses.user_id == user_id,
                CryptoAddresses.asset == "BTC",
                CryptoAddresses.network == self.config.BITCOIN_NETWORK,
                CryptoAddresses.account_id.is_not(None),
            )
        )
        addresses = {item.address: item for item in address_result.scalars().all()}
        created: list[Transactions] = []

        for entry in entries:
            # Wallet history also contains sends and non-deposit records.
            if entry.get("category") != "receive":
                continue
            confirmations = entry.get("confirmations")
            address = entry.get("address")
            txid = entry.get("txid")
            output_index = entry.get("vout")
            if (
                not isinstance(confirmations, int)
                or confirmations < self.config.BITCOIN_MIN_CONFIRMATIONS
                or not isinstance(address, str)
                or not isinstance(txid, str)
                or not isinstance(output_index, int)
                or output_index < 0
            ):
                continue

            address_record = addresses.get(address)
            if address_record is None or address_record.account_id is None:
                continue
            amount_value = entry.get("amount")
            if not isinstance(amount_value, (int, float)):
                continue
            amount = Decimal(str(amount_value))
            if amount <= 0:
                continue

            # The chain-output uniqueness constraint is the durable duplicate
            # guard; this lookup avoids constructing an already-known journal.
            existing = await self.session.execute(
                select(Transactions.id).where(
                    Transactions.asset == "BTC",
                    Transactions.network == self.config.BITCOIN_NETWORK,
                    Transactions.blockchain_tx_hash == txid,
                    Transactions.output_index == output_index,
                )
            )
            if existing.scalar_one_or_none() is not None:
                continue

            system_account = await self.ledger.get_system_account(
                "BTC", self.config.BITCOIN_NETWORK
            )
            # A deposit increases the customer's liability and offsets it in
            # the system clearing account, keeping the journal balanced.
            created.append(
                await create_transaction(
                    self.session,
                    TransactionTypeEnum.DEPOSIT.value,
                    LedgerTransaction(
                        lines=[
                            LedgerLine(address_record.account_id, amount),
                            LedgerLine(system_account.id, -amount),
                        ]
                    ),
                    asset="BTC",
                    network=self.config.BITCOIN_NETWORK,
                    status="confirmed",
                    blockchain_tx_hash=txid,
                    output_index=output_index,
                )
            )
        return created

    async def create_withdrawal_intent(
        self,
        account: Accounts,
        amount: Decimal,
        destination: str,
        idempotency_key: str,
    ) -> Transactions:
        """Create and commit a customer-balance reservation for a withdrawal.

        Amounts must be positive, no larger than Bitcoin's maximum supply, and
        exactly representable in whole satoshis. The transaction debits the
        customer and credits the system clearing account. Committing before
        the external RPC call ensures the reservation survives a process or
        network failure during broadcasting.
        """
        self._validate_account(account)
        if (
            amount <= 0
            or amount > Decimal("21000000")
            or amount.quantize(_SATOSHI) != amount
        ):
            raise InvalidLedgerTransactionError(
                "BTC withdrawal amounts must be positive whole satoshi values"
            )
        system_account = await self.ledger.get_system_account(
            "BTC", self.config.BITCOIN_NETWORK
        )
        record = await create_transaction(
            self.session,
            TransactionTypeEnum.WITHDRAWAL.value,
            LedgerTransaction(
                lines=[
                    LedgerLine(account.id, -amount),
                    LedgerLine(system_account.id, amount),
                ]
            ),
            asset="BTC",
            network=self.config.BITCOIN_NETWORK,
            status="pending",
            idempotency_key=idempotency_key,
            destination=destination,
        )
        await self.session.commit()
        return record

    async def broadcast_withdrawal(
        self,
        record: Transactions,
        amount: Decimal,
        destination: str,
    ) -> Transactions:
        """Broadcast a previously reserved withdrawal and save its txid.

        A provider error marks the reservation ``needs_review`` and commits
        that status before the error is propagated. This preserves the debit
        because a transport failure can be ambiguous: the node may have
        accepted the transaction even if the response did not reach this
        process.
        """
        try:
            record.blockchain_tx_hash = await self.adapter.send_to_address(
                destination, float(amount)
            )
        except BitcoinBackendError:
            record.status = "needs_review"
            await self.session.commit()
            raise

        record.status = "broadcast"
        await self.session.commit()
        return record

    async def reconcile(self, initiated_by_user_id: UUID) -> ReconciliationReport:
        """Build and persist a read-only wallet/ledger comparison.

        The method collects wallet activity and balances, journal-derived
        account balances, transaction totals, and known deposit addresses.
        The pure report builder compares these snapshots; this method saves
        the resulting report and initiator but does not repair accounting
        records or change transaction statuses.
        """
        wallet_entries = await self.adapter.list_transactions()
        wallet_balances = await self.adapter.get_balance_summary()

        # Include every BTC account on this network, including clearing
        # accounts, so cached balances can be checked against their journal.
        account_result = await self.session.execute(
            select(Accounts).where(
                Accounts.asset == "BTC",
                Accounts.network == self.config.BITCOIN_NETWORK,
            )
        )
        account_rows = list(account_result.scalars().all())
        account_ids = {account.id for account in account_rows}
        # Journal sums are the accounting source of truth; balance_cache is a
        # denormalized value that is checked against those sums.
        line_result = await self.session.execute(
            select(
                TransactionLines.account_id,
                func.coalesce(func.sum(TransactionLines.amount), 0),
            )
            .where(TransactionLines.account_id.in_(account_ids))
            .group_by(TransactionLines.account_id)
        )
        ledger_balances = {
            account_id: Decimal(str(amount))
            for account_id, amount in line_result.all()
        }
        transaction_totals_result = await self.session.execute(
            select(
                Transactions.id,
                func.coalesce(func.sum(TransactionLines.amount), 0),
                func.count(TransactionLines.id),
            )
            .select_from(Transactions)
            .outerjoin(
                TransactionLines,
                TransactionLines.transaction_id == Transactions.id,
            )
            .where(
                Transactions.asset == "BTC",
                Transactions.network == self.config.BITCOIN_NETWORK,
            )
            .group_by(Transactions.id)
        )
        transaction_totals: dict[UUID, Decimal] = {}
        transaction_line_counts: dict[UUID, int] = {}
        # Separate totals and line counts identify both unbalanced transactions
        # and headers with too few journal lines.
        for transaction_id, amount, line_count in transaction_totals_result.all():
            transaction_totals[transaction_id] = Decimal(str(amount))
            transaction_line_counts[transaction_id] = line_count
        account_snapshots = [
            LedgerAccountSnapshot(
                account_id=account.id,
                is_system=account.is_system,
                cached_balance=account.balance_cache or Decimal("0"),
                ledger_balance=ledger_balances.get(account.id, Decimal("0")),
            )
            for account in account_rows
        ]

        address_result = await self.session.execute(
            select(CryptoAddresses).where(
                CryptoAddresses.asset == "BTC",
                CryptoAddresses.network == self.config.BITCOIN_NETWORK,
                CryptoAddresses.account_id.is_not(None),
            )
        )
        deposit_addresses = {
            address.address: address.account_id
            for address in address_result.scalars().all()
            if address.account_id is not None
        }

        transaction_result = await self.session.execute(
            select(Transactions, TransactionLines.amount, Accounts.is_system)
            .outerjoin(
                TransactionLines,
                TransactionLines.transaction_id == Transactions.id,
            )
            .outerjoin(Accounts, Accounts.id == TransactionLines.account_id)
            .where(
                Transactions.asset == "BTC",
                Transactions.network == self.config.BITCOIN_NETWORK,
                Transactions.tx_type.in_(
                    (
                        TransactionTypeEnum.DEPOSIT.value,
                        TransactionTypeEnum.WITHDRAWAL.value,
                    )
                ),
            )
        )
        transaction_rows: dict[UUID, Transactions] = {}
        transaction_amounts: dict[UUID, Decimal] = {}
        # Reconciliation compares customer-facing amounts, excluding the
        # balancing line posted to a system account.
        for transaction, line_amount, is_system in transaction_result.all():
            transaction_rows[transaction.id] = transaction
            transaction_amounts.setdefault(transaction.id, Decimal("0"))
            if line_amount is None or is_system is None:
                continue
            amount = Decimal(str(line_amount))
            if is_system:
                continue
            if transaction.tx_type == TransactionTypeEnum.DEPOSIT.value and amount > 0:
                transaction_amounts[transaction.id] = (
                    transaction_amounts.get(transaction.id, Decimal("0")) + amount
                )
            elif (
                transaction.tx_type == TransactionTypeEnum.WITHDRAWAL.value
                and amount < 0
            ):
                transaction_amounts[transaction.id] = (
                    transaction_amounts.get(transaction.id, Decimal("0")) + abs(amount)
                )

        ledger_transactions = [
            LedgerChainTransaction(
                transaction_id=transaction.id,
                tx_type=transaction.tx_type,
                status=transaction.status,
                blockchain_tx_hash=transaction.blockchain_tx_hash,
                output_index=transaction.output_index,
                amount=transaction_amounts.get(transaction.id, Decimal("0")),
            )
            for transaction in transaction_rows.values()
        ]
        report = build_bitcoin_reconciliation_report(
            network=self.config.BITCOIN_NETWORK,
            minimum_confirmations=self.config.BITCOIN_MIN_CONFIRMATIONS,
            accounts=account_snapshots,
            deposit_addresses=deposit_addresses,
            ledger_transactions=ledger_transactions,
            ledger_transaction_totals=transaction_totals,
            ledger_transaction_line_counts=transaction_line_counts,
            wallet_entries=wallet_entries,
            wallet_balances=wallet_balances,
        )

        run = ReconciliationRuns(
            asset="BTC",
            network=self.config.BITCOIN_NETWORK,
            status=report.status,
            initiated_by_user_id=initiated_by_user_id,
            report={},
        )
        self.session.add(run)
        await self.session.flush()
        # Assign the generated run ID into the report before storing its JSON
        # snapshot, so the returned and persisted reports refer to the same run.
        report.run_id = run.id
        run.report = report.model_dump(mode="json")
        await self.session.flush()
        return report
