from typing import Any

import pytest
from httpx import AsyncClient

from online_cinema.models import UserGroupEnum
from tests.conftest import CreateMovie, MakeUser


def _h(tokens: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _stats(client: AsyncClient, movie_id: int) -> dict[str, Any]:
    resp = await client.get(f"/api/v1/movies/{movie_id}/stats")
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    return body


async def test_reactions_and_stats(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    alice = await make_user(email="alice@example.com")
    bob = await make_user(email="bob@example.com")
    url = f"/api/v1/movies/{movie_id}/reaction"

    await client.put(url, headers=_h(alice), json={"reaction": "LIKE"})
    await client.put(url, headers=_h(bob), json={"reaction": "DISLIKE"})
    stats = await _stats(client, movie_id)
    assert (stats["likes"], stats["dislikes"]) == (1, 1)

    await client.put(url, headers=_h(alice), json={"reaction": "DISLIKE"})
    stats = await _stats(client, movie_id)
    assert (stats["likes"], stats["dislikes"]) == (0, 2)

    removed = await client.delete(url, headers=_h(alice))
    assert removed.status_code == 204
    assert (await _stats(client, movie_id))["dislikes"] == 1


async def test_reaction_requires_auth_and_existing_movie(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    no_auth = await client.put(
        f"/api/v1/movies/{movie_id}/reaction", json={"reaction": "LIKE"}
    )
    assert no_auth.status_code == 401

    tokens = await make_user()
    missing = await client.put(
        "/api/v1/movies/9999/reaction",
        headers=_h(tokens),
        json={"reaction": "LIKE"},
    )
    assert missing.status_code == 404


async def test_rating(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    alice = await make_user(email="alice@example.com")
    bob = await make_user(email="bob@example.com")
    url = f"/api/v1/movies/{movie_id}/rating"

    for bad in (0, 11):
        resp = await client.put(url, headers=_h(alice), json={"score": bad})
        assert resp.status_code == 422

    await client.put(url, headers=_h(alice), json={"score": 8})
    await client.put(url, headers=_h(bob), json={"score": 6})
    stats = await _stats(client, movie_id)
    assert stats["average_rating"] == 7.0
    assert stats["ratings_count"] == 2

    await client.put(url, headers=_h(alice), json={"score": 10})
    stats = await _stats(client, movie_id)
    assert stats["average_rating"] == 8.0
    assert stats["ratings_count"] == 2


async def test_comments_replies_and_notifications(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    alice = await make_user(email="alice@example.com")
    bob = await make_user(email="bob@example.com")
    url = f"/api/v1/movies/{movie_id}/comments"

    first = await client.post(url, headers=_h(alice), json={"text": "Great movie"})
    assert first.status_code == 201
    comment_id = first.json()["id"]

    reply = await client.post(
        url, headers=_h(bob), json={"text": "Agree", "parent_id": comment_id}
    )
    assert reply.status_code == 201
    assert reply.json()["parent_id"] == comment_id

    like_url = f"/api/v1/comments/{comment_id}/like"
    assert (await client.post(like_url, headers=_h(bob))).status_code == 200
    assert (await client.post(like_url, headers=_h(bob))).status_code == 200

    own = await client.post(
        url, headers=_h(alice), json={"text": "Thanks", "parent_id": comment_id}
    )
    assert own.status_code == 201

    notes = await client.get("/api/v1/notifications", headers=_h(alice))
    assert sorted(n["type"] for n in notes.json()) == [
        "COMMENT_LIKE",
        "COMMENT_REPLY",
    ]

    await client.post("/api/v1/notifications/read-all", headers=_h(alice))
    unread = await client.get(
        "/api/v1/notifications", headers=_h(alice), params={"unread_only": "true"}
    )
    assert unread.json() == []

    items = (await client.get(url)).json()
    assert len(items) == 3
    liked = next(c for c in items if c["id"] == comment_id)
    assert liked["likes_count"] == 1
    assert liked["author"] == "alice"


async def test_comment_delete_permissions(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    alice = await make_user(email="alice@example.com")
    bob = await make_user(email="bob@example.com")
    mod = await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR)
    url = f"/api/v1/movies/{movie_id}/comments"

    parent = (await client.post(url, headers=_h(alice), json={"text": "Hi"})).json()
    await client.post(
        url, headers=_h(bob), json={"text": "Re", "parent_id": parent["id"]}
    )

    forbidden = await client.delete(f"/api/v1/comments/{parent['id']}", headers=_h(bob))
    assert forbidden.status_code == 403

    deleted = await client.delete(f"/api/v1/comments/{parent['id']}", headers=_h(alice))
    assert deleted.status_code == 204
    assert (await client.get(url)).json() == []  # відповідь видалилась каскадом

    bobs = (await client.post(url, headers=_h(bob), json={"text": "Mine"})).json()
    by_mod = await client.delete(f"/api/v1/comments/{bobs['id']}", headers=_h(mod))
    assert by_mod.status_code == 204


async def test_comment_validation(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    movie_id = await create_movie()
    other_movie = await create_movie(name="Heat", year=1995)
    tokens = await make_user()
    url = f"/api/v1/movies/{movie_id}/comments"

    blank = await client.post(url, headers=_h(tokens), json={"text": "   "})
    assert blank.status_code == 422

    parent = (await client.post(url, headers=_h(tokens), json={"text": "A"})).json()
    wrong_movie = await client.post(
        f"/api/v1/movies/{other_movie}/comments",
        headers=_h(tokens),
        json={"text": "B", "parent_id": parent["id"]},
    )
    assert wrong_movie.status_code == 404


@pytest.mark.asyncio
async def test_full_catalog_social_comments_and_notifications_flow(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    mod_tokens = await make_user(
        email="moderator@example.com", group=UserGroupEnum.MODERATOR
    )
    user1_tokens = await make_user(email="alice_social@example.com")
    user2_tokens = await make_user(email="bob_social@example.com")

    mod_h = {"Authorization": f"Bearer {mod_tokens['access_token']}"}
    u1_h = {"Authorization": f"Bearer {user1_tokens['access_token']}"}
    u2_h = {"Authorization": f"Bearer {user2_tokens['access_token']}"}

    cert_resp = await client.post(
        "/api/v1/certifications", headers=mod_h, json={"name": "R"}
    )
    assert cert_resp.status_code == 201
    cert_id = cert_resp.json()["id"]

    genre_resp = await client.post(
        "/api/v1/genres", headers=mod_h, json={"name": "Sci-Fi"}
    )
    assert genre_resp.status_code == 201
    genre_id = genre_resp.json()["id"]

    create_resp = await client.post(
        "/api/v1/movies",
        headers=mod_h,
        json={
            "name": "Arrival",
            "year": 2016,
            "time": 116,
            "imdb": 7.9,
            "votes": 750000,
            "description": "Linguist communicates with aliens",
            "price": "11.00",
            "certification_id": cert_id,
            "genre_ids": [genre_id],
            "star_ids": [],
            "director_ids": [],
        },
    )
    assert create_resp.status_code == 201
    movie_id = create_resp.json()["id"]

    patch_resp = await client.patch(
        f"/api/v1/movies/{movie_id}",
        headers=mod_h,
        json={"price": "8.99", "imdb": 8.0},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["price"] == "8.99"

    search_resp = await client.get(
        "/api/v1/movies", params={"search": "Arrival", "genre_id": genre_id}
    )
    assert search_resp.status_code == 200
    assert any(item["id"] == movie_id for item in search_resp.json()["items"])

    fav_add = await client.post(f"/api/v1/favorites/{movie_id}", headers=u1_h)
    assert fav_add.status_code == 201

    fav_dup = await client.post(f"/api/v1/favorites/{movie_id}", headers=u1_h)
    assert fav_dup.status_code == 409

    fav_list = await client.get("/api/v1/favorites", headers=u1_h)
    assert fav_list.status_code == 200
    assert any(m["id"] == movie_id for m in fav_list.json()["items"])

    fav_del = await client.delete(f"/api/v1/favorites/{movie_id}", headers=u1_h)
    assert fav_del.status_code == 204

    react1 = await client.put(
        f"/api/v1/movies/{movie_id}/reaction",
        headers=u1_h,
        json={"reaction": "LIKE"},
    )
    assert react1.status_code == 200

    react2 = await client.put(
        f"/api/v1/movies/{movie_id}/reaction",
        headers=u2_h,
        json={"reaction": "DISLIKE"},
    )
    assert react2.status_code == 200

    rate1 = await client.put(
        f"/api/v1/movies/{movie_id}/rating",
        headers=u1_h,
        json={"score": 9},
    )
    assert rate1.status_code == 200

    rate2 = await client.put(
        f"/api/v1/movies/{movie_id}/rating",
        headers=u2_h,
        json={"score": 7},
    )
    assert rate2.status_code == 200

    stats = await client.get(f"/api/v1/movies/{movie_id}/stats")
    assert stats.status_code == 200
    assert stats.json()["likes"] == 1
    assert stats.json()["dislikes"] == 1
    assert stats.json()["ratings_count"] == 2
    assert stats.json()["average_rating"] == 8.0

    await client.delete(f"/api/v1/movies/{movie_id}/reaction", headers=u2_h)
    await client.delete(f"/api/v1/movies/{movie_id}/rating", headers=u2_h)

    c1 = await client.post(
        f"/api/v1/movies/{movie_id}/comments",
        headers=u1_h,
        json={"text": "Amazing sci-fi story"},
    )
    assert c1.status_code == 201
    comment_id = c1.json()["id"]

    reply = await client.post(
        f"/api/v1/movies/{movie_id}/comments",
        headers=u2_h,
        json={"text": "Totally agree!", "parent_id": comment_id},
    )
    assert reply.status_code == 201
    reply_id = reply.json()["id"]

    like = await client.post(f"/api/v1/comments/{comment_id}/like", headers=u2_h)
    assert like.status_code == 200

    like_again = await client.post(f"/api/v1/comments/{comment_id}/like", headers=u2_h)
    assert like_again.status_code == 200
    assert like_again.json()["message"] == "Already liked"

    comments_list = await client.get(f"/api/v1/movies/{movie_id}/comments")
    assert comments_list.status_code == 200
    assert len(comments_list.json()) == 2

    notes = await client.get(
        "/api/v1/notifications", headers=u1_h, params={"unread_only": True}
    )
    assert notes.status_code == 200
    assert len(notes.json()) >= 2
    first_note_id = notes.json()[0]["id"]

    mark_one = await client.post(
        f"/api/v1/notifications/{first_note_id}/read", headers=u1_h
    )
    assert mark_one.status_code == 200

    mark_all = await client.post("/api/v1/notifications/read-all", headers=u1_h)
    assert mark_all.status_code == 200

    forbidden_del = await client.delete(f"/api/v1/comments/{comment_id}", headers=u2_h)
    assert forbidden_del.status_code == 403

    assert (
        await client.delete(f"/api/v1/comments/{reply_id}", headers=u2_h)
    ).status_code == 204
    assert (
        await client.delete(f"/api/v1/comments/{comment_id}", headers=u1_h)
    ).status_code == 204

    extra_movie_id = await create_movie(name="Temp Movie", price="5.00")
    add_cart = await client.post(
        "/api/v1/cart/items", headers=u1_h, json={"movie_id": extra_movie_id}
    )
    assert add_cart.status_code == 201

    blocked_del = await client.delete(f"/api/v1/movies/{extra_movie_id}", headers=mod_h)
    assert blocked_del.status_code == 409

    forced_del = await client.delete(
        f"/api/v1/movies/{extra_movie_id}", headers=mod_h, params={"force": "true"}
    )
    assert forced_del.status_code == 204


async def test_reaction_and_rating_overwrite_and_delete(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    movie_id = await create_movie(name="Overwrite Movie", year=2022, price="11.00")
    user = await make_user(email="overwrite_user@example.com")
    h = _h(user)

    r1 = await client.put(
        f"/api/v1/movies/{movie_id}/reaction", headers=h, json={"reaction": "LIKE"}
    )
    assert r1.status_code == 200
    r2 = await client.put(
        f"/api/v1/movies/{movie_id}/reaction", headers=h, json={"reaction": "DISLIKE"}
    )
    assert r2.status_code == 200
    stats_after_flip = await _stats(client, movie_id)
    assert (stats_after_flip["likes"], stats_after_flip["dislikes"]) == (0, 1)

    del_r = await client.delete(f"/api/v1/movies/{movie_id}/reaction", headers=h)
    assert del_r.status_code == 204

    rate1 = await client.put(
        f"/api/v1/movies/{movie_id}/rating", headers=h, json={"score": 5}
    )
    assert rate1.status_code == 200
    rate2 = await client.put(
        f"/api/v1/movies/{movie_id}/rating", headers=h, json={"score": 9}
    )
    assert rate2.status_code == 200
    stats_after_rate = await _stats(client, movie_id)
    assert stats_after_rate["average_rating"] == 9.0
    assert stats_after_rate["ratings_count"] == 1

    del_rate = await client.delete(f"/api/v1/movies/{movie_id}/rating", headers=h)
    assert del_rate.status_code == 204
