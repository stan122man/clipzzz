ALTER TABLE page_profiles ADD COLUMN default_template_id TEXT;

CREATE TABLE clip_templates (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES page_profiles(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    config_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(profile_id, slug)
);
CREATE INDEX idx_clip_templates_profile ON clip_templates(profile_id, created_at);

INSERT OR IGNORE INTO page_profiles(id, slug, name, config_json)
VALUES (
    'profile-stories',
    'stories',
    'Stories',
    '{"schema_version":1,"known_names":["Rowan","Morgan Sage","Merlin","Arden","Marley","Drew","Robin","Quinn","the valley"],"vocabulary":["the harbour","Northport","the ancient key","village","island","forest","city","valley"],"preferred_duration":{"min_seconds":25,"target_seconds":60,"max_seconds":150},"ranking":{"instructions":"Prioritise complete lore explanations, memorable dialogue, character moments, comparisons and self-contained stories about the valley.","weights":{"hook":0.2,"clarity":0.25,"payoff":0.15,"context":0.2,"relevance":0.2}},"caption_theme":{"id":"stories-gold","font":"Georgia","font_size":70,"primary_color":"#FFF7DD","highlight_color":"#D7B45A","outline_color":"#17120A","outline_width":6,"vertical_position":0.76,"max_words_per_card":6},"default_layout":{"mode":"center_crop","x":0.5,"y":0.46,"zoom":1.0},"timing":{"setup_padding_ms":1200,"ending_padding_ms":1600,"preserve_reaction":true},"export":{"folder_template":"{profile}/{source}","filename_template":"{candidate}.mp4","quality_crf":19},"known_faces":[],"known_voices":[],"performance_history":[]}'
);

INSERT OR IGNORE INTO clip_templates(id, profile_id, slug, name, config_json)
VALUES (
    'template-comic-clean-pop',
    'profile-comedy',
    'comic-clean-pop',
    'Comedy — Clean Pop',
    '{"schema_version":1,"output":{"format":"portrait_9_16","width":1080,"height":1920,"fps":30},"captions":{"font_family":"Arial Black","font_size":74,"primary_color":"#FFFFFF","highlight_color":"#FFE14A","outline_color":"#111111","outline_width":6,"vertical_position":76,"uppercase":false,"max_words_per_card":6,"animation":"pop","animation_duration_ms":120,"animation_intensity":1.1},"layout":{"mode":"center","x":0.5,"y":0.5,"zoom":1.0},"export":{"quality_crf":19}}'
), (
    'template-stories-gold-fade',
    'profile-stories',
    'stories-gold-fade',
    'Stories — Gold Story',
    '{"schema_version":1,"output":{"format":"portrait_9_16","width":1080,"height":1920,"fps":30},"captions":{"font_family":"Georgia","font_size":70,"primary_color":"#FFF7DD","highlight_color":"#D7B45A","outline_color":"#17120A","outline_width":6,"vertical_position":76,"uppercase":false,"max_words_per_card":7,"animation":"fade","animation_duration_ms":160,"animation_intensity":1.06},"layout":{"mode":"center","x":0.5,"y":0.46,"zoom":1.0},"export":{"quality_crf":19}}'
);

UPDATE page_profiles SET default_template_id = 'template-comic-clean-pop'
WHERE id = 'profile-comedy' AND default_template_id IS NULL;
UPDATE page_profiles SET default_template_id = 'template-stories-gold-fade'
WHERE id = 'profile-stories' AND default_template_id IS NULL;
