import csv
from io import StringIO

from app.modules.export import create_csv, export_filename


def test_csv_export():
    response = create_csv(
        "books.csv",
        ["Название", "Автор"],
        [
            ["1984", "Джордж Оруэлл"],
            ["Дюна", "Фрэнк Герберт"]
        ]
    )

    assert response.status_code == 200
    assert bytes(response.body).startswith(b"\xef\xbb\xbf")

    content = bytes(response.body).decode("utf-8-sig")
    rows = list(csv.reader(StringIO(content), delimiter=";"))

    assert rows == [
        ["Название", "Автор"],
        ["1984", "Джордж Оруэлл"],
        ["Дюна", "Фрэнк Герберт"]
    ]

    assert response.headers["content-disposition"] == (
        'attachment; filename="books.csv"'
    )


def test_empty_csv():
    response = create_csv(
        "empty.csv",
        ["ID", "Название"],
        []
    )

    content = bytes(response.body).decode("utf-8-sig")
    rows = list(csv.reader(StringIO(content), delimiter=";"))

    assert rows == [["ID", "Название"]]


def test_csv_formula_protection():
    response = create_csv(
        "test.csv",
        ["Название"],
        [["=1+1"]]
    )

    content = bytes(response.body).decode("utf-8-sig")
    rows = list(csv.reader(StringIO(content), delimiter=";"))

    assert rows[1][0] == "'=1+1"


def test_export_filename():
    filename = export_filename("catalog_full")

    assert filename.startswith("catalog_full_")
    assert filename.endswith(".csv")