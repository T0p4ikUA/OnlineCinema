from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NamedItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class NameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class GenreWithCount(NamedItem):
    movie_count: int


class MovieCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    year: int = Field(ge=1888, le=2100)
    time: int = Field(gt=0, le=1000)
    imdb: float = Field(ge=0, le=10)
    votes: int = Field(ge=0)
    meta_score: float | None = Field(default=None, ge=0, le=100)
    gross: float | None = Field(default=None, ge=0)
    description: str = Field(min_length=1)
    price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    certification_id: int
    genre_ids: list[int] = Field(default_factory=list)
    star_ids: list[int] = Field(default_factory=list)
    director_ids: list[int] = Field(default_factory=list)


class MovieUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    year: int | None = Field(default=None, ge=1888, le=2100)
    time: int | None = Field(default=None, gt=0, le=1000)
    imdb: float | None = Field(default=None, ge=0, le=10)
    votes: int | None = Field(default=None, ge=0)
    meta_score: float | None = Field(default=None, ge=0, le=100)
    gross: float | None = Field(default=None, ge=0)
    description: str | None = Field(default=None, min_length=1)
    price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    certification_id: int | None = None
    genre_ids: list[int] | None = None
    star_ids: list[int] | None = None
    director_ids: list[int] | None = None


class MovieListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    uuid: UUID
    name: str
    year: int
    time: int
    imdb: float
    votes: int
    price: Decimal
    certification: NamedItem
    genres: list[NamedItem]


class MovieDetail(MovieListItem):
    meta_score: float | None
    gross: float | None
    description: str
    stars: list[NamedItem]
    directors: list[NamedItem]


class MovieListResponse(BaseModel):
    items: list[MovieListItem]
    total: int
    page: int
    per_page: int
    total_pages: int
