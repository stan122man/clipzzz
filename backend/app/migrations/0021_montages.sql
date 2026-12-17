-- A montage joins several finished clips (possibly from different episodes)
-- into one vertical video. Each clip keeps its own timeline, template, camera
-- scenes and captions; the montage only records the playback order and the
-- durable render.
CREATE TABLE montages (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES page_profiles(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    candidate_ids_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','rendering','completed','failed','cancelled')),
    job_id TEXT REFERENCES processing_jobs(id) ON DELETE SET NULL,
    output_path TEXT NOT NULL,
    duration_ms INTEGER,
    settings_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created_by TEXT NOT NULL DEFAULT 'agent',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);
CREATE INDEX idx_montages_profile ON montages(profile_id, created_at DESC);
