from httpx import AsyncClient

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
