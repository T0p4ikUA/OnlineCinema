from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel

from online_cinema.models import PaymentStatusEnum


class PaymentResponse(BaseModel):
    id: int
    order_id: int
    created_at: datetime
    status: PaymentStatusEnum
    amount: Decimal
    movies: list[str]


class PaymentResultResponse(BaseModel):
    message: str
    recommendations: list[str] = []
