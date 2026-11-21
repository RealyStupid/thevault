"""Public facade for shared ledger operations.

Callers provide the active request's SQLAlchemy session and domain transaction.
This module deliberately leaves commit/rollback ownership to the caller (or
the request-scoped database dependency), so a caller can compose ledger work
with other database changes in one transaction.
"""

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
    """Validate and stage a balanced transaction in the request's DB session.

    The service checks account membership, asset/network agreement, and
    available customer balances, updates cached balances, and flushes the
    transaction header and signed lines. ``flush`` sends pending changes to
    the database but does not commit them; the caller retains transaction
    control. Optional chain and retry metadata are passed through unchanged.
    """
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
