from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.config import settings
from online_cinema.core.security import generate_token, hash_password
from online_cinema.db.session import get_db
from online_cinema.models import ActivationToken, User, UserGroup, UserGroupEnum
from online_cinema.schemas.accounts import (
    MessageResponse,
    ResendActivationRequest,
    UserRegisterRequest,
    UserResponse,
)
from online_cinema.tasks.email import send_activation_email

router = APIRouter(prefix="/api/v1/accounts", tags=["accounts"])


def _new_activation_token(user_id: int) -> ActivationToken:
    return ActivationToken(
        user_id=user_id,
        token=generate_token(),
        expires_at=datetime.now(timezone.utc)
        + timedelta(hours=settings.ACTIVATION_TOKEN_EXPIRE_HOURS),
    )


@router.post("/register", response_model=UserResponse, status_code=201)
async def register(
    data: UserRegisterRequest, db: AsyncSession = Depends(get_db)
) -> User:
    """Register a new account; an activation link is sent by email."""
    email = data.email.lower()

    if await db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")

    group = await db.scalar(
        select(UserGroup).where(UserGroup.name == UserGroupEnum.USER)
    )
    if group is None:
        raise HTTPException(500, "User groups are not initialized")

    user = User(
        email=email,
        hashed_password=hash_password(data.password),
        group_id=group.id,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")

    token = _new_activation_token(user.id)
    db.add(token)
    await db.commit()

    send_activation_email.delay(user.email, token.token)
    return user


@router.get("/activate", response_model=MessageResponse)
async def activate(token: str, db: AsyncSession = Depends(get_db)) -> MessageResponse:
    """Activate an account with the token from the activation email."""
    row = await db.scalar(select(ActivationToken).where(ActivationToken.token == token))
    if row is None:
        raise HTTPException(400, "Invalid activation token")
    if row.expires_at < datetime.now(timezone.utc):
        raise HTTPException(400, "Activation token expired. Request a new one.")

    user = await db.get(User, row.user_id)
    if user is None:
        raise HTTPException(400, "Invalid activation token")

    user.is_active = True
    await db.delete(row)
    await db.commit()
    return MessageResponse(message="Account activated successfully")


@router.post("/resend-activation", response_model=MessageResponse)
async def resend_activation(
    data: ResendActivationRequest, db: AsyncSession = Depends(get_db)
) -> MessageResponse:
    """Send a new activation link if the previous one expired."""
    user = await db.scalar(select(User).where(User.email == data.email.lower()))

    if user is not None and not user.is_active:
        await db.execute(
            delete(ActivationToken).where(ActivationToken.user_id == user.id)
        )
        token = _new_activation_token(user.id)
        db.add(token)
        await db.commit()
        send_activation_email.delay(user.email, token.token)

    return MessageResponse(
        message="If the account exists and is not activated, a new link was sent"
    )
