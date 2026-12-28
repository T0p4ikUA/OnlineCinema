import logging
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from online_cinema.core.deps import get_current_user, require_role
from online_cinema.db.session import get_db
from online_cinema.models import (
    OrderItem,
    OrderStatusEnum,
    Payment,
    PaymentItem,
    PaymentStatusEnum,
    User,
    UserGroupEnum,
)
from online_cinema.schemas.orders import CheckoutResponse, OrderResponse
from online_cinema.schemas.payments import PaymentResponse, PaymentResultResponse
from online_cinema.services.fulfillment import (
    fulfill_checkout,
    handle_charge_refunded,
    handle_session_expired,
    mark_refunded,
)
from online_cinema.services.orders import date_bounds, load_order, order_response
from online_cinema.services.purchases import purchased_movie_ids
from online_cinema.services.stripe_service import (
    PaymentProviderError,
    create_checkout_session,
    expire_checkout_session,
    parse_webhook,
    refund_payment_intent,
)
from online_cinema.tasks.email import send_payment_confirmation_email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["payments"])
admin_router = APIRouter(prefix="/api/v1/admin/payments", tags=["admin"])

moderator = require_role(UserGroupEnum.MODERATOR)

PAYMENT_LOAD = (
    selectinload(Payment.items)
    .joinedload(PaymentItem.order_item)
    .joinedload(OrderItem.movie)
)


def payment_response(payment: Payment) -> PaymentResponse:
    return PaymentResponse(
        id=payment.id,
        order_id=payment.order_id,
        created_at=payment.created_at,
        status=payment.status,
        amount=payment.amount,
        movies=[i.order_item.movie.name for i in payment.items],
    )


@router.post("/orders/{order_id}/pay", response_model=CheckoutResponse)
async def pay_order(
    order_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CheckoutResponse:
    """Create a Stripe Checkout session for a pending order."""
    order = await load_order(db, order_id, user.id)
    if order.status != OrderStatusEnum.PENDING:
        raise HTTPException(409, f"Order is {order.status.value.lower()}")

    purchased = set(await db.scalars(purchased_movie_ids(user.id)))
    if any(i.movie_id in purchased for i in order.items):
        raise HTTPException(
            409,
            "Some movies of this order are already purchased. "
            "Cancel the order and create a new one",
        )

    changed = False
    for item in order.items:
        if item.price_at_order != item.movie.price:
            item.price_at_order = item.movie.price
            changed = True
    if changed:
        order.total_amount = sum(
            (i.price_at_order for i in order.items), Decimal("0.00")
        )
        await db.commit()
        raise HTTPException(
            409,
            detail={
                "message": "Prices have changed. Check the new total and repeat "
                "the payment request",
                "new_total": str(order.total_amount),
            },
        )

    if order.checkout_session_id:
        try:
            await expire_checkout_session(order.checkout_session_id)
        except PaymentProviderError:
            logger.warning("Could not expire old session for order %s", order.id)

    try:
        session_id, url = await create_checkout_session(
            order_id=order.id,
            email=user.email,
            items=[
                (i.movie.name, i.price_at_order)
                for i in sorted(order.items, key=lambda x: x.id)
            ],
        )
    except PaymentProviderError:
        raise HTTPException(502, "Payment provider is unavailable, try again later")

    order.checkout_session_id = session_id
    await db.commit()
    return CheckoutResponse(order_id=order.id, checkout_url=url)


@router.post("/orders/{order_id}/refund", response_model=OrderResponse)
async def refund_order(
    order_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrderResponse:
    """Request a refund for a paid order."""
    order = await load_order(db, order_id, user.id)
    if order.status != OrderStatusEnum.PAID:
        raise HTTPException(409, "Only paid orders can be refunded")
    payment = await db.scalar(
        select(Payment).where(
            Payment.order_id == order.id,
            Payment.status == PaymentStatusEnum.SUCCESSFUL,
        )
    )
    if payment is None or not payment.external_payment_id:
        raise HTTPException(409, "No refundable payment found for this order")

    try:
        await refund_payment_intent(payment.external_payment_id)
    except PaymentProviderError:
        raise HTTPException(502, "Payment provider is unavailable, try again later")
    await mark_refunded(db, payment)
    return order_response(await load_order(db, order_id, user.id))


@router.get("/payments", response_model=list[PaymentResponse])
async def payment_history(
    status: PaymentStatusEnum | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[PaymentResponse]:
    """List your payments."""
    stmt = select(Payment).where(Payment.user_id == user.id)
    if status is not None:
        stmt = stmt.where(Payment.status == status)
    rows = await db.scalars(
        stmt.options(PAYMENT_LOAD)
        .order_by(Payment.created_at.desc(), Payment.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return [payment_response(p) for p in rows]


@router.get("/payments/success", response_model=PaymentResultResponse)
async def payment_success(session_id: str | None = None) -> PaymentResultResponse:
    """Page shown after a successful Stripe checkout."""
    return PaymentResultResponse(
        message="Thank you! Your payment is being confirmed. You will receive an "
        "email as soon as the order is paid"
    )


@router.get("/payments/cancel", response_model=PaymentResultResponse)
async def payment_canceled(order_id: int | None = None) -> PaymentResultResponse:
    """Page shown when checkout is canceled, with hints."""
    return PaymentResultResponse(
        message="The payment was not completed",
        recommendations=[
            "Try a different payment method",
            "Check the card number, expiry date and CVC",
            "Make sure the card has enough funds and online payments are enabled",
            "Contact your bank if the problem persists",
            "You can retry from your orders: POST /api/v1/orders/{id}/pay",
        ],
    )


@router.post("/webhooks/stripe")
async def stripe_webhook(
    request: Request, db: AsyncSession = Depends(get_db)
) -> dict[str, str]:
    """Stripe webhook: confirms payments, expirations and refunds."""
    payload = await request.body()
    try:
        event = parse_webhook(payload, request.headers.get("stripe-signature"))
    except ValueError:
        raise HTTPException(400, "Invalid webhook signature or payload")

    kind = event.get("type")
    obj: dict[str, Any] = (event.get("data") or {}).get("object") or {}

    if kind in (
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    ):
        result = await fulfill_checkout(db, obj)
        if result is not None:
            send_payment_confirmation_email.delay(
                result.email, result.order_id, str(result.total)
            )
    elif kind == "checkout.session.expired":
        await handle_session_expired(db, obj)
    elif kind == "charge.refunded":
        await handle_charge_refunded(db, obj)
    return {"status": "ok"}


@admin_router.get("", response_model=list[PaymentResponse])
async def admin_list_payments(
    user_id: int | None = None,
    status: PaymentStatusEnum | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _: User = Depends(moderator),
    db: AsyncSession = Depends(get_db),
) -> list[PaymentResponse]:
    """List all payments with filters (moderator)."""
    stmt = select(Payment)
    if user_id is not None:
        stmt = stmt.where(Payment.user_id == user_id)
    if status is not None:
        stmt = stmt.where(Payment.status == status)
    start, end = date_bounds(date_from, date_to)
    if start is not None:
        stmt = stmt.where(Payment.created_at >= start)
    if end is not None:
        stmt = stmt.where(Payment.created_at < end)
    rows = await db.scalars(
        stmt.options(PAYMENT_LOAD)
        .order_by(Payment.created_at.desc(), Payment.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return [payment_response(p) for p in rows]
