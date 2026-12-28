import json
from typing import Any

import pytest
from httpx import AsyncClient

from online_cinema.models import UserGroupEnum
from tests.conftest import FakeStripe, MakeUser


def _h(tokens: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _create(
    client: AsyncClient, path: str, name: str, headers: dict[str, str]
) -> int:
    resp = await client.post(f"/api/v1/{path}", headers=headers, json={"name": name})
    assert resp.status_code == 201
    return int(resp.json()["id"])


@pytest.mark.usefixtures("trust_webhooks")
async def test_registration_to_purchase_journey(
    client: AsyncClient,
    make_user: MakeUser,
    sent_emails: list[tuple[str, str]],
    sent_payment_emails: list[tuple[str, int, str]],
    fake_stripe: FakeStripe,
) -> None:
    mod = _h(await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR))
    cert = await _create(client, "certifications", "PG-13", mod)
    action = await _create(client, "genres", "Action", mod)
    drama = await _create(client, "genres", "Drama", mod)
    ids: dict[str, int] = {}
    for name, year, imdb, price, genre in [
        ("Inception", 2010, 8.8, "12.99", action),
        ("Heat", 1995, 8.3, "7.50", drama),
        ("Cheap Flick", 2020, 4.1, "1.00", action),
    ]:
        created = await client.post(
            "/api/v1/movies",
            headers=mod,
            json={
                "name": name,
                "year": year,
                "time": 120,
                "imdb": imdb,
                "votes": 1000,
                "description": f"{name} description",
                "price": price,
                "certification_id": cert,
                "genre_ids": [genre],
            },
        )
        assert created.status_code == 201
        ids[name] = created.json()["id"]

    creds = {"email": "fan@example.com", "password": "Str0ng!Pass"}
    assert (await client.post(
        "/api/v1/accounts/register",
        json=creds
    )).status_code == 201
    early = await client.post("/api/v1/accounts/login", json=creds)
    assert early.status_code == 403  # акаунт ще не активовано
    activation_token = sent_emails[-1][1]
    activated = await client.get(
        "/api/v1/accounts/activate", params={"token": activation_token}
    )
    assert activated.status_code == 200
    login = await client.post("/api/v1/accounts/login", json=creds)
    assert login.status_code == 200
    fan = _h(login.json())

    found = await client.get(
        "/api/v1/movies",
        params={
            "genre_id": action,
            "imdb_min": 8,
            "sort_by": "year"
        },
    )
    assert [m["name"] for m in found.json()["items"]] == ["Inception"]
    genres = {
        g["name"]: g["movie_count"] for g in (await client.get(
            "/api/v1/genres")
        ).json()
    }
    assert genres == {"Action": 2, "Drama": 1}

    inception = ids["Inception"]
    await client.post(f"/api/v1/favorites/{inception}", headers=fan)
    await client.put(
        f"/api/v1/movies/{inception}/reaction", headers=fan, json={"reaction": "LIKE"}
    )
    await client.put(
        f"/api/v1/movies/{inception}/rating", headers=fan, json={"score": 9}
    )
    await client.post(
        f"/api/v1/movies/{inception}/comments", headers=fan, json={"text": "Great"}
    )
    stats = (await client.get(f"/api/v1/movies/{inception}/stats")).json()
    assert (stats["likes"], stats["average_rating"], stats["comments_count"]) == (
        1,
        9.0,
        1,
    )

    for name in ("Inception", "Heat"):
        added = await client.post(
            "/api/v1/cart/items", headers=fan, json={"movie_id": ids[name]}
        )
        assert added.status_code == 201
    order = (await client.post("/api/v1/orders", headers=fan)).json()["order"]
    assert order["total_amount"] == "20.49"
    pay = await client.post(f"/api/v1/orders/{order['id']}/pay", headers=fan)
    assert pay.status_code == 200

    event: dict[str, Any] = {
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": fake_stripe.sessions[-1]["id"],
                "payment_status": "paid",
                "payment_intent": "pi_journey",
                "amount_total": 2049,
                "metadata": {"order_id": str(order["id"])},
            }
        },
    }
    webhook = await client.post(
        "/api/v1/webhooks/stripe",
        content=json.dumps(event),
        headers={"stripe-signature": "t=1,v1=test"},
    )
    assert webhook.status_code == 200

    paid = await client.get(f"/api/v1/orders/{order['id']}", headers=fan)
    assert paid.json()["status"] == "PAID"
    purchases = await client.get("/api/v1/purchases", headers=fan)
    assert purchases.json()["total"] == 2
    assert (await client.get("/api/v1/cart", headers=fan)).json()["items"] == []
    repeat = await client.post(
        "/api/v1/cart/items", headers=fan, json={"movie_id": inception}
    )
    assert repeat.status_code == 409  # повторна покупка заборонена
    assert sent_payment_emails[0][0] == "fan@example.com"
