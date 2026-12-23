from pydantic import BaseModel, Field, ConfigDict, model_validator
from datetime import datetime, date
from typing import Literal, Self

class User(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True
    )

    id: int = Field(gt=0)
    full_name: str = Field(min_length=1, max_length=150)
    email: str = Field(min_length=1, max_length=255)
    password_hash: str = Field(min_length=1, max_length=255, repr=False)
    role: Literal["reader", "librarian", "admin"]
    is_active: bool = True
    created_at: datetime

    def can_reserve(self) -> bool:
        return self.is_active and self.role == "reader"

    def is_staff(self) -> bool:
        return self.is_active and self.role in ("librarian", "admin")


class Genre(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True
    )

    id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=100)

    def rename(self, name: str):
        self.name = name


class Book(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True
    )

    id: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=255)
    author: str = Field(min_length=1, max_length=255)
    genre_id: int = Field(gt=0)
    publication_year: int | None = Field(default=None, gt=0, le=32767)
    description: str | None = None
    cover_path: str | None = Field(default=None, max_length=500)
    pdf_path: str | None = Field(default=None, max_length=500)
    archived_at: datetime | None = None
    is_active: bool = True

    def matches(self, query: str) -> bool:
        query = query.strip().casefold()

        return (
            query in self.title.casefold() or query in self.author.casefold()
        )


class BookCopy(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True
    )

    id: int = Field(gt=0)
    book_id: int = Field(gt=0)
    inventory_number: str = Field(
        min_length=1, max_length=50
    )
    is_active: bool = True

    def belongs_to(self, book_id: int) -> bool:
        return self.book_id == book_id


class Reservation(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    id: int = Field(gt=0)
    user_id: int = Field(gt=0)
    copy_id: int = Field(gt=0)
    created_at: datetime
    expires_at: datetime
    status: Literal["active", "completed", "cancelled", "expired"] = "active"

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def is_valid(self, now: datetime) -> bool:
        return self.status == "active" and not self.is_expired(now)


    @model_validator(mode="after")
    def validate_dates(self) -> Self:

        if self.expires_at <= self.created_at:
            raise ValueError("Срок резервирования должен быть позже даты создания")

        return self

class Loan(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    id: int = Field(gt=0)
    user_id: int = Field(gt=0)
    copy_id: int = Field(gt=0)
    issued_by: int = Field(gt=0)
    issued_at: datetime
    due_date: date
    returned_at: datetime | None = None

    def is_returned(self) -> bool:
        return self.returned_at is not None

    @model_validator(mode="after")
    def validate_dates(self) -> Self:

        if self.due_date <= self.issued_at.date():
            raise ValueError("Срок возврата не может быть раньше даты выдачи")

        if self.returned_at is not None and self.returned_at < self.issued_at:
            raise ValueError("Дата возврата не может быть раньше даты выдачи")

        return self