"""Authenticated routes that dispatch crypto actions to asset managers."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_config
from core.crypto.manager import CryptoManager
from core.crypto.reconciliation import ReconciliationReport
from core.crypto.exceptions import (
    AccountNotFoundError,
    BitcoinBackendError,
    InsufficientFundsError,
    InvalidLedgerTransactionError,
    UnsupportedAssetError,
)
from core.database import get_db
from core.security import get_current_admin, get_current_user
from models import (
    Accounts,
    ReconciliationRuns,
    TransactionLines,
    Transactions,
    Users,
)
from schema import (
    CryptoOperation,
    DepositAddressRequest,
    DepositAddressResponse,
    DepositSyncResponse,
    InternalTransferRequest,
    ReconciliationRequest,
    TransactionResponse,
    WithdrawalRequest,
)


router = APIRouter(prefix="/api/crypto", tags=["Crypto"])


@router.post(
    "/reconciliation",
    response_model=ReconciliationReport,
    status_code=status.HTTP_201_CREATED,
)
async def run_reconciliation(
    request: ReconciliationRequest,
    session: AsyncSession = Depends(get_db),
    current_admin: Users = Depends(get_current_admin),
) -> ReconciliationReport:
    """Run and persist a read-only reconciliation for the selected asset."""
    try:
        return await CryptoManager(session).reconcile(
            request.asset,
            current_admin.id,
        )
    except UnsupportedAssetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BitcoinBackendError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get(
    "/reconciliation",
    response_model=list[ReconciliationReport],
)
async def list_reconciliation_runs(
    asset: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
    current_admin: Users = Depends(get_current_admin),
) -> list[ReconciliationReport]:
    """Return recent saved reconciliation reports to an administrator."""
    query = select(ReconciliationRuns).order_by(
        ReconciliationRuns.created_at.desc()
    )
    if asset is not None:
        query = query.where(ReconciliationRuns.asset == asset.upper())
    result = await session.execute(query.limit(limit))
    return [
        ReconciliationReport.model_validate(run.report)
        for run in result.scalars().all()
    ]


def _transaction_response(record: Transactions) -> TransactionResponse:
    """Keep transaction responses limited to identifiers and public status."""
    return TransactionResponse(
        id=record.id,
        tx_type=record.tx_type,
        asset=record.asset,
        network=record.network,
        status=record.status,
        blockchain_tx_hash=record.blockchain_tx_hash,
        destination=record.destination,
    )


@router.post(
    "/transactions",
    response_model=DepositAddressResponse | DepositSyncResponse | TransactionResponse,
)
async def route_crypto_operation(
    request: CryptoOperation,
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> DepositAddressResponse | DepositSyncResponse | TransactionResponse:
    """Dispatch a tagged crypto operation to its asset manager or the ledger."""
    if request.operation == "deposit_address":
        return await create_deposit_address(
            DepositAddressRequest(account_id=request.account_id),
            session,
            current_user,
        )
    if request.operation == "deposit_sync":
        return await sync_deposits(
            request.asset,
            session,
            current_user,
        )
    if request.operation == "internal_transfer":
        return await transfer_internally(
            InternalTransferRequest(
                source_account_id=request.source_account_id,
                destination_account_id=request.destination_account_id,
                amount=request.amount,
            ),
            session,
            current_user,
        )
    return await withdraw(
        WithdrawalRequest(
            account_id=request.account_id,
            amount=request.amount,
            destination=request.destination,
        ),
        request.idempotency_key,
        session,
        current_user,
    )


@router.post(
    "/deposit-addresses",
    response_model=DepositAddressResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_deposit_address(
    request: DepositAddressRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> DepositAddressResponse:
    """Ask the selected asset manager for a chain address owned by the caller."""
    manager = CryptoManager(session)
    try:
        account = await manager.get_account(request.account_id, current_user.id)
        address = await manager.for_asset(account.asset).create_deposit_address(account)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UnsupportedAssetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BitcoinBackendError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    await session.commit()
    await session.refresh(address)

    return DepositAddressResponse(
        id=address.id,
        account_id=request.account_id,
        asset=address.asset,
        network=address.network,
        address=address.address,
    )


@router.post("/deposits/sync", response_model=DepositSyncResponse)
async def sync_deposits(
    asset: str = "BTC",
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> DepositSyncResponse:
    """Credit only chain-reported deposits for this user after confirmation depth."""
    try:
        records = await CryptoManager(session).for_asset(
            asset.upper()
        ).sync_confirmed_deposits(current_user.id)
    except UnsupportedAssetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BitcoinBackendError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    await session.commit()
    for record in records:
        await session.refresh(record)
    return DepositSyncResponse(
        credited=len(records),
        transactions=[_transaction_response(record) for record in records],
    )


@router.post(
    "/transfers",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def transfer_internally(
    request: InternalTransferRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> TransactionResponse:
    """Move value between customer accounts without sending an on-chain payment."""
    manager = CryptoManager(session)
    try:
        source = await manager.get_account(
            request.source_account_id,
            current_user.id,
        )
        destination = await session.get(Accounts, request.destination_account_id)
        if destination is None:
            raise AccountNotFoundError(
                f"Account {request.destination_account_id} was not found"
            )
        if source.id == destination.id:
            raise InvalidLedgerTransactionError(
                "Source and destination accounts must be different"
            )
        record = await manager.internal_transfer(
            source,
            destination,
            request.amount,
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InsufficientFundsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (InvalidLedgerTransactionError, UnsupportedAssetError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await session.commit()
    await session.refresh(record)
    return _transaction_response(record)


@router.post(
    "/withdrawals",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def withdraw(
    request: WithdrawalRequest,
    idempotency_key: str = Header(
        min_length=8,
        max_length=128,
        alias="Idempotency-Key",
    ),
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> TransactionResponse:
    """Reserve BTC value, then broadcast through the configured wallet adapter."""
    settings = get_config()
    try:
        manager = CryptoManager(session)
        account = await manager.get_account(request.account_id, current_user.id)
        bitcoin = manager.for_asset(account.asset)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UnsupportedAssetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    existing_result = await session.execute(
        select(Transactions).where(Transactions.idempotency_key == idempotency_key)
    )
    existing = existing_result.scalar_one_or_none()
    if existing is not None:
        owner_result = await session.execute(
            select(TransactionLines.amount).where(
                TransactionLines.transaction_id == existing.id,
                TransactionLines.account_id == account.id,
            )
        )
        existing_amount = owner_result.scalar_one_or_none()
        if (
            existing_amount is None
            or existing_amount != -request.amount
            or existing.destination != request.destination
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency key was already used for a different withdrawal",
            )
        if existing.status == "broadcast":
            return _transaction_response(existing)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Withdrawal {existing.id} is {existing.status} and must not be retried",
        )

    if not settings.BITCOIN_BROADCAST_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Bitcoin withdrawal broadcasting is disabled",
        )

    try:
        if not await bitcoin.validate_destination(request.destination):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Bitcoin withdrawal address is invalid for the configured network",
            )
    except BitcoinBackendError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        record = await bitcoin.create_withdrawal_intent(
            account,
            request.amount,
            request.destination,
            idempotency_key,
        )
    except InsufficientFundsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidLedgerTransactionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        record = await bitcoin.broadcast_withdrawal(
            record,
            request.amount,
            request.destination,
        )
    except BitcoinBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"Withdrawal {record.id} is reserved for reconciliation; "
                "do not retry with a new idempotency key."
            ),
        ) from exc
    return _transaction_response(record)


@router.get("/transactions/{transaction_id}", response_model=TransactionResponse)
async def get_transaction(
    transaction_id: UUID,
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> TransactionResponse:
    """Return a transaction only when it has a ledger line for this user."""
    result = await session.execute(
        select(Transactions)
        .join(TransactionLines)
        .join(Accounts)
        .where(
            Transactions.id == transaction_id,
            Accounts.user_id == current_user.id,
        )
    )
    record = result.unique().scalar_one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail="Transaction was not found")
    return _transaction_response(record)
