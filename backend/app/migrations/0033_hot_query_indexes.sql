-- Hot-path indexes for polling, studio review badges, export provenance,
-- caption corrections, and notification feed sorting.
CREATE INDEX IF NOT EXISTS idx_portrait_jobs_active
    ON portrait_jobs(candidate_id, kind)
    WHERE status IN ('queued', 'running');

CREATE INDEX IF NOT EXISTS idx_portrait_jobs_candidate
    ON portrait_jobs(candidate_id);

CREATE INDEX IF NOT EXISTS idx_review_decisions_candidate
    ON review_decisions(candidate_id, decision);

CREATE INDEX IF NOT EXISTS idx_exports_candidate_rev
    ON exports(candidate_id, timeline_revision);

CREATE INDEX IF NOT EXISTS idx_exports_job
    ON exports(job_id)
    WHERE job_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_caption_corrections_timeline
    ON caption_corrections(timeline_id);

CREATE INDEX IF NOT EXISTS idx_notifications_created
    ON app_notifications(created_at DESC, id DESC);
