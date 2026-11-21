"""Authenticated routes for creating and listing custodial asset accounts."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_config
from core.crypto.manager import CryptoManager
from core.crypto.exceptions import UnsupportedAssetError
from core.database import get_db
from core.security import get_current_user
from models import Accounts, RoleEnum, Users
from schema import AccountCreate, AccountResponse


router = APIRouter(prefix="/api/accounts", tags=["Accounts"])


async def _create_account(
    session: AsyncSession,
    *,
    user_id: UUID,
    asset: str,
) -> Accounts:
    """Create one account for a registered asset and the configured network."""
    try:
        CryptoManager(session).for_asset(asset)
    except UnsupportedAssetError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    result = await session.execute(
        select(Accounts.id).where(
            Accounts.user_id == user_id,
            Accounts.asset == asset,
            Accounts.network == get_config().BITCOIN_NETWORK,
        )
    )
    if result.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The user already has an account for this asset and network",
        )

    account = Accounts(
        user_id=user_id,
        asset=asset,
        network=get_config().BITCOIN_NETWORK,
    )
    session.add(account)
    await session.flush()
    await session.commit()
    await session.refresh(account)
    return account


@router.post("", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
async def create_account(
    request: AccountCreate,
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> Accounts:
    """Create a caller-owned account, or an account for a user as an admin."""
    owner_id = request.user_id or current_user.id
    if owner_id != current_user.id and current_user.role != RoleEnum.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may create accounts only for yourself",
        )
    if await session.get(Users, owner_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User was not found",
        )
    return await _create_account(session, user_id=owner_id, asset=request.asset)


@router.get("", response_model=list[AccountResponse])
async def list_accounts(
    user_id: UUID | None = None,
    session: AsyncSession = Depends(get_db),
    current_user: Users = Depends(get_current_user),
) -> list[Accounts]:
    """List the caller's accounts; administrators may select another user."""
    owner_id = user_id or current_user.id
    if owner_id != current_user.id and current_user.role != RoleEnum.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may view only your own accounts",
        )
    result = await session.execute(
        select(Accounts).where(
            Accounts.user_id == owner_id,
            Accounts.is_system.is_(False),
        )
    )
    return list(result.scalars().all())
