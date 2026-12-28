from typing import Any

import pytest
from httpx import AsyncClient

from online_cinema.models import UserGroupEnum
from tests.conftest import MakeUser

MOVIES = "/api/v1/movies"


@pytest.fixture
async def mod_headers(make_user: MakeUser) -> dict[str, str]:
    tokens = await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR)
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _create(
    client: AsyncClient, path: str, name: str, headers: dict[str, str]
) -> int:
    resp = await client.post(f"/api/v1/{path}", headers=headers, json={"name": name})
    assert resp.status_code == 201
    return int(resp.json()["id"])


def _payload(cert_id: int, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": "Inception",
        "year": 2010,
        "time": 148,
        "imdb": 8.8,
        "votes": 2300000,
        "description": "A thief enters dreams",
        "price": "12.99",
        "certification_id": cert_id,
        "genre_ids": [],
        "star_ids": [],
        "director_ids": [],
    }
    data.update(overrides)
    return data


@pytest.fixture
async def seeded(client: AsyncClient, mod_headers: dict[str, str]) -> dict[str, int]:
    cert = await _create(client, "certifications", "PG-13", mod_headers)
    action = await _create(client, "genres", "Action", mod_headers)
    drama = await _create(client, "genres", "Drama", mod_headers)
    star = await _create(client, "stars", "Leonardo DiCaprio", mod_headers)
    director = await _create(client, "directors", "Christopher Nolan", mod_headers)

    first = await client.post(
        MOVIES,
        headers=mod_headers,
        json=_payload(
            cert, genre_ids=[action], star_ids=[star], director_ids=[director]
        ),
    )
    assert first.status_code == 201
    second = await client.post(
        MOVIES,
        headers=mod_headers,
        json=_payload(
            cert,
            name="Heat",
            year=1995,
            time=170,
            imdb=8.3,
            votes=700000,
            price="7.50",
            description="A detective hunts a crew",
            genre_ids=[drama],
        ),
    )
    assert second.status_code == 201
    return {"cert": cert, "action": action, "drama": drama, "movie": first.json()["id"]}


def _names(resp: Any) -> list[str]:
    return [m["name"] for m in resp.json()["items"]]


async def test_only_moderator_can_create(
    client: AsyncClient, make_user: MakeUser
) -> None:
    tokens = await make_user()
    resp = await client.post(
        "/api/v1/genres",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
        json={"name": "Action"},
    )
    assert resp.status_code == 403


async def test_movie_detail(client: AsyncClient, seeded: dict[str, int]) -> None:
    resp = await client.get(f"{MOVIES}/{seeded['movie']}")
    body = resp.json()
    assert resp.status_code == 200
    assert body["name"] == "Inception"
    assert body["certification"]["name"] == "PG-13"
    assert body["stars"][0]["name"] == "Leonardo DiCaprio"
    assert body["directors"][0]["name"] == "Christopher Nolan"


async def test_duplicate_movie_conflict(
    client: AsyncClient, mod_headers: dict[str, str], seeded: dict[str, int]
) -> None:
    resp = await client.post(MOVIES, headers=mod_headers, json=_payload(seeded["cert"]))
    assert resp.status_code == 409


async def test_invalid_references(
    client: AsyncClient, mod_headers: dict[str, str], seeded: dict[str, int]
) -> None:
    bad_genre = await client.post(
        MOVIES,
        headers=mod_headers,
        json=_payload(seeded["cert"], name="X", genre_ids=[9999]),
    )
    assert bad_genre.status_code == 422
    bad_cert = await client.post(
        MOVIES, headers=mod_headers, json=_payload(9999, name="Y")
    )
    assert bad_cert.status_code == 422


async def test_pagination(client: AsyncClient, seeded: dict[str, int]) -> None:
    resp = await client.get(MOVIES, params={"per_page": 1, "page": 2})
    body = resp.json()
    assert body["total"] == 2
    assert body["total_pages"] == 2
    assert len(body["items"]) == 1


async def test_filters(client: AsyncClient, seeded: dict[str, int]) -> None:
    by_year = await client.get(MOVIES, params={"year_from": 2000})
    assert _names(by_year) == ["Inception"]
    by_imdb = await client.get(MOVIES, params={"imdb_min": 8.5})
    assert _names(by_imdb) == ["Inception"]
    by_genre = await client.get(MOVIES, params={"genre_id": seeded["drama"]})
    assert _names(by_genre) == ["Heat"]


async def test_search(client: AsyncClient, seeded: dict[str, int]) -> None:
    for term, expected in [
        ("heat", ["Heat"]),
        ("detective", ["Heat"]),
        ("leonardo", ["Inception"]),
        ("nolan", ["Inception"]),
    ]:
        resp = await client.get(MOVIES, params={"search": term})
        assert _names(resp) == expected, term


async def test_sorting(client: AsyncClient, seeded: dict[str, int]) -> None:
    by_price = await client.get(MOVIES, params={"sort_by": "price", "order": "asc"})
    assert _names(by_price) == ["Heat", "Inception"]
    by_votes = await client.get(MOVIES, params={"sort_by": "votes", "order": "desc"})
    assert _names(by_votes) == ["Inception", "Heat"]


async def test_genres_with_counts(client: AsyncClient, seeded: dict[str, int]) -> None:
    resp = await client.get("/api/v1/genres")
    counts = {g["name"]: g["movie_count"] for g in resp.json()}
    assert counts == {"Action": 1, "Drama": 1}


async def test_update_and_delete_movie(
    client: AsyncClient, mod_headers: dict[str, str], seeded: dict[str, int]
) -> None:
    url = f"{MOVIES}/{seeded['movie']}"
    patched = await client.patch(
        url, headers=mod_headers, json={"price": "9.99", "genre_ids": []}
    )
    assert patched.status_code == 200
    assert patched.json()["price"] == "9.99"
    assert patched.json()["genres"] == []

    deleted = await client.delete(url, headers=mod_headers)
    assert deleted.status_code == 204
    assert (await client.get(url)).status_code == 404


async def test_reference_conflicts(
    client: AsyncClient, mod_headers: dict[str, str], seeded: dict[str, int]
) -> None:
    dup = await client.post(
        "/api/v1/genres", headers=mod_headers, json={"name": "Action"}
    )
    assert dup.status_code == 409
    in_use = await client.delete(
        f"/api/v1/certifications/{seeded['cert']}", headers=mod_headers
    )
    assert in_use.status_code == 409
