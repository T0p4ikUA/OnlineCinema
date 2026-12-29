import pytest
from httpx import AsyncClient

from tests.conftest import MakeUser, bearer

PATHS = ["genres", "stars", "directors", "certifications"]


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
