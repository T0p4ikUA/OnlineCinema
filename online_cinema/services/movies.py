import math
from dataclasses import dataclass
from typing import Any, Literal, cast

from fastapi import HTTPException, Query
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from online_cinema.models import Director, Genre, Movie, Star

SortBy = Literal["price", "year", "votes", "imdb", "name"]
Order = Literal["asc", "desc"]

SORT_COLUMNS: dict[str, Any] = {
    "price": Movie.price,
    "year": Movie.year,
    "votes": Movie.votes,
    "imdb": Movie.imdb,
    "name": Movie.name,
}

MOVIE_LOAD = (
    joinedload(Movie.certification),
    selectinload(Movie.genres),
    selectinload(Movie.stars),
    selectinload(Movie.directors),
)


def apply_filters(
    stmt: Select[tuple[Movie]],
    *,
    year_from: int | None = None,
    year_to: int | None = None,
    imdb_min: float | None = None,
    imdb_max: float | None = None,
    genre_id: int | None = None,
    search: str | None = None,
) -> Select[tuple[Movie]]:
    if year_from is not None:
        stmt = stmt.where(Movie.year >= year_from)
    if year_to is not None:
        stmt = stmt.where(Movie.year <= year_to)
    if imdb_min is not None:
        stmt = stmt.where(Movie.imdb >= imdb_min)
    if imdb_max is not None:
        stmt = stmt.where(Movie.imdb <= imdb_max)
    if genre_id is not None:
        stmt = stmt.where(Movie.genres.any(Genre.id == genre_id))
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Movie.name.ilike(pattern),
                Movie.description.ilike(pattern),
                Movie.stars.any(Star.name.ilike(pattern)),
                Movie.directors.any(Director.name.ilike(pattern)),
            )
        )
    return stmt


async def fetch_page(
    db: AsyncSession,
    stmt: Select[tuple[Movie]],
    *,
    sort_by: SortBy,
    order: Order,
    page: int,
    per_page: int,
) -> dict[str, Any]:
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    column = SORT_COLUMNS[sort_by]
    direction = column.desc() if order == "desc" else column.asc()
    rows = await db.scalars(
        stmt.order_by(direction, Movie.id)
        .options(*MOVIE_LOAD)
        .offset((page - 1) * per_page)
        .limit(per_page)
    )
    return {
        "items": list(rows),
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": math.ceil(total / per_page),
    }


async def ensure_movie_exists(db: AsyncSession, movie_id: int) -> Movie:
    movie = await db.get(Movie, movie_id)
    if movie is None:
        raise HTTPException(404, "Movie not found")
    return movie


@dataclass
class CatalogParams:

    page: int = Query(1, ge=1)
    per_page: int = Query(10, ge=1, le=100)
    year_from: int | None = Query(None, ge=1888)
    year_to: int | None = Query(None, le=2100)
    imdb_min: float | None = Query(None, ge=0, le=10)
    imdb_max: float | None = Query(None, ge=0, le=10)
    genre_id: int | None = None
    search: str | None = Query(None, max_length=100)
    sort_by: SortBy = "year"
    order: Order = "desc"


async def fetch_catalog(
    db: AsyncSession,
    stmt: Select[Movie] | Select[tuple[Movie]],
    params: Any,
) -> dict[str, Any]:
    typed_stmt = cast(Select[tuple[Movie]], stmt)
    filtered_stmt = apply_filters(
        typed_stmt,
        year_from=params.year_from,
        year_to=params.year_to,
        imdb_min=params.imdb_min,
        imdb_max=params.imdb_max,
        genre_id=params.genre_id,
        search=params.search,
    )
    return await fetch_page(
        db,
        filtered_stmt,
        sort_by=params.sort_by,
        order=params.order,
        page=params.page,
        per_page=params.per_page,
    )
