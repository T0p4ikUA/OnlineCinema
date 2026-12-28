from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from online_cinema.core.deps import require_role
from online_cinema.db.session import get_db
from online_cinema.models import ActivationToken, User, UserGroup, UserGroupEnum
from online_cinema.schemas.accounts import AdminUserResponse, ChangeGroupRequest

router = APIRouter(prefix="/api/v1/admin/users", tags=["admin"])

admin_only = require_role(UserGroupEnum.ADMIN)


def _to_response(user: User) -> AdminUserResponse:
    return AdminUserResponse(
        id=user.id,
        email=user.email,
        is_active=user.is_active,
        group=user.group.name,
        created_at=user.created_at,
    )


async def _get_user(db: AsyncSession, user_id: int) -> User:
    user = await db.scalar(
        select(User).options(joinedload(User.group)).where(User.id == user_id)
    )
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return user


@router.get("", response_model=list[AdminUserResponse])
async def list_users(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _: User = Depends(admin_only),
    db: AsyncSession = Depends(get_db),
) -> list[AdminUserResponse]:
    """List users (admin only)."""
    result = await db.scalars(
        select(User)
        .options(joinedload(User.group))
        .order_by(User.id)
        .offset(skip)
        .limit(limit)
    )
    return [_to_response(u) for u in result.unique()]


@router.patch("/{user_id}/group", response_model=AdminUserResponse)
async def change_group(
    user_id: int,
    data: ChangeGroupRequest,
    admin: User = Depends(admin_only),
    db: AsyncSession = Depends(get_db),
) -> AdminUserResponse:
    """Change a user's group (admin only)."""
    if user_id == admin.id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "You cannot change your own group"
        )
    user = await _get_user(db, user_id)
    group = await db.scalar(select(UserGroup).where(UserGroup.name == data.group))
    if group is None:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Group not found")
    user.group = group
    await db.commit()
    return _to_response(user)


@router.post("/{user_id}/activate", response_model=AdminUserResponse)
async def activate_user(
    user_id: int,
    _: User = Depends(admin_only),
    db: AsyncSession = Depends(get_db),
) -> AdminUserResponse:
    """Manually activate a user account (admin only)."""
    user = await _get_user(db, user_id)
    user.is_active = True
    await db.execute(delete(ActivationToken).where(ActivationToken.user_id == user.id))
    await db.commit()
    return _to_response(user)
