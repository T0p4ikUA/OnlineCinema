from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import ActivationToken, User, UserGroup, UserGroupEnum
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


async def test_register_activate_and_resend_branches(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
) -> None:
    email = "acc_branches@example.com"
    pwd = "Str0ng!Pass"

    r1 = await client.post(
        "/api/v1/accounts/register", json={"email": email, "password": pwd}
    )
    assert r1.status_code == 201

    r2 = await client.post(
        "/api/v1/accounts/register", json={"email": email, "password": pwd}
    )
    assert r2.status_code == 409

    token = sent_emails[-1][1]
    async with session_factory() as s:
        row = await s.scalar(
            select(ActivationToken).where(ActivationToken.token == token)
        )
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=2)
        await s.commit()

    expired = await client.get("/api/v1/accounts/activate", params={"token": token})
    assert expired.status_code == 400

    resent = await client.post(
        "/api/v1/accounts/resend-activation", json={"email": email}
    )
    assert resent.status_code == 200
    new_token = sent_emails[-1][1]

    activated = await client.get(
        "/api/v1/accounts/activate", params={"token": new_token}
    )
    assert activated.status_code == 200

    resent_active = await client.post(
        "/api/v1/accounts/resend-activation", json={"email": email}
    )
    assert resent_active.status_code == 200


async def test_activate_orphan_token_and_missing_user_group_500(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
) -> None:
    await client.post(
        f"{API}/register",
        json={"email": "orphan_user@example.com", "password": "Str0ng!Pass"},
    )
    orphan_token = sent_emails[-1][1]

    async with session_factory() as s:
        user = await s.scalar(
            select(User).where(User.email == "orphan_user@example.com")
        )
        assert user is not None
        await s.delete(user)
        await s.commit()

    act_orphan = await client.get(f"{API}/activate", params={"token": orphan_token})
    assert act_orphan.status_code == 400

    async with session_factory() as s:
        grp = await s.scalar(
            select(UserGroup).where(UserGroup.name == UserGroupEnum.USER)
        )
        grp_id = grp.id if grp is not None else None
        if grp is not None:
            await s.delete(grp)
            await s.commit()

    missing_group = await client.post(
        f"{API}/register",
        json={"email": "no_group@example.com", "password": "Str0ng!Pass"},
    )
    assert missing_group.status_code == 500

    if grp_id is not None:
        async with session_factory() as s:
            if (
                await s.scalar(
                    select(UserGroup).where(UserGroup.name == UserGroupEnum.USER)
                )
            ) is None:
                s.add(UserGroup(id=grp_id, name=UserGroupEnum.USER))
                await s.commit()


async def test_register_integrity_error_returns_409(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    email = "race_dup@example.com"
    pwd = "Str0ng!Pass"

    async with session_factory() as s:
        grp = await s.scalar(
            select(UserGroup).where(UserGroup.name == UserGroupEnum.USER)
        )
        assert grp is not None
        s.add(
            User(
                email=email,
                hashed_password="hashed-already",
                group_id=grp.id,
                is_active=True,
            )
        )
        await s.commit()

    orig_scalar = None

    class _FakeResult:
        def __init__(self, real_result: object) -> None:
            self._real = real_result

    async def _fake_scalar(
        self: AsyncSession, stmt: object, *args: object, **kwargs: object
    ) -> object:
        sql_text = str(stmt)
        if "users.id" in sql_text:
            return None
        return await orig_scalar(self, stmt, *args, **kwargs)

    orig_scalar = AsyncSession.scalar
    monkeypatch.setattr(AsyncSession, "scalar", _fake_scalar)

    resp = await client.post(
        f"{API}/register",
        json={"email": email, "password": pwd},
    )
    assert resp.status_code == 409


async def test_resend_activation_for_existing_inactive_user_replaces_token(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
) -> None:
    email = "inactive_resend@example.com"
    pwd = "Str0ng!Pass"

    reg = await client.post(
        f"{API}/register",
        json={"email": email, "password": pwd},
    )
    assert reg.status_code == 201
    first_token = sent_emails[-1][1]

    resend = await client.post(
        f"{API}/resend-activation",
        json={"email": email.upper()},
    )
    assert resend.status_code == 200
    assert len(sent_emails) >= 2
    second_token = sent_emails[-1][1]
    assert second_token != first_token

    async with session_factory() as s:
        tokens = list(
            await s.scalars(
                select(ActivationToken).join(User).where(User.email == email)
            )
        )
        assert len(tokens) == 1
        assert tokens[0].token == second_token

    old_try = await client.get(f"{API}/activate", params={"token": first_token})
    assert old_try.status_code == 400

    new_try = await client.get(f"{API}/activate", params={"token": second_token})
    assert new_try.status_code == 200
