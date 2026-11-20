"""Administrator-only user-management routes."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from api.router.auth import create_user_record
from core.database import get_db
from core.security import get_current_admin
from models import Users
from schema import AdminUserCreate, UserResponse


router = APIRouter(prefix="/api/users", tags=["Users"])


@router.post(
    "",
    response_model=UserResponse,
    status_code=201,
    dependencies=[Depends(get_current_admin)],
)
async def create_user(
    request: AdminUserCreate,
    session: AsyncSession = Depends(get_db),
) -> Users:
    """Allow an administrator to create a user with a selected role."""
    return await create_user_record(
        session,
        handle=request.handle,
        email=request.email,
        password=request.password,
        role=request.role,
    )
