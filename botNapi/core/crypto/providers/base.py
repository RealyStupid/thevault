"""Structural interfaces for asset managers and chain-provider adapters.

Protocols describe the methods callers rely on without requiring concrete
inheritance. This lets a manager use a production RPC adapter or a test
double with the same method shape.
"""

from decimal import Decimal
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from core.crypto.reconciliation import ReconciliationReport

if TYPE_CHECKING:
    from models import Accounts, CryptoAddresses, Transactions


class AssetManager(Protocol):
    """Operations exposed by a module that supports one blockchain asset.

    Implementations coordinate asset-specific chain rules with the shared
    ledger. They own the higher-level workflow, while ``ChainAdapter`` below
    provides the lower-level node/wallet operations.
    """

    async def validate_destination(self, address: str) -> bool:
        """Validate an external withdrawal destination on the active network."""
        ...

    async def create_deposit_address(self, account: "Accounts") -> "CryptoAddresses":
        """Create and persist a deposit address for an asset account."""
        ...

    async def sync_confirmed_deposits(self, user_id: UUID) -> list["Transactions"]:
        """Credit confirmed chain deposits belonging to a user."""
        ...

    async def create_withdrawal_intent(
        self,
        account: "Accounts",
        amount: Decimal,
        destination: str,
        idempotency_key: str,
    ) -> "Transactions":
        """Reserve value before any external broadcast."""
        ...

    async def broadcast_withdrawal(
        self,
        record: "Transactions",
        amount: Decimal,
        destination: str,
    ) -> "Transactions":
        """Submit a reserved withdrawal to the asset's chain provider."""
        ...

    async def reconcile(self, initiated_by_user_id: UUID) -> ReconciliationReport:
        """Compare provider state with persisted accounting records."""
        ...


class ChainAdapter(Protocol):
    """Operations an asset manager may delegate to a chain provider.

    ``BitcoinManager`` accepts this protocol as an injected dependency. The
    production implementation is ``BitcoinCoreAdapter``; tests can supply a
    deterministic fake without changing deposit, withdrawal, or reconciliation
    logic.
    """

    async def new_deposit_address(self, label: str) -> str:
        """Create a fresh address controlled by the configured provider wallet."""
        ...

    async def validate_address(self, address: str) -> bool:
        """Validate an external destination for the provider's configured network."""
        ...

    async def list_transactions(self) -> list[dict[str, object]]:
        """Return wallet transaction entries used to discover deposits."""
        ...

    async def get_balance_summary(self) -> dict[str, Decimal]:
        """Return confirmed, pending, and immature wallet balances."""
        ...

    async def send_to_address(self, address: str, amount: float) -> str:
        """Broadcast a transaction and return its chain transaction identifier."""
        ...
