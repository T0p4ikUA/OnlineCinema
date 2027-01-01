import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.config import settings
from online_cinema.core.deps import get_current_user
from online_cinema.db.session import get_db
from online_cinema.models import User, UserProfile
from online_cinema.schemas.accounts import ProfileResponse, ProfileUpdateRequest
from online_cinema.services.storage import avatar_url, delete_avatar, upload_avatar

router = APIRouter(prefix="/api/v1/profile", tags=["profile"])

ALLOWED_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


async def _get_or_create_profile(db: AsyncSession, user: User) -> UserProfile:
    profile = await db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile is None:
        profile = UserProfile(user_id=user.id)
        db.add(profile)
        await db.flush()
    return profile


def _to_response(user: User, profile: UserProfile) -> ProfileResponse:
    return ProfileResponse(
        email=user.email,
        first_name=profile.first_name,
        last_name=profile.last_name,
        gender=profile.gender,
        date_of_birth=profile.date_of_birth,
        info=profile.info,
        avatar_url=avatar_url(profile.avatar) if profile.avatar else None,
    )


@router.get("", response_model=ProfileResponse)
async def get_profile(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> ProfileResponse:
    """Return the current user's profile."""
    profile = await _get_or_create_profile(db, user)
    await db.commit()
    return _to_response(user, profile)


@router.patch("", response_model=ProfileResponse)
async def update_profile(
    data: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProfileResponse:
    """Update the current user's profile fields."""
    profile = await _get_or_create_profile(db, user)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    await db.commit()
    return _to_response(user, profile)


@router.post("/avatar", response_model=ProfileResponse)
async def upload_profile_avatar(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProfileResponse:
    """Upload a JPEG, PNG or WebP avatar (up to 2 MB)."""
    content_type = file.content_type or ""
    ext = ALLOWED_TYPES.get(content_type)
    if ext is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Only JPEG, PNG or WebP images are allowed"
        )

    max_bytes = settings.AVATAR_MAX_SIZE_MB * 1024 * 1024
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"File is larger than {settings.AVATAR_MAX_SIZE_MB} MB",
        )

    profile = await _get_or_create_profile(db, user)
    new_key = await asyncio.to_thread(
        upload_avatar, user.id, content, content_type, ext
    )
    old_key = profile.avatar
    profile.avatar = new_key
    await db.commit()

    if old_key:
        await asyncio.to_thread(delete_avatar, old_key)
    return _to_response(user, profile)
