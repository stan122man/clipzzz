ALTER TABLE clip_candidates ADD COLUMN template_id TEXT;
ALTER TABLE clip_candidates ADD COLUMN template_snapshot_json TEXT;

UPDATE clip_candidates
SET template_id = (
    SELECT p.default_template_id
    FROM page_profiles p
    WHERE p.id = clip_candidates.profile_id
)
WHERE template_id IS NULL;

UPDATE clip_candidates
SET template_snapshot_json = (
    SELECT json_object(
        'id', t.id,
        'name', t.name,
        'config', json(t.config_json)
    )
    FROM clip_templates t
    WHERE t.id = clip_candidates.template_id
)
WHERE template_id IS NOT NULL AND template_snapshot_json IS NULL;

CREATE INDEX idx_candidates_template ON clip_candidates(template_id, created_at);
