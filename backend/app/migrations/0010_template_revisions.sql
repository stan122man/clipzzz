CREATE TABLE clip_template_revisions (
    id TEXT PRIMARY KEY,
    template_id TEXT NOT NULL REFERENCES clip_templates(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision > 0),
    name TEXT NOT NULL,
    config_json TEXT NOT NULL,
    actor TEXT NOT NULL CHECK(actor IN ('human_ui','agent','system')),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(template_id, revision)
);

CREATE INDEX idx_template_revisions_template
ON clip_template_revisions(template_id, revision DESC);

INSERT INTO clip_template_revisions(id,template_id,revision,name,config_json,actor,reason,created_at)
SELECT
    'template-revision-' || id || '-1',
    id,
    1,
    name,
    config_json,
    'system',
    'Current template captured when version history was enabled',
    updated_at
FROM clip_templates;
