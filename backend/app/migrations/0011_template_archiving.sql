ALTER TABLE clip_templates ADD COLUMN archived_at TEXT;
CREATE INDEX idx_clip_templates_active_profile
ON clip_templates(profile_id, archived_at, created_at);
