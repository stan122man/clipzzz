ALTER TABLE agent_chat_sessions
    ADD COLUMN template_id TEXT REFERENCES clip_templates(id);

UPDATE agent_chat_sessions
SET template_id = (
    SELECT default_template_id
    FROM page_profiles
    WHERE page_profiles.id = agent_chat_sessions.profile_id
)
WHERE template_id IS NULL;

CREATE INDEX idx_agent_chat_sessions_provider_profile_template
    ON agent_chat_sessions(provider, profile_id, template_id, updated_at);

-- Enable local speaker diarisation when necessary for dialogue edits.
-- It starts only when a dialogue edit needs speaker evidence, never at startup.
INSERT OR IGNORE INTO app_preferences(key, value)
VALUES ('codex_speaker_awareness_enabled', '1');
