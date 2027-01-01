from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.deps import get_current_user
from online_cinema.db.session import get_db
from online_cinema.models import Favorite, Movie, User
from online_cinema.schemas.accounts import MessageResponse
from online_cinema.schemas.movies import MovieListResponse
from online_cinema.services.movies import (
    CatalogParams,
    ensure_movie_exists,
    fetch_catalog,
)

router = APIRouter(prefix="/api/v1/favorites", tags=["favorites"])


@router.get("", response_model=MovieListResponse)
async def list_favorites(
    params: CatalogParams = Depends(),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """List favorite movies with search, filters and sorting."""
    stmt = (
        select(Movie)
        .join(Favorite, Favorite.movie_id == Movie.id)
        .where(Favorite.user_id == user.id)
    )
    return await fetch_catalog(db, stmt, params)


@router.post("/{movie_id}", response_model=MessageResponse, status_code=201)
async def add_favorite(
    movie_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Add a movie to favorites."""
    await ensure_movie_exists(db, movie_id)
    db.add(Favorite(user_id=user.id, movie_id=movie_id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Movie is already in favorites")
    return MessageResponse(message="Added to favorites")


@router.delete("/{movie_id}", status_code=204)
async def remove_favorite(
    movie_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Remove a movie from favorites."""
    result = await db.execute(
        delete(Favorite).where(
            Favorite.user_id == user.id, Favorite.movie_id == movie_id
        )
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(404, "Movie is not in favorites")
    await db.commit()
