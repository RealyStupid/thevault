"""Pydantic request and response models used by API routes."""

import uuid
from decimal import Decimal
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

from models import RoleEnum


class UserRegister(BaseModel):
    """Public signup body and administrator-created user body."""

    handle: str = Field(min_length=3, max_length=30, pattern=r"^[a-zA-Z0-9_\-]+$")
    email: str = Field(
        min_length=6,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    password: str = Field(min_length=12, max_length=128)


class AdminUserCreate(UserRegister):
    """Administrator-only user creation with explicit role assignment."""

    role: RoleEnum = RoleEnum.USER


class UserResponse(BaseModel):
    """Public user fields; password hashes are never serialized."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    handle: str
    email: str
    role: RoleEnum


class LoginRequest(BaseModel):
    """Credentials used to obtain a bearer access token."""

    email: str
    password: str


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AccountCreate(BaseModel):
    """Request to create an asset account for the caller or chosen user."""

    asset: str = Field(min_length=2, max_length=16, pattern=r"^[A-Z0-9]+$")
    user_id: uuid.UUID | None = None


class AccountResponse(BaseModel):
    """Public account details including its current cached ledger balance."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    asset: str
    network: str
    balance_cache: Decimal


class DepositAddressRequest(BaseModel):
    """Account that should receive a newly generated chain deposit address."""

    account_id: uuid.UUID


class DepositAddressResponse(BaseModel):
    """A chain address assigned to an account."""

    id: uuid.UUID
    account_id: uuid.UUID
    asset: str
    network: str
    address: str


class InternalTransferRequest(BaseModel):
    """Signed-in user's internal transfer request to another account."""

    source_account_id: uuid.UUID
    destination_account_id: uuid.UUID
    amount: Decimal = Field(gt=0, max_digits=38, decimal_places=18)


class WithdrawalRequest(BaseModel):
    """Signed-in user's request to send an asset to an external address."""

    account_id: uuid.UUID
    amount: Decimal = Field(gt=0, max_digits=38, decimal_places=18)
    destination: str = Field(min_length=14, max_length=255)


class DepositAddressOperation(DepositAddressRequest):
    """Discriminated operation that asks the asset manager for an address."""

    operation: Literal["deposit_address"]


class DepositSyncOperation(BaseModel):
    """Discriminated operation that scans chain data for confirmed deposits."""

    operation: Literal["deposit_sync"]
    asset: str = "BTC"


class InternalTransferOperation(InternalTransferRequest):
    """Discriminated operation for an internal, ledger-only payment."""

    operation: Literal["internal_transfer"]


class WithdrawalOperation(WithdrawalRequest):
    """Discriminated external withdrawal with a retry-safe request key."""

    operation: Literal["withdrawal"]
    idempotency_key: str = Field(min_length=8, max_length=128)


CryptoOperation = Annotated[
    Union[
        DepositAddressOperation,
        DepositSyncOperation,
        InternalTransferOperation,
        WithdrawalOperation,
    ],
    Field(discriminator="operation"),
]


class TransactionResponse(BaseModel):
    """Status and identifiers for a persisted ledger or chain transaction."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tx_type: str
    asset: str
    network: str
    status: str
    blockchain_tx_hash: str | None = None
    destination: str | None = None


class DepositSyncResponse(BaseModel):
    """Summary of confirmed chain deposits credited during a sync request."""

    credited: int
    transactions: list[TransactionResponse]


class ReconciliationRequest(BaseModel):
    """Asset whose current provider and ledger state should be audited."""

    asset: str = Field(
        default="BTC",
        min_length=2,
        max_length=16,
        pattern=r"^[A-Z0-9]+$",
    )