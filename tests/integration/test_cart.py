from typing import Any

from httpx import AsyncClient

from online_cinema.models import UserGroupEnum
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
