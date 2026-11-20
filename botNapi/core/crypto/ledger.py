"""Public ledger operations shared by API routes and other application code."""

from sqlalchemy.ext.asyncio import AsyncSession

from core.crypto.schema import LedgerTransaction
from core.crypto.service.ledger_service import LedgerService
from models import Transactions


async def create_transaction(
    session: AsyncSession,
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
    """Validate and stage a balanced transaction in the request's DB session."""
    return await LedgerService(session).create_transaction(
        tx_type,
        tx,
        asset=asset,
        network=network,
        status=status,
        blockchain_tx_hash=blockchain_tx_hash,
        output_index=output_index,
        idempotency_key=idempotency_key,
        destination=destination,
    )
