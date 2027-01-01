from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.deps import require_role
from online_cinema.db.session import get_db
from online_cinema.models import (
    CartItem,
    Certification,
    Director,
    Genre,
    Movie,
    OrderItem,
    Star,
    User,
    UserGroupEnum,
)
from online_cinema.schemas.movies import (
    MovieCreate,
    MovieDetail,
    MovieListResponse,
    MovieUpdate,
)
from online_cinema.services.movies import (
    MOVIE_LOAD,
    Order,
    SortBy,
    apply_filters,
    fetch_page,
)
from online_cinema.services.purchases import purchased_movie_ids

router = APIRouter(prefix="/api/v1/movies", tags=["movies"])
moderator = require_role(UserGroupEnum.MODERATOR)

DUPLICATE = "Movie with the same name, year and duration already exists"
NULLABLE_FIELDS = {"meta_score", "gross"}


async def _get_movie(db: AsyncSession, movie_id: int) -> Movie:
    movie = await db.scalar(
        select(Movie)
        .where(Movie.id == movie_id)
        .options(*MOVIE_LOAD)
        .execution_options(populate_existing=True)
    )
    if movie is None:
        raise HTTPException(404, "Movie not found")
    return movie


async def _load_by_ids(
    db: AsyncSession, model: Any, ids: list[int], label: str
) -> list[Any]:
    unique_ids = list(dict.fromkeys(ids))
    if not unique_ids:
        return []
    rows = (await db.scalars(select(model).where(model.id.in_(unique_ids)))).all()
    if len(rows) != len(unique_ids):
        raise HTTPException(422, f"Some {label} ids do not exist")
    return list(rows)


async def _ensure_certification(db: AsyncSession, cert_id: int) -> None:
    if await db.get(Certification, cert_id) is None:
        raise HTTPException(422, "Certification does not exist")


@router.get("", response_model=MovieListResponse)
async def list_movies(
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    year_from: int | None = Query(None, ge=1888),
    year_to: int | None = Query(None, le=2100),
    imdb_min: float | None = Query(None, ge=0, le=10),
    imdb_max: float | None = Query(None, ge=0, le=10),
    genre_id: int | None = None,
    search: str | None = Query(None, max_length=100),
    sort_by: SortBy = "year",
    order: Order = "desc",
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Browse the catalog with pagination, filters, sorting and search."""
    stmt = apply_filters(
        select(Movie),
        year_from=year_from,
        year_to=year_to,
        imdb_min=imdb_min,
        imdb_max=imdb_max,
        genre_id=genre_id,
        search=search,
    )
    return await fetch_page(
        db, stmt, sort_by=sort_by, order=order, page=page, per_page=per_page
    )


@router.get("/{movie_id}", response_model=MovieDetail)
async def get_movie(movie_id: int, db: AsyncSession = Depends(get_db)) -> Movie:
    """Return detailed information about a movie."""
    return await _get_movie(db, movie_id)


@router.post("", response_model=MovieDetail, status_code=201)
async def create_movie(
    data: MovieCreate,
    _: User = Depends(moderator),
    db: AsyncSession = Depends(get_db),
) -> Movie:
    """Create a movie (moderator)."""
    await _ensure_certification(db, data.certification_id)
    movie = Movie(**data.model_dump(exclude={"genre_ids", "star_ids", "director_ids"}))
    movie.genres = await _load_by_ids(db, Genre, data.genre_ids, "genre")
    movie.stars = await _load_by_ids(db, Star, data.star_ids, "star")
    movie.directors = await _load_by_ids(db, Director, data.director_ids, "director")
    db.add(movie)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, DUPLICATE)
    return await _get_movie(db, movie.id)


@router.patch("/{movie_id}", response_model=MovieDetail)
async def update_movie(
    movie_id: int,
    data: MovieUpdate,
    _: User = Depends(moderator),
    db: AsyncSession = Depends(get_db),
) -> Movie:
    """Update a movie (moderator)."""
    movie = await _get_movie(db, movie_id)
    payload = data.model_dump(exclude_unset=True)

    genre_ids = payload.pop("genre_ids", None)
    star_ids = payload.pop("star_ids", None)
    director_ids = payload.pop("director_ids", None)

    if payload.get("certification_id") is not None:
        await _ensure_certification(db, payload["certification_id"])
    for field, value in payload.items():
        if value is None and field not in NULLABLE_FIELDS:
            continue
        setattr(movie, field, value)

    if genre_ids is not None:
        movie.genres = await _load_by_ids(db, Genre, genre_ids, "genre")
    if star_ids is not None:
        movie.stars = await _load_by_ids(db, Star, star_ids, "star")
    if director_ids is not None:
        movie.directors = await _load_by_ids(db, Director, director_ids, "director")

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, DUPLICATE)
    return await _get_movie(db, movie_id)


@router.delete("/{movie_id}", status_code=204)
async def delete_movie(
    movie_id: int,
    force: bool = Query(
        False, description="Delete even if the movie is in users' carts"
    ),
    _: User = Depends(moderator),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a movie (moderator); purchased movies cannot be deleted."""
    movie = await _get_movie(db, movie_id)

    bought = await db.scalar(
        purchased_movie_ids().where(OrderItem.movie_id == movie_id).limit(1)
    )
    if bought is not None:
        raise HTTPException(
            409, "Movie was purchased by at least one user and cannot be deleted"
        )

    in_carts = await db.scalar(
        select(func.count(CartItem.id)).where(CartItem.movie_id == movie_id)
    )
    if in_carts and not force:
        raise HTTPException(
            409,
            f"Movie is in {in_carts} user cart(s). "
            "Repeat the request with force=true to delete it anyway",
        )

    try:
        await db.delete(movie)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Movie is referenced by orders and cannot be deleted")
