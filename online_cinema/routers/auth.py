from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.config import settings
from online_cinema.core.deps import get_current_user
from online_cinema.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_token,
    hash_password,
    verify_password,
)
from online_cinema.db.session import get_db
from online_cinema.models import PasswordResetToken, RefreshToken, User
from online_cinema.schemas.accounts import (
    AccessTokenResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    ResetPasswordRequest,
    TokenPairResponse,
)
from online_cinema.tasks.email import send_password_reset_email

router = APIRouter(prefix="/api/v1/accounts", tags=["auth"])


async def _revoke_refresh_tokens(db: AsyncSession, user_id: int) -> None:
    await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user_id))


@router.post("/login", response_model=TokenPairResponse)
async def login(
    data: LoginRequest, db: AsyncSession = Depends(get_db)
) -> TokenPairResponse:
    """Log in and receive an access/refresh token pair."""
    user = await db.scalar(select(User).where(User.email == data.email.lower()))
    if user is None or not verify_password(data.password, user.hashed_password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account is not activated")

    access = create_access_token(user.id)
    refresh, expires_at = create_refresh_token(user.id)
    db.add(RefreshToken(user_id=user.id, token=refresh, expires_at=expires_at))
    await db.commit()
    return TokenPairResponse(access_token=access, refresh_token=refresh)


@router.post("/refresh", response_model=AccessTokenResponse)
async def refresh_access_token(
    data: RefreshRequest, db: AsyncSession = Depends(get_db)
) -> AccessTokenResponse:
    """Exchange a valid refresh token for a new access token."""
    invalid = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")
    try:
        user_id = decode_token(data.refresh_token, "refresh")
    except ValueError:
        raise invalid

    row = await db.scalar(
        select(RefreshToken).where(RefreshToken.token == data.refresh_token)
    )
    if (
        row is None
        or row.user_id != user_id
        or row.expires_at < datetime.now(timezone.utc)
    ):
        raise invalid

    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise invalid
    return AccessTokenResponse(access_token=create_access_token(user_id))


@router.post("/logout", response_model=MessageResponse)
async def logout(
    data: LogoutRequest, db: AsyncSession = Depends(get_db)
) -> MessageResponse:
    """Log out by revoking the given refresh token."""
    await db.execute(
        delete(RefreshToken).where(RefreshToken.token == data.refresh_token)
    )
    await db.commit()
    return MessageResponse(message="Logged out")


@router.post("/change-password", response_model=MessageResponse)
async def change_password(
    data: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Change the password by providing the old and the new one."""
    if not verify_password(data.old_password, user.hashed_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Old password is incorrect")
    if data.old_password == data.new_password:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "New password must differ from the old one",
        )
    user.hashed_password = hash_password(data.new_password)
    await _revoke_refresh_tokens(db, user.id)
    await db.commit()
    return MessageResponse(message="Password changed")


@router.post("/forgot-password", response_model=MessageResponse)
async def forgot_password(
    data: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)
) -> MessageResponse:
    """Email a password reset token to an active account."""
    user = await db.scalar(select(User).where(User.email == data.email.lower()))
    if user is not None and user.is_active:
        await db.execute(
            delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id)
        )
        token = PasswordResetToken(
            user_id=user.id,
            token=generate_token(),
            expires_at=datetime.now(timezone.utc)
            + timedelta(hours=settings.PASSWORD_RESET_TOKEN_EXPIRE_HOURS),
        )
        db.add(token)
        await db.commit()
        send_password_reset_email.delay(user.email, token.token)
    return MessageResponse(
        message="If the account exists and is active, a reset email was sent"
    )


@router.post("/reset-password", response_model=MessageResponse)
async def reset_password(
    data: ResetPasswordRequest, db: AsyncSession = Depends(get_db)
) -> MessageResponse:
    """Set a new password using a reset token from the email."""
    row = await db.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token == data.token)
    )
    if row is None or row.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired token")

    user = await db.get(User, row.user_id)
    if user is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired token")

    user.hashed_password = hash_password(data.new_password)
    await db.delete(row)
    await _revoke_refresh_tokens(db, user.id)
    await db.commit()
    return MessageResponse(message="Password has been reset")
