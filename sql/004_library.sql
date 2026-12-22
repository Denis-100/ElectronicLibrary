BEGIN;
CREATE TABLE IF NOT EXISTS book_files (
 book_id integer REFERENCES books PRIMARY KEY, pdf bytea, cover bytea
);
CREATE TABLE IF NOT EXISTS reader_books (
 user_id integer REFERENCES users, book_id integer REFERENCES books,
 favorite boolean NOT NULL DEFAULT false, rating smallint CHECK(rating BETWEEN 1 AND 5),
 review varchar(1500), PRIMARY KEY(user_id,book_id)
);
ALTER TABLE loans ADD COLUMN IF NOT EXISTS renewed boolean NOT NULL DEFAULT false;
ALTER TABLE notifications DROP CONSTRAINT IF EXISTS notifications_kind_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_kind_check CHECK
 (kind IN ('reservation_created','loan_issued','loan_returned','due_soon','overdue','renewed'));
COMMIT;
