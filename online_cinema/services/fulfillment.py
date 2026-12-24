import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from online_cinema.models import (
    Cart,
    CartItem,
    Order,
    OrderStatusEnum,
    Payment,
    PaymentItem,
    PaymentStatusEnum,
    User,
)
from online_cinema.services.stripe_service import refund_payment_intent, to_cents

logger = logging.getLogger(__name__)


@dataclass
class Fulfilled:
    email: str
    order_id: int
    total: Decimal


def _order_id(obj: dict[str, Any]) -> int | None:
    raw = (obj.get("metadata") or {}).get("order_id") or obj.get("client_reference_id")
    try:
        return int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


async def _locked_order(db: AsyncSession, order_id: int) -> Order | None:
    return await db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.items))
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def fulfill_checkout(db: AsyncSession, session: dict[str, Any]) -> Fulfilled | None:
    if session.get("payment_status") != "paid":
        return None
    order_id = _order_id(session)
    order = await _locked_order(db, order_id) if order_id else None
    if order is None:
        logger.warning("Paid session %s has no matching order", session.get("id"))
        return None
    if order.status == OrderStatusEnum.PAID:
        await db.rollback()
        return None

    payment_intent: str | None = session.get("payment_intent")
    total = order.total_amount or Decimal("0.00")
    if order.status != OrderStatusEnum.PENDING or session.get(
        "amount_total"
    ) != to_cents(total):
        logger.error("Cannot fulfill order %s, refunding %s", order.id, payment_intent)
        await db.rollback()
        if payment_intent:
            await refund_payment_intent(payment_intent)
        return None

    payment = Payment(
        user_id=order.user_id,
        order_id=order.id,
        status=PaymentStatusEnum.SUCCESSFUL,
        amount=total,
        external_payment_id=payment_intent,
        items=[
            PaymentItem(order_item_id=i.id, price_at_payment=i.price_at_order)
            for i in order.items
        ],
    )
    db.add(payment)
    order.status = OrderStatusEnum.PAID
    order.checkout_session_id = None

    await db.execute(
        delete(CartItem).where(
            CartItem.cart_id.in_(select(Cart.id).where(Cart.user_id == order.user_id)),
            CartItem.movie_id.in_([i.movie_id for i in order.items]),
        )
    )
    user = await db.get(User, order.user_id)
    result = Fulfilled(
        email=user.email if user else "", order_id=order.id, total=total
    )
    await db.commit()
    return result


async def handle_session_expired(db: AsyncSession, session: dict[str, Any]) -> None:
    order_id = _order_id(session)
    order = await _locked_order(db, order_id) if order_id else None
    if (
        order is None
        or order.status != OrderStatusEnum.PENDING
        or order.checkout_session_id != session.get("id")
    ):
        await db.rollback()
        return
    db.add(
        Payment(
            user_id=order.user_id,
            order_id=order.id,
            status=PaymentStatusEnum.CANCELED,
            amount=order.total_amount or Decimal("0.00"),
        )
    )
    order.checkout_session_id = None
    await db.commit()


async def mark_refunded(db: AsyncSession, payment: Payment) -> None:
    payment.status = PaymentStatusEnum.REFUNDED
    order = await db.get(Order, payment.order_id)
    if order is not None:
        order.status = OrderStatusEnum.CANCELED  # фільми знову не «куплені»
    await db.commit()


async def handle_charge_refunded(db: AsyncSession, charge: dict[str, Any]) -> None:
    payment_intent = charge.get("payment_intent")
    if not payment_intent or not charge.get("refunded"):
        return
    payment = await db.scalar(
        select(Payment)
        .where(Payment.external_payment_id == payment_intent)
        .with_for_update()
    )
    if payment is None or payment.status == PaymentStatusEnum.REFUNDED:
        await db.rollback()
        return
    await mark_refunded(db, payment)
