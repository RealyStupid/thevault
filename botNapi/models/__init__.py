"""
    This package contains SQLAlchemy models for the application.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy.dialects.postgresql import UUID, CITEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import (
    Column,
    DateTime,
    Enum,
    ForeignKey,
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

# -- user models --
class RoleEnum(str, enum.Enum):
    ADMIN = "admin"
    USER = "user"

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
