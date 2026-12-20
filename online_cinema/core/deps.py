from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from online_cinema.core.security import decode_token
from online_cinema.db.session import get_db
from online_cinema.models import User, UserGroupEnum

bearer_scheme = HTTPBearer(auto_error=False)

ROLE_RANK = {
    UserGroupEnum.USER: 1,
    UserGroupEnum.MODERATOR: 2,
    UserGroupEnum.ADMIN: 3,
}


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None:
        raise _unauthorized()
    try:
        user_id = decode_token(credentials.credentials, "access")
    except ValueError:
        raise _unauthorized("Invalid or expired token")

    user = await db.scalar(
        select(User).options(joinedload(User.group)).where(User.id == user_id)
    )
    if user is None or not user.is_active:
        raise _unauthorized("Invalid or expired token")
    return user


def require_role(minimum: UserGroupEnum) -> Callable[..., Awaitable[User]]:
    async def checker(user: User = Depends(get_current_user)) -> User:
        if ROLE_RANK[user.group.name] < ROLE_RANK[minimum]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not enough permissions")
        return user

    return checker
