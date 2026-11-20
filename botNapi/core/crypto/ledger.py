"""Public ledger operations shared by API routes and other application code."""

from sqlalchemy.ext.asyncio import AsyncSession

from core.crypto.schema import LedgerTransaction
from core.crypto.service.ledger_service import LedgerService
from models import TransactionTypeEnum, Transactions


async def create_transaction(
    session: AsyncSession,
    tx_type: TransactionTypeEnum,
    tx: LedgerTransaction,
) -> Transactions:
    """Validate and stage a balanced transaction in the request's DB session."""
    return await LedgerService(session).create_transaction(tx_type, tx)
