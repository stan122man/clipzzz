CREATE TABLE image_maker_turns (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES clip_candidates(id) ON DELETE CASCADE,
    message TEXT NOT NULL,
    context_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    progress TEXT NOT NULL DEFAULT 'Waiting',
    response TEXT NOT NULL DEFAULT '',
    images_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_image_maker_candidate ON image_maker_turns(candidate_id,created_at);
CREATE UNIQUE INDEX idx_image_maker_active ON image_maker_turns(candidate_id)
    WHERE status IN ('queued','running');
