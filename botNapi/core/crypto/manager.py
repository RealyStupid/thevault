"""Asset-manager registry and shared crypto-operation router."""

from collections.abc import Callable, Mapping
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import Configs, get_config
from core.crypto.bitcoin import BitcoinManager
from core.crypto.exceptions import (
    AccountNotFoundError,
    InvalidLedgerTransactionError,
    UnsupportedAssetError,
)
from core.crypto.ledger import create_transaction
from core.crypto.providers.base import AssetManager
from core.crypto.reconciliation import ReconciliationReport
from core.crypto.schema import LedgerLine, LedgerTransaction
from models import Accounts, TransactionTypeEnum, Transactions


AssetManagerFactory = Callable[[AsyncSession, Configs], AssetManager]


def _bitcoin_manager(session: AsyncSession, config: Configs) -> AssetManager:
    """Construct the Bitcoin-specific implementation for the BTC asset code."""
    return BitcoinManager(session, config=config)


class CryptoManager:
    """Resolve assets for chain operations, transfers, and reconciliation."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        config: Configs | None = None,
        asset_managers: Mapping[str, AssetManagerFactory] | None = None,
    ):
        self.session = session
        self.config = config or get_config()
        self.asset_managers = asset_managers or {"BTC": _bitcoin_manager}

    def for_asset(self, asset: str) -> AssetManager:
        """Return the registered manager or reject an unsupported asset code."""
        factory = self.asset_managers.get(asset.upper())
        if factory is None:
            raise UnsupportedAssetError(
                f"No chain manager is registered for {asset.upper()}"
            )
        return factory(self.session, self.config)

    async def get_account(self, account_id: UUID, user_id: UUID) -> Accounts:
        """Load a user-owned account or raise the domain's not-found error."""
        result = await self.session.execute(
            select(Accounts).where(
                Accounts.id == account_id,
                Accounts.user_id == user_id,
            )
        )
        account = result.scalar_one_or_none()
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} was not found")
        return account

    async def internal_transfer(
        self,
        source: Accounts,
        destination: Accounts,
        amount: Decimal,
    ) -> Transactions:
        """Route an internal payment to the shared balance-enforcing ledger."""
        if source.asset != destination.asset or source.network != destination.network:
            raise InvalidLedgerTransactionError(
                "Internal transfers require matching assets and networks"
            )
        if source.is_system or destination.is_system:
            raise InvalidLedgerTransactionError(
                "Internal transfers must use customer accounts"
            )
        return await create_transaction(
            self.session,
            TransactionTypeEnum.INTERNAL_TRANSFER.value,
            LedgerTransaction(
                lines=[
                    LedgerLine(source.id, -amount),
                    LedgerLine(destination.id, amount),
                ]
            ),
            asset=source.asset,
            network=source.network,
        )

    async def reconcile(
        self,
        asset: str,
        initiated_by_user_id: UUID,
    ) -> ReconciliationReport:
        """Run the selected asset manager's read-only reconciliation checks."""
        return await self.for_asset(asset).reconcile(initiated_by_user_id)
