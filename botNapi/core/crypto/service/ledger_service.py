"""Database-backed validation and creation for double-entry ledger records."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.crypto.exceptions import (
    AccountNotFoundError,
    InvalidLedgerTransactionError,
    LedgerUnbalancedError,
)
from core.crypto.schema import LedgerTransaction
from models import Accounts, TransactionLines, Transactions, TransactionTypeEnum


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

    async def create_transaction(
        self,
        tx_type: TransactionTypeEnum,
        tx: LedgerTransaction,
    ) -> Transactions:
        """Validate account references and stage the transaction and its lines."""
        self.validate(tx)

        account_ids = {line.account_id for line in tx.lines}
        result = await self.session.execute(
            select(Accounts.id).where(Accounts.id.in_(account_ids))
        )
        existing_account_ids = set(result.scalars().all())
        missing_account_ids = account_ids - existing_account_ids
        if missing_account_ids:
            missing = ", ".join(
                sorted(str(account_id) for account_id in missing_account_ids)
            )
            raise AccountNotFoundError(f"Ledger account(s) not found: {missing}")

        for line in tx.lines:
            account = await self.session.get(Accounts, line.account_id)
            if account:
                account.balance_cache += line.amount
                
        transaction = Transactions(tx_type=tx_type)
        transaction.lines = [
            TransactionLines(account_id=line.account_id, amount=line.amount)
            for line in tx.lines
        ]
        self.session.add(transaction)
        await self.session.flush()
        return transaction
