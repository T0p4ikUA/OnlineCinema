import pytest

from datetime import datetime, timedelta, timezone
from online_cinema.models import RefreshToken

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import (
    ActivationToken,
    PasswordResetToken,
    User,
    UserGroupEnum,
)
from tests.conftest import MakeUser

API = "/api/v1/accounts"
CREDS = {"email": "user@example.com", "password": "Str0ng!Pass"}


async def test_login_success(client: AsyncClient, make_user: MakeUser) -> None:
    tokens = await make_user()
    assert tokens["access_token"] and tokens["refresh_token"]


async def test_login_wrong_password(client: AsyncClient, make_user: MakeUser) -> None:
    await make_user()
    resp = await client.post(
        f"{API}/login",
        json={"email": CREDS["email"], "password": "Wrong!Pass1"},
    )
    assert resp.status_code == 401


async def test_login_inactive_user(client: AsyncClient) -> None:
    await client.post(f"{API}/register", json=CREDS)
    resp = await client.post(f"{API}/login", json=CREDS)
    assert resp.status_code == 403


async def test_refresh_and_logout(client: AsyncClient, make_user: MakeUser) -> None:
    tokens = await make_user()
    refresh = tokens["refresh_token"]

    ok = await client.post(f"{API}/refresh", json={"refresh_token": refresh})
    assert ok.status_code == 200
    assert ok.json()["access_token"]

    out = await client.post(f"{API}/logout", json={"refresh_token": refresh})
    assert out.status_code == 200

    after = await client.post(f"{API}/refresh", json={"refresh_token": refresh})
    assert after.status_code == 401


async def test_refresh_rejects_access_token(
    client: AsyncClient, make_user: MakeUser
) -> None:
    tokens = await make_user()
    resp = await client.post(
        f"{API}/refresh", json={"refresh_token": tokens["access_token"]}
    )
    assert resp.status_code == 401


