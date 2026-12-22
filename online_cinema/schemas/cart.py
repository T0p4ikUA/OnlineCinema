from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, EmailStr


class CartAddRequest(BaseModel):
    movie_id: int


class CartItemResponse(BaseModel):
    movie_id: int
    name: str
    price: Decimal
    year: int
    genres: list[str]
    added_at: datetime


class CartResponse(BaseModel):
    items: list[CartItemResponse]
    total_price: Decimal


class AdminCartSummary(BaseModel):
    user_id: int
    email: EmailStr
    items_count: int
