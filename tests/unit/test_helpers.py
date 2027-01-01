from datetime import date, datetime, timezone
from decimal import Decimal

from online_cinema.services.orders import date_bounds
from online_cinema.services.storage import avatar_url
from online_cinema.services.stripe_service import to_cents


def test_to_cents() -> None:
    assert to_cents(Decimal("12.99")) == 1299
    assert to_cents(Decimal("0.5")) == 50
    assert to_cents(Decimal("10")) == 1000


def test_date_bounds() -> None:
    assert date_bounds(None, None) == (None, None)
    start, end = date_bounds(date(2026, 1, 1), date(2026, 1, 31))
    assert start == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert end == datetime(2026, 2, 1, tzinfo=timezone.utc)


def test_avatar_url_is_presigned() -> None:
    url = avatar_url("1/avatar.png")
    assert "1/avatar.png" in url
    assert "X-Amz-Signature" in url
