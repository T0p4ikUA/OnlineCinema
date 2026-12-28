from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from online_cinema.core.deps import get_current_user, require_role
from online_cinema.db.session import get_db
from online_cinema.models import Cart, CartItem, Movie, User, UserGroupEnum
from online_cinema.schemas.cart import (
    AdminCartSummary,
    CartAddRequest,
    CartItemResponse,
    CartResponse,
)
from online_cinema.schemas.movies import MovieListResponse
from online_cinema.services.movies import (
    CatalogParams,
    ensure_movie_exists,
    fetch_catalog,
)
from online_cinema.services.purchases import is_purchased, purchased_movie_ids

router = APIRouter(prefix="/api/v1/cart", tags=["cart"])
purchases_router = APIRouter(prefix="/api/v1/purchases", tags=["purchases"])
admin_router = APIRouter(prefix="/api/v1/admin/carts", tags=["admin"])

moderator = require_role(UserGroupEnum.MODERATOR)


async def _find_cart(db: AsyncSession, user_id: int) -> Cart | None:
    return await db.scalar(select(Cart).where(Cart.user_id == user_id))


async def _cart_view(db: AsyncSession, cart: Cart | None) -> CartResponse:
    if cart is None:
        return CartResponse(items=[], total_price=Decimal("0.00"))
    rows = await db.scalars(
        select(CartItem)
        .where(CartItem.cart_id == cart.id)
        .options(joinedload(CartItem.movie).selectinload(Movie.genres))
        .order_by(CartItem.added_at, CartItem.id)
    )
    items = [
        CartItemResponse(
            movie_id=row.movie_id,
            name=row.movie.name,
            price=row.movie.price,
            year=row.movie.year,
            genres=[g.name for g in row.movie.genres],
            added_at=row.added_at,
        )
        for row in rows
    ]
    total = sum((item.price for item in items), Decimal("0.00"))
    return CartResponse(items=items, total_price=total)


@router.get("", response_model=CartResponse)
async def view_cart(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> CartResponse:
    """Show the cart with the total price."""
    return await _cart_view(db, await _find_cart(db, user.id))


@router.post("/items", response_model=CartResponse, status_code=201)
async def add_to_cart(
    data: CartAddRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CartResponse:
    """Add a movie to the cart unless it is already purchased."""
    movie = await ensure_movie_exists(db, data.movie_id)
    if await is_purchased(db, user.id, movie.id):
        raise HTTPException(409, "You have already purchased this movie")

    cart = await _find_cart(db, user.id)
    if cart is None:
        cart = Cart(user_id=user.id)
        db.add(cart)
        await db.flush()

    db.add(CartItem(cart_id=cart.id, movie_id=movie.id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Movie is already in your cart")
    return await _cart_view(db, cart)


@router.delete("/items/{movie_id}", status_code=204)
async def remove_from_cart(
    movie_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Remove a movie from the cart."""
    cart = await _find_cart(db, user.id)
    if cart is None:
        raise HTTPException(404, "Movie is not in your cart")
    result = await db.execute(
        delete(CartItem).where(
            CartItem.cart_id == cart.id, CartItem.movie_id == movie_id
        )
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(404, "Movie is not in your cart")
    await db.commit()


@router.delete("", status_code=204)
async def clear_cart(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> None:
    """Remove every movie from the cart."""
    cart = await _find_cart(db, user.id)
    if cart is not None:
        await db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        await db.commit()


@purchases_router.get("", response_model=MovieListResponse)
async def list_purchases(
    params: CatalogParams = Depends(),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """List purchased movies with search, filters and sorting."""
    stmt = select(Movie).where(Movie.id.in_(purchased_movie_ids(user.id)))
    return await fetch_catalog(db, stmt, params)


@admin_router.get("", response_model=list[AdminCartSummary])
async def list_carts(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(moderator),
    db: AsyncSession = Depends(get_db),
) -> list[AdminCartSummary]:
    """List users' carts (moderator)."""
    rows = await db.execute(
        select(Cart.user_id, User.email, func.count(CartItem.id))
        .select_from(Cart)
        .join(User, User.id == Cart.user_id)
        .join(CartItem, CartItem.cart_id == Cart.id)
        .group_by(Cart.user_id, User.email)
        .order_by(Cart.user_id)
        .offset(skip)
        .limit(limit)
    )
    return [
        AdminCartSummary(user_id=r[0], email=r[1], items_count=r[2]) for r in rows.all()
    ]


@admin_router.get("/{user_id}", response_model=CartResponse)
async def user_cart(
    user_id: int,
    _: User = Depends(moderator),
    db: AsyncSession = Depends(get_db),
) -> CartResponse:
    """Show a user's cart (moderator)."""
    if await db.get(User, user_id) is None:
        raise HTTPException(404, "User not found")
    return await _cart_view(db, await _find_cart(db, user_id))
