BEGIN;

-- Пользователи
CREATE TABLE users (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name VARCHAR(150) NOT NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL
        CHECK (role IN ('reader', 'librarian', 'admin')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Жанры
CREATE TABLE genres (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE
);

-- Книги
CREATE TABLE books (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    author VARCHAR(255) NOT NULL,
    genre_id INTEGER NOT NULL REFERENCES genres(id),
    publication_year SMALLINT CHECK (publication_year > 0),
    description TEXT,
    cover_path VARCHAR(500),
    pdf_path VARCHAR(500),
    archived_at TIMESTAMPTZ,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

-- Физические экземпляры книг
CREATE TABLE book_copies (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    book_id INTEGER NOT NULL REFERENCES books(id),
    inventory_number VARCHAR(50) NOT NULL UNIQUE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

-- Резервирования
CREATE TABLE reservations (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    copy_id INTEGER NOT NULL REFERENCES book_copies(id),
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(20) NOT NULL
        CHECK (status IN (
            'active', 'completed', 'cancelled', 'expired'
        )),
    CHECK (expires_at > created_at)
);

-- Выдачи книг
CREATE TABLE loans (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    copy_id INTEGER NOT NULL REFERENCES book_copies(id),
    issued_by INTEGER NOT NULL REFERENCES users(id),
    issued_at TIMESTAMPTZ NOT NULL,
    due_date DATE NOT NULL,
    returned_at TIMESTAMPTZ,
    CHECK (due_date >= issued_at::DATE),
    CHECK (returned_at >= issued_at)
);

-- Запрет двух активных резервов одного экземпляра
CREATE UNIQUE INDEX uq_active_reservation
ON reservations(copy_id)
WHERE status = 'active';

-- Запрет двух незавершённых выдач одного экземпляра
CREATE UNIQUE INDEX uq_active_loan
ON loans(copy_id)
WHERE returned_at IS NULL;

CREATE TABLE IF NOT EXISTS action_logs (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    user_id INTEGER REFERENCES users(id),

    action VARCHAR(50) NOT NULL,

    entity_type VARCHAR(50) NOT NULL,

    entity_id INTEGER,

    result VARCHAR(20) NOT NULL
        CHECK (result IN ('success', 'failure')),

    old_values JSONB,

    new_values JSONB,

    details TEXT
);

CREATE INDEX IF NOT EXISTS idx_action_logs_created_at
ON action_logs(created_at);

CREATE INDEX IF NOT EXISTS idx_action_logs_user_id
ON action_logs(user_id);


CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind VARCHAR(32) NOT NULL
        CHECK (kind IN ('reservation_created', 'loan_issued', 'loan_returned')),
    entity_id INTEGER NOT NULL CHECK (entity_id > 0),
    book_title VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    read_at TIMESTAMPTZ CHECK (read_at >= created_at),
    CONSTRAINT uq_notification_event UNIQUE (kind, entity_id)
);

CREATE INDEX IF NOT EXISTS idx_notifications_user_feed
ON notifications(user_id, id DESC);

CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
ON notifications(user_id)
WHERE read_at IS NULL;

COMMIT;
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
