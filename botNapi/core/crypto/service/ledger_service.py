"""Database-backed validation and creation for double-entry ledger records."""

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
    """Apply ledger rules and stage transaction rows using one async session."""

    def __init__(self, session: AsyncSession):
        """Keep the request-scoped session used by all ledger database work."""
        self.session = session

    def validate(self, tx: LedgerTransaction) -> None:
        """Require at least two account lines and signed amounts summing to zero."""
        if len(tx.lines) < 2:
            raise InvalidLedgerTransactionError(
                "A ledger transaction must contain at least two account lines"
            )

        total = sum(line.amount for line in tx.lines)
        if total != Decimal("0"):
            raise LedgerUnbalancedError(f"Transaction unbalanced: {total}")

    async def get_system_account(self, asset: str, network: str) -> Accounts:
        """Return or stage the single clearing account for an asset and network."""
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
        """Lock affected accounts, validate balances, and stage a balanced event."""
        self.validate(tx)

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
