import hashlib
import hmac
import json
import time
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
import stripe

from online_cinema.services import stripe_service
from online_cinema.services.stripe_service import (
    PaymentProviderError,
    create_checkout_session,
    expire_checkout_session,
    parse_webhook,
    refund_payment_intent,
)

SECRET = "whsec_test"


async def test_create_checkout_session_builds_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create(**params: Any) -> SimpleNamespace:
        captured.update(params)
        return SimpleNamespace(id="cs_1", url="https://checkout.stripe.test/cs_1")

    monkeypatch.setattr(stripe.checkout.Session, "create", fake_create)
    session_id, url = await create_checkout_session(
        order_id=5, email="a@example.com", items=[("Inception", Decimal("12.99"))]
    )
    assert (session_id, url) == ("cs_1", "https://checkout.stripe.test/cs_1")
    assert captured["mode"] == "payment"
    assert captured["client_reference_id"] == "5"
    assert captured["metadata"] == {"order_id": "5"}
    assert captured["line_items"][0]["price_data"]["unit_amount"] == 1299
    assert "payment_method_types" not in captured
    assert "{CHECKOUT_SESSION_ID}" in captured["success_url"]


async def test_checkout_session_without_url_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        stripe.checkout.Session,
        "create",
        lambda **params: SimpleNamespace(id="cs_1", url=None),
    )
    with pytest.raises(PaymentProviderError):
        await create_checkout_session(
            order_id=1, email="a@example.com", items=[("A", Decimal("1.00"))]
        )


async def test_expire_and_refund_call_stripe(monkeypatch: pytest.MonkeyPatch) -> None:
    expired: list[str] = []
    refunds: list[dict[str, Any]] = []
    monkeypatch.setattr(
        stripe.checkout.Session, "expire", lambda session_id: expired.append(session_id)
    )
    monkeypatch.setattr(stripe.Refund, "create", lambda **kw: refunds.append(kw))

    await expire_checkout_session("cs_1")
    await refund_payment_intent("pi_1")
    assert expired == ["cs_1"]
    assert refunds == [{"payment_intent": "pi_1", "idempotency_key": "refund-pi_1"}]


async def test_stripe_errors_become_provider_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise stripe.StripeError("boom")

    monkeypatch.setattr(stripe.checkout.Session, "create", boom)
    monkeypatch.setattr(stripe.checkout.Session, "expire", boom)
    monkeypatch.setattr(stripe.Refund, "create", boom)

    with pytest.raises(PaymentProviderError):
        await create_checkout_session(
            order_id=1, email="a@example.com", items=[("A", Decimal("1.00"))]
        )
    with pytest.raises(PaymentProviderError):
        await expire_checkout_session("cs_1")
    with pytest.raises(PaymentProviderError):
        await refund_payment_intent("pi_1")


def _signed(payload: bytes, timestamp: int, secret: str = SECRET) -> str:
    signed = f"{timestamp}.".encode() + payload
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def _event() -> bytes:
    return json.dumps(
        {
            "id": "evt_1",
            "object": "event",
            "type": "charge.refunded",
            "data": {"object": {}},
        }
    ).encode()


def test_parse_webhook_accepts_valid_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stripe_service.settings, "STRIPE_WEBHOOK_SECRET", SECRET)
    payload = _event()
    event = parse_webhook(payload, _signed(payload, int(time.time())))
    assert event["type"] == "charge.refunded"


def test_parse_webhook_rejects_bad_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stripe_service.settings, "STRIPE_WEBHOOK_SECRET", SECRET)
    payload = _event()
    now = int(time.time())

    with pytest.raises(ValueError):
        parse_webhook(payload, None)
    with pytest.raises(ValueError):
        parse_webhook(payload, _signed(payload, now, secret="whsec_wrong"))
    with pytest.raises(ValueError):
        parse_webhook(payload, _signed(payload, now - 3600))  # застарілий запит
    broken = b"not json"
    with pytest.raises(ValueError):
        parse_webhook(broken, _signed(broken, now))
