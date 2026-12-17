BEGIN;

DO $$
DECLARE
    reader_ids INTEGER[];
    staff_id INTEGER;
    reader_id INTEGER;
    item RECORD;
    counter INTEGER := 0;
    issued TIMESTAMPTZ;
    returned TIMESTAMPTZ;
    due DATE;

BEGIN

    SELECT ARRAY(
        SELECT id FROM users
        WHERE role = 'reader' AND is_active = TRUE
        ORDER BY id
        LIMIT 3
    ) INTO reader_ids;

    SELECT id INTO staff_id
    FROM users
    WHERE role IN ('librarian', 'admin')
        AND is_active = TRUE
    ORDER BY id
    LIMIT 1;

    IF cardinality(reader_ids) = 0 OR staff_id IS NULL THEN
        RAISE EXCEPTION 'Нет необходимых пользователей';
    END IF;

    FOR item IN
        SELECT bc.id
        FROM book_copies bc
        JOIN books b ON b.id = bc.book_id
        WHERE bc.inventory_number IN (
            'DEMO-KT10-001',
            'DEMO-KT10-002',
            'DEMO-KT10-003',
            'DEMO-KT10-004',
            'DEMO-KT10-006',
            'DEMO-KT10-007',
            'DEMO-KT10-008',
            'DEMO-KT10-011',
            'DEMO-KT10-012',
            'DEMO-KT10-016',
            'DEMO-KT10-021',
            'DEMO-KT10-026'
        )
        AND bc.is_active = TRUE
        AND b.is_active = TRUE
        AND NOT EXISTS (
            SELECT 1 FROM loans l
            WHERE l.copy_id = bc.id
        )
        AND NOT EXISTS (
            SELECT 1 FROM reservations r
            WHERE r.copy_id = bc.id
        )
        ORDER BY bc.inventory_number
    LOOP

        counter := counter + 1;

        reader_id := reader_ids[
            1 + (counter - 1) % cardinality(reader_ids)
        ];

        issued := TIMESTAMPTZ '2026-12-01 10:00+03'
            + (counter % 3) * INTERVAL '1 day';

        due := (issued AT TIME ZONE 'Europe/Moscow')::DATE + 14;

        IF counter % 3 = 0 THEN
            returned := issued + INTERVAL '16 days';
        ELSE
            returned := issued + INTERVAL '7 days';
        END IF;

        INSERT INTO reservations (
            user_id, copy_id, created_at, expires_at, status
        )
        VALUES (
            reader_id,
            item.id,
            issued - INTERVAL '2 hours',
            issued + INTERVAL '46 hours',
            'completed'
        );

        INSERT INTO loans (
            user_id, copy_id, issued_by,
            issued_at, due_date, returned_at
        )
        VALUES (
            reader_id,
            item.id,
            staff_id,
            issued,
            due,
            returned
        );

    END LOOP;

    RAISE NOTICE 'Добавлено выдач: %', counter;

END $$;

COMMIT;