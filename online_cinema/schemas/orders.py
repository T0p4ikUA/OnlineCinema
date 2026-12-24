from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel

from online_cinema.models import OrderStatusEnum


class OrderItemResponse(BaseModel):
    movie_id: int
    name: str
    price: Decimal


class OrderResponse(BaseModel):
    id: int
    user_id: int
    created_at: datetime
    status: OrderStatusEnum
    total_amount: Decimal
    items: list[OrderItemResponse]


class SkippedItem(BaseModel):
    movie_id: int
    name: str
    reason: str


class OrderCreateResponse(BaseModel):
    order: OrderResponse
    skipped: list[SkippedItem]


class CheckoutResponse(BaseModel):
    order_id: int
    checkout_url: str
