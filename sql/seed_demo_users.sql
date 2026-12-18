-- ТОЛЬКО ДЛЯ ЛОКАЛЬНОЙ УЧЕБНОЙ БД.
-- Внимание: известный пароль demo-password (включая администратора).
-- Не запускать на публичном или рабочем сервере.
-- Выполнить один раз в БД electronic_library после sql/schema.sql.
-- Повторный запуск не меняет существующие учётные записи.

BEGIN;

INSERT INTO users (full_name, email, password_hash, role, is_active)
VALUES
    (
        'Демо-читатель 1',
        'reader1@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$QptszUGKQ7sRbR3yNiB0gg$9Rq9ogZnrM1n75/kbaK9t8trITNcYGKR6wA10rWVJPo',
        'reader',
        TRUE
    ),
    (
        'Демо-читатель 2',
        'reader2@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$pnP929BRlfx9hE5NEpRwoA$Gzp3FMwzy8TeVqLr16oIg4Mdw9L8Td8saMuqWoJQqDA',
        'reader',
        TRUE
    ),
    (
        'Демо-читатель 3',
        'reader3@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$khiGfvRLYd/Cx6zsxzB14w$ecMtQCmeWo9B/S4O8F/ksuoX/lrA0NsIOJClZFYypfA',
        'reader',
        FALSE
    ),
    (
        'Демо-библиотекарь',
        'librarian@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$e74gs92vpWxAQ+Uo3tI9Ew$L61GSbo7C20occFwOUZ8ieK3HSd4JiVMU9Zw7wzC9XM',
        'librarian',
        TRUE
    ),
    (
        'Демо-администратор',
        'admin@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$HOGUcIs3UzlZ2DwwetOZ4g$0FHtt4KTppVZvbtdW/oaz3eIlf+DLwcggdUb03zqTDE',
        'admin',
        TRUE
    )
ON CONFLICT (email) DO NOTHING;

COMMIT;

-- Проверить созданные записи (без password_hash):
SELECT email, role, is_active
FROM users
WHERE email IN (
    'reader1@example.com',
    'reader2@example.com',
    'reader3@example.com',
    'librarian@example.com',
    'admin@example.com'
)
ORDER BY email;
