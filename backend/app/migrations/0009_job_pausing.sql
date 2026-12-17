ALTER TABLE processing_jobs
ADD COLUMN pause_requested INTEGER NOT NULL DEFAULT 0 CHECK(pause_requested IN (0,1));

CREATE INDEX idx_jobs_pause_requested ON processing_jobs(pause_requested, status, created_at);
