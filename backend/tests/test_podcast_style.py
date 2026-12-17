from __future__ import annotations

import json

from backend.app.db import Database
from backend.app.services.podcast_style import PROFILE_ID, TEMPLATE_ID, ensure_podcast_show
from backend.app.services.show_seed import ensure_episode_folder_shows
from backend.app.services.templates import TemplateService, validate_profile_config, validate_template_config
from backend.app.services.timelines import TimelineService


def test_podcast_seeds_a_durable_independent_profile_and_template(tmp_path):
    db = Database(tmp_path / 'podcast.db'); db.migrate()
    before = db.query_all('SELECT * FROM page_profiles ORDER BY id')
    ensure_podcast_show(db); ensure_podcast_show(db)
    profile = db.query_one('SELECT * FROM page_profiles WHERE id=?', (PROFILE_ID,))
    assert profile['name'] == 'Podcast Clips'
    assert profile['default_template_id'] == TEMPLATE_ID
    config = validate_profile_config(json.loads(profile['config_json']))
    assert config['tracking'] == {'focus': 'face', 'movement_speed': 'smooth', 'single_subject': False}
    assert config['known_names'] == []
    assert 'two participants' in config['style_rubric']
    template = TemplateService(db).get(TEMPLATE_ID)
    assert validate_template_config(template['config'])['layout']['mode'] == 'split_50_50'
    assert template['config']['output']['format'] == 'portrait_9_16'
    assert template['config']['captions']['highlight_color'] == '#59E1FF'
    from backend.tests.test_export_command import timeline
    from backend.app.domain import validate_timeline
    projected = TimelineService(db)._timeline_with_template(validate_timeline(timeline(), source_duration=60), template)
    assert projected['layout'] == 'split_50_50'
    assert projected['output']['width'] == 1080 and projected['output']['height'] == 1920
    assert projected['captions']['style']['maxWordsPerCard'] == 3
    assert db.query_one('SELECT COUNT(*) AS n FROM clip_template_revisions WHERE template_id=?', (TEMPLATE_ID,))['n'] == 1
    assert db.query_all('SELECT * FROM page_profiles WHERE id!=? ORDER BY id', (PROFILE_ID,)) == before
    # Later human styling/default choices are never reset on app restart.
    changed = dict(config, style_rubric='My saved human style')
    db.execute('UPDATE page_profiles SET config_json=? WHERE id=?', (json.dumps(changed), PROFILE_ID))
    ensure_podcast_show(db)
    assert json.loads(db.query_one('SELECT config_json FROM page_profiles WHERE id=?', (PROFILE_ID,))['config_json']) == changed


def test_podcast_folder_links_to_seed_without_duplicate_category(tmp_path):
    db = Database(tmp_path / 'folders.db'); db.migrate()
    folder = tmp_path / 'episodes' / 'Podcast Clips'; folder.mkdir(parents=True)
    ensure_podcast_show(db)
    ensure_episode_folder_shows(db, folder.parent)
    assert ensure_episode_folder_shows(db, folder.parent) == []
    profiles = db.query_all("SELECT * FROM page_profiles WHERE lower(name) LIKE '%podcast%'")
    assert len(profiles) == 1 and profiles[0]['id'] == PROFILE_ID
    assert json.loads(profiles[0]['config_json'])['episode_library_folder'] == str(folder.resolve())
    assert db.query_all('SELECT * FROM processing_jobs') == []


def test_podcast_preset_keeps_split_tracking_style_when_copied(tmp_path):
    db = Database(tmp_path / 'preset.db'); db.migrate()
    service = TemplateService(db)
    assert any(p['id'] == 'podcast-clips' for p in service.list_profile_presets())
    profile = service.create_profile_from_preset('My stage clips', 'podcast-clips')
    assert profile['id'] != PROFILE_ID
    assert json.loads(profile['config_json'])['tracking']['single_subject'] is False
    assert service.get(profile['default_template_id'])['config']['layout']['mode'] == 'split_50_50'


def test_podcast_tracker_reads_saved_face_and_smooth_defaults():
    from unittest.mock import Mock
    from backend.app.services.crop_suggestions import CropSuggestionService
    from backend.app.services.podcast_style import PROFILE_CONFIG
    service = object.__new__(CropSuggestionService)
    service.database = Mock()
    service.database.query_one.return_value = {'config_json': json.dumps(PROFILE_CONFIG)}
    assert service._profile_tracking_settings('clip-test', None, None) == ('face', 'smooth', False)
    assert service._profile_tracking_settings('clip-test', 'body', 'locked') == ('body', 'locked', False)
