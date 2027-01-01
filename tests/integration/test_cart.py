from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import User, UserGroupEnum
from online_cinema.routers import profile as profile_router
from tests.conftest import CreateMovie, MakeUser, MarkPurchased

CART = "/api/v1/cart"
ITEMS = "/api/v1/cart/items"


def _h(tokens: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _names(resp: Any) -> list[str]:
    return [m["name"] for m in resp.json()["items"]]


async def test_cart_requires_auth(client: AsyncClient) -> None:
    assert (await client.get(CART)).status_code == 401
    resp = await client.post(ITEMS, json={"movie_id": 1})
    assert resp.status_code == 401


async def test_cart_flow(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    inception = await create_movie(name="Inception", price="12.99")
    heat = await create_movie(name="Heat", year=1995, price="7.50")
    headers = _h(await make_user())

    added = await client.post(ITEMS, headers=headers, json={"movie_id": inception})
    assert added.status_code == 201
    assert added.json()["items"][0]["name"] == "Inception"
    both = await client.post(ITEMS, headers=headers, json={"movie_id": heat})
    assert both.json()["total_price"] == "20.49"

    dup = await client.post(ITEMS, headers=headers, json={"movie_id": inception})
    assert dup.status_code == 409
    unknown = await client.post(ITEMS, headers=headers, json={"movie_id": 9999})
    assert unknown.status_code == 404

    removed = await client.delete(f"{ITEMS}/{inception}", headers=headers)
    assert removed.status_code == 204
    again = await client.delete(f"{ITEMS}/{inception}", headers=headers)
    assert again.status_code == 404
    cart = (await client.get(CART, headers=headers)).json()
    assert len(cart["items"]) == 1

    assert (await client.delete(CART, headers=headers)).status_code == 204
    empty = (await client.get(CART, headers=headers)).json()
    assert empty["items"] == []
    assert empty["total_price"] == "0.00"


async def test_cannot_add_purchased_movie(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
) -> None:
    movie_id = await create_movie()
    buyer = _h(await make_user(email="buyer@example.com"))
    other = _h(await make_user(email="other@example.com"))
    await mark_purchased("buyer@example.com", movie_id)

    blocked = await client.post(ITEMS, headers=buyer, json={"movie_id": movie_id})
    assert blocked.status_code == 409
    purchases = await client.get("/api/v1/purchases", headers=buyer)
    assert _names(purchases) == ["Inception"]

    allowed = await client.post(ITEMS, headers=other, json={"movie_id": movie_id})
    assert allowed.status_code == 201


async def test_moderator_views_carts(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    alice = _h(await make_user(email="alice@example.com"))
    mod = _h(await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR))
    await client.post(ITEMS, headers=alice, json={"movie_id": movie_id})

    forbidden = await client.get("/api/v1/admin/carts", headers=alice)
    assert forbidden.status_code == 403

    listing = await client.get("/api/v1/admin/carts", headers=mod)
    assert listing.status_code == 200
    summary = listing.json()[0]
    assert summary["email"] == "alice@example.com"
    assert summary["items_count"] == 1

    detail = await client.get(f"/api/v1/admin/carts/{summary['user_id']}", headers=mod)
    assert detail.json()["items"][0]["name"] == "Inception"
    missing = await client.get("/api/v1/admin/carts/9999", headers=mod)
    assert missing.status_code == 404


async def test_delete_movie_rules(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
) -> None:
    bought = await create_movie(name="Bought", year=2000)
    carted = await create_movie(name="Carted", year=2001)
    free = await create_movie(name="Free", year=2002)
    buyer = _h(await make_user(email="buyer@example.com"))
    mod = _h(await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR))
    await mark_purchased("buyer@example.com", bought)
    await client.post(ITEMS, headers=buyer, json={"movie_id": carted})

    forced = await client.delete(
        f"/api/v1/movies/{bought}", headers=mod, params={"force": "true"}
    )
    assert forced.status_code == 409

    warned = await client.delete(f"/api/v1/movies/{carted}", headers=mod)
    assert warned.status_code == 409
    assert "cart" in warned.json()["detail"]

    confirmed = await client.delete(
        f"/api/v1/movies/{carted}", headers=mod, params={"force": "true"}
    )
    assert confirmed.status_code == 204
    cart = (await client.get(CART, headers=buyer)).json()
    assert cart["items"] == []

    freed = await client.delete(f"/api/v1/movies/{free}", headers=mod)
    assert freed.status_code == 204


@pytest.mark.asyncio
async def test_full_cart_profile_and_reference_coverage(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_tokens = await make_user(email="cart_user@example.com")
    mod_tokens = await make_user(
        email="ref_mod@example.com", group=UserGroupEnum.MODERATOR
    )
    u_h = {"Authorization": f"Bearer {user_tokens['access_token']}"}
    m_h = {"Authorization": f"Bearer {mod_tokens['access_token']}"}

    empty_cart = await client.get("/api/v1/cart", headers=u_h)
    assert empty_cart.status_code == 200
    assert empty_cart.json()["items"] == []

    missing_del = await client.delete("/api/v1/cart/items/99999", headers=u_h)
    assert missing_del.status_code == 404

    m1 = await create_movie(name="Cart Movie 1", year=2020, price="10.00")
    m2 = await create_movie(name="Cart Movie 2", year=2021, price="12.50")

    add1 = await client.post("/api/v1/cart/items", headers=u_h, json={"movie_id": m1})
    assert add1.status_code == 201
    dup1 = await client.post("/api/v1/cart/items", headers=u_h, json={"movie_id": m1})
    assert dup1.status_code == 409

    add2 = await client.post("/api/v1/cart/items", headers=u_h, json={"movie_id": m2})
    assert add2.status_code == 201

    assert (
        await client.delete(f"/api/v1/cart/items/{m2}", headers=u_h)
    ).status_code == 204
    assert (
        await client.delete(f"/api/v1/cart/items/{m2}", headers=u_h)
    ).status_code == 404

    admin_carts = await client.get("/api/v1/admin/carts", headers=m_h)
    assert admin_carts.status_code == 200
    assert len(admin_carts.json()) >= 1

    async with session_factory() as db:
        u_row = await db.scalar(
            select(User).where(User.email == "cart_user@example.com")
        )
        assert u_row is not None
        u_id = u_row.id

    user_cart_resp = await client.get(f"/api/v1/admin/carts/{u_id}", headers=m_h)
    assert user_cart_resp.status_code == 200
    assert len(user_cart_resp.json()["items"]) == 1

    bad_user_cart = await client.get("/api/v1/admin/carts/999999", headers=m_h)
    assert bad_user_cart.status_code == 404

    assert (await client.delete("/api/v1/cart", headers=u_h)).status_code == 204
    await mark_purchased("cart_user@example.com", m1)
    bought_err = await client.post(
        "/api/v1/cart/items", headers=u_h, json={"movie_id": m1}
    )
    assert bought_err.status_code == 409
    purchases = await client.get("/api/v1/purchases", headers=u_h)
    assert purchases.status_code == 200
    assert purchases.json()["total"] == 1

    prof_get = await client.get("/api/v1/profile", headers=u_h)
    assert prof_get.status_code == 200
    assert prof_get.json()["email"] == "cart_user@example.com"

    prof_patch = await client.patch(
        "/api/v1/profile",
        headers=u_h,
        json={"first_name": "Alex", "last_name": "Tester", "info": "Movie fan"},
    )
    assert prof_patch.status_code == 200
    assert prof_patch.json()["first_name"] == "Alex"

    bad_avatar = await client.post(
        "/api/v1/profile/avatar",
        headers=u_h,
        files={"file": ("doc.txt", b"not an image", "text/plain")},
    )
    assert bad_avatar.status_code == 400

    monkeypatch.setattr(
        profile_router,
        "upload_avatar",
        lambda uid, content, ct, ext: f"avatars/{uid}.{ext}",
    )
    monkeypatch.setattr(profile_router, "delete_avatar", lambda key: None)
    monkeypatch.setattr(
        profile_router, "avatar_url", lambda key: f"https://cdn.test/{key}"
    )

    ok_avatar = await client.post(
        "/api/v1/profile/avatar",
        headers=u_h,
        files={"file": ("pic.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
    )
    assert ok_avatar.status_code == 200
    assert ok_avatar.json()["avatar_url"] is not None

    for prefix in ("stars", "directors", "certifications", "genres"):
        created = await client.post(
            f"/api/v1/{prefix}", headers=m_h, json={"name": f"Unique_{prefix}_1"}
        )
        assert created.status_code == 201
        item_id = created.json()["id"]

        assert (await client.get(f"/api/v1/{prefix}/{item_id}")).status_code == 200
        assert (await client.get(f"/api/v1/{prefix}/999999")).status_code == 404
        assert (await client.get(f"/api/v1/{prefix}")).status_code == 200

        dup_item = await client.post(
            f"/api/v1/{prefix}", headers=m_h, json={"name": f"Unique_{prefix}_1"}
        )
        assert dup_item.status_code == 409

        upd = await client.put(
            f"/api/v1/{prefix}/{item_id}",
            headers=m_h,
            json={"name": f"Unique_{prefix}_2"},
        )
        assert upd.status_code == 200
        assert upd.json()["name"] == f"Unique_{prefix}_2"

        assert (
            await client.delete(f"/api/v1/{prefix}/{item_id}", headers=m_h)
        ).status_code == 204


async def test_profile_update_avatar_and_cart_edge_cases(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tokens = await make_user(email="prof_edge@example.com")
    h = _h(tokens)

    prof = await client.get("/api/v1/profile", headers=h)
    assert prof.status_code == 200

    bad_date = await client.patch(
        "/api/v1/profile", headers=h, json={"date_of_birth": "2999-12-31"}
    )
    assert bad_date.status_code == 422

    updated = await client.patch(
        "/api/v1/profile",
        headers=h,
        json={
            "first_name": "Nadia",
            "last_name": "Koval",
            "gender": "WOMAN",
            "date_of_birth": "1998-05-15",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["first_name"] == "Nadia"

    bad_file = await client.post(
        "/api/v1/profile/avatar",
        headers=h,
        files={"file": ("note.txt", b"plain text", "text/plain")},
    )
    assert bad_file.status_code == 400

    monkeypatch.setattr(
        profile_router, "upload_avatar", lambda uid, content, ct, ext: f"u/{uid}.{ext}"
    )
    monkeypatch.setattr(profile_router, "delete_avatar", lambda key: None)
    monkeypatch.setattr(
        profile_router, "avatar_url", lambda key: f"https://files.test/{key}"
    )

    ok_file = await client.post(
        "/api/v1/profile/avatar",
        headers=h,
        files={"file": ("avatar.png", b"\x89PNG\r\n\x1a\nimg", "image/png")},
    )
    assert ok_file.status_code == 200
    assert ok_file.json()[
        "avatar_url"
    ] == "https://files.test/u/1.png" or ok_file.json()["avatar_url"].startswith(
        "https://files.test/u/"
    )

    m_id = await create_movie(name="Cart Edge Movie", year=2022, price="11.00")
    await mark_purchased("prof_edge@example.com", m_id)
    dup_bought = await client.post(ITEMS, headers=h, json={"movie_id": m_id})
    assert dup_bought.status_code == 409


async def test_cart_admin_listing_pagination_and_missing_user(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    u1 = await make_user(email="cart_admin_1@example.com")
    u2 = await make_user(email="cart_admin_2@example.com")
    mod = await make_user(
        email="cart_admin_mod@example.com", group=UserGroupEnum.MODERATOR
    )

    h1 = _h(u1)
    h2 = _h(u2)
    mh = _h(mod)

    m1 = await create_movie(name="Cart Admin One", year=2018, price="8.50")
    m2 = await create_movie(name="Cart Admin Two", year=2019, price="11.50")

    assert (
        await client.post(ITEMS, headers=h1, json={"movie_id": m1})
    ).status_code == 201
    assert (
        await client.post(ITEMS, headers=h2, json={"movie_id": m2})
    ).status_code == 201

    paged = await client.get(
        "/api/v1/admin/carts", headers=mh, params={"skip": 0, "limit": 1}
    )
    assert paged.status_code == 200
    assert len(paged.json()) == 1

    not_found = await client.get("/api/v1/admin/carts/999999", headers=mh)
    assert not_found.status_code == 404


async def test_cart_add_remove_item_and_purchased_block(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
) -> None:
    headers = _h(await make_user(email="cart_item_ops@example.com"))
    m1 = await create_movie(name="Cart Op 1", year=2020, price="7.50")
    m2 = await create_movie(name="Cart Op 2", year=2021, price="12.50")

    r1 = await client.post(ITEMS, headers=headers, json={"movie_id": m1})
    assert r1.status_code == 201
    assert r1.json()["total_price"] == "7.50"

    r2 = await client.post(ITEMS, headers=headers, json={"movie_id": m2})
    assert r2.status_code == 201
    assert r2.json()["total_price"] == "20.00"

    rem = await client.delete(f"{ITEMS}/{m1}", headers=headers)
    assert rem.status_code == 204
    rem_again = await client.delete(f"{ITEMS}/{m1}", headers=headers)
    assert rem_again.status_code == 404

    await mark_purchased("cart_item_ops@example.com", m2)
    blocked = await client.post(ITEMS, headers=headers, json={"movie_id": m2})
    assert blocked.status_code == 409
