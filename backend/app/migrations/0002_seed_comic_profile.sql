INSERT OR IGNORE INTO page_profiles(id, slug, name, config_json)
VALUES (
    'profile-comedy',
    'comedy',
    'Comedy — Jamie Winter / Open Mic',
    '{"schema_version":1,"known_names":["Jamie Winter","Alex Rivers","Casey Taylor","Open Mic"],"vocabulary":["roast","regular","bucket pull","panel"],"preferred_duration":{"min_seconds":20,"target_seconds":55,"max_seconds":120},"ranking":{"instructions":"Prioritise self-contained jokes, roasts, conflict, surprising statements and complete setups/payoffs involving Jamie Winter or Open Mic.","weights":{"hook":0.25,"clarity":0.2,"payoff":0.25,"context":0.1,"relevance":0.2}},"caption_theme":{"id":"comic-clean","font":"Arial","font_size":74,"primary_color":"#FFFFFF","highlight_color":"#FFE14A","outline_color":"#111111","outline_width":6,"vertical_position":0.76,"max_words_per_card":6},"default_layout":{"mode":"center_crop","x":0.5,"y":0.5,"zoom":1.0},"timing":{"setup_padding_ms":800,"ending_padding_ms":1400,"preserve_reaction":true},"export":{"folder_template":"{profile}/{source}","filename_template":"{candidate}.mp4","quality_crf":19},"known_faces":[],"known_voices":[],"performance_history":[]}'
);

INSERT OR IGNORE INTO spelling_dictionary(profile_id, incorrect, replacement) VALUES
('profile-comedy', 'jamie winter', 'Jamie Winter'),
('profile-comedy', 'alex rivers', 'Alex Rivers'),
('profile-comedy', 'casey taylor', 'Casey Taylor'),
('profile-comedy', 'open mic', 'Open Mic');
