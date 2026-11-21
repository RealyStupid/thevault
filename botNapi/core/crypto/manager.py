"""Asset-manager registry and shared crypto-operation router.

This layer chooses an asset-specific implementation while keeping account
ownership checks and internal transfers common to all registered assets.
Bitcoin is the only manager registered by default at present.
"""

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
    """Construct the Bitcoin-specific implementation for the BTC asset code.

    The factory has the same signature as ``AssetManagerFactory`` so the
    registry can create a manager with the current request session and config.
    """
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
        """Bind request state and choose the asset implementation registry.

        ``asset_managers`` maps normalized asset codes to factories. When no
        mapping is supplied, the built-in registry contains BTC only.
        """
        self.session = session
        self.config = config or get_config()
        self.asset_managers = asset_managers or {"BTC": _bitcoin_manager}

    def for_asset(self, asset: str) -> AssetManager:
        """Return a fresh manager for an asset code, case-insensitively.

        The returned manager shares this ``CryptoManager``'s session and
        configuration. Unsupported codes fail explicitly rather than
        silently selecting a default chain.
        """
        factory = self.asset_managers.get(asset.upper())
        if factory is None:
            raise UnsupportedAssetError(
                f"No chain manager is registered for {asset.upper()}"
            )
        return factory(self.session, self.config)

    async def get_account(self, account_id: UUID, user_id: UUID) -> Accounts:
        """Load an account only when its owner matches ``user_id``.

        Combining both identifiers in the query prevents an account UUID from
        being used to access another user's balance or chain operations.
        """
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
        """Move value between customer accounts without contacting a chain.

        The source receives a negative ledger line and the destination receives
        an equal positive line. Both accounts must represent the same asset
        and network, and system clearing accounts are excluded. The shared
        ledger then locks the accounts and enforces the source balance.
        """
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
        """Delegate a read-only reconciliation to the selected asset manager.

        ``initiated_by_user_id`` is retained in the persisted report record so
        an operator-triggered run has an attributable initiator.
        """
        return await self.for_asset(asset).reconcile(initiated_by_user_id)
