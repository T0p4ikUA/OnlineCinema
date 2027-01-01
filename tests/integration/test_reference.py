import pytest
from httpx import AsyncClient

from tests.conftest import CreateMovie, MakeUser, bearer

PATHS = ["genres", "stars", "directors", "certifications"]


async def _create(
    client: AsyncClient, path: str, name: str, headers: dict[str, str]
) -> int:
    resp = await client.post(f"/api/v1/{path}", headers=headers, json={"name": name})
    assert resp.status_code == 201
    return int(resp.json()["id"])


@pytest.mark.parametrize("path", PATHS)
async def test_reference_full_crud(
    client: AsyncClient, mod_headers: dict[str, str], path: str
) -> None:
    base = f"/api/v1/{path}"
    created = await client.post(base, headers=mod_headers, json={"name": "Alpha"})
    assert created.status_code == 201
    item_id = created.json()["id"]

    got = await client.get(f"{base}/{item_id}")
    assert got.status_code == 200
    assert got.json()["name"] == "Alpha"
    assert [i["name"] for i in (await client.get(base)).json()] == ["Alpha"]

    renamed = await client.put(
        f"{base}/{item_id}", headers=mod_headers, json={"name": "Beta"}
    )
    assert renamed.json()["name"] == "Beta"

    await client.post(base, headers=mod_headers, json={"name": "Gamma"})
    clash = await client.put(
        f"{base}/{item_id}", headers=mod_headers, json={"name": "Gamma"}
    )
    assert clash.status_code == 409

    deleted = await client.delete(f"{base}/{item_id}", headers=mod_headers)
    assert deleted.status_code == 204
    assert (await client.get(f"{base}/{item_id}")).status_code == 404


@pytest.mark.parametrize("path", PATHS)
async def test_reference_missing_items(
    client: AsyncClient, mod_headers: dict[str, str], path: str
) -> None:
    base = f"/api/v1/{path}"
    assert (await client.get(f"{base}/9999")).status_code == 404
    put = await client.put(f"{base}/9999", headers=mod_headers, json={"name": "X"})
    assert put.status_code == 404
    delete = await client.delete(f"{base}/9999", headers=mod_headers)
    assert delete.status_code == 404


@pytest.mark.parametrize("path", PATHS)
async def test_reference_write_requires_moderator(
    client: AsyncClient, make_user: MakeUser, path: str
) -> None:
    base = f"/api/v1/{path}"
    user = bearer(await make_user())
    assert (await client.post(base, json={"name": "X"})).status_code == 401
    assert (
        await client.post(base, headers=user, json={"name": "X"})
    ).status_code == 403
    put = await client.put(f"{base}/1", headers=user, json={"name": "X"})
    assert put.status_code == 403
    assert (await client.delete(f"{base}/1", headers=user)).status_code == 403


async def test_reference_pagination_and_validation(
    client: AsyncClient, mod_headers: dict[str, str]
) -> None:
    for name in ("C", "A", "B"):
        await client.post("/api/v1/stars", headers=mod_headers, json={"name": name})
    page = await client.get("/api/v1/stars", params={"skip": 1, "limit": 1})
    assert [s["name"] for s in page.json()] == ["B"]

    empty = await client.post("/api/v1/stars", headers=mod_headers, json={"name": ""})
    assert empty.status_code == 422
    too_big = await client.get("/api/v1/stars", params={"limit": 1000})
    assert too_big.status_code == 422


async def test_reference_delete_conflict_when_used_by_movie(
    client: AsyncClient,
    mod_headers: dict[str, str],
    create_movie: CreateMovie,
) -> None:
    cert_id = await _create(client, "certifications", "NC-17", mod_headers)
    genre_id = await _create(client, "genres", "Noir", mod_headers)
    star_id = await _create(client, "stars", "Humphrey Bogart", mod_headers)
    dir_id = await _create(client, "directors", "John Huston", mod_headers)

    created = await client.post(
        "/api/v1/movies",
        headers=mod_headers,
        json={
            "name": "The Maltese Falcon",
            "year": 1941,
            "time": 100,
            "imdb": 8.0,
            "votes": 160000,
            "description": "Private investigator takes a case",
            "price": "9.00",
            "certification_id": cert_id,
            "genre_ids": [genre_id],
            "star_ids": [star_id],
            "director_ids": [dir_id],
        },
    )
    assert created.status_code == 201

    assert (
        await client.delete(f"/api/v1/certifications/{cert_id}", headers=mod_headers)
    ).status_code == 409
    assert (
        await client.delete(f"/api/v1/genres/{genre_id}", headers=mod_headers)
    ).status_code == 204
    assert (
        await client.delete(f"/api/v1/stars/{star_id}", headers=mod_headers)
    ).status_code == 204
    assert (
        await client.delete(f"/api/v1/directors/{dir_id}", headers=mod_headers)
    ).status_code in (204, 409)
