import asyncio
import json
import logging
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any, TypeVar

import stripe

from online_cinema.core.config import settings

logger = logging.getLogger(__name__)

T = TypeVar("T")


class PaymentProviderError(Exception):
    """Stripe is unavailable or defused your request."""


def to_cents(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value())


async def _call(func: Callable[[], T]) -> T:
    stripe.api_key = settings.STRIPE_SECRET_KEY
    try:
        return await asyncio.to_thread(func)
    except stripe.StripeError as exc:
        logger.error("Stripe error: %s", exc)
        raise PaymentProviderError(str(exc)) from exc


async def create_checkout_session(
    *, order_id: int, email: str, items: list[tuple[str, Decimal]]
) -> tuple[str, str]:

    def create() -> tuple[str, str]:
        params: dict[str, Any] = {
            "mode": "payment",
            "customer_email": email,
            "client_reference_id": str(order_id),
            "metadata": {"order_id": str(order_id)},
            "line_items": [
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": settings.STRIPE_CURRENCY,
                        "unit_amount": to_cents(price),
                        "product_data": {"name": name},
                    },
                }
                for name, price in items
            ],
            "success_url": (
                f"{settings.BASE_URL}/api/v1/payments/success"
                "?session_id={CHECKOUT_SESSION_ID}"
            ),
            "cancel_url": f"{settings.BASE_URL}"
                          f"/api/v1/payments/cancel?order_id={order_id}",
            "expires_at": int(time.time()) + settings.CHECKOUT_EXPIRE_MINUTES * 60,
        }
        session = stripe.checkout.Session.create(**params)
        if not session.url:
            raise PaymentProviderError("Stripe returned no checkout URL")
        return session.id, session.url

    return await _call(create)


async def expire_checkout_session(session_id: str) -> None:
    await _call(lambda: stripe.checkout.Session.expire(session_id))


async def refund_payment_intent(payment_intent_id: str) -> None:
    await _call(
        lambda: stripe.Refund.create(
            payment_intent=payment_intent_id,
            idempotency_key=f"refund-{payment_intent_id}",
        )
    )


def parse_webhook(payload: bytes, signature: str | None) -> dict[str, Any]:
    if not signature:
        raise ValueError("Missing Stripe signature")
    try:
        stripe.Webhook.construct_event(
            payload, signature, settings.STRIPE_WEBHOOK_SECRET
        )
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise ValueError("Invalid webhook signature or payload") from exc
    event: dict[str, Any] = json.loads(payload)
    return event
