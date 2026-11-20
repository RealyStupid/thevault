"""
    This package contains SQLAlchemy models for the application.
"""
import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy.dialects.postgresql import UUID, CITEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import (
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)

from core.database import Base

# helper functions
def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

def now_col() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

# -- enums --
class RoleEnum(str, enum.Enum):
    ADMIN = "admin"
    USER = "user"

class AssetTypeEnum(str, enum.Enum):
    BTC = "BTC"

class TransactionTypeEnum(str, enum.Enum):
    DEPOSIT = "deposit"             # deposit, when a user adds coins to the master wallet
    WITHDRAWAL = "withdrawal"         # withdrawal, when coins leave the master wallet
    INTERNAL_EXCHANGE = "internal"  # internal, meaning the coins never leave the master wallet

class Users(Base):
    __tablename__ = "users"

    id:                 Mapped[uuid.UUID]       = uuid_pk()

    handle:             Mapped[str]             = mapped_column(CITEXT, unique=True, nullable=False)
    email:              Mapped[str]             = mapped_column(CITEXT, unique=True, nullable=False)
    role:               Mapped[RoleEnum]        = mapped_column(
                                                    Enum(RoleEnum, name="user_role_enum", native_enum=True, values_callable=lambda obj: [e.value for e in obj]),
                                                    default=RoleEnum.USER, server_default=RoleEnum.USER.value, nullable=False
                                                )
    password_hashed:    Mapped[str]             = mapped_column(Text, nullable=False)

    # relationships
    accounts:           Mapped[list["Accounts"]]        = relationship(back_populates="user", cascade="all, delete-orphan")
    addresses:          Mapped[list["CryptoAddresses"]] = relationship(back_populates="user", cascade="all, delete-orphan")

# -- Crypto Deposit Addresses --
class CryptoAddresses(Base):
    __tablename__ = "crypto_addresses"

    id:                 Mapped[uuid.UUID]       = uuid_pk()
    user_id:            Mapped[uuid.UUID]       = mapped_column(ForeignKey("users.id"), nullable=False)
    asset:              Mapped[AssetTypeEnum]   = mapped_column(
                                                        Enum(AssetTypeEnum, name="crypto_addrs_enum", native_enum=True, values_callable=lambda obj: [e.value for e in obj]),
                                                        nullable=False
                                                    )
    address:            Mapped[str]             = mapped_column(String(255), unique=True, nullable=False)
    
    user:               Mapped["Users"]         = relationship(back_populates="addresses")

# -- Ledger Accounts --
class Accounts(Base):
    __tablename__ = "accounts"

    id:                 Mapped[uuid.UUID]       = uuid_pk()
    user_id:            Mapped[uuid.UUID]       = mapped_column(ForeignKey("users.id"), nullable=False)
    
    asset:              Mapped[AssetTypeEnum]   = mapped_column(
                                                        Enum(AssetTypeEnum, name="account_asset_enum", native_enum=True, values_callable=lambda obj: [e.value for e in obj]),
                                                        nullable=False
                                                    )

    # ALWAYS USE NUMERIC FOR MONEY/CRYPTO
    balance_cache:      Mapped[Decimal]         = mapped_column(
                                                    Numeric(precision=38, scale=18), 
                                                    default=Decimal("0.0"), 
                                                    server_default="0.0", 
                                                    nullable=True
                                                )

    user:               Mapped["Users"]                     = relationship(back_populates="accounts")
    lines:              Mapped[list["TransactionLines"]]    = relationship(back_populates="account")

    __table_args__ = (
    UniqueConstraint(
        "user_id",
        "asset",
        name="uq_user_asset_account"
    ),
)

# -- Transaction Header --
class Transactions(Base):
    __tablename__ = "transactions"

    id:                 Mapped[uuid.UUID]       = uuid_pk()
    tx_type:            Mapped[TransactionTypeEnum] = mapped_column(
                                                        Enum(TransactionTypeEnum, name="tx_type_enum", native_enum=True, values_callable=lambda obj: [e.value for e in obj]), 
                                                        nullable=False
                                                    )
    
    blockchain_tx_hash: Mapped[str | None]      = mapped_column(String(255), unique=True, nullable=True) 
    created_at:         Mapped[datetime]        = now_col()

    lines:              Mapped[list["TransactionLines"]] = relationship(back_populates="transaction", cascade="all, delete-orphan")

# -- Transaction Lines --
class TransactionLines(Base):
    __tablename__ = "transaction_lines"

    id:                 Mapped[uuid.UUID]       = uuid_pk()
    transaction_id:     Mapped[uuid.UUID]       = mapped_column(ForeignKey("transactions.id"), nullable=False)
    account_id:         Mapped[uuid.UUID]       = mapped_column(ForeignKey("accounts.id"), nullable=False)
    
    amount:             Mapped[Decimal]         = mapped_column(Numeric(precision=38, scale=18), nullable=False)

    transaction:        Mapped["Transactions"]  = relationship(back_populates="lines")
    account:            Mapped["Accounts"]      = relationship(back_populates="lines")