import csv
from dataclasses import dataclass, replace
from io import StringIO
import re
import unicodedata

from app.modules.action_logs import record_action
from app.modules.catalog import (
    create_book_with_copies, lock_book_identity_writes, validate_copy_count,
)
from app.modules.export import safe_cell

COLUMNS = ("title", "author", "genre", "publication_year", "copies")
MAX_BYTES = 1024 * 1024
MAX_ROWS = 500
MAX_TOTAL_COPIES = 2000


def key(text):
    return unicodedata.normalize("NFC", " ".join(text.split())).casefold()


@dataclass(frozen=True)
class ImportRow:
    line: int
    title: str = ""
    author: str = ""
    genre: str = ""
    publication_year: int | None = None
    copies: int | None = None
    reason: str | None = None

    @property
    def identity(self):
        return key(self.title), key(self.author), self.publication_year

    def dto(self, status, *, book_id=None):
        data = vars(self) | {"status": status}
        if status != "ready":
            data["book_id"] = book_id
        return data


def positive_number(text, label):
    if not re.fullmatch(r"[0-9]{1,6}", text):
        raise ValueError(f"{label}: требуется целое число")
    return int(text)


def parse_csv(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV должен использовать кодировку UTF-8") from exc
    if "\x00" in text:
        raise ValueError("CSV содержит недопустимые символы")
    reader = csv.reader(StringIO(text, newline=""), delimiter=";", strict=True)
    records = []
    try:
        if tuple(next(reader, ())) != COLUMNS:
            raise ValueError("Неверный заголовок CSV. Скачайте шаблон.")
        while True:
            line = reader.line_num + 1
            fields = next(reader, None)
            if fields is None:
                break
            if not fields or (len(fields) == 1 and not fields[0].strip()):
                continue
            if len(records) >= MAX_ROWS:
                raise ValueError(f"В CSV допускается не более {MAX_ROWS} записей")
            if len(fields) != len(COLUMNS):
                records.append(ImportRow(line, reason="Ожидается 5 столбцов"))
                continue
            title, author, genre, year, count = (v.strip() for v in fields)
            entry = ImportRow(line, title[:255], author[:255], genre[:100])
            try:
                if not title or len(title) > 255:
                    raise ValueError("Название обязательно, не более 255 символов")
                if not author or len(author) > 255:
                    raise ValueError("Автор обязателен, не более 255 символов")
                if not genre or len(genre) > 100:
                    raise ValueError("Жанр обязателен, не более 100 символов")
                publication_year = positive_number(year, "Год") if year else None
                if publication_year is not None and not 1 <= publication_year <= 32767:
                    raise ValueError("Год должен быть от 1 до 32767")
                count = positive_number(count, "Количество экземпляров")
                validate_copy_count(count)
                entry = replace(entry, publication_year=publication_year, copies=count)
            except ValueError as exc:
                entry = replace(entry, reason=str(exc))
            records.append(entry)
    except csv.Error as exc:
        raise ValueError(f"Неверная структура CSV около строки {reader.line_num}") from exc
    if not records:
        raise ValueError("В CSV нет записей")
    return tuple(records)


async def catalogue_snapshot(conn):
    records = await conn.fetch("SELECT title, author, publication_year FROM books")
    existing = {(key(r["title"]), key(r["author"]), r["publication_year"]) for r in records}
    genres = {}
    for row in await conn.fetch("SELECT id, name FROM genres"):
        k = key(row["name"])
        genres[k] = row["id"] if k not in genres else None
    return existing, genres


async def validate_preview(conn, records):
    existing, genres = await catalogue_snapshot(conn)
    seen = set()
    checked = []
    copies_total = 0
    for row in records:
        if row.reason is None:
            if row.identity in seen:
                row = replace(row, reason="Дубликат в файле")
            else:
                seen.add(row.identity)
                if row.identity in existing:
                    row = replace(row, reason="Книга уже есть в каталоге, включая архив")
                elif not genres.get(key(row.genre)):
                    row = replace(row, reason="Жанр не найден или неоднозначен")
        if row.reason is None:
            if copies_total + row.copies > MAX_TOTAL_COPIES:
                row = replace(row, reason=f"Лимит на файл: {MAX_TOTAL_COPIES} экземпляров")
            else:
                copies_total += row.copies
        checked.append(row)
    return tuple(checked)


def error_report(rows):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(("Строка", "Название", "Автор", "Причина"))
    for row in rows:
        if row["status"] == "rejected":
            writer.writerow([safe_cell(row[f]) for f in ("line", "title", "author", "reason")])
    return "\ufeff" + stream.getvalue()


async def import_confirmed(pool, records, actor_id):
    results = []
    async with pool.acquire() as conn, conn.transaction():
        await lock_book_identity_writes(conn)
        if not await conn.fetchval(
            "SELECT is_active AND role IN ('librarian','admin') FROM users WHERE id=$1 FOR SHARE", actor_id
        ):
            raise PermissionError("Недостаточно прав")
        existing, genres = await catalogue_snapshot(conn)
        for row in records:
            reason = row.reason
            book_id = None
            if reason is None:
                if row.identity in existing:
                    reason = "Книга уже есть в каталоге, включая архив"
                elif not (genre_id := genres.get(key(row.genre))):
                    reason = "Жанр не найден или неоднозначен"
                else:
                    try:
                        async with conn.transaction():
                            book = await create_book_with_copies(
                                conn, row.title, row.author, genre_id, row.publication_year,
                                copies_count=row.copies, actor_id=actor_id,
                            )
                    except ValueError as exc:
                        reason = str(exc)
                    else:
                        book_id = book.id
                        existing.add(row.identity)
            results.append(replace(row, reason=reason).dto(
                "rejected" if reason is not None else "imported", book_id=book_id
            ))
        imported = sum(r["status"] == "imported" for r in results)
        rejected = len(results) - imported
        await record_action(
            conn, action="import_books", entity_type="book", entity_id=None, user_id=actor_id,
            result="success" if imported else "failure",
            new_values={"imported_count": imported, "rejected_count": rejected},
        )
    return {"imported_count": imported, "rejected_count": rejected,
            "rows": results, "report_csv": error_report(results)}
