-- Per-episode moment index: every strong moment the AI found in one full read,
-- ranked, so "another clip" takes the best unused one instead of re-scanning.
CREATE TABLE moments (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'other',
    score REAL NOT NULL,
    hook TEXT NOT NULL DEFAULT '',
    why TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    -- 'available' or 'rejected'. "Used" is worked out live from overlapping clips.
    status TEXT NOT NULL DEFAULT 'available',
    status_reason TEXT NOT NULL DEFAULT '',
    run_id TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_moments_source ON moments(source_id, profile_id, status);
CREATE INDEX idx_moments_profile ON moments(profile_id, status, score);

CREATE TABLE moment_index_runs (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL,
    model TEXT,
    moment_count INTEGER NOT NULL DEFAULT 0,
    -- The transcript version that was read; a newer transcript makes the index stale.
    transcript_updated_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_moment_runs_source ON moment_index_runs(source_id, profile_id, created_at);
