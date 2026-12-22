from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.models import Order, OrderItem, OrderStatusEnum


def purchased_movie_ids(user_id: int | None = None) -> Select[int]:
    stmt = (
        select(OrderItem.movie_id)
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.status == OrderStatusEnum.PAID)
    )
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    return stmt


async def is_purchased(db: AsyncSession, user_id: int, movie_id: int) -> bool:
    stmt = purchased_movie_ids(user_id).where(OrderItem.movie_id == movie_id)
    return await db.scalar(stmt.limit(1)) is not None
