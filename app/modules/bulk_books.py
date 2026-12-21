from app.modules.action_logs import record_action
from app.modules.catalog import archive_locked_book, lock_catalogue_book


async def apply_bulk(pool, actor_id: int, book_ids: list[int], *, genre_id: int | None = None):
    action = "bulk_archive_book" if genre_id is None else "bulk_change_book_genre"
    rows = []
    for book_id in book_ids:
        async with pool.acquire() as conn, conn.transaction():
            before = after = None
            try:
                # The per-book decision and successful audit commit together.
                # A nested transaction also isolates any future known failure.
                async with conn.transaction():
                    staff = await conn.fetchval(
                        "SELECT is_active AND role IN ('librarian','admin') "
                        "FROM users WHERE id=$1 FOR SHARE",
                        actor_id,
                    )
                    if not staff:
                        raise ValueError("Недостаточно прав")
                    book = await lock_catalogue_book(conn, book_id)
                    if book is None:
                        raise ValueError("Книга не найдена")
                    if genre_id is None:
                        if not book["is_active"]:
                            status, reason = "unchanged", "Книга уже в архиве"
                        else:
                            await archive_locked_book(conn, book)
                            before, after = {"is_active": True}, {"is_active": False}
                            status, reason = "updated", None
                    else:
                        if not book["is_active"]:
                            raise ValueError("Книга в архиве")
                        genre = await conn.fetchval(
                            "SELECT id FROM genres WHERE id=$1 FOR KEY SHARE", genre_id
                        )
                        if genre is None:
                            raise ValueError("Жанр не найден")
                        if book["genre_id"] == genre_id:
                            status, reason = "unchanged", "Жанр уже установлен"
                        else:
                            await conn.execute(
                                "UPDATE books SET genre_id=$2 WHERE id=$1", book_id, genre_id,
                            )
                            before, after = {"genre_id": book["genre_id"]}, {"genre_id": genre_id}
                            status, reason = "updated", None
            except ValueError as exc:
                status, reason = "rejected", str(exc)
                before = after = None
            await record_action(
                conn, action=action, entity_type="book", entity_id=book_id,
                user_id=actor_id, result="failure" if status == "rejected" else "success",
                old_values=before, new_values=after, details=reason,
            )
        rows.append({"book_id": book_id, "status": status, "reason": reason})
    return {
        "updated_count": sum(row["status"] == "updated" for row in rows),
        "unchanged_count": sum(row["status"] == "unchanged" for row in rows),
        "rejected_count": sum(row["status"] == "rejected" for row in rows),
        "rows": rows,
    }
