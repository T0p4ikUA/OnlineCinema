from fastapi import APIRouter, Depends
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.deps import get_current_user
from online_cinema.db.session import get_db
from online_cinema.models import (
    Comment,
    MovieRating,
    MovieReaction,
    ReactionEnum,
    User,
)
from online_cinema.schemas.accounts import MessageResponse
from online_cinema.schemas.social import MovieStats, RatingRequest, ReactionRequest
from online_cinema.services.movies import ensure_movie_exists

router = APIRouter(prefix="/api/v1/movies", tags=["reactions and ratings"])


@router.put("/{movie_id}/reaction", response_model=MessageResponse)
async def set_reaction(
    movie_id: int,
    data: ReactionRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Like or dislike a movie."""
    await ensure_movie_exists(db, movie_id)
    row = await db.scalar(
        select(MovieReaction).where(
            MovieReaction.user_id == user.id, MovieReaction.movie_id == movie_id
        )
    )
    if row is None:
        db.add(
            MovieReaction(user_id=user.id, movie_id=movie_id, reaction=data.reaction)
        )
    else:
        row.reaction = data.reaction
    await db.commit()
    return MessageResponse(message="Reaction saved")


@router.delete("/{movie_id}/reaction", status_code=204)
async def remove_reaction(
    movie_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Remove your like or dislike."""
    await ensure_movie_exists(db, movie_id)
    await db.execute(
        delete(MovieReaction).where(
            MovieReaction.user_id == user.id, MovieReaction.movie_id == movie_id
        )
    )
    await db.commit()


@router.put("/{movie_id}/rating", response_model=MessageResponse)
async def set_rating(
    movie_id: int,
    data: RatingRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Rate a movie from 1 to 10."""
    await ensure_movie_exists(db, movie_id)
    row = await db.scalar(
        select(MovieRating).where(
            MovieRating.user_id == user.id, MovieRating.movie_id == movie_id
        )
    )
    if row is None:
        db.add(MovieRating(user_id=user.id, movie_id=movie_id, score=data.score))
    else:
        row.score = data.score
    await db.commit()
    return MessageResponse(message="Rating saved")


@router.delete("/{movie_id}/rating", status_code=204)
async def remove_rating(
    movie_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Remove your rating."""
    await ensure_movie_exists(db, movie_id)
    await db.execute(
        delete(MovieRating).where(
            MovieRating.user_id == user.id, MovieRating.movie_id == movie_id
        )
    )
    await db.commit()


@router.get("/{movie_id}/stats", response_model=MovieStats)
async def movie_stats(movie_id: int, db: AsyncSession = Depends(get_db)) -> MovieStats:
    """Return likes, dislikes, average rating and comment counts."""
    await ensure_movie_exists(db, movie_id)

    reaction_rows = await db.execute(
        select(MovieReaction.reaction, func.count())
        .where(MovieReaction.movie_id == movie_id)
        .group_by(MovieReaction.reaction)
    )
    reactions = {row[0]: row[1] for row in reaction_rows.all()}

    rating_row = await db.execute(
        select(func.avg(MovieRating.score), func.count(MovieRating.id)).where(
            MovieRating.movie_id == movie_id
        )
    )
    average, ratings_count = rating_row.one()

    comments_count = await db.scalar(
        select(func.count(Comment.id)).where(Comment.movie_id == movie_id)
    )
    return MovieStats(
        likes=reactions.get(ReactionEnum.LIKE, 0),
        dislikes=reactions.get(ReactionEnum.DISLIKE, 0),
        average_rating=round(float(average), 2) if average is not None else None,
        ratings_count=ratings_count,
        comments_count=comments_count or 0,
    )
