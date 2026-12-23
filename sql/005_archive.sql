ALTER TABLE books ADD COLUMN IF NOT EXISTS archived_at timestamptz;
-- A repeated bulk request records success without a state transition.
UPDATE books b SET archived_at = a.stamp
FROM (
    SELECT entity_id, max(created_at) AS stamp FROM action_logs
    WHERE entity_type='book' AND result='success'
      AND action IN ('archive_book','bulk_archive_book')
      AND new_values->>'is_active'='false'
    GROUP BY entity_id
) a WHERE b.id=a.entity_id AND NOT b.is_active AND b.archived_at IS NULL;
