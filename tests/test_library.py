from datetime import datetime, date, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.models import Book, BookCopy, Reservation, Loan
from app.modules.loans import calculate_overdue_days
from app.modules.users import validate_full_name, validate_email


def test_empty_boot_title():
    with pytest.raises(ValidationError):
        Book(
            id=1,
            title="",
            author="Автор",
            genre_id=1
        )

def test_invalid_copy_id():
    with pytest.raises(ValidationError):
        BookCopy(
            id=-1,
            book_id=1,
            inventory_number="INV-001"
        )

def test_reservation_expiration():
    now = datetime.now(timezone.utc)

    reservation = Reservation(
        id=1,
        user_id=1,
        copy_id=1,
        created_at=now,
        expires_at=now + timedelta(hours=48)
    )

    assert reservation.is_valid(now)
    assert not reservation.is_valid(reservation.expires_at)
    assert reservation.is_expired(reservation.expires_at)


@pytest.mark.parametrize(
    "today, expected",
    [
        (date(2026, 12, 19), 0),
        (date(2026, 12, 20), 0),
        (date(2026, 12, 21), 1),
        (date(2026, 12, 25), 5)
    ]
)
def test_overdue_dats(today, expected):
    loan = Loan(
        id=1,
        user_id=1,
        copy_id=1,
        issued_by=2,
        issued_at=datetime(
            2026, 12, 6, tzinfo=timezone.utc
        ),
        due_date=date(2026, 12, 20)
    )

    assert calculate_overdue_days(loan, today) == expected


@pytest.mark.parametrize("hours", [-1, 0])
def test_invalid_reservation_dates(hours):

    now = datetime.now(timezone.utc)

    with pytest.raises(ValidationError):
        Reservation(
            id=1,
            user_id=1,
            copy_id=1,
            created_at=now,
            expires_at=now + timedelta(hours=hours)
        )


def test_invalid_load_due_date():
    with pytest.raises(ValidationError):
        Loan(
            id=1,
            user_id=1,
            copy_id=1,
            issued_by=2,
            issued_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
            due_date=date(2026, 12, 15)
        )

def test_invalid_load_return_date():
    now = datetime.now(timezone.utc)

    with pytest.raises(ValidationError):
        Loan(
            id=1,
            user_id=1,
            copy_id=1,
            issued_by=2,
            issued_at=now,
            due_date=now.date() + timedelta(days=14),
            returned_at=now - timedelta(hours=1)
        )

def test_load_immediate_return():
    now = datetime.now(timezone.utc)

    loan = Loan(
        id=1,
        user_id=1,
        copy_id=1,
        issued_by=2,
        issued_at=now,
        due_date=now.date() + timedelta(days=14),
        returned_at=now
    )

    assert loan.is_returned()


@pytest.mark.parametrize("email", ["user@domain", "user@@main.ru", "@mail.ru"])
def test_invalid_email(email):
    with pytest.raises(ValueError):
        validate_email(email)


def test_valid_email():
    assert validate_email(" USER@MAIL.RU ") == "user@mail.ru"


@pytest.mark.parametrize("name", ["", "   ", "А" * 151])
def test_invalid_full_name(name):
    with pytest.raises(ValueError):
        validate_full_name(name)


def test_valid_full_name():
    assert validate_full_name("  Иван Иванов  ") == "Иван Иванов"