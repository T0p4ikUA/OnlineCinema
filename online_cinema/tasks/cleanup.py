import asyncio
from datetime import datetime, timezone

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from online_cinema.core.celery_app import celery_app
from online_cinema.core.config import settings
from online_cinema.models import ActivationToken, PasswordResetToken, RefreshToken


async def _delete_expired() -> int:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            now = datetime.now(timezone.utc)
            total = 0
            for model in (ActivationToken, PasswordResetToken, RefreshToken):
                result = await session.execute(
                    delete(model).where(model.expires_at < now)
                )
                total += int(result.rowcount)  # type: ignore[attr-defined]
            await session.commit()
            return total
    finally:
        await engine.dispose()


@celery_app.task
def delete_expired_activation_tokens() -> int:
    return asyncio.run(_delete_expired())
