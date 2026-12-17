import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.app.config import AppConfig
from backend.app.services import media as module
from backend.app.services.media import MediaService, CancelledError, stat_fingerprint


@pytest.fixture
def media(tmp_path, monkeypatch):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path/'db', cache_dir=tmp_path/'cache', output_dir=tmp_path/'out', frontend_dist=tmp_path/'dist')
    original=tmp_path/'source.mp4'; original.write_bytes(b'original remains intact')
    source={'id':'src-test', 'original_path':str(original),'sha256':'hash','proxy_path':None}
    svc=MediaService(Mock(),config)
    output=svc.source_cache_dir('src-test')/'proxy.mp4'; output.write_bytes(b'old preview')
    source['proxy_path']=str(output)
    monkeypatch.setattr(svc,'read_source',lambda _:source)
    monkeypatch.setattr(svc,'_source_and_fingerprint',lambda _:(source,stat_fingerprint(original,'hash')))
    monkeypatch.setattr(module,'probe_media',lambda *a:{})
    calls=[]
    def encode(hardware,software,cancelled):
        calls.append(hardware)
        Path(hardware[-1]).write_bytes(b'new seek friendly preview')
    monkeypatch.setattr(svc,'_ffmpeg',encode)
    return svc,source,output,calls


def test_explicit_upgrade_replaces_old_cache_once_and_versions_url(media):
    svc,source,output,calls=media
    before=svc.playback_info('src-test')
    assert before['proxy_ready'] and not before['optimized']
    svc.create_proxy('src-test')
    assert not calls  # ordinary processing does not silently rebuild existing episodes
    svc.create_proxy('src-test',upgrade=True)
    after=svc.playback_info('src-test')
    assert after['optimized'] and after['media_url'] != before['media_url']
    svc.create_proxy('src-test',upgrade=True)
    assert len(calls)==1
    assert Path(source['original_path']).read_bytes()==b'original remains intact'


def test_failed_or_cancelled_upgrade_keeps_existing_preview(media,monkeypatch):
    svc,_,output,_=media
    before=output.read_bytes()
    def fail(*args): raise RuntimeError('encoder unavailable')
    monkeypatch.setattr(svc,'_ffmpeg',fail)
    with pytest.raises(RuntimeError): svc.create_proxy('src-test',upgrade=True)
    assert output.read_bytes()==before
    assert not list(output.parent.glob('*.partial.mp4'))
    with pytest.raises(CancelledError): svc.create_proxy('src-test',cancelled=lambda:True,upgrade=True)
    assert output.read_bytes()==before


def test_replaced_cache_or_invalid_marker_never_reports_optimized(media):
    svc,_,output,_=media
    svc.create_proxy('src-test',upgrade=True)
    output.write_bytes(b'changed externally')
    assert not svc.playback_info('src-test')['optimized']
    output.with_suffix('.editing.json').write_text('not-json')
    assert not svc.playback_info('src-test')['optimized']
    output.unlink()
    assert not svc.playback_info('src-test')['proxy_ready']


@pytest.mark.parametrize('codec,playable', [('eac3', False), ('AC3', False), ('dts', False), ('truehd', False), ('aac', True), ('opus', True), (None, True), ('', True)])
def test_editor_audio_support_matches_the_desktop_window(codec, playable):
    assert module.editor_can_play_audio(codec) is playable


def test_dolby_original_without_proxy_reports_that_its_sound_cannot_play(media):
    svc,source,output,calls=media
    source['audio_codec']='eac3'
    with_proxy=svc.playback_info('src-test')
    assert with_proxy['proxy_ready'] and with_proxy['audio_playable'] is False and 'EAC3' not in with_proxy['message']
    output.unlink()
    info=svc.playback_info('src-test')
    assert not info['proxy_ready'] and info['audio_playable'] is False and info['audio_codec']=='eac3'
    assert 'EAC3' in info['message']
    source['audio_codec']='aac'
    assert svc.playback_info('src-test')['audio_playable'] is True
