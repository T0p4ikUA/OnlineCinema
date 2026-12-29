import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import User
from online_cinema.models import UserGroupEnum
from online_cinema.routers import profile
from tests.conftest import MakeUser


def _auth(tokens: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def test_user_cannot_access_admin(
    client: AsyncClient, make_user: MakeUser
) -> None:
    tokens = await make_user()
    resp = await client.get("/api/v1/admin/users", headers=_auth(tokens))
    assert resp.status_code == 403


async def test_moderator_cannot_access_admin(
    client: AsyncClient, make_user: MakeUser
) -> None:
    tokens = await make_user(group=UserGroupEnum.MODERATOR)
    resp = await client.get("/api/v1/admin/users", headers=_auth(tokens))
    assert resp.status_code == 403


async def test_admin_changes_group_and_activates(
    client: AsyncClient, make_user: MakeUser
) -> None:
    admin = await make_user(email="admin@example.com", group=UserGroupEnum.ADMIN)
    await client.post(
        "/api/v1/accounts/register",
        json={"email": "new@example.com", "password": "Str0ng!Pass"},
    )

    users = await client.get("/api/v1/admin/users", headers=_auth(admin))
    assert users.status_code == 200
    target = next(u for u in users.json() if u["email"] == "new@example.com")
    assert target["is_active"] is False

    activated = await client.post(
        f"/api/v1/admin/users/{target['id']}/activate", headers=_auth(admin)
    )
    assert activated.json()["is_active"] is True

    changed = await client.patch(
        f"/api/v1/admin/users/{target['id']}/group",
        headers=_auth(admin),
        json={"group": "MODERATOR"},
    )
    assert changed.status_code == 200
    assert changed.json()["group"] == "MODERATOR"


async def test_admin_cannot_change_own_group(
    client: AsyncClient, make_user: MakeUser
) -> None:
    admin = await make_user(email="admin@example.com", group=UserGroupEnum.ADMIN)
    users = await client.get("/api/v1/admin/users", headers=_auth(admin))
    own_id = users.json()[0]["id"]
    resp = await client.patch(
        f"/api/v1/admin/users/{own_id}/group",
        headers=_auth(admin),
        json={"group": "USER"},
    )
    assert resp.status_code == 400


async def test_update_profile(client: AsyncClient, make_user: MakeUser) -> None:
    tokens = await make_user()
    resp = await client.patch(
        "/api/v1/profile",
        headers=_auth(tokens),
        json={"first_name": "Ivan", "gender": "MAN", "date_of_birth": "2000-01-31"},
    )
    assert resp.status_code == 200
    assert resp.json()["first_name"] == "Ivan"

    got = await client.get("/api/v1/profile", headers=_auth(tokens))
    assert got.json()["gender"] == "MAN"


async def test_birth_date_in_future_rejected(
    client: AsyncClient, make_user: MakeUser
) -> None:
    tokens = await make_user()
    resp = await client.patch(
        "/api/v1/profile",
        headers=_auth(tokens),
        json={"date_of_birth": "2999-01-01"},
    )
    assert resp.status_code == 422


async def test_avatar_upload(
    client: AsyncClient, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profile, "upload_avatar", lambda *a, **k: "1/test.png")
    monkeypatch.setattr(profile, "delete_avatar", lambda key: None)
    monkeypatch.setattr(profile, "avatar_url", lambda key: f"http://files/{key}")

    tokens = await make_user()
    resp = await client.post(
        "/api/v1/profile/avatar",
        headers=_auth(tokens),
        files={"file": ("a.png", b"fake-image-bytes", "image/png")},
    )
    assert resp.status_code == 200
    assert resp.json()["avatar_url"] == "http://files/1/test.png"


async def test_avatar_wrong_type(client: AsyncClient, make_user: MakeUser) -> None:
    tokens = await make_user()
    resp = await client.post(
        "/api/v1/profile/avatar",
        headers=_auth(tokens),
        files={"file": ("a.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 400


async def test_admin_user_management_and_self_demotion_guard(
    client: AsyncClient,
    make_user: MakeUser,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    admin_tokens = await make_user(
        email="admin_guard@example.com", group=UserGroupEnum.ADMIN
    )
    admin_h = {"Authorization": f"Bearer {admin_tokens['access_token']}"}

    await client.post(
        "/api/v1/accounts/register",
        json={"email": "pending_member@example.com", "password": "Str0ng!Pass"},
    )

    users_resp = await client.get("/api/v1/admin/users", headers=admin_h)
    assert users_resp.status_code == 200
    users = users_resp.json()

    member = next(u for u in users if u["email"] == "pending_member@example.com")
    assert member["is_active"] is False

    act_resp = await client.post(
        f"/api/v1/admin/users/{member['id']}/activate", headers=admin_h
    )
    assert act_resp.status_code == 200
    assert act_resp.json()["is_active"] is True

    role_resp = await client.patch(
        f"/api/v1/admin/users/{member['id']}/group",
        headers=admin_h,
        json={"group": "MODERATOR"},
    )
    assert role_resp.status_code == 200
    assert role_resp.json()["group"] == "MODERATOR"

    async with session_factory() as s:
        admin_user = await s.scalar(
            select(User).where(User.email == "admin_guard@example.com")
        )
        assert admin_user is not None
        admin_id = admin_user.id

    self_patch = await client.patch(
        f"/api/v1/admin/users/{admin_id}/group",
        headers=admin_h,
        json={"group": "USER"},
    )
    assert self_patch.status_code == 400
