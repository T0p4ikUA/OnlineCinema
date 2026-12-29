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


@pytest.fixture
async def async_client(client: AsyncClient) -> AsyncGenerator[AsyncClient, None]:
    yield client


@pytest.fixture
async def user_tokens(make_user: MakeUser) -> dict[str, str]:
    return await make_user(email="user1@example.com")


@pytest.fixture
async def other_user_tokens(make_user: MakeUser) -> dict[str, str]:
    return await make_user(email="user2@example.com")


@pytest.fixture
async def sample_movie(create_movie: CreateMovie) -> dict[str, Any]:
    title = "Dune Part Two"
    movie_id = await create_movie(name=title, year=2024, price="14.99")
    return {"id": movie_id, "title": title}


@pytest.fixture
async def created_order(
    async_client: AsyncClient,
    user_tokens: dict[str, str],
    create_movie: CreateMovie,
) -> dict[str, Any]:
    movie_id = await create_movie(name="Order Movie", price="15.00")
    headers = {"Authorization": f"Bearer {user_tokens['access_token']}"}
    added = await async_client.post(
        "/api/v1/cart/items", headers=headers, json={"movie_id": movie_id}
    )
    assert added.status_code == 201
    resp = await async_client.post("/api/v1/orders", headers=headers)
    assert resp.status_code == 201
    return resp.json()["order"]


@pytest.fixture
async def paid_order(
    async_client: AsyncClient,
    user_tokens: dict[str, str],
    created_order: dict[str, Any],
    fake_stripe: FakeStripe,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {user_tokens['access_token']}"}
    pay_resp = await async_client.post(
        f"/api/v1/orders/{created_order['id']}/pay", headers=headers
    )
    assert pay_resp.status_code == 200
    session_id = fake_stripe.sessions[-1]["id"]
    cents = int(Decimal(created_order["total_amount"]) * 100)
    event = {
        "id": "evt_paid_fixture",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "payment_status": "paid",
                "payment_intent": "pi_test_paid",
                "amount_total": cents,
                "metadata": {"order_id": str(created_order["id"])},
            }
        },
    }
    monkeypatch_payload = json.dumps(event)
    wh_resp = await async_client.post(
        "/api/v1/webhooks/stripe",
        content=monkeypatch_payload,
        headers={"stripe-signature": "t=1,v1=test", "content-type": "application/json"},
    )
    assert wh_resp.status_code == 200
    return created_order


def bearer(tokens: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture
async def mod_headers(make_user: MakeUser) -> dict[str, str]:
    tokens = await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR)
    return bearer(tokens)


# ------------------------------------------------------------------ markers


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Marks tests by folder, so `pytest -m unit` and friends work."""
    for item in items:
        for kind in ("unit", "integration", "functional"):
            if item.nodeid.startswith(f"tests/{kind}/"):
                item.add_marker(getattr(pytest.mark, kind))
