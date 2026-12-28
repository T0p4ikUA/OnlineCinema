from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.security import verify_password
from online_cinema.db.session import get_db
from online_cinema.models import User

basic_scheme = HTTPBasic(auto_error=False)


async def docs_user(
    credentials: HTTPBasicCredentials | None = Depends(basic_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Sign in to view the API documentation",
        headers={"WWW-Authenticate": 'Basic realm="API documentation"'},
    )
    if credentials is None:
        raise unauthorized
    user = await db.scalar(
        select(User).where(User.email == credentials.username.lower())
    )
    if (
        user is None
        or not user.is_active
        or not verify_password(credentials.password, user.hashed_password)
    ):
        raise unauthorized
    return user
