CREATE TABLE app_notifications (
    id TEXT PRIMARY KEY,
    event_key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK(kind IN ('job','export','batch','monitor','system')),
    severity TEXT NOT NULL CHECK(severity IN ('info','success','error')),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    entity_id TEXT,
    profile_id TEXT REFERENCES page_profiles(id) ON DELETE SET NULL,
    action_view TEXT CHECK(action_view IN ('activity','discovery','review') OR action_view IS NULL),
    read_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_notifications_unread ON app_notifications(read_at, created_at DESC);
