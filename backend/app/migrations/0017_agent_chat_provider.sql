ALTER TABLE agent_chat_sessions ADD COLUMN provider TEXT NOT NULL DEFAULT 'claude'
    CHECK (provider IN ('claude', 'codex'));

CREATE INDEX idx_agent_chat_sessions_provider_profile
    ON agent_chat_sessions(provider, profile_id, updated_at);
