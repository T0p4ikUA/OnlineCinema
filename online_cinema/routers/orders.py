import logging
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from online_cinema.core.deps import get_current_user, require_role
from online_cinema.db.session import get_db
from online_cinema.models import (
    Cart,
    CartItem,
    Order,
    OrderItem,
    OrderStatusEnum,
    User,
    UserGroupEnum,
)
from online_cinema.schemas.orders import (
    OrderCreateResponse,
    OrderResponse,
    SkippedItem,
)
from online_cinema.services.orders import (
    ORDER_LOAD,
    date_bounds,
    load_order,
    order_response,
)
from online_cinema.services.purchases import purchased_movie_ids
from online_cinema.services.stripe_service import (
    PaymentProviderError,
    expire_checkout_session,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])
admin_router = APIRouter(prefix="/api/v1/admin/orders", tags=["admin"])

moderator = require_role(UserGroupEnum.MODERATOR)


@router.post("", response_model=OrderCreateResponse, status_code=201)
async def create_order(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> OrderCreateResponse:
    """Create an order from the cart; unavailable movies are skipped."""
    cart = await db.scalar(select(Cart).where(Cart.user_id == user.id))
    cart_items: list[CartItem] = []
    if cart is not None:
        rows = await db.scalars(
            select(CartItem)
            .where(CartItem.cart_id == cart.id)
            .options(joinedload(CartItem.movie))
            .order_by(CartItem.added_at, CartItem.id)
        )
        cart_items = list(rows)
    if cart is None or not cart_items:
        raise HTTPException(400, "Cart is empty")

    purchased = set(await db.scalars(purchased_movie_ids(user.id)))
    pending = set(
        await db.scalars(
            select(OrderItem.movie_id)
            .join(Order, Order.id == OrderItem.order_id)
            .where(
                Order.user_id == user.id,
                Order.status == OrderStatusEnum.PENDING,
            )
        )
    )

    chosen: list[CartItem] = []
    skipped: list[SkippedItem] = []
    for item in cart_items:
        if item.movie_id in purchased:
            reason = "Already purchased"
        elif item.movie_id in pending:
            reason = "Already in another pending order"
        else:
            chosen.append(item)
            continue
        skipped.append(
            SkippedItem(movie_id=item.movie_id, name=item.movie.name, reason=reason)
        )

    if not chosen:
        raise HTTPException(
            409,
            detail={
                "message": "None of the movies in your cart can be ordered",
                "skipped": [s.model_dump() for s in skipped],
            },
        )
    if purchased:
        await db.execute(
            delete(CartItem).where(
                CartItem.cart_id == cart.id, CartItem.movie_id.in_(purchased)
            )
        )

    order = Order(
        user_id=user.id,
        status=OrderStatusEnum.PENDING,
        total_amount=sum((i.movie.price for i in chosen), Decimal("0.00")),
        items=[
            OrderItem(movie_id=i.movie_id, price_at_order=i.movie.price) for i in chosen
        ],
    )
    db.add(order)
    await db.commit()
    order = await load_order(db, order.id)
    return OrderCreateResponse(order=order_response(order), skipped=skipped)


@router.get("", response_model=list[OrderResponse])
async def list_orders(
    status: OrderStatusEnum | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[OrderResponse]:
    """List your orders."""
    stmt = select(Order).where(Order.user_id == user.id)
    if status is not None:
        stmt = stmt.where(Order.status == status)
    rows = await db.scalars(
        stmt.options(ORDER_LOAD)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return [order_response(o) for o in rows]


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(
    order_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrderResponse:
    """Return one of your orders."""
    return order_response(await load_order(db, order_id, user.id))


@router.post("/{order_id}/cancel", response_model=OrderResponse)
async def cancel_order(
    order_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrderResponse:
    """Cancel an unpaid order."""
    order = await load_order(db, order_id, user.id)
    if order.status == OrderStatusEnum.PAID:
        raise HTTPException(
            409, "A paid order can be canceled only via a refund request"
        )
    if order.status == OrderStatusEnum.CANCELED:
        raise HTTPException(409, "Order is already canceled")

    session_id = order.checkout_session_id
    order.status = OrderStatusEnum.CANCELED
    order.checkout_session_id = None
    await db.commit()

    if session_id:
        try:
            await expire_checkout_session(session_id)
        except PaymentProviderError:
            logger.warning("Could not expire checkout session %s", session_id)
    return order_response(order)


@admin_router.get("", response_model=list[OrderResponse])
async def admin_list_orders(
    user_id: int | None = None,
    status: OrderStatusEnum | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _: User = Depends(moderator),
    db: AsyncSession = Depends(get_db),
) -> list[OrderResponse]:
    """List all orders with filters (moderator)."""
    stmt = select(Order)
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    if status is not None:
        stmt = stmt.where(Order.status == status)
    start, end = date_bounds(date_from, date_to)
    if start is not None:
        stmt = stmt.where(Order.created_at >= start)
    if end is not None:
        stmt = stmt.where(Order.created_at < end)
    rows = await db.scalars(
        stmt.options(ORDER_LOAD)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return [order_response(o) for o in rows]
