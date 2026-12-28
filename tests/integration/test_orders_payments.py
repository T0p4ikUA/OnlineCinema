import json
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import Movie, UserGroupEnum
from tests.conftest import CreateMovie, FakeStripe, MakeUser, MarkPurchased

ORDERS = "/api/v1/orders"
WEBHOOK = "/api/v1/webhooks/stripe"


def _h(tokens: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _order(
    client: AsyncClient, headers: dict[str, str], movie_ids: list[int]
) -> dict[str, Any]:
    for movie_id in movie_ids:
        added = await client.post(
            "/api/v1/cart/items", headers=headers, json={"movie_id": movie_id}
        )
        assert added.status_code == 201
    resp = await client.post(ORDERS, headers=headers)
    assert resp.status_code == 201, resp.text
    order: dict[str, Any] = resp.json()["order"]
    return order


async def _pay(
    client: AsyncClient, headers: dict[str, str], order_id: int
) -> dict[str, Any]:
    resp = await client.post(f"{ORDERS}/{order_id}/pay", headers=headers)
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _webhook(client: AsyncClient, event: dict[str, Any]) -> Any:
    return await client.post(
        WEBHOOK,
        content=json.dumps(event),
        headers={"stripe-signature": "t=1,v1=test", "content-type": "application/json"},
    )


def _completed(
    order: dict[str, Any],
    session_id: str,
    *,
    cents: int | None = None,
    intent: str = "pi_test_1",
) -> dict[str, Any]:
    if cents is None:
        cents = int(Decimal(order["total_amount"]) * 100)
    return {
        "id": "evt_1",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "payment_status": "paid",
                "payment_intent": intent,
                "amount_total": cents,
                "metadata": {"order_id": str(order["id"])},
            }
        },
    }


async def _paid_order(
    client: AsyncClient,
    headers: dict[str, str],
    fake_stripe: FakeStripe,
    movie_ids: list[int],
) -> dict[str, Any]:
    order = await _order(client, headers, movie_ids)
    await _pay(client, headers, order["id"])
    session_id = fake_stripe.sessions[-1]["id"]
    resp = await _webhook(client, _completed(order, session_id))
    assert resp.status_code == 200
    return order


