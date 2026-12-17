BEGIN;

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

COMMIT;