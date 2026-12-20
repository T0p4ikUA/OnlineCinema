import argparse
import asyncio

from sqlalchemy import select

from online_cinema.core.security import hash_password, validate_password_strength
from online_cinema.db.session import async_session, engine
from online_cinema.models import User, UserGroup, UserGroupEnum


async def main(email: str, password: str) -> None:
    validate_password_strength(password)
    async with async_session() as session:
        group = await session.scalar(
            select(UserGroup).where(UserGroup.name == UserGroupEnum.ADMIN)
        )
        if group is None:
            raise SystemExit("Groups are not seeded. Run: alembic upgrade head")

        user = await session.scalar(select(User).where(User.email == email.lower()))
        if user is None:
            user = User(
                email=email.lower(),
                hashed_password=hash_password(password),
                is_active=True,
                group_id=group.id,
            )
            session.add(user)
            print(f"Admin created: {user.email}")
        else:
            user.group_id = group.id
            user.is_active = True
            print(f"User promoted to admin: {user.email}")
        await session.commit()
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("email")
    parser.add_argument("password")
    args = parser.parse_args()
    asyncio.run(main(args.email, args.password))