async def test_create_order_from_cart(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie(name="A", price="10.00")
    b = await create_movie(name="B", year=2001, price="5.50")
    headers = _h(await make_user())

    order = await _order(client, headers, [a, b])
    assert order["status"] == "PENDING"
    assert order["total_amount"] == "15.50"
    assert [i["name"] for i in order["items"]] == ["A", "B"]
    cart = (await client.get("/api/v1/cart", headers=headers)).json()
    assert len(cart["items"]) == 2


async def test_empty_cart_cannot_be_ordered(
    client: AsyncClient, make_user: MakeUser
) -> None:
    headers = _h(await make_user())
    assert (await client.post(ORDERS, headers=headers)).status_code == 400
    assert (await client.post(ORDERS)).status_code == 401


async def test_purchased_movies_are_skipped(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
) -> None:
    a = await create_movie(name="A")
    b = await create_movie(name="B", year=2001)
    headers = _h(await make_user())
    for movie_id in (a, b):
        await client.post(
            "/api/v1/cart/items", headers=headers, json={"movie_id": movie_id}
        )
    await mark_purchased("user@example.com", a)

    resp = await client.post(ORDERS, headers=headers)
    assert resp.status_code == 201
    body = resp.json()
    assert [i["name"] for i in body["order"]["items"]] == ["B"]
    assert body["skipped"][0]["movie_id"] == a
    assert body["skipped"][0]["reason"] == "Already purchased"


async def test_only_purchased_movies_gives_conflict(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    await client.post("/api/v1/cart/items", headers=headers, json={"movie_id": a})
    await mark_purchased("user@example.com", a)
    resp = await client.post(ORDERS, headers=headers)
    assert resp.status_code == 409


async def test_duplicate_pending_order_blocked(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    await _order(client, headers, [a])
    again = await client.post(ORDERS, headers=headers)
    assert again.status_code == 409


async def test_cancel_order(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    url = f"{ORDERS}/{order['id']}/cancel"

    canceled = await client.post(url, headers=headers)
    assert canceled.status_code == 200
    assert canceled.json()["status"] == "CANCELED"
    again = await client.post(url, headers=headers)
    assert again.status_code == 409
    assert (await client.post(ORDERS, headers=headers)).status_code == 201


async def test_orders_are_private(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie()
    alice = _h(await make_user(email="alice@example.com"))
    bob = _h(await make_user(email="bob@example.com"))
    order = await _order(client, alice, [a])

    got = await client.get(f"{ORDERS}/{order['id']}", headers=bob)
    assert got.status_code == 404
    assert (await client.get(ORDERS, headers=bob)).json() == []
    pay = await client.post(f"{ORDERS}/{order['id']}/pay", headers=bob)
    assert pay.status_code == 404


async def test_pay_creates_session_and_replaces_old_one(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie(name="A", price="10.00")
    headers = _h(await make_user())
    order = await _order(client, headers, [a])

    first = await _pay(client, headers, order["id"])
    assert first["checkout_url"].startswith("https://checkout.stripe.test/")
    assert fake_stripe.sessions[0]["items"] == [("A", Decimal("10.00"))]

    await _pay(client, headers, order["id"])
    assert len(fake_stripe.sessions) == 2
    assert fake_stripe.expired == [fake_stripe.sessions[0]["id"]]


async def test_pay_detects_price_change(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    a = await create_movie(name="A", price="10.00")
    headers = _h(await make_user())
    order = await _order(client, headers, [a])

    async with session_factory() as s:
        movie = await s.get(Movie, a)
        assert movie is not None
        movie.price = Decimal("11.00")
        await s.commit()

    changed = await client.post(f"{ORDERS}/{order['id']}/pay", headers=headers)
    assert changed.status_code == 409
    assert changed.json()["detail"]["new_total"] == "11.00"
    await _pay(client, headers, order["id"])


async def test_pay_rejects_non_pending_order(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await client.post(f"{ORDERS}/{order['id']}/cancel", headers=headers)
    resp = await client.post(f"{ORDERS}/{order['id']}/pay", headers=headers)
    assert resp.status_code == 409


@pytest.mark.usefixtures("trust_webhooks")
async def test_webhook_fulfills_order(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
    sent_payment_emails: list[tuple[str, int, str]],
) -> None:
    a = await create_movie(name="A", price="10.00")
    b = await create_movie(name="B", year=2001, price="5.50")
    headers = _h(await make_user())
    order = await _paid_order(client, headers, fake_stripe, [a, b])

    got = await client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert got.json()["status"] == "PAID"
    payments = (await client.get("/api/v1/payments", headers=headers)).json()
    assert len(payments) == 1
    assert payments[0]["status"] == "SUCCESSFUL"
    assert payments[0]["amount"] == "15.50"
    assert sorted(payments[0]["movies"]) == ["A", "B"]
    assert (await client.get("/api/v1/cart", headers=headers)).json()["items"] == []
    purchases = await client.get("/api/v1/purchases", headers=headers)
    assert purchases.json()["total"] == 2
    assert sent_payment_emails == [("user@example.com", order["id"], "15.50")]

    replay = await _webhook(client, _completed(order, fake_stripe.sessions[-1]["id"]))
    assert replay.status_code == 200
    assert len((await client.get("/api/v1/payments", headers=headers)).json()) == 1
    assert len(sent_payment_emails) == 1


@pytest.mark.usefixtures("trust_webhooks")
async def test_webhook_amount_mismatch_refunds(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie(price="10.00")
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await _pay(client, headers, order["id"])

    event = _completed(order, fake_stripe.sessions[-1]["id"], cents=999)
    assert (await _webhook(client, event)).status_code == 200
    assert fake_stripe.refunds == ["pi_test_1"]
    got = await client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert got.json()["status"] == "PENDING"


@pytest.mark.usefixtures("trust_webhooks")
async def test_payment_for_canceled_order_is_refunded(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await _pay(client, headers, order["id"])
    await client.post(f"{ORDERS}/{order['id']}/cancel", headers=headers)

    event = _completed(order, fake_stripe.sessions[-1]["id"])
    assert (await _webhook(client, event)).status_code == 200
    assert fake_stripe.refunds == ["pi_test_1"]
    assert (await client.get("/api/v1/payments", headers=headers)).json() == []


@pytest.mark.usefixtures("trust_webhooks")
async def test_session_expired_records_canceled_payment(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await _pay(client, headers, order["id"])

    event = {
        "type": "checkout.session.expired",
        "data": {
            "object": {
                "id": fake_stripe.sessions[-1]["id"],
                "metadata": {"order_id": str(order["id"])},
            }
        },
    }
    assert (await _webhook(client, event)).status_code == 200
    payments = (await client.get("/api/v1/payments", headers=headers)).json()
    assert [p["status"] for p in payments] == ["CANCELED"]
    got = await client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert got.json()["status"] == "PENDING"


@pytest.mark.usefixtures("trust_webhooks")
async def test_refund_flow(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    pending = await _order(client, headers, [a])
    refund_url = f"{ORDERS}/{pending['id']}/refund"
    early = await client.post(refund_url, headers=headers)
    assert early.status_code == 409

    await _pay(client, headers, pending["id"])
    await _webhook(client, _completed(pending, fake_stripe.sessions[-1]["id"]))

    refunded = await client.post(refund_url, headers=headers)
    assert refunded.status_code == 200
    assert refunded.json()["status"] == "CANCELED"
    assert fake_stripe.refunds == ["pi_test_1"]
    history = (await client.get("/api/v1/payments", headers=headers)).json()
    assert history[0]["status"] == "REFUNDED"
    purchases = await client.get("/api/v1/purchases", headers=headers)
    assert purchases.json()["total"] == 0
    readd = await client.post(
        "/api/v1/cart/items", headers=headers, json={"movie_id": a}
    )
    assert readd.status_code == 201


@pytest.mark.usefixtures("trust_webhooks")
async def test_charge_refunded_webhook(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _paid_order(client, headers, fake_stripe, [a])

    event = {
        "type": "charge.refunded",
        "data": {"object": {"payment_intent": "pi_test_1", "refunded": True}},
    }
    assert (await _webhook(client, event)).status_code == 200
    history = (await client.get("/api/v1/payments", headers=headers)).json()
    assert history[0]["status"] == "REFUNDED"
    got = await client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert got.json()["status"] == "CANCELED"


async def test_webhook_rejects_bad_signature(client: AsyncClient) -> None:
    body = json.dumps({"type": "checkout.session.completed", "data": {"object": {}}})
    bad = await client.post(
        WEBHOOK, content=body, headers={"stripe-signature": "t=1,v1=bad"}
    )
    assert bad.status_code == 400
    missing = await client.post(WEBHOOK, content=body)
    assert missing.status_code == 400


async def test_cancel_page_gives_recommendations(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/payments/cancel")
    assert resp.status_code == 200
    assert "Try a different payment method" in resp.json()["recommendations"]


async def test_cannot_delete_movie_in_pending_order(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie()
    buyer = _h(await make_user(email="buyer@example.com"))
    mod = _h(await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR))
    await _order(client, buyer, [a])
    resp = await client.delete(
        f"/api/v1/movies/{a}", headers=mod, params={"force": "true"}
    )
    assert resp.status_code == 409


@pytest.mark.usefixtures("trust_webhooks")
async def test_admin_filters(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    user = _h(await make_user(email="buyer@example.com"))
    mod = _h(await make_user(email="mod@example.com", group=UserGroupEnum.MODERATOR))
    order = await _paid_order(client, user, fake_stripe, [a])
    admin_orders = "/api/v1/admin/orders"

    forbidden = await client.get(admin_orders, headers=user)
    assert forbidden.status_code == 403

    by_user = await client.get(
        admin_orders, headers=mod, params={"user_id": order["user_id"]}
    )
    assert len(by_user.json()) == 1
    paid = await client.get(admin_orders, headers=mod, params={"status": "PAID"})
    assert len(paid.json()) == 1
    pending = await client.get(admin_orders, headers=mod, params={"status": "PENDING"})
    assert pending.json() == []
    future = await client.get(
        admin_orders, headers=mod, params={"date_from": "2999-01-01"}
    )
    assert future.json() == []

    admin_payments = "/api/v1/admin/payments"
    payments = await client.get(
        admin_payments, headers=mod, params={"status": "SUCCESSFUL"}
    )
    assert len(payments.json()) == 1
    refunded = await client.get(
        admin_payments, headers=mod, params={"status": "REFUNDED"}
    )
    assert refunded.json() == []
