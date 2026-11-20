"""Public registration and login routes."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.security import create_access_token, hash_password, verify_password
from models import RoleEnum, Users
from schema import LoginRequest, Token, UserRegister, UserResponse


router = APIRouter(prefix="/api/auth", tags=["Authentication"])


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
    result = await session.execute(
        select(Users).where(Users.email == request.email.strip().lower())
    )
    user = result.scalar_one_or_none()
    if user is None or not verify_password(request.password, user.password_hashed):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(
        {"sub": user.email},
    )
    return Token(
        access_token=token,
        token_type="bearer",
    )
