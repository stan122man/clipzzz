CREATE TABLE page_profiles (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    config_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE sources (
    id TEXT PRIMARY KEY,
    original_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    extension TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    sha256 TEXT NOT NULL UNIQUE,
    duration_ms INTEGER NOT NULL CHECK(duration_ms >= 0),
    width INTEGER NOT NULL CHECK(width >= 0),
    height INTEGER NOT NULL CHECK(height >= 0),
    fps_num INTEGER NOT NULL DEFAULT 0,
    fps_den INTEGER NOT NULL DEFAULT 1,
    video_codec TEXT,
    audio_codec TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    proxy_path TEXT,
    audio_path TEXT,
    waveform_path TEXT,
    status TEXT NOT NULL DEFAULT 'imported' CHECK(status IN ('imported','processing','ready','failed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_sources_created ON sources(created_at DESC);

CREATE TABLE processing_jobs (
    id TEXT PRIMARY KEY,
    source_id TEXT REFERENCES sources(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','cancelled')),
    stage TEXT NOT NULL DEFAULT 'queued',
    progress REAL NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 1),
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_jobs_status ON processing_jobs(status, created_at);
CREATE INDEX idx_jobs_source ON processing_jobs(source_id, created_at DESC);

CREATE TABLE transcripts (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL UNIQUE REFERENCES sources(id) ON DELETE CASCADE,
    engine TEXT NOT NULL,
    model TEXT,
    language TEXT,
    text TEXT NOT NULL DEFAULT '',
    confidence REAL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE speakers (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    display_name TEXT,
    confidence REAL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(source_id, label)
);

CREATE TABLE transcript_segments (
    id TEXT PRIMARY KEY,
    transcript_id TEXT NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
    end_ms INTEGER NOT NULL CHECK(end_ms > start_ms),
    text TEXT NOT NULL,
    speaker_id TEXT REFERENCES speakers(id) ON DELETE SET NULL,
    confidence REAL,
    UNIQUE(transcript_id, ordinal)
);
CREATE INDEX idx_segments_time ON transcript_segments(transcript_id, start_ms);

CREATE TABLE transcript_words (
    id TEXT PRIMARY KEY,
    transcript_id TEXT NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    segment_id TEXT REFERENCES transcript_segments(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
    end_ms INTEGER NOT NULL CHECK(end_ms >= start_ms),
    text TEXT NOT NULL,
    normalized_text TEXT NOT NULL,
    speaker_id TEXT REFERENCES speakers(id) ON DELETE SET NULL,
    confidence REAL,
    UNIQUE(transcript_id, ordinal)
);
CREATE INDEX idx_words_time ON transcript_words(transcript_id, start_ms);

CREATE TABLE spelling_dictionary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT REFERENCES page_profiles(id) ON DELETE CASCADE,
    incorrect TEXT NOT NULL,
    replacement TEXT NOT NULL,
    use_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE(profile_id, incorrect)
);

CREATE TABLE clip_candidates (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES page_profiles(id),
    start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
    end_ms INTEGER NOT NULL CHECK(end_ms > start_ms),
    original_start_ms INTEGER NOT NULL,
    original_end_ms INTEGER NOT NULL,
    title TEXT NOT NULL,
    transcript_excerpt TEXT NOT NULL,
    overall_score REAL NOT NULL CHECK(overall_score >= 0 AND overall_score <= 100),
    hook_score REAL NOT NULL CHECK(hook_score >= 0 AND hook_score <= 100),
    clarity_score REAL NOT NULL CHECK(clarity_score >= 0 AND clarity_score <= 100),
    payoff_score REAL NOT NULL CHECK(payoff_score >= 0 AND payoff_score <= 100),
    context_score REAL NOT NULL CHECK(context_score >= 0 AND context_score <= 100),
    relevance_score REAL NOT NULL CHECK(relevance_score >= 0 AND relevance_score <= 100),
    rationale TEXT NOT NULL,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','reviewing','approved','rejected','exported')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_candidates_queue ON clip_candidates(status, overall_score DESC, created_at);
CREATE INDEX idx_candidates_source ON clip_candidates(source_id, start_ms);

CREATE TABLE edit_timelines (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL UNIQUE REFERENCES clip_candidates(id) ON DELETE CASCADE,
    schema_version INTEGER NOT NULL DEFAULT 1,
    current_revision INTEGER NOT NULL DEFAULT 1,
    data_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE timeline_revisions (
    id TEXT PRIMARY KEY,
    timeline_id TEXT NOT NULL REFERENCES edit_timelines(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    author TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(timeline_id, revision)
);

CREATE TABLE crop_keyframes (
    id TEXT PRIMARY KEY,
    timeline_id TEXT NOT NULL REFERENCES edit_timelines(id) ON DELETE CASCADE,
    time_ms INTEGER NOT NULL CHECK(time_ms >= 0),
    x REAL NOT NULL CHECK(x >= 0 AND x <= 1),
    y REAL NOT NULL CHECK(y >= 0 AND y <= 1),
    zoom REAL NOT NULL CHECK(zoom >= 1 AND zoom <= 5),
    easing TEXT NOT NULL DEFAULT 'smooth',
    source TEXT NOT NULL DEFAULT 'manual',
    UNIQUE(timeline_id, time_ms)
);

CREATE TABLE caption_corrections (
    id TEXT PRIMARY KEY,
    timeline_id TEXT NOT NULL REFERENCES edit_timelines(id) ON DELETE CASCADE,
    word_id TEXT REFERENCES transcript_words(id) ON DELETE SET NULL,
    original_text TEXT NOT NULL,
    corrected_text TEXT NOT NULL,
    line_break_after INTEGER NOT NULL DEFAULT 0 CHECK(line_break_after IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE review_decisions (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES clip_candidates(id) ON DELETE CASCADE,
    actor_type TEXT NOT NULL CHECK(actor_type IN ('human_ui','agent')),
    decision TEXT NOT NULL CHECK(decision IN ('reviewing','approved','rejected')),
    reason TEXT,
    time_spent_ms INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE exports (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES clip_candidates(id) ON DELETE CASCADE,
    job_id TEXT REFERENCES processing_jobs(id) ON DELETE SET NULL,
    timeline_revision INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','rendering','completed','failed','cancelled')),
    is_draft INTEGER NOT NULL DEFAULT 0 CHECK(is_draft IN (0,1)),
    output_path TEXT NOT NULL,
    settings_json TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);
CREATE INDEX idx_exports_status ON exports(status, created_at DESC);

CREATE TABLE future_analytics (
    id TEXT PRIMARY KEY,
    candidate_id TEXT REFERENCES clip_candidates(id) ON DELETE SET NULL,
    export_id TEXT REFERENCES exports(id) ON DELETE SET NULL,
    platform TEXT,
    metric_name TEXT NOT NULL,
    metric_value REAL NOT NULL,
    observed_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
