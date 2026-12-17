CREATE TABLE portrait_reviews (
    candidate_id TEXT NOT NULL REFERENCES clip_candidates(id) ON DELETE CASCADE,
    scene_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('checked','attention')),
    note TEXT NOT NULL,
    actor TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(candidate_id, scene_id)
);
CREATE TABLE portrait_jobs (
    id TEXT PRIMARY KEY,
    candidate_id TEXT REFERENCES clip_candidates(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    stage TEXT NOT NULL DEFAULT 'Waiting',
    payload_json TEXT NOT NULL,
    result_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE portrait_seen (
    job_id TEXT NOT NULL REFERENCES portrait_jobs(id) ON DELETE CASCADE,
    scene_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    PRIMARY KEY(job_id, scene_id)
);
CREATE TABLE portrait_preferences (
    profile_id TEXT PRIMARY KEY REFERENCES page_profiles(id) ON DELETE CASCADE,
    instructions TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
