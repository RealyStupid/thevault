"""Bitcoin deposit-address, confirmed-deposit, and withdrawal operations."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import Configs, get_config
from core.crypto.exceptions import (
    BitcoinBackendError,
    InvalidLedgerTransactionError,
)
from core.crypto.ledger import create_transaction
from core.crypto.providers.base import ChainAdapter
from core.crypto.providers.bitcoin_core import BitcoinCoreAdapter
from core.crypto.schema import LedgerLine, LedgerTransaction
from core.crypto.service.ledger_service import LedgerService
from models import Accounts, CryptoAddresses, TransactionTypeEnum, Transactions


_SATOSHI = Decimal("0.00000001")


class BitcoinManager:
    """Apply Bitcoin-specific network rules before using the shared ledger."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        config: Configs | None = None,
        adapter: ChainAdapter | None = None,
    ):
        self.session = session
        self.config = config or get_config()
        self.adapter = adapter or BitcoinCoreAdapter(self.config)
        self.ledger = LedgerService(session)

    def _validate_account(self, account: Accounts) -> None:
        """Ensure an account belongs to the configured Bitcoin network."""
        if account.asset != "BTC" or account.network != self.config.BITCOIN_NETWORK:
            raise InvalidLedgerTransactionError(
                "The account is not a BTC account on the configured network"
            )

    async def create_deposit_address(self, account: Accounts) -> CryptoAddresses:
        """Generate and persist a fresh Bitcoin deposit address for an account."""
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
        """Credit each previously unseen receive output after configured confirms."""
        entries = await self.adapter.list_transactions()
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
        """Reserve user balance durably before any external Bitcoin broadcast."""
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
        """Broadcast a reserved withdrawal and persist its returned chain ID."""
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
