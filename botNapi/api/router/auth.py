"""Public registration and login routes."""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.security import create_access_token, hash_password, verify_password
from core.config import get_config
from models import RoleEnum, Users
from schema import LoginRequest, Token, UserRegister, UserResponse


router = APIRouter(prefix="/api/auth", tags=["Authentication"])
logger = logging.getLogger("the_vault.auth")


async def create_user_record(
    session: AsyncSession,
    *,
    handle: str,
    email: str,
    password: str,
    role: RoleEnum = RoleEnum.USER,
) -> Users:
    """Create a user after checking case-insensitive handle and email conflicts."""
    normalized_email = email.strip().lower()
    result = await session.execute(
        select(Users.id).where(
            or_(Users.handle == handle, Users.email == normalized_email)
        )
    )
    if result.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with that handle or email already exists",
        )

    user = Users(
        handle=handle,
        email=normalized_email,
        role=role,
        password_hashed=hash_password(password),
    )
    session.add(user)
    await session.flush()
    await session.commit()
    await session.refresh(user)
    return user


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    request: UserRegister,
    session: AsyncSession = Depends(get_db),
) -> Users:
    """Register a standard user without accepting a client-selected role."""
    return await create_user_record(
        session,
        handle=request.handle,
        email=request.email,
        password=request.password,
    )


@router.post("/token", response_model=Token)
async def login(
    request: LoginRequest,
    session: AsyncSession = Depends(get_db),
) -> Token:
    """Verify credentials and return a signed bearer access token."""
    normalized_email = request.email.strip().lower()
    result = await session.execute(
        select(Users).where(Users.email == normalized_email)
    )
    user = result.scalar_one_or_none()
    password_verified = (
        verify_password(request.password, user.password_hashed)
        if user is not None
        else False
    )
    logger.debug(
        "Login verification: email=%r password_length=%d user_found=%s "
        "password_verified=%s",
        normalized_email,
        len(request.password),
        user is not None,
        password_verified,
    )
    if user is None or not password_verified:
        config = get_config()
        detail: str | dict[str, object] = "Incorrect email or password"
        if config.DEBUG:
            detail = {
                "detail": "Incorrect email or password",
                "debug": {
                    "email": normalized_email,
                    "password_length": len(request.password),
                    "user_found": user is not None,
                    "password_verified": password_verified,
                },
            }
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(
        {"sub": user.email},
    )
    return Token(
        access_token=token,
        token_type="bearer",
    )
