from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.deps import require_role
from online_cinema.db.session import get_db
from online_cinema.models import (
    Certification,
    Director,
    Genre,
    Star,
    User,
    UserGroupEnum,
    movie_genres,
)
from online_cinema.schemas.movies import GenreWithCount, NamedItem, NameRequest

moderator = require_role(UserGroupEnum.MODERATOR)


def build_reference_router(
    *, model: Any, prefix: str, tag: str, public_list: bool = True
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[tag])

    async def get_or_404(db: AsyncSession, item_id: int) -> Any:
        item = await db.get(model, item_id)
        if item is None:
            raise HTTPException(404, f"{tag} item not found")
        return item

    if public_list:

        @router.get("", response_model=list[NamedItem])
        async def list_items(
            skip: int = Query(0, ge=0),
            limit: int = Query(50, ge=1, le=200),
            db: AsyncSession = Depends(get_db),
        ) -> list[Any]:
            """List reference items sorted by name."""
            rows = await db.scalars(
                select(model).order_by(model.name).offset(skip).limit(limit)
            )
            return list(rows)

    @router.get("/{item_id}", response_model=NamedItem)
    async def get_item(item_id: int, db: AsyncSession = Depends(get_db)) -> Any:
        """Return a reference item by id."""
        return await get_or_404(db, item_id)

    @router.post("", response_model=NamedItem, status_code=201)
    async def create_item(
        data: NameRequest,
        _: User = Depends(moderator),
        db: AsyncSession = Depends(get_db),
    ) -> Any:
        """Create a reference item (moderator)."""
        item = model(name=data.name.strip())
        db.add(item)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(409, "Item with this name already exists")
        return item

    @router.put("/{item_id}", response_model=NamedItem)
    async def update_item(
        item_id: int,
        data: NameRequest,
        _: User = Depends(moderator),
        db: AsyncSession = Depends(get_db),
    ) -> Any:
        """Rename a reference item (moderator)."""
        item = await get_or_404(db, item_id)
        item.name = data.name.strip()
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(409, "Item with this name already exists")
        return item

    @router.delete("/{item_id}", status_code=204)
    async def delete_item(
        item_id: int,
        _: User = Depends(moderator),
        db: AsyncSession = Depends(get_db),
    ) -> None:
        """Delete a reference item (moderator)."""
        item = await get_or_404(db, item_id)
        try:
            await db.delete(item)
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(409, "Item is used by movies and cannot be deleted")

    return router


genres_router = build_reference_router(
    model=Genre, prefix="/api/v1/genres", tag="genres", public_list=False
)
stars_router = build_reference_router(model=Star, prefix="/api/v1/stars", tag="stars")
directors_router = build_reference_router(
    model=Director, prefix="/api/v1/directors", tag="directors"
)
certifications_router = build_reference_router(
    model=Certification, prefix="/api/v1/certifications", tag="certifications"
)


@genres_router.get("", response_model=list[GenreWithCount])
async def list_genres(db: AsyncSession = Depends(get_db)) -> list[GenreWithCount]:
    """List genres with the number of movies in each."""
    stmt = (
        select(Genre.id, Genre.name, func.count(movie_genres.c.movie_id))
        .outerjoin(movie_genres, movie_genres.c.genre_id == Genre.id)
        .group_by(Genre.id, Genre.name)
        .order_by(Genre.name)
    )
    rows = (await db.execute(stmt)).all()
    return [GenreWithCount(id=r[0], name=r[1], movie_count=r[2]) for r in rows]
