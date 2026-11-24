"""Password hashing, access-token creation, and current-user dependencies."""

from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_config
from core.database import get_db
from models import RoleEnum, Users

pwd_context = PasswordHash.recommended()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token")


def hash_password(password: str) -> str:
    """Hash a plaintext password using the configured recommended algorithm."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Compare a submitted password with its stored password hash."""
    return pwd_context.verify(plain_password, hashed_password)

def get_active_secret_key() -> str:
    """Return the primary secret key used for signing new tokens."""
    return get_config().SECRET_KEY

def get_verification_keys() -> list[str]:
    """Return a list of valid keys for token verification.
    
    Includes the primary key and any fallback/previous keys configured
    to support seamless key rotation without invalidating active sessions.
    """
    settings = get_config()
    keys = [settings.SECRET_KEY]

    # Check for a fallback key if one is defined during a rotation window
    previous_key = getattr(settings, "SECRET_KEY_PREVIOUS", None)
    if previous_key:
        keys.append(previous_key)
        
    return keys

def create_access_token(
    data: dict[str, str],
    expires_delta: timedelta | None = None,
) -> str:
    """Sign an access token with an expiration based on application settings."""
    settings = get_config()
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta
        or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire})

    return jwt.encode(to_encode, get_active_secret_key(), algorithm=settings.ALGORITHM)


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> Users:
    """Decode a bearer token and load the user named by its subject claim."""
    settings = get_config()
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = None
    
    # Attempt to decode the token using the primary key, then fallback keys
    for secret in get_verification_keys():
        try:
            payload = jwt.decode(token, secret, algorithms=[settings.ALGORITHM])
            break  # Stop trying if the signature is valid
        except JWTError:
            continue
            
    if payload is None:
        raise credentials_exception

    email = payload.get("sub")
    if not isinstance(email, str):
        raise credentials_exception

    result = await db.execute(select(Users).where(Users.email == email))
    user = result.scalar_one_or_none()
    if user is None:
        raise credentials_exception
    return user


async def get_current_admin(
    current_user: Users = Depends(get_current_user),
) -> Users:
    """Require an authenticated administrator for user-management routes."""
    if current_user.role != RoleEnum.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required",
        )
    return current_user
