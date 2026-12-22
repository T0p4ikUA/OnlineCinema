from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from online_cinema.models import NotificationTypeEnum, ReactionEnum


class ReactionRequest(BaseModel):
    reaction: ReactionEnum


class RatingRequest(BaseModel):
    score: int = Field(ge=1, le=10)


class MovieStats(BaseModel):
    likes: int
    dislikes: int
    average_rating: float | None
    ratings_count: int
    comments_count: int


class CommentCreate(BaseModel):
    text: str = Field(max_length=2000)
    parent_id: int | None = None

    @field_validator("text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Comment must not be empty")
        return value


class CommentResponse(BaseModel):
    id: int
    movie_id: int
    user_id: int
    author: str
    parent_id: int | None
    text: str
    likes_count: int
    created_at: datetime


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: NotificationTypeEnum
    message: str
    movie_id: int | None
    comment_id: int | None
    is_read: bool
    created_at: datetime
