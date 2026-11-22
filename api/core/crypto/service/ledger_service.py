"""Database-backed validation and creation for double-entry ledger records.

This service stages journal transactions and cached account-balance updates
inside the caller's SQLAlchemy session. It does not own the commit boundary.
"""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.crypto.exceptions import (
    AccountNotFoundError,
    InsufficientFundsError,
    InvalidLedgerTransactionError,
    LedgerUnbalancedError,
)
from core.crypto.schema import LedgerTransaction
from models import Accounts, TransactionLines, Transactions


class LedgerService:
    """Apply shared accounting rules using one async SQLAlchemy session.

    Methods flush records but do not commit. The route or higher-level
    operation owns the transaction boundary.
    """

    def __init__(self, session: AsyncSession):
        """Keep the request-scoped session used for all ledger database work."""
        self.session = session

    def validate(self, tx: LedgerTransaction) -> None:
        """Require a nontrivial journal whose signed amounts sum exactly to zero.

        Decimal arithmetic is used so this equality check is exact for values
        supplied to the ledger. Account existence and balance checks happen
        later, once the affected rows have been locked.
        """
        if len(tx.lines) < 2:
            raise InvalidLedgerTransactionError(
                "A ledger transaction must contain at least two account lines"
            )

        total = sum(line.amount for line in tx.lines)
        if total != Decimal("0"):
            raise LedgerUnbalancedError(f"Transaction unbalanced: {total}")

    async def get_system_account(self, asset: str, network: str) -> Accounts:
        """Find or stage the clearing account for one asset/network pair.

        Existing rows are locked for updates. If none exists, a zero-balance
        system account is added and flushed so its ID can be used immediately.
        The database uniqueness index is the final guard against duplicate
        system accounts.
        """
        result = await self.session.execute(
            select(Accounts)
            .where(
                Accounts.is_system.is_(True),
                Accounts.asset == asset,
                Accounts.network == network,
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        account = result.scalar_one_or_none()
        if account is None:
            account = Accounts(
                user_id=None,
                asset=asset,
                network=network,
                is_system=True,
                balance_cache=Decimal("0"),
            )
            self.session.add(account)
            await self.session.flush()
        return account

    async def create_transaction(
        self,
        tx_type: str,
        tx: LedgerTransaction,
        *,
        asset: str,
        network: str,
        status: str = "completed",
        blockchain_tx_hash: str | None = None,
        output_index: int | None = None,
        idempotency_key: str | None = None,
        destination: str | None = None,
    ) -> Transactions:
        """Lock accounts, validate the journal, update caches, and flush rows.

        Account locks are acquired in sorted UUID order to make concurrent
        operations use current balances and reduce deadlock risk. Repeated
        lines for one account are netted for the balance check, while the
        original signed lines are retained in the journal. This method does
        not commit the session.
        """
        self.validate(tx)

        # Stable lock ordering reduces deadlocks when two transfers touch the
        # same accounts in opposite source/destination order.
        account_ids = {line.account_id for line in tx.lines}
        result = await self.session.execute(
            select(Accounts)
            .where(Accounts.id.in_(account_ids))
            .order_by(Accounts.id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        accounts = {account.id: account for account in result.scalars().all()}
        existing_account_ids = set(accounts)
        missing_account_ids = account_ids - existing_account_ids
        if missing_account_ids:
            missing = ", ".join(
                sorted(str(account_id) for account_id in missing_account_ids)
            )
            raise AccountNotFoundError(f"Ledger account(s) not found: {missing}")

        # A transaction may contain multiple lines for one account. Check the
        # resulting net change once per account, after validating asset/network.
        line_totals: dict[UUID, Decimal] = {}
        for line in tx.lines:
            account = accounts[line.account_id]
            if account.asset != asset or account.network != network:
                raise InvalidLedgerTransactionError(
                    "All accounts in a transaction must use the same asset and network"
                )
            line_totals[line.account_id] = (
                line_totals.get(line.account_id, Decimal("0")) + line.amount
            )

        # Update the cached balance in the same DB transaction as the journal
        # insert so a successful commit cannot persist only one representation.
        for account_id, amount in line_totals.items():
            account = accounts[account_id]
            new_balance = (account.balance_cache or Decimal("0")) + amount
            if not account.is_system and new_balance < 0:
                raise InsufficientFundsError(
                    f"Insufficient balance in account {account_id}"
                )
            account.balance_cache = new_balance

        transaction = Transactions(
            tx_type=tx_type,
            asset=asset,
            network=network,
            status=status,
            blockchain_tx_hash=blockchain_tx_hash,
            output_index=output_index,
            idempotency_key=idempotency_key,
            destination=destination,
        )
        transaction.lines = [
            TransactionLines(account_id=line.account_id, amount=line.amount)
            for line in tx.lines
        ]
        self.session.add(transaction)
        await self.session.flush()
        return transaction
