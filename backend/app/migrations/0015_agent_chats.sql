CREATE TABLE agent_chat_sessions (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES page_profiles(id),
    title TEXT NOT NULL DEFAULT 'New conversation',
    model TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (STRFTIME('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (STRFTIME('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE agent_chat_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES agent_chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (STRFTIME('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX idx_agent_chat_messages_session ON agent_chat_messages(session_id, created_at);
CREATE INDEX idx_agent_chat_sessions_profile ON agent_chat_sessions(profile_id, updated_at);
