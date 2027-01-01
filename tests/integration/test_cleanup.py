from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import (
    ActivationToken,
    PasswordResetToken,
    RefreshToken,
    User,
    UserGroup,
)
from online_cinema.tasks.cleanup import delete_expired


async def test_cleanup_removes_only_expired_tokens(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(timezone.utc)
    past, future = now - timedelta(hours=1), now + timedelta(hours=1)
    async with session_factory() as s:
        group = await s.scalar(select(UserGroup).limit(1))
        assert group is not None
        first = User(email="a@example.com", hashed_password="x", group_id=group.id)
        second = User(email="b@example.com", hashed_password="x", group_id=group.id)
        s.add_all([first, second])
        await s.flush()
        s.add_all(
            [
                ActivationToken(user_id=first.id, token="old", expires_at=past),
                ActivationToken(user_id=second.id, token="fresh", expires_at=future),
                PasswordResetToken(user_id=first.id, token="old-r", expires_at=past),
                RefreshToken(user_id=first.id, token="old-rt", expires_at=past),
                RefreshToken(user_id=second.id, token="live-rt", expires_at=future),
            ]
        )
        await s.commit()

        assert await delete_expired(s) == 3
        assert (await s.scalars(select(ActivationToken.token))).all() == ["fresh"]
        assert (await s.scalars(select(RefreshToken.token))).all() == ["live-rt"]
        assert (await s.scalars(select(PasswordResetToken.token))).all() == []
