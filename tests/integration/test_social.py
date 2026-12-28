from typing import Any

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
    # повторний лайк не створює нового сповіщення
    assert (await client.post(like_url, headers=_h(bob))).status_code == 200

    # відповідь самому собі не створює сповіщення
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