async def test_protected_endpoint_requires_token(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/profile")
    assert resp.status_code == 401


async def test_change_password(client: AsyncClient, make_user: MakeUser) -> None:
    tokens = await make_user()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    bad = await client.post(
        f"{API}/change-password",
        headers=headers,
        json={"old_password": "Wrong!Pass1", "new_password": "N3w!Password"},
    )
    assert bad.status_code == 400

    ok = await client.post(
        f"{API}/change-password",
        headers=headers,
        json={"old_password": CREDS["password"], "new_password": "N3w!Password"},
    )
    assert ok.status_code == 200

    old_login = await client.post(f"{API}/login", json=CREDS)
    assert old_login.status_code == 401
    new_login = await client.post(
        f"{API}/login",
        json={"email": CREDS["email"], "password": "N3w!Password"},
    )
    assert new_login.status_code == 200


async def test_forgot_and_reset_password(
    client: AsyncClient,
    make_user: MakeUser,
    sent_reset_emails: list[tuple[str, str]],
) -> None:
    await make_user()
    resp = await client.post(f"{API}/forgot-password", json={"email": CREDS["email"]})
    assert resp.status_code == 200
    assert len(sent_reset_emails) == 1
    token = sent_reset_emails[0][1]

    weak = await client.post(
        f"{API}/reset-password", json={"token": token, "new_password": "weak"}
    )
    assert weak.status_code == 422

    ok = await client.post(
        f"{API}/reset-password",
        json={"token": token, "new_password": "Res3t!Password"},
    )
    assert ok.status_code == 200

    again = await client.post(
        f"{API}/reset-password",
        json={"token": token, "new_password": "Res3t!Password"},
    )
    assert again.status_code == 400

    login = await client.post(
        f"{API}/login",
        json={"email": CREDS["email"], "password": "Res3t!Password"},
    )
    assert login.status_code == 200


async def test_forgot_password_unknown_email(
    client: AsyncClient, sent_reset_emails: list[tuple[str, str]]
) -> None:
    resp = await client.post(
        f"{API}/forgot-password", json={"email": "ghost@example.com"}
    )
    assert resp.status_code == 200
    assert sent_reset_emails == []


@pytest.mark.asyncio
async def test_full_accounts_auth_and_admin_flow(
    client: AsyncClient,
    make_user: MakeUser,
    session_factory: async_sessionmaker[AsyncSession],
    sent_emails: list[tuple[str, str]],
    sent_reset_emails: list[tuple[str, str]],
) -> None:
    email = "flow_user@example.com"
    password = "Str0ng!Password1"
    new_password = "Str0ng!Password2"

    reg = await client.post(
        "/api/v1/accounts/register", json={"email": email, "password": password}
    )
    assert reg.status_code == 201
    created_user_id = reg.json()["id"]

    dup = await client.post(
        "/api/v1/accounts/register", json={"email": email, "password": password}
    )
    assert dup.status_code == 409

    pre_login = await client.post(
        "/api/v1/accounts/login", json={"email": email, "password": password}
    )
    assert pre_login.status_code == 403

    resend = await client.post(
        "/api/v1/accounts/resend-activation", json={"email": email}
    )
    assert resend.status_code == 200
    latest_activation_token = sent_emails[-1][1]

    bad_act = await client.get(
        "/api/v1/accounts/activate", params={"token": "invalid-token-123"}
    )
    assert bad_act.status_code == 400

    async with session_factory() as db:
        tok_row = await db.scalar(
            select(ActivationToken).where(
                ActivationToken.token == latest_activation_token
            )
        )
        assert tok_row is not None
        tok_row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        await db.commit()

    expired_act = await client.get(
        "/api/v1/accounts/activate", params={"token": latest_activation_token}
    )
    assert expired_act.status_code == 400

    await client.post("/api/v1/accounts/resend-activation", json={"email": email})
    valid_activation_token = sent_emails[-1][1]
    act_ok = await client.get(
        "/api/v1/accounts/activate", params={"token": valid_activation_token}
    )
    assert act_ok.status_code == 200

    login = await client.post(
        "/api/v1/accounts/login", json={"email": email, "password": password}
    )
    assert login.status_code == 200
    tokens = login.json()
    auth_headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    refreshed = await client.post(
        "/api/v1/accounts/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refreshed.status_code == 200
    assert "access_token" in refreshed.json()

    same_pwd = await client.post(
        "/api/v1/accounts/change-password",
        headers=auth_headers,
        json={"old_password": password, "new_password": password},
    )
    assert same_pwd.status_code == 400

    changed_pwd = await client.post(
        "/api/v1/accounts/change-password",
        headers=auth_headers,
        json={"old_password": password, "new_password": new_password},
    )
    assert changed_pwd.status_code == 200

    revoked_refresh = await client.post(
        "/api/v1/accounts/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert revoked_refresh.status_code == 401

    forgot = await client.post(
        "/api/v1/accounts/forgot-password", json={"email": email}
    )
    assert forgot.status_code == 200
    reset_token = sent_reset_emails[-1][1]

    final_password = "Str0ng!Password3"
    reset = await client.post(
        "/api/v1/accounts/reset-password",
        json={"token": reset_token, "new_password": final_password},
    )
    assert reset.status_code == 200

    async with session_factory() as db:
        used_tok = await db.scalar(
            select(PasswordResetToken).where(PasswordResetToken.token == reset_token)
        )
        assert used_tok is None

    relogin = await client.post(
        "/api/v1/accounts/login", json={"email": email, "password": final_password}
    )
    assert relogin.status_code == 200
    new_tokens = relogin.json()

    logout = await client.post(
        "/api/v1/accounts/logout", json={"refresh_token": new_tokens["refresh_token"]}
    )
    assert logout.status_code == 200

    non_admin_list = await client.get("/api/v1/admin/users", headers=auth_headers)
    assert non_admin_list.status_code == 403

    admin_tokens = await make_user(email="admin@example.com", group=UserGroupEnum.ADMIN)
    admin_headers = {"Authorization": f"Bearer {admin_tokens['access_token']}"}

    users_list = await client.get("/api/v1/admin/users", headers=admin_headers)
    assert users_list.status_code == 200
    assert len(users_list.json()) >= 2

    async with session_factory() as db:
        admin_user = await db.scalar(
            select(User).where(User.email == "admin@example.com")
        )
        assert admin_user is not None
        admin_id = admin_user.id

    self_group_err = await client.patch(
        f"/api/v1/admin/users/{admin_id}/group",
        headers=admin_headers,
        json={"group": UserGroupEnum.USER.value},
    )
    assert self_group_err.status_code == 400

    promote = await client.patch(
        f"/api/v1/admin/users/{created_user_id}/group",
        headers=admin_headers,
        json={"group": UserGroupEnum.MODERATOR.value},
    )
    assert promote.status_code == 200
    assert promote.json()["group"] == UserGroupEnum.MODERATOR.value

    manual_act = await client.post(
        f"/api/v1/admin/users/{created_user_id}/activate", headers=admin_headers
    )
    assert manual_act.status_code == 200
    assert manual_act.json()["is_active"] is True


async def test_auth_refresh_edge_cases_and_inactive_user(
    client: AsyncClient,
    make_user: MakeUser,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    tokens = await make_user(email="refresh_edge@example.com")
    refresh_token = tokens["refresh_token"]

    bad_jwt = await client.post(
        f"{API}/refresh", json={"refresh_token": "not-a-valid-jwt"}
    )
    assert bad_jwt.status_code == 401

    unknown_token = await client.post(
        f"{API}/refresh", json={"refresh_token": tokens["access_token"]}
    )
    assert unknown_token.status_code == 401

    async with session_factory() as s:
        row = await s.scalar(
            select(RefreshToken).where(RefreshToken.token == refresh_token)
        )
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        await s.commit()

    expired = await client.post(
        f"{API}/refresh", json={"refresh_token": refresh_token}
    )
    assert expired.status_code == 401

    fresh = await make_user(email="deact_refresh@example.com")
    async with session_factory() as s:
        user = await s.scalar(
            select(User).where(User.email == "deact_refresh@example.com")
        )
        assert user is not None
        user.is_active = False
        await s.commit()

    inactive_refresh = await client.post(
        f"{API}/refresh", json={"refresh_token": fresh["refresh_token"]}
    )
    assert inactive_refresh.status_code == 401
