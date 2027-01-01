import json
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from online_cinema.models import Movie, UserGroupEnum
from online_cinema.routers import orders as orders_router
from online_cinema.routers import payments
from online_cinema.routers import payments as payments_router
from online_cinema.services.stripe_service import PaymentProviderError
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


@pytest.mark.asyncio
async def test_user_cannot_view_or_cancel_another_users_order(
    async_client, user_tokens, other_user_tokens, created_order
):
    resp = await async_client.get(
        f"/api/v1/orders/{created_order['id']}",
        headers={"Authorization": f"Bearer {other_user_tokens['access_token']}"},
    )
    assert resp.status_code in (403, 404)

    cancel_resp = await async_client.post(
        f"/api/v1/orders/{created_order['id']}/cancel",
        headers={"Authorization": f"Bearer {other_user_tokens['access_token']}"},
    )
    assert cancel_resp.status_code in (403, 404)

    owner_cancel = await async_client.post(
        f"/api/v1/orders/{created_order['id']}/cancel",
        headers={"Authorization": f"Bearer {user_tokens['access_token']}"},
    )
    assert owner_cancel.status_code == 200
    assert owner_cancel.json()["status"] == "CANCELED"


@pytest.mark.usefixtures("trust_webhooks")
async def test_pay_paid_order_is_rejected(async_client, user_tokens, paid_order):
    resp = await async_client.post(
        f"/api/v1/orders/{paid_order['id']}/pay",
        headers={"Authorization": f"Bearer {user_tokens['access_token']}"},
    )
    assert resp.status_code in (400, 409, 422)


async def test_webhook_ignores_or_handles_unknown_event_type(async_client, monkeypatch):
    monkeypatch.setattr(
        payments,
        "parse_webhook",
        lambda payload, sig: {"type": "customer.created", "data": {"object": {}}},
    )

    resp = await async_client.post(
        "/api/v1/webhooks/stripe",
        content=b"{}",
        headers={
            "stripe-signature": "t=1,v1=test_sig",
            "content-type": "application/json",
        },
    )
    assert resp.status_code in (200, 202, 400)


