BEGIN;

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
