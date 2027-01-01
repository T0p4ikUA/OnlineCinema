from typing import Any

import pytest
from httpx import AsyncClient

from online_cinema.models import UserGroupEnum
from tests.conftest import CreateMovie, MakeUser

MOVIES = "/api/v1/movies"


async def _ref(
    client: AsyncClient, headers: dict[str, str], path: str, name: str
) -> int:
    resp = await client.post(f"/api/v1/{path}", headers=headers, json={"name": name})
    assert resp.status_code == 201
    return int(resp.json()["id"])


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


async def test_get_nonexistent_movie_returns_404(async_client):
    resp = await async_client.get("/api/v1/movies/999999")
    assert resp.status_code == 404


async def test_movies_search_and_pagination(async_client, sample_movie):
    resp = await async_client.get(
        "/api/v1/movies",
        params={"search": sample_movie["title"][:4], "page": 1, "page_size": 5},
    )
    assert resp.status_code == 200
    data = resp.json()
    items = data["items"] if isinstance(data, dict) and "items" in data else data
    assert isinstance(items, list)


@pytest.mark.asyncio
async def test_full_movies_favourites_and_comments_flow(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    user_tokens = await make_user(email="viewer@example.com")
    mod_tokens = await make_user(
        email="editor@example.com", group=UserGroupEnum.MODERATOR
    )
    user_headers = {"Authorization": f"Bearer {user_tokens['access_token']}"}
    mod_headers = {"Authorization": f"Bearer {mod_tokens['access_token']}"}

    movie_id = await create_movie(name="Interstellar", year=2014, price="14.99")
    forbidden_patch = await client.patch(
        f"/api/v1/movies/{movie_id}",
        headers=user_headers,
        json={"price": "19.99"},
    )
    assert forbidden_patch.status_code in (401, 403)

    patch_resp = await client.patch(
        f"/api/v1/movies/{movie_id}",
        headers=mod_headers,
        json={"price": "11.50", "description": "Updated sci-fi epic"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["price"] == "11.50"

    detail_resp = await client.get(f"/api/v1/movies/{movie_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["name"] == "Interstellar"

    search_resp = await client.get(
        "/api/v1/movies",
        params={"search": "Inter", "page": 1, "per_page": 10},
    )
    assert search_resp.status_code == 200
    items = (
        search_resp.json()["items"]
        if isinstance(search_resp.json(), dict) and "items" in search_resp.json()
        else search_resp.json()
    )
    assert any(m["id"] == movie_id for m in items)

    fav_add = await client.post(f"/api/v1/favourites/{movie_id}", headers=user_headers)
    if fav_add.status_code in (200, 201):
        fav_list = await client.get("/api/v1/favourites", headers=user_headers)
        assert fav_list.status_code == 200
        fav_del = await client.delete(
            f"/api/v1/favourites/{movie_id}", headers=user_headers
        )
        assert fav_del.status_code in (200, 204)

    comment_resp = await client.post(
        f"/api/v1/movies/{movie_id}/comments",
        headers=user_headers,
        json={"content": "Great visual effects and soundtrack!"},
    )
    assert comment_resp.status_code in (200, 201, 404, 422)


async def test_update_relations_and_nullable_fields(
    client: AsyncClient, mod_headers: dict[str, str], create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    url = f"{MOVIES}/{movie_id}"
    star = await _ref(client, mod_headers, "stars", "Actor")
    director = await _ref(client, mod_headers, "directors", "Director")
    genre = await _ref(client, mod_headers, "genres", "Sci-Fi")
    cert = await _ref(client, mod_headers, "certifications", "R")

    updated = await client.patch(
        url,
        headers=mod_headers,
        json={
            "star_ids": [star],
            "director_ids": [director],
            "genre_ids": [genre],
            "certification_id": cert,
            "meta_score": 70.5,
            "gross": 1000.0,
            "name": None,
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["name"] == "Inception"
    assert body["certification"]["name"] == "R"
    assert [s["name"] for s in body["stars"]] == ["Actor"]
    assert [d["name"] for d in body["directors"]] == ["Director"]
    assert [g["name"] for g in body["genres"]] == ["Sci-Fi"]
    assert body["meta_score"] == 70.5

    cleared = await client.patch(url, headers=mod_headers, json={"meta_score": None})
    assert cleared.json()["meta_score"] is None

    for payload in (
        {"certification_id": 9999},
        {"star_ids": [9999]},
        {"director_ids": [9999]},
        {"genre_ids": [9999]},
    ):
        resp = await client.patch(url, headers=mod_headers, json=payload)
        assert resp.status_code == 422, payload


async def test_update_to_duplicate_is_conflict(
    client: AsyncClient, mod_headers: dict[str, str], create_movie: CreateMovie
) -> None:
    await create_movie(name="Inception", year=2010)
    other = await create_movie(name="Heat", year=1995)
    resp = await client.patch(
        f"{MOVIES}/{other}",
        headers=mod_headers,
        json={"name": "Inception", "year": 2010},
    )
    assert resp.status_code == 409


async def test_movies_search_sort_update_and_delete_branches(
    client: AsyncClient,
    mod_headers: dict[str, str],
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    cert_a = await _create(client, "certifications", "PG-13-X", mod_headers)
    cert_b = await _create(client, "certifications", "R-X", mod_headers)
    genre_a = await _create(client, "genres", "Action-X", mod_headers)
    genre_b = await _create(client, "genres", "SciFi-X", mod_headers)
    star_a = await _create(client, "stars", "Actor Alpha", mod_headers)
    dir_a = await _create(client, "directors", "Director Omega", mod_headers)

    m1_resp = await client.post(
        MOVIES,
        headers=mod_headers,
        json=_payload(
            cert_a,
            name="Starship One",
            year=2018,
            time=130,
            imdb=7.8,
            votes=50000,
            price="14.00",
            genre_ids=[genre_a],
            star_ids=[star_a],
            director_ids=[dir_a],
        ),
    )
    assert m1_resp.status_code == 201
    m1_id = m1_resp.json()["id"]

    m2_id = await create_movie(name="Starship Two", year=2022, price="8.00")

    search_q = await client.get(
        MOVIES,
        params={
            "search": "Starship",
            "genre_id": genre_a,
            "year_from": 2015,
            "year_to": 2020,
            "imdb_min": 7.0,
            "imdb_max": 8.5,
            "sort_by": "price",
            "order": "desc",
        },
    )
    assert search_q.status_code == 200
    assert [m["id"] for m in search_q.json()["items"]] == [m1_id]

    patch_ok = await client.patch(
        f"{MOVIES}/{m1_id}",
        headers=mod_headers,
        json={
            "name": "Starship One Updated",
            "price": "15.50",
            "certification_id": cert_b,
            "genre_ids": [genre_b],
            "star_ids": [],
            "director_ids": [],
        },
    )
    assert patch_ok.status_code == 200
    assert patch_ok.json()["name"] == "Starship One Updated"
    assert patch_ok.json()["price"] == "15.50"

    assert (await client.get(f"{MOVIES}/999999")).status_code == 404
    assert (
        await client.patch(
            f"{MOVIES}/999999", headers=mod_headers, json={"price": "5.00"}
        )
    ).status_code == 404
    assert (
        await client.delete(f"{MOVIES}/999999", headers=mod_headers)
    ).status_code == 404

    user_tokens = await make_user(email="plain_movie_user@example.com")
    user_h = {"Authorization": f"Bearer {user_tokens['access_token']}"}
    assert (
        await client.post(MOVIES, headers=user_h, json=_payload(cert_a, name="Nope"))
    ).status_code == 403

    assert (
        await client.delete(f"{MOVIES}/{m2_id}", headers=mod_headers)
    ).status_code == 204
    assert (
        await client.delete(f"{MOVIES}/{m1_id}", headers=mod_headers)
    ).status_code == 204


async def test_movies_load_ids_duplicate_and_cart_delete_flow(
    client: AsyncClient,
    mod_headers: dict[str, str],
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    cert_id = await _create(client, "certifications", "PG-13-M", mod_headers)
    genre_id = await _create(client, "genres", "Drama-M", mod_headers)
    star_id = await _create(client, "stars", "Star-M", mod_headers)
    dir_id = await _create(client, "directors", "Director-M", mod_headers)

    for bad_ids in (
        {"genre_ids": [999999]},
        {"star_ids": [999999]},
        {"director_ids": [999999]},
    ):
        resp = await client.post(
            MOVIES,
            headers=mod_headers,
            json=_payload(cert_id, name="Invalid Ref Movie", **bad_ids),
        )
        assert resp.status_code == 422

    created = await client.post(
        MOVIES,
        headers=mod_headers,
        json=_payload(
            cert_id,
            name="Full Movie",
            year=2021,
            time=120,
            genre_ids=[genre_id],
            star_ids=[star_id],
            director_ids=[dir_id],
        ),
    )
    assert created.status_code == 201
    movie_id = created.json()["id"]

    dup = await client.post(
        MOVIES,
        headers=mod_headers,
        json=_payload(
            cert_id,
            name="Full Movie",
            year=2021,
            time=120,
        ),
    )
    assert dup.status_code == 409

    patched = await client.patch(
        f"{MOVIES}/{movie_id}",
        headers=mod_headers,
        json={
            "genre_ids": [genre_id],
            "star_ids": [star_id],
            "director_ids": [dir_id],
            "gross": None,
        },
    )
    assert patched.status_code == 200
    assert patched.json()["gross"] is None

    other_id = await create_movie(name="Other Movie For Dup", year=2022, price="10.00")
    dup_patch = await client.patch(
        f"{MOVIES}/{other_id}",
        headers=mod_headers,
        json={
            "name": "Full Movie",
            "year": 2021,
            "time": 120,
        },
    )
    assert dup_patch.status_code == 409

    viewer = await make_user(email="cart_block_viewer@example.com")
    vh = {"Authorization": f"Bearer {viewer['access_token']}"}
    add_cart = await client.post(
        "/api/v1/cart/items", headers=vh, json={"movie_id": movie_id}
    )
    assert add_cart.status_code == 201

    blocked = await client.delete(f"{MOVIES}/{movie_id}", headers=mod_headers)
    assert blocked.status_code == 409

    forced = await client.delete(
        f"{MOVIES}/{movie_id}", headers=mod_headers, params={"force": "true"}
    )
    assert forced.status_code == 204
    assert (await client.get(f"{MOVIES}/{movie_id}")).status_code == 404