@pytest.mark.usefixtures("trust_webhooks")
async def test_orders_and_payments_edge_cases(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
    fake_stripe: FakeStripe,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from online_cinema.routers import payments as payments_router
    from online_cinema.services.stripe_service import PaymentProviderError

    user_tokens = await make_user(email="edge_buyer@example.com")
    headers = _h(user_tokens)

    success_page = await client.get("/api/v1/payments/success")
    assert success_page.status_code == 200

    m1 = await create_movie(name="Edge Movie 1", year=2022, price="10.00")
    order = await _order(client, headers, [m1])

    orders_pending = await client.get(
        ORDERS, headers=headers, params={"status": "PENDING"}
    )
    assert orders_pending.status_code == 200
    assert len(orders_pending.json()) == 1

    async def fail_session(**kwargs: Any) -> tuple[str, str]:
        raise PaymentProviderError("Stripe down")

    monkeypatch.setattr(payments_router, "create_checkout_session", fail_session)
    pay_502 = await client.post(f"{ORDERS}/{order['id']}/pay", headers=headers)
    assert pay_502.status_code == 502

    await mark_purchased("edge_buyer@example.com", m1)
    pay_bought = await client.post(f"{ORDERS}/{order['id']}/pay", headers=headers)
    assert pay_bought.status_code == 409

    async def ok_session(
        *, order_id: int, email: str, items: list[tuple[str, Any]]
    ) -> tuple[str, str]:
        sid = f"cs_edge_{order_id}"
        fake_stripe.sessions.append({"id": sid, "order_id": order_id, "items": items})
        return sid, f"https://checkout.stripe.test/{sid}"

    monkeypatch.setattr(payments_router, "create_checkout_session", ok_session)
    m2 = await create_movie(name="Edge Movie 2", year=2023, price="12.00")
    paid_ord = await _paid_order(client, headers, fake_stripe, [m2])

    cancel_paid = await client.post(
        f"{ORDERS}/{paid_ord['id']}/cancel", headers=headers
    )
    assert cancel_paid.status_code == 409

    hist = await client.get(
        "/api/v1/payments", headers=headers, params={"status": "SUCCESSFUL"}
    )
    assert hist.status_code == 200
    assert len(hist.json()) == 1

    async def fail_refund(payment_intent_id: str) -> None:
        raise PaymentProviderError("Refund failed")

    monkeypatch.setattr(payments_router, "refund_payment_intent", fail_refund)
    refund_502 = await client.post(f"{ORDERS}/{paid_ord['id']}/refund", headers=headers)
    assert refund_502.status_code == 502


async def test_new_order_skips_movies_from_other_pending_order(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie(name="A")
    b = await create_movie(name="B", year=2001)
    headers = _h(await make_user())
    await _order(client, headers, [a])
    await client.post("/api/v1/cart/items", headers=headers, json={"movie_id": b})

    resp = await client.post(ORDERS, headers=headers)
    assert resp.status_code == 201
    body = resp.json()
    assert [i["name"] for i in body["order"]["items"]] == ["B"]
    assert body["skipped"][0]["reason"] == "Already in another pending order"


async def test_order_list_filters_and_pagination(
    client: AsyncClient, make_user: MakeUser, create_movie: CreateMovie
) -> None:
    a = await create_movie(name="A")
    b = await create_movie(name="B", year=2001)
    headers = _h(await make_user())
    first = await _order(client, headers, [a])
    await client.post(f"{ORDERS}/{first['id']}/cancel", headers=headers)
    await _order(client, headers, [b])

    canceled = await client.get(ORDERS, headers=headers, params={"status": "CANCELED"})
    assert len(canceled.json()) == 1
    pending = await client.get(ORDERS, headers=headers, params={"status": "PENDING"})
    assert len(pending.json()) == 1
    page = await client.get(ORDERS, headers=headers, params={"limit": 1})
    assert len(page.json()) == 1
    bad = await client.get(ORDERS, headers=headers, params={"status": "UNKNOWN"})
    assert bad.status_code == 422


async def test_pay_reports_provider_failure(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])

    async def broken(**kwargs: Any) -> tuple[str, str]:
        raise PaymentProviderError("stripe is down")

    monkeypatch.setattr(payments_router, "create_checkout_session", broken)
    resp = await client.post(f"{ORDERS}/{order['id']}/pay", headers=headers)
    assert resp.status_code == 502


@pytest.mark.usefixtures("trust_webhooks")
async def test_refund_reports_provider_failure(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _paid_order(client, headers, fake_stripe, [a])

    async def broken(payment_intent_id: str) -> None:
        raise PaymentProviderError("stripe is down")

    monkeypatch.setattr(payments_router, "refund_payment_intent", broken)
    resp = await client.post(f"{ORDERS}/{order['id']}/refund", headers=headers)
    assert resp.status_code == 502
    got = await client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert got.json()["status"] == "PAID"


async def test_refund_without_payment_record(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    await mark_purchased("user@example.com", a)
    order_id = (await client.get(ORDERS, headers=headers)).json()[0]["id"]
    resp = await client.post(f"{ORDERS}/{order_id}/refund", headers=headers)
    assert resp.status_code == 409


async def test_pay_rejects_order_with_purchased_movie(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await mark_purchased("user@example.com", a)
    resp = await client.post(f"{ORDERS}/{order['id']}/pay", headers=headers)
    assert resp.status_code == 409


async def test_cancel_survives_provider_failure(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await _pay(client, headers, order["id"])

    async def broken(session_id: str) -> None:
        raise PaymentProviderError("stripe is down")

    monkeypatch.setattr(orders_router, "expire_checkout_session", broken)
    resp = await client.post(f"{ORDERS}/{order['id']}/cancel", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "CANCELED"


@pytest.mark.usefixtures("trust_webhooks")
async def test_webhook_ignores_unpaid_unknown_and_malformed_events(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await _pay(client, headers, order["id"])
    session_id = fake_stripe.sessions[-1]["id"]

    unpaid = _completed(order, session_id)
    unpaid["data"]["object"]["payment_status"] = "unpaid"
    unknown_order = _completed({"id": 9999, "total_amount": "1.00"}, "cs_x")
    no_metadata = {
        "type": "checkout.session.completed",
        "data": {"object": {"payment_status": "paid"}},
    }
    other_type = {"type": "customer.created", "data": {"object": {}}}
    no_data = {"type": "charge.refunded"}
    for event in (unpaid, unknown_order, no_metadata, other_type, no_data):
        assert (await _webhook(client, event)).status_code == 200

    got = await client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert got.json()["status"] == "PENDING"
    assert fake_stripe.refunds == []


@pytest.mark.usefixtures("trust_webhooks")
async def test_async_payment_succeeded_event_fulfills_order(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await _pay(client, headers, order["id"])

    event = _completed(order, fake_stripe.sessions[-1]["id"])
    event["type"] = "checkout.session.async_payment_succeeded"
    assert (await _webhook(client, event)).status_code == 200
    got = await client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert got.json()["status"] == "PAID"


@pytest.mark.usefixtures("trust_webhooks")
async def test_charge_refunded_edge_cases(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    await _paid_order(client, headers, fake_stripe, [a])

    def refunded(intent: str | None, full: bool) -> dict[str, Any]:
        charge: dict[str, Any] = {"refunded": full}
        if intent:
            charge["payment_intent"] = intent
        return {"type": "charge.refunded", "data": {"object": charge}}

    for event in (
        refunded("pi_test_1", False),
        refunded("pi_other", True),
        refunded(None, True),
    ):
        assert (await _webhook(client, event)).status_code == 200
    history = (await client.get("/api/v1/payments", headers=headers)).json()
    assert history[0]["status"] == "SUCCESSFUL"

    full_refund = refunded("pi_test_1", True)
    await _webhook(client, full_refund)
    await _webhook(client, full_refund)
    history = (await client.get("/api/v1/payments", headers=headers)).json()
    assert [p["status"] for p in history] == ["REFUNDED"]


@pytest.mark.usefixtures("trust_webhooks")
async def test_expired_event_for_replaced_session_is_ignored(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    order = await _order(client, headers, [a])
    await _pay(client, headers, order["id"])
    first_session = fake_stripe.sessions[0]["id"]
    await _pay(client, headers, order["id"])

    event = {
        "type": "checkout.session.expired",
        "data": {
            "object": {
                "id": first_session,
                "metadata": {"order_id": str(order["id"])},
            }
        },
    }
    assert (await _webhook(client, event)).status_code == 200
    assert (await client.get("/api/v1/payments", headers=headers)).json() == []


@pytest.mark.usefixtures("trust_webhooks")
async def test_payment_history_status_filter_and_success_page(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    a = await create_movie()
    headers = _h(await make_user())
    await _paid_order(client, headers, fake_stripe, [a])

    ok = await client.get(
        "/api/v1/payments", headers=headers, params={"status": "SUCCESSFUL"}
    )
    assert len(ok.json()) == 1
    none = await client.get(
        "/api/v1/payments", headers=headers, params={"status": "REFUNDED"}
    )
    assert none.json() == []
    success = await client.get(
        "/api/v1/payments/success", params={"session_id": "cs_x"}
    )
    assert success.status_code == 200


@pytest.mark.usefixtures("trust_webhooks")
async def test_fulfill_checkout_uses_client_reference_id_and_sends_email(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
    sent_payment_emails: list[tuple[str, int, str]],
) -> None:
    movie_id = await create_movie(name="Ref Movie", price="12.50")
    headers = _h(await make_user(email="ref_buyer@example.com"))
    order = await _order(client, headers, [movie_id])
    await _pay(client, headers, order["id"])

    event = {
        "id": "evt_client_ref",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": fake_stripe.sessions[-1]["id"],
                "payment_status": "paid",
                "payment_intent": "pi_client_ref_1",
                "amount_total": 1250,
                "client_reference_id": str(order["id"]),
            }
        },
    }
    resp = await _webhook(client, event)
    assert resp.status_code == 200
    assert (await client.get(f"{ORDERS}/{order['id']}", headers=headers)).json()[
        "status"
    ] == "PAID"
    assert sent_payment_emails == [("ref_buyer@example.com", order["id"], "12.50")]


@pytest.mark.usefixtures("trust_webhooks")
async def test_fulfill_canceled_order_triggers_refund(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    movie_id = await create_movie(name="Cancel Refund Movie", price="8.00")
    headers = _h(await make_user())
    order = await _order(client, headers, [movie_id])
    await _pay(client, headers, order["id"])
    session_id = fake_stripe.sessions[-1]["id"]
    await client.post(f"{ORDERS}/{order['id']}/cancel", headers=headers)

    resp = await _webhook(
        client, _completed(order, session_id, cents=800, intent="pi_canceled_order")
    )
    assert resp.status_code == 200
    assert fake_stripe.refunds == ["pi_canceled_order"]
    assert (await client.get(f"{ORDERS}/{order['id']}", headers=headers)).json()[
        "status"
    ] == "CANCELED"


@pytest.mark.usefixtures("trust_webhooks")
async def test_expired_active_session_marks_payment_canceled(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    movie_id = await create_movie(name="Expire Active Movie", price="6.00")
    headers = _h(await make_user())
    order = await _order(client, headers, [movie_id])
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
    resp = await _webhook(client, event)
    assert resp.status_code == 200
    payments_list = (await client.get("/api/v1/payments", headers=headers)).json()
    assert len(payments_list) == 1
    assert payments_list[0]["status"] == "CANCELED"
    assert (await client.get(f"{ORDERS}/{order['id']}", headers=headers)).json()[
        "status"
    ] == "PENDING"


@pytest.mark.usefixtures("trust_webhooks")
async def test_payments_refund_success_and_admin_date_filters(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    buyer_tokens = await make_user(email="refund_filter_buyer@example.com")
    mod_tokens = await make_user(
        email="refund_filter_mod@example.com", group=UserGroupEnum.MODERATOR
    )
    bh = _h(buyer_tokens)
    mh = _h(mod_tokens)

    movie_id = await create_movie(name="Refundable Film", year=2022, price="15.00")
    order = await _paid_order(client, bh, fake_stripe, [movie_id])

    hist_all = await client.get("/api/v1/payments", headers=bh)
    assert hist_all.status_code == 200
    assert len(hist_all.json()) == 1

    admin_filtered = await client.get(
        "/api/v1/admin/payments",
        headers=mh,
        params={
            "user_id": order["user_id"],
            "status": "SUCCESSFUL",
            "date_from": "2020-01-01",
            "date_to": "2099-12-31",
            "skip": 0,
            "limit": 10,
        },
    )
    assert admin_filtered.status_code == 200
    assert len(admin_filtered.json()) == 1

    refunded = await client.post(f"{ORDERS}/{order['id']}/refund", headers=bh)
    assert refunded.status_code == 200
    assert refunded.json()["status"] == "CANCELED"


@pytest.mark.usefixtures("trust_webhooks")
async def test_payments_refund_errors_and_history_filters(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    fake_stripe: FakeStripe,
) -> None:
    buyer = _h(await make_user(email="pay_err_buyer@example.com"))
    m1 = await create_movie(name="Pay Err 1", year=2021, price="10.00")
    m2 = await create_movie(name="Pay Err 2", year=2022, price="12.00")

    pending_order = await _order(client, buyer, [m1])
    refund_pending = await client.post(
        f"{ORDERS}/{pending_order['id']}/refund", headers=buyer
    )
    assert refund_pending.status_code == 409

    paid_ord = await _paid_order(client, buyer, fake_stripe, [m2])
    pay_again = await client.post(f"{ORDERS}/{paid_ord['id']}/pay", headers=buyer)
    assert pay_again.status_code == 409

    all_payments = await client.get("/api/v1/payments", headers=buyer)
    assert all_payments.status_code == 200
    assert len(all_payments.json()) == 1

    canceled_page = await client.get(
        "/api/v1/payments/cancel", params={"order_id": pending_order["id"]}
    )
    assert canceled_page.status_code == 200
    assert canceled_page.json()["recommendations"]


async def test_create_order_mixed_skipped_reasons_and_admin_date_range(
    client: AsyncClient,
    make_user: MakeUser,
    create_movie: CreateMovie,
    mark_purchased: MarkPurchased,
    fake_stripe: FakeStripe,
) -> None:
    m_bought = await create_movie(name="Bought Skip", year=2018, price="10.00")
    m_pending = await create_movie(name="Pending Skip", year=2019, price="12.00")
    m_ok = await create_movie(name="Available Buy", year=2020, price="9.00")

    buyer = _h(await make_user(email="mixed_skip@example.com"))
    mod = _h(
        await make_user(email="mixed_mod@example.com", group=UserGroupEnum.MODERATOR)
    )

    pending_order = await _order(client, buyer, [m_pending])
    await _pay(client, buyer, pending_order["id"])
    assert len(fake_stripe.sessions) == 1

    await mark_purchased("mixed_skip@example.com", m_bought)

    bought_add = await client.post(
        "/api/v1/cart/items", headers=buyer, json={"movie_id": m_bought}
    )
    assert bought_add.status_code == 409

    added = await client.post(
        "/api/v1/cart/items", headers=buyer, json={"movie_id": m_ok}
    )
    assert added.status_code == 201, added.json()

    created = await client.post(ORDERS, headers=buyer)
    assert created.status_code == 201
    body = created.json()
    assert [i["movie_id"] for i in body["order"]["items"]] == [m_ok]
    assert [s["movie_id"] for s in body["skipped"]] == [m_pending]
    assert body["skipped"][0]["reason"] == "Already in another pending order"

    canceled = await client.post(
        f"{ORDERS}/{pending_order['id']}/cancel", headers=buyer
    )
    assert canceled.status_code == 200
    assert fake_stripe.expired == [fake_stripe.sessions[0]["id"]]

    admin_range = await client.get(
        "/api/v1/admin/orders",
        headers=mod,
        params={
            "date_from": "2020-01-01",
            "date_to": "2099-12-31",
            "skip": 0,
            "limit": 5,
        },
    )
    assert admin_range.status_code == 200
    assert len(admin_range.json()) >= 2
