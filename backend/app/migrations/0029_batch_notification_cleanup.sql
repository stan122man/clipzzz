-- A finished batch was re-stamped with a new completed_at on every status
-- poll, and each new stamp recorded another "Batch complete" notification
-- (thousands per day). The code no longer re-stamps; this repairs the rows.

-- 1. Give finished batches their real finish time: when their last job ended.
UPDATE batch_jobs
SET completed_at = COALESCE(
    (SELECT MAX(COALESCE(j.completed_at, j.updated_at))
     FROM batch_job_items i JOIN processing_jobs j ON j.id = i.processing_job_id
     WHERE i.batch_id = batch_jobs.id),
    completed_at)
WHERE status IN ('completed', 'failed', 'cancelled') AND completed_at IS NOT NULL;

-- 2. Keep only the first notification per batch and outcome. (With a bare
--    column next to MIN(), SQLite returns the id of that earliest row.)
DELETE FROM app_notifications
WHERE kind = 'batch' AND entity_id IS NOT NULL
  AND id NOT IN (
    SELECT id FROM (
        SELECT id, MIN(created_at) FROM app_notifications
        WHERE kind = 'batch' AND entity_id IS NOT NULL
        GROUP BY entity_id, title));

-- 3. Point the kept notification at the repaired finish time so the next
--    sync recognises it instead of recording one more.
UPDATE app_notifications
SET event_key = (
    SELECT substr('batch:' || b.id || ':' || b.status || ':' || b.completed_at, 1, 500)
    FROM batch_jobs b WHERE b.id = app_notifications.entity_id)
WHERE kind = 'batch'
  AND entity_id IN (
    SELECT id FROM batch_jobs WHERE status IN ('completed', 'failed') AND completed_at IS NOT NULL)
  AND title = (
    SELECT CASE b.status WHEN 'failed' THEN 'Batch needs attention' ELSE 'Batch complete' END
    FROM batch_jobs b WHERE b.id = app_notifications.entity_id);
