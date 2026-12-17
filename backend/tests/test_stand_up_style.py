from __future__ import annotations

import json

from backend.app.db import Database
from backend.app.services.stand_up_style import PROFILE_ID, TEMPLATE_ID, ensure_stand_up_show
from backend.app.services.show_seed import ensure_episode_folder_shows
from backend.app.services.templates import TemplateService, validate_profile_config, validate_template_config


def test_standup_seeds_a_durable_independent_profile_and_template(tmp_path):
    db = Database(tmp_path / 'standup.db'); db.migrate()
    before = db.query_all('SELECT * FROM page_profiles ORDER BY id')
    ensure_stand_up_show(db); ensure_stand_up_show(db)
    profile = db.query_one('SELECT * FROM page_profiles WHERE id=?', (PROFILE_ID,))
    assert profile['name'] == 'Stand-up Comedy'
    assert profile['default_template_id'] == TEMPLATE_ID
    config = validate_profile_config(json.loads(profile['config_json']))
    assert config['tracking'] == {'focus': 'auto', 'movement_speed': 'responsive', 'single_subject': True}
    assert config['known_names'] == []
    assert 'SAME comedian' in config['style_rubric']
    template = TemplateService(db).get(TEMPLATE_ID)
    assert validate_template_config(template['config'])['layout']['mode'] == 'center'
    assert template['config']['output']['format'] == 'portrait_9_16'
    assert template['config']['captions']['highlight_color'] == '#FFE14A'
    assert db.query_one('SELECT COUNT(*) AS n FROM clip_template_revisions WHERE template_id=?', (TEMPLATE_ID,))['n'] == 1
    assert db.query_all('SELECT * FROM page_profiles WHERE id!=? ORDER BY id', (PROFILE_ID,)) == before
    # Later human styling/default choices are never reset on app restart.
    changed = dict(config, style_rubric='My saved human style')
    db.execute('UPDATE page_profiles SET config_json=? WHERE id=?', (json.dumps(changed), PROFILE_ID))
    ensure_stand_up_show(db)
    assert json.loads(db.query_one('SELECT config_json FROM page_profiles WHERE id=?', (PROFILE_ID,))['config_json']) == changed


def test_standup_folder_links_to_seed_without_duplicate_category(tmp_path):
    db = Database(tmp_path / 'folders.db'); db.migrate()
    folder = tmp_path / 'episodes' / 'Stand-up Comedy'; folder.mkdir(parents=True)
    ensure_stand_up_show(db)
    ensure_episode_folder_shows(db, folder.parent)
    assert ensure_episode_folder_shows(db, folder.parent) == []
    profiles = db.query_all("SELECT * FROM page_profiles WHERE lower(name) LIKE '%stand%'")
    assert len(profiles) == 1 and profiles[0]['id'] == PROFILE_ID
    assert json.loads(profiles[0]['config_json'])['episode_library_folder'] == str(folder.resolve())
    assert db.query_all('SELECT * FROM processing_jobs') == []


def test_standup_preset_keeps_single_performer_style_when_copied(tmp_path):
    db = Database(tmp_path / 'preset.db'); db.migrate()
    service = TemplateService(db)
    assert any(p['id'] == 'stand-up-comedy' for p in service.list_profile_presets())
    profile = service.create_profile_from_preset('My stage clips', 'stand-up-comedy')
    assert profile['id'] != PROFILE_ID
    assert json.loads(profile['config_json'])['tracking']['single_subject'] is True
    assert service.get(profile['default_template_id'])['config']['layout']['mode'] == 'center'


def test_tracking_mcp_omits_unspecified_defaults_for_live_server_compatibility(monkeypatch):
    from backend.app import mcp_server
    calls = []
    monkeypatch.setattr(mcp_server, '_candidate_details', lambda candidate_id: {'timeline': {'layout': 'center'}})
    def request(*args, **kwargs):
        calls.append(args); return {'usable': False}
    monkeypatch.setattr(mcp_server, '_request', request)
    mcp_server.suggest_camera_tracking('clip-test')
    assert calls[-1][2] == {'timeline': {'layout': 'center'}}
    mcp_server.suggest_camera_tracking('clip-test', focus='face', movement_speed='locked')
    assert calls[-1][2]['focus'] == 'face' and calls[-1][2]['movement_speed'] == 'locked'
