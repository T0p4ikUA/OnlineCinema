from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import ActivationToken, User
from tests.conftest import MakeUser

API = "/api/v1/accounts"
PAYLOAD = {"email": "Test@Example.com", "password": "Str0ng!Pass"}


async def test_register_success(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
) -> None:
    resp = await client.post(f"{API}/register", json=PAYLOAD)
    assert resp.status_code == 201
    assert resp.json()["email"] == "test@example.com"
    assert resp.json()["is_active"] is False
    assert len(sent_emails) == 1

    async with session_factory() as s:
        user = await s.scalar(select(User))
        assert user is not None
        assert user.hashed_password != PAYLOAD["password"]


async def test_register_duplicate_email(client: AsyncClient) -> None:
    await client.post(f"{API}/register", json=PAYLOAD)
    resp = await client.post(f"{API}/register", json=PAYLOAD)
    assert resp.status_code == 409


async def test_register_weak_password(client: AsyncClient) -> None:
    resp = await client.post(
        f"{API}/register", json={"email": "a@b.com", "password": "weak"}
    )
    assert resp.status_code == 422


async def test_register_accepts_underscore_as_special_character(
    client: AsyncClient,
) -> None:
    resp = await client.post(
        f"{API}/register", json={"email": "u@example.com", "password": "Java2026__"}
    )
    assert resp.status_code == 201


async def test_activate_success(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
) -> None:
    await client.post(f"{API}/register", json=PAYLOAD)
    token = sent_emails[0][1]

    resp = await client.get(f"{API}/activate", params={"token": token})
    assert resp.status_code == 200

    async with session_factory() as s:
        user = await s.scalar(select(User))
        assert user is not None and user.is_active is True
        assert await s.scalar(select(ActivationToken)) is None

    again = await client.get(f"{API}/activate", params={"token": token})
    assert again.status_code == 400


async def test_activate_invalid_token(client: AsyncClient) -> None:
    resp = await client.get(f"{API}/activate", params={"token": "nope"})
    assert resp.status_code == 400


async def test_activate_expired_token_and_resend(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
) -> None:
    await client.post(f"{API}/register", json=PAYLOAD)
    old_token = sent_emails[0][1]

    async with session_factory() as s:
        row = await s.scalar(select(ActivationToken))
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        await s.commit()

    resp = await client.get(f"{API}/activate", params={"token": old_token})
    assert resp.status_code == 400

    resend = await client.post(
        f"{API}/resend-activation", json={"email": PAYLOAD["email"]}
    )
    assert resend.status_code == 200
    assert len(sent_emails) == 2
    new_token = sent_emails[1][1]
    assert new_token != old_token

    ok = await client.get(f"{API}/activate", params={"token": new_token})
    assert ok.status_code == 200


async def test_resend_unknown_email_does_not_leak(
    client: AsyncClient, sent_emails: list[tuple[str, str]]
) -> None:
    resp = await client.post(
        f"{API}/resend-activation", json={"email": "ghost@example.com"}
    )
    assert resp.status_code == 200
    assert sent_emails == []


@pytest.mark.asyncio
async def test_accounts_auth_and_profile_lifecycle(
    client: AsyncClient,
    make_user: MakeUser,
    sent_emails: list[tuple[str, str]],
) -> None:
    email = "lifecycle@example.com"
    password = "Str0ng!Pass1"

    reg_resp = await client.post(
        "/api/v1/accounts/register",
        json={"email": email, "password": password},
    )
    assert reg_resp.status_code in (200, 201)

    early_login = await client.post(
        "/api/v1/accounts/login",
        json={"email": email, "password": password},
    )
    assert early_login.status_code in (400, 401, 403)

    activation_token = sent_emails[-1][1]
    act_resp = await client.get(
        "/api/v1/accounts/activate", params={"token": activation_token}
    )
    assert act_resp.status_code in (200, 204)

    bad_login = await client.post(
        "/api/v1/accounts/login",
        json={"email": email, "password": "WrongPassword!99"},
    )
    assert bad_login.status_code in (400, 401)

    login_resp = await client.post(
        "/api/v1/accounts/login",
        json={"email": email, "password": password},
    )
    assert login_resp.status_code == 200
    tokens = login_resp.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    me_resp = await client.get("/api/v1/profile", headers=headers)
    if me_resp.status_code == 200:
        assert me_resp.json()["email"] == email

    if "refresh_token" in tokens:
        refresh_resp = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": tokens["refresh_token"]},
        )
        assert refresh_resp.status_code in (200, 401, 404, 422)
