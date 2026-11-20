"""Development-only HTTP endpoint for exercising ledger transactions."""

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.crypto.exceptions import (
    AccountNotFoundError,
    InvalidLedgerTransactionError,
    LedgerUnbalancedError,
)
from core.crypto.ledger import create_transaction
from core.crypto.schema import LedgerLine, LedgerTransaction
from core.database import get_db
from models import TransactionTypeEnum


router = APIRouter(prefix="/api/test/ledger", tags=["Ledger test"])


class LedgerLineRequest(BaseModel):
    """Request representation of one account and its signed amount."""

    account_id: UUID
    amount: Decimal


class LedgerTransactionRequest(BaseModel):
    """Request body for recording a balanced transaction in the ledger."""

    tx_type: TransactionTypeEnum
    lines: list[LedgerLineRequest] = Field(min_length=2)


class LedgerTransactionResponse(BaseModel):
    """Transaction identifier and lines accepted by the ledger service."""

    transaction_id: UUID
    tx_type: TransactionTypeEnum
    lines: list[LedgerLineRequest]


@router.post(
    "/transactions",
    response_model=LedgerTransactionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_ledger_transaction(
    request: LedgerTransactionRequest,
    session: AsyncSession = Depends(get_db),
) -> LedgerTransactionResponse:
    """Persist a balanced transaction so developers can test the ledger API."""
    transaction = LedgerTransaction(
        lines=[
            LedgerLine(account_id=line.account_id, amount=line.amount)
            for line in request.lines
        ]
    )

    try:
        record = await create_transaction(session, request.tx_type, transaction)
    except LedgerUnbalancedError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except InvalidLedgerTransactionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return LedgerTransactionResponse(
        transaction_id=record.id,
        tx_type=record.tx_type,
        lines=request.lines,
    )
