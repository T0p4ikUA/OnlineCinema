from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from online_cinema.models import Order, OrderItem
from online_cinema.schemas.orders import OrderItemResponse, OrderResponse

ORDER_LOAD = selectinload(Order.items).joinedload(OrderItem.movie)


def date_bounds(
    date_from: date | None, date_to: date | None
) -> tuple[datetime | None, datetime | None]:
    start = (
        datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        if date_from
        else None
    )
    end = (
        datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc)
        if date_to
        else None
    )
    return start, end


async def load_order(
    db: AsyncSession, order_id: int, user_id: int | None = None
) -> Order:
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(ORDER_LOAD)
        .execution_options(populate_existing=True)
    )
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    order = await db.scalar(stmt)
    if order is None:
        raise HTTPException(404, "Order not found")
    return order


def order_response(order: Order) -> OrderResponse:
    return OrderResponse(
        id=order.id,
        user_id=order.user_id,
        created_at=order.created_at,
        status=order.status,
        total_amount=order.total_amount or Decimal("0.00"),
        items=[
            OrderItemResponse(
                movie_id=i.movie_id, name=i.movie.name, price=i.price_at_order
            )
            for i in sorted(order.items, key=lambda x: x.id)
        ],
    )
