import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from online_cinema.core.config import settings
from online_cinema.db.base import Base
from online_cinema.db.session import get_db
from online_cinema.main import app
from online_cinema.models import (
    Certification,
    Movie,
    Order,
    OrderItem,
    OrderStatusEnum,
    User,
    UserGroup,
    UserGroupEnum,
)
from online_cinema.routers import accounts, auth, orders, payments
from online_cinema.services import fulfillment


def _test_db_url() -> str:
    name = settings.POSTGRES_DB
    if not name.endswith("_test"):
        name += "_test"
    return (
        f"postgresql+asyncpg://{settings.POSTGRES_USER}:{settings.POSTGRES_PASSWORD}"
        f"@{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/{name}"
    )


# ---------------------------------------------------------------- database


@pytest.fixture
async def session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    engine = create_async_engine(_test_db_url(), poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all([UserGroup(name=g) for g in UserGroupEnum])
        await session.commit()

    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


# ------------------------------------------------------------------ emails


@pytest.fixture(autouse=True)
def sent_emails(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Instead of the real Celery queue, collect (email, token) in a list."""
    sent: list[tuple[str, str]] = []

    def fake_delay(email: str, token: str) -> None:
        sent.append((email, token))

    monkeypatch.setattr(accounts.send_activation_email, "delay", fake_delay)
    return sent


@pytest.fixture(autouse=True)
def sent_reset_emails(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    def fake_delay(email: str, token: str) -> None:
        sent.append((email, token))

    monkeypatch.setattr(auth.send_password_reset_email, "delay", fake_delay)
    return sent


@pytest.fixture(autouse=True)
def sent_payment_emails(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, int, str]]:
    sent: list[tuple[str, int, str]] = []

    def fake_delay(email: str, order_id: int, total: str) -> None:
        sent.append((email, order_id, total))

    monkeypatch.setattr(payments.send_payment_confirmation_email, "delay", fake_delay)
    return sent


# ------------------------------------------------------------------- users

MakeUser = Callable[..., Awaitable[dict[str, str]]]


@pytest.fixture
def make_user(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
) -> MakeUser:
    """Registers, activates and logs in a user. Returns the token pair."""

    async def _make(
        email: str = "user@example.com",
        password: str = "Str0ng!Pass",
        group: UserGroupEnum = UserGroupEnum.USER,
    ) -> dict[str, str]:
        await client.post(
            "/api/v1/accounts/register", json={"email": email, "password": password}
        )
        token = sent_emails[-1][1]
        await client.get("/api/v1/accounts/activate", params={"token": token})

        if group != UserGroupEnum.USER:
            async with session_factory() as s:
                grp = await s.scalar(select(UserGroup).where(UserGroup.name == group))
                user = await s.scalar(select(User).where(User.email == email.lower()))
                assert grp is not None and user is not None
                user.group_id = grp.id
                await s.commit()

        resp = await client.post(
            "/api/v1/accounts/login", json={"email": email, "password": password}
        )
        assert resp.status_code == 200
        data: dict[str, str] = resp.json()
        return data

    return _make


# ------------------------------------------------------------------ movies

CreateMovie = Callable[..., Awaitable[int]]
MarkPurchased = Callable[[str, int], Awaitable[None]]


@pytest.fixture
def create_movie(
    session_factory: async_sessionmaker[AsyncSession],
) -> CreateMovie:
    async def _create(
        name: str = "Inception", year: int = 2010, price: str = "12.99"
    ) -> int:
        async with session_factory() as s:
            cert = await s.scalar(
                select(Certification).where(Certification.name == "PG-13")
            )
            if cert is None:
                cert = Certification(name="PG-13")
                s.add(cert)
                await s.flush()
            movie = Movie(
                name=name,
                year=year,
                time=120,
                imdb=8.0,
                votes=1000,
                description="Test movie",
                price=Decimal(price),
                certification_id=cert.id,
            )
            s.add(movie)
            await s.commit()
            return movie.id

    return _create


@pytest.fixture
def mark_purchased(
    session_factory: async_sessionmaker[AsyncSession],
) -> MarkPurchased:
    """Imitates a paid order for the given user and movie."""

    async def _mark(email: str, movie_id: int) -> None:
        async with session_factory() as s:
            user = await s.scalar(select(User).where(User.email == email))
            movie = await s.get(Movie, movie_id)
            assert user is not None and movie is not None
            order = Order(
                user_id=user.id,
                status=OrderStatusEnum.PAID,
                total_amount=movie.price,
            )
            s.add(order)
            await s.flush()
            s.add(
                OrderItem(
                    order_id=order.id,
                    movie_id=movie_id,
                    price_at_order=movie.price,
                )
            )
            await s.commit()

    return _mark


# ------------------------------------------------------------------ stripe


class FakeStripe:
    def __init__(self) -> None:
        self.sessions: list[dict[str, Any]] = []
        self.refunds: list[str] = []
        self.expired: list[str] = []


@pytest.fixture(autouse=True)
def fake_stripe(monkeypatch: pytest.MonkeyPatch) -> FakeStripe:
    fake = FakeStripe()

    async def create_session(
        *, order_id: int, email: str, items: list[tuple[str, Any]]
    ) -> tuple[str, str]:
        session_id = f"cs_test_{order_id}_{len(fake.sessions)}"
        fake.sessions.append({"id": session_id, "order_id": order_id, "items": items})
        return session_id, f"https://checkout.stripe.test/{session_id}"

    async def refund(payment_intent_id: str) -> None:
        fake.refunds.append(payment_intent_id)

    async def expire(session_id: str) -> None:
        fake.expired.append(session_id)

    monkeypatch.setattr(payments, "create_checkout_session", create_session)
    monkeypatch.setattr(payments, "refund_payment_intent", refund)
    monkeypatch.setattr(payments, "expire_checkout_session", expire)
    monkeypatch.setattr(orders, "expire_checkout_session", expire)
    monkeypatch.setattr(fulfillment, "refund_payment_intent", refund)
    return fake


@pytest.fixture
def trust_webhooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skips signature checks: the request body is treated as the Stripe event."""
    monkeypatch.setattr(
        payments, "parse_webhook", lambda payload, signature: json.loads(payload)
    )


# ------------------------------------------------------------------ markers


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Marks tests by folder, so `pytest -m unit` and friends work."""
    for item in items:
        for kind in ("unit", "integration", "functional"):
            if item.nodeid.startswith(f"tests/{kind}/"):
                item.add_marker(getattr(pytest.mark, kind))
