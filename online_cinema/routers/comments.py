from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from online_cinema.core.deps import ROLE_RANK, get_current_user
from online_cinema.db.session import get_db
from online_cinema.models import (
    Comment,
    CommentLike,
    Notification,
    NotificationTypeEnum,
    User,
    UserGroupEnum,
)
from online_cinema.schemas.accounts import MessageResponse
from online_cinema.schemas.social import CommentCreate, CommentResponse
from online_cinema.services.movies import ensure_movie_exists

router = APIRouter(tags=["comments"])


def _author(email: str) -> str:
    return email.split("@")[0]


def _to_response(comment: Comment, email: str, likes: int) -> CommentResponse:
    return CommentResponse(
        id=comment.id,
        movie_id=comment.movie_id,
        user_id=comment.user_id,
        author=_author(email),
        parent_id=comment.parent_id,
        text=comment.text,
        likes_count=likes,
        created_at=comment.created_at,
    )


@router.get("/api/v1/movies/{movie_id}/comments", response_model=list[CommentResponse])
async def list_comments(
    movie_id: int,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
) -> list[CommentResponse]:
    """List comments of a movie with their like counts."""
    await ensure_movie_exists(db, movie_id)
    likes = (
        select(func.count(CommentLike.id))
        .where(CommentLike.comment_id == Comment.id)
        .correlate(Comment)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(Comment, User.email, likes.label("likes_count"))
        .join(User, User.id == Comment.user_id)
        .where(Comment.movie_id == movie_id)
        .order_by(Comment.created_at, Comment.id)
        .offset(skip)
        .limit(limit)
    )
    return [_to_response(c, email, n) for c, email, n in rows.all()]


@router.post(
    "/api/v1/movies/{movie_id}/comments",
    response_model=CommentResponse,
    status_code=201,
)
async def add_comment(
    movie_id: int,
    data: CommentCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CommentResponse:
    """Add a comment or a reply to a movie."""
    await ensure_movie_exists(db, movie_id)

    parent_owner_id: int | None = None
    if data.parent_id is not None:
        parent = await db.get(Comment, data.parent_id)
        if parent is None or parent.movie_id != movie_id:
            raise HTTPException(404, "Parent comment not found")
        parent_owner_id = parent.user_id

    comment = Comment(
        movie_id=movie_id, user_id=user.id, parent_id=data.parent_id, text=data.text
    )
    db.add(comment)
    await db.flush()

    if parent_owner_id is not None and parent_owner_id != user.id:
        db.add(
            Notification(
                user_id=parent_owner_id,
                type=NotificationTypeEnum.COMMENT_REPLY,
                message=f"{_author(user.email)} replied to your comment",
                movie_id=movie_id,
                comment_id=comment.id,
            )
        )
    await db.commit()
    await db.refresh(comment)
    return _to_response(comment, user.email, 0)


@router.delete("/api/v1/comments/{comment_id}", status_code=204)
async def delete_comment(
    comment_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a comment (author or moderator)."""
    comment = await db.get(Comment, comment_id)
    if comment is None:
        raise HTTPException(404, "Comment not found")
    is_staff = ROLE_RANK[user.group.name] >= ROLE_RANK[UserGroupEnum.MODERATOR]
    if comment.user_id != user.id and not is_staff:
        raise HTTPException(403, "You can delete only your own comments")
    await db.delete(comment)  # відповіді й лайки видаляє БД (CASCADE)
    await db.commit()


@router.post("/api/v1/comments/{comment_id}/like", response_model=MessageResponse)
async def like_comment(
    comment_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Like a comment; its author gets a notification."""
    comment = await db.get(Comment, comment_id)
    if comment is None:
        raise HTTPException(404, "Comment not found")
    owner_id = comment.user_id
    movie_id = comment.movie_id

    db.add(CommentLike(comment_id=comment_id, user_id=user.id))
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return MessageResponse(message="Already liked")

    if owner_id != user.id:
        db.add(
            Notification(
                user_id=owner_id,
                type=NotificationTypeEnum.COMMENT_LIKE,
                message=f"{_author(user.email)} liked your comment",
                movie_id=movie_id,
                comment_id=comment_id,
            )
        )
    await db.commit()
    return MessageResponse(message="Liked")


@router.delete("/api/v1/comments/{comment_id}/like", status_code=204)
async def unlike_comment(
    comment_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Remove your like from a comment."""
    await db.execute(
        delete(CommentLike).where(
            CommentLike.comment_id == comment_id, CommentLike.user_id == user.id
        )
    )
    await db.commit()
