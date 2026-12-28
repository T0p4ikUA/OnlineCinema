from typing import Any

from httpx import AsyncClient

from tests.conftest import CreateMovie, MakeUser

FAVORITES = "/api/v1/favorites"


def _h(tokens: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _names(resp: Any) -> list[str]:
    return [m["name"] for m in resp.json()["items"]]


async def test_favorites_flow(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    inception = await create_movie(name="Inception", year=2010)
    heat = await create_movie(name="Heat", year=1995)
    headers = _h(await make_user())

    first = await client.post(f"{FAVORITES}/{inception}", headers=headers)
    assert first.status_code == 201
    dup = await client.post(f"{FAVORITES}/{inception}", headers=headers)
    assert dup.status_code == 409
    unknown = await client.post(f"{FAVORITES}/9999", headers=headers)
    assert unknown.status_code == 404
    await client.post(f"{FAVORITES}/{heat}", headers=headers)

    by_year = await client.get(
        FAVORITES, headers=headers, params={"sort_by": "year", "order": "asc"}
    )
    assert _names(by_year) == ["Heat", "Inception"]
    searched = await client.get(
        FAVORITES,
        headers=headers,
        params={"search": "inception"}
    )
    assert _names(searched) == ["Inception"]
    filtered = await client.get(FAVORITES, headers=headers, params={"year_from": 2000})
    assert _names(filtered) == ["Inception"]

    removed = await client.delete(f"{FAVORITES}/{inception}", headers=headers)
    assert removed.status_code == 204
    again = await client.delete(f"{FAVORITES}/{inception}", headers=headers)
    assert again.status_code == 404
    assert _names(await client.get(FAVORITES, headers=headers)) == ["Heat"]


async def test_favorites_are_private(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    alice = _h(await make_user(email="alice@example.com"))
    bob = _h(await make_user(email="bob@example.com"))

    await client.post(f"{FAVORITES}/{movie_id}", headers=alice)
    resp = await client.get(FAVORITES, headers=bob)
    assert resp.json()["total"] == 0
