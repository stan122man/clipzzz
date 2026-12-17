CREATE TABLE batch_jobs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    profile_id TEXT NOT NULL REFERENCES page_profiles(id),
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','completed','failed','cancelled')),
    progress REAL NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 1),
    created_by TEXT NOT NULL DEFAULT 'human_ui' CHECK(created_by IN ('human_ui','agent')),
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);
CREATE INDEX idx_batch_jobs_status ON batch_jobs(status, created_at DESC);

CREATE TABLE batch_job_items (
    batch_id TEXT NOT NULL REFERENCES batch_jobs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    processing_job_id TEXT NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    PRIMARY KEY(batch_id, source_id),
    UNIQUE(batch_id, ordinal)
);
CREATE INDEX idx_batch_items_job ON batch_job_items(processing_job_id);

CREATE TABLE agent_plans (
    id TEXT PRIMARY KEY,
    request_text TEXT NOT NULL,
    action TEXT NOT NULL,
    profile_id TEXT REFERENCES page_profiles(id),
    status TEXT NOT NULL DEFAULT 'preview' CHECK(status IN ('preview','confirmed','executed','cancelled','failed')),
    payload_json TEXT NOT NULL DEFAULT '{}',
    preview_json TEXT NOT NULL DEFAULT '{}',
    batch_id TEXT REFERENCES batch_jobs(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    confirmed_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_agent_plans_status ON agent_plans(status, created_at DESC);
