CREATE TEMP TABLE templates_needing_export_contract (
    id TEXT PRIMARY KEY
);

INSERT INTO templates_needing_export_contract(id)
SELECT id
FROM clip_templates
WHERE json_type(config_json, '$.export.folder_template') IS NULL
   OR json_type(config_json, '$.export.filename_template') IS NULL;

UPDATE clip_templates
SET config_json = json_set(
        config_json,
        '$.export.folder_template', COALESCE(json_extract(config_json, '$.export.folder_template'), '{profile}/{source}'),
        '$.export.filename_template', COALESCE(json_extract(config_json, '$.export.filename_template'), '{candidate}.mp4')
    ),
    updated_at = CURRENT_TIMESTAMP
WHERE id IN (SELECT id FROM templates_needing_export_contract);

INSERT INTO clip_template_revisions(id,template_id,revision,name,config_json,actor,reason,created_at)
SELECT
    'template-revision-' || lower(hex(randomblob(16))),
    template.id,
    COALESCE((SELECT MAX(history.revision) FROM clip_template_revisions history WHERE history.template_id=template.id), 0) + 1,
    template.name,
    template.config_json,
    'system',
    'Completed reusable export folder and filename defaults',
    CURRENT_TIMESTAMP
FROM clip_templates template
JOIN templates_needing_export_contract pending ON pending.id=template.id;

DROP TABLE templates_needing_export_contract;
