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


async def test_comments_pagination_unlike_and_missing_targets(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    movie_id = await create_movie(
        name="Comments Pagination Movie", year=2021, price="10.00"
    )
    u1 = await make_user(email="comm_page_1@example.com")
    u2 = await make_user(email="comm_page_2@example.com")
    h1 = _h(u1)
    h2 = _h(u2)

    assert (await client.get("/api/v1/movies/999999/comments")).status_code == 404

    c1 = await client.post(
        f"/api/v1/movies/{movie_id}/comments", headers=h1, json={"text": "One"}
    )
    c2 = await client.post(
        f"/api/v1/movies/{movie_id}/comments", headers=h1, json={"text": "Two"}
    )
    assert c1.status_code == 201
    assert c2.status_code == 201
    c1_id = c1.json()["id"]

    page = await client.get(
        f"/api/v1/movies/{movie_id}/comments", params={"skip": 1, "limit": 1}
    )
    assert page.status_code == 200
    assert len(page.json()) == 1

    liked = await client.post(f"/api/v1/comments/{c1_id}/like", headers=h2)
    assert liked.status_code == 200

    unliked = await client.delete(f"/api/v1/comments/{c1_id}/like", headers=h2)
    assert unliked.status_code == 204

    assert (
        await client.delete("/api/v1/comments/999999", headers=h1)
    ).status_code == 404


async def test_comments_and_stats_missing_entities_and_empty_stats(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    user = await make_user(email="edge_social@example.com")
    h = _h(user)
    movie_id = await create_movie(name="Fresh Stats Movie", year=2023, price="10.00")
    other_id = await create_movie(name="Other Stats Movie", year=2024, price="11.00")

    fresh_stats = await _stats(client, movie_id)
    assert fresh_stats["average_rating"] is None
    assert fresh_stats["ratings_count"] == 0
    assert fresh_stats["comments_count"] == 0

    assert (await client.get("/api/v1/movies/999999/stats")).status_code == 404
    assert (
        await client.delete("/api/v1/movies/999999/reaction", headers=h)
    ).status_code == 404
    assert (
        await client.delete("/api/v1/movies/999999/rating", headers=h)
    ).status_code == 404

    assert (await client.get("/api/v1/movies/999999/comments")).status_code == 404
    assert (
        await client.post(
            "/api/v1/movies/999999/comments", headers=h, json={"text": "No movie"}
        )
    ).status_code == 404
    assert (
        await client.post("/api/v1/comments/999999/like", headers=h)
    ).status_code == 404
    assert (
        await client.delete("/api/v1/comments/999999", headers=h)
    ).status_code == 404

    parent = await client.post(
        f"/api/v1/movies/{movie_id}/comments", headers=h, json={"text": "Parent"}
    )
    assert parent.status_code == 201
    parent_id = parent.json()["id"]

    wrong_parent = await client.post(
        f"/api/v1/movies/{other_id}/comments",
        headers=h,
        json={"text": "Cross movie reply", "parent_id": parent_id},
    )
    assert wrong_parent.status_code == 404

    like_resp = await client.post(f"/api/v1/comments/{parent_id}/like", headers=h)
    assert like_resp.status_code == 200
    unlike_resp = await client.delete(f"/api/v1/comments/{parent_id}/like", headers=h)
    assert unlike_resp.status_code == 204


async def test_comments_full_likes_replies_and_mod_cascade_delete(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    movie_id = await create_movie(name="Comments Full Flow", year=2022, price="10.00")
    author = await make_user(email="comment_author@example.com")
    replier = await make_user(email="comment_replier@example.com")
    mod = await make_user(
        email="comment_mod@example.com", group=UserGroupEnum.MODERATOR
    )

    ah = _h(author)
    rh = _h(replier)
    mh = _h(mod)
    comments_url = f"/api/v1/movies/{movie_id}/comments"

    root = await client.post(comments_url, headers=ah, json={"text": "Root comment"})
    assert root.status_code == 201
    root_id = root.json()["id"]

    reply = await client.post(
        comments_url,
        headers=rh,
        json={"text": "Reply from another user", "parent_id": root_id},
    )
    assert reply.status_code == 201

    like_other = await client.post(f"/api/v1/comments/{root_id}/like", headers=rh)
    assert like_other.status_code == 200
    assert like_other.json()["message"] == "Liked"

    like_dup = await client.post(f"/api/v1/comments/{root_id}/like", headers=rh)
    assert like_dup.status_code == 200
    assert like_dup.json()["message"] == "Already liked"

    listed = await client.get(comments_url, params={"skip": 0, "limit": 20})
    assert listed.status_code == 200
    items = listed.json()
    assert len(items) == 2
    root_item = next(c for c in items if c["id"] == root_id)
    assert root_item["likes_count"] == 1
    assert root_item["author"] == "comment_author"

    notes = await client.get("/api/v1/notifications", headers=ah)
    assert notes.status_code == 200
    assert len(notes.json()) >= 2

    unlike_other = await client.delete(f"/api/v1/comments/{root_id}/like", headers=rh)
    assert unlike_other.status_code == 204

    listed_after_unlike = await client.get(comments_url)
    assert listed_after_unlike.status_code == 200
    root_after = next(c for c in listed_after_unlike.json() if c["id"] == root_id)
    assert root_after["likes_count"] == 0

    mod_del = await client.delete(f"/api/v1/comments/{root_id}", headers=mh)
    assert mod_del.status_code == 204
    assert (await client.get(comments_url)).json() == []


async def test_reply_to_nonexistent_comment(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    movie_id = await create_movie()
    user = await make_user()
    headers = _h(user)

    response = await client.post(
        f"/api/v1/movies/{movie_id}/comments",
        headers=headers,
        json={
            "text": "Reply to missing comment",
            "parent_id": 999999,
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Parent comment not found"


async def test_list_comments_empty(
    client: AsyncClient,
    create_movie: CreateMovie,
) -> None:
    movie_id = await create_movie()

    response = await client.get(f"/api/v1/movies/{movie_id}/comments")

    assert response.status_code == 200
    assert response.json() == []


async def test_comments_invalid_pagination(
    client: AsyncClient,
    create_movie: CreateMovie,
) -> None:
    movie_id = await create_movie()
    url = f"/api/v1/movies/{movie_id}/comments"

    negative_skip = await client.get(url, params={"skip": -1})
    assert negative_skip.status_code == 422

    zero_limit = await client.get(url, params={"limit": 0})
    assert zero_limit.status_code == 422

    excessive_limit = await client.get(url, params={"limit": 201})
    assert excessive_limit.status_code == 422


async def test_delete_comment_requires_auth(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
) -> None:
    movie_id = await create_movie()
    user = await make_user()

    comment = await client.post(
        f"/api/v1/movies/{movie_id}/comments",
        headers=_h(user),
        json={"text": "Test comment"},
    )

    comment_id = comment.json()["id"]

    response = await client.delete(f"/api/v1/comments/{comment_id}")

    assert response.status_code == 401
