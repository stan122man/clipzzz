-- Full snapshots keep source transcript replacements reversible independently of clips.
CREATE TABLE transcript_history (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    snapshot_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_transcript_history_source ON transcript_history(source_id, created_at DESC);
