import os
import time
from pathlib import Path
import pytest
from backend.app.config import AppConfig
from backend.app.services.operations import StudioOperations

@pytest.fixture
def ops(tmp_path):
    value=StudioOperations(AppConfig(data_dir=tmp_path/'data',database_path=tmp_path/'db.sqlite',cache_dir=tmp_path/'cache',output_dir=tmp_path/'exports',frontend_dist=tmp_path/'dist',episode_library_dir=tmp_path/'episodes'))
    value.config.episode_library_dir.mkdir()
    yield value
    value.shutdown()

def seed(ops, source='src-cold', missing=False):
    original=ops.config.episode_library_dir/(source+'.mp4'); original.write_bytes(b'precious episode')
    folder=ops.config.cache_dir/source;folder.mkdir();proxy=folder/'proxy.mp4';proxy.write_bytes(b'disposable proxy')
    ops.db.execute('INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,proxy_path,duration_ms,width,height,fps_num,fps_den) VALUES (?,?,?,?,?,?,?,10000,1280,720,25,1)',(source,str(original),original.name,'.mp4',original.stat().st_size,source,str(proxy)))
    os.utime(proxy,(time.time()-86400*5,)*2)
    if missing: original.unlink()
    return original,proxy

def test_whitelist_cleanup_keeps_originals_assets_and_clears_only_managed_link(ops, monkeypatch):
    original,proxy=seed(ops);service=ops.playback_storage
    monkeypatch.setattr(service,'limit',lambda:0)
    broll=ops.config.cache_dir/'broll';broll.mkdir();asset=broll/'proxy.mp4';asset.write_bytes(b'only copy')
    audio=proxy.parent/'transcription.wav';audio.write_bytes(b'needed for alignment')
    result=service.cleanup()
    assert result['freed_bytes']==len(b'disposable proxy')
    assert not proxy.exists() and original.read_bytes()==b'precious episode'
    assert asset.read_bytes()==b'only copy' and audio.exists()
    assert ops.db.query_one("SELECT proxy_path FROM sources WHERE id='src-cold'")['proxy_path'] is None

@pytest.mark.parametrize('reason',['missing','changed','lease','recent','busy','original_in_cache'])
def test_protected_media_is_never_evicted(ops,monkeypatch,reason):
    original,proxy=seed(ops,missing=reason=='missing');service=ops.playback_storage;monkeypatch.setattr(service,'limit',lambda:0)
    if reason=='changed': original.write_bytes(b'replaced different source')
    if reason=='lease': service.touch('src-cold')
    if reason=='recent': os.utime(proxy,None)
    if reason=='busy': monkeypatch.setattr(service,'busy',lambda:True)
    if reason=='original_in_cache': ops.db.execute("UPDATE sources SET original_path=?,size_bytes=? WHERE id='src-cold'",(str(proxy),proxy.stat().st_size))
    assert service.cleanup()['freed_bytes']==0
    assert proxy.exists()

def test_replaced_file_between_scan_and_cleanup_is_kept(ops,monkeypatch):
    original,proxy=seed(ops);service=ops.playback_storage;entries=service.entries();proxy.write_bytes(b'new preview with new contents')
    monkeypatch.setattr(service,'entries',lambda:entries);monkeypatch.setattr(service,'limit',lambda:0)
    assert service.cleanup()['freed_bytes']==0
    assert proxy.exists()

def test_recent_human_timeline_is_protected(ops,monkeypatch):
    original,proxy=seed(ops)
    from backend.tests.test_montages import seed_clip
    seed_clip(ops,'clip-storage','src-cold',0,5000)
    ops.timeline_service.get_or_create('clip-storage')
    monkeypatch.setattr(ops.playback_storage,'limit',lambda:0)
    assert ops.playback_storage.cleanup()['freed_bytes']==0

def test_junction_or_symlink_never_followed(ops, tmp_path):
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    link = ops.config.cache_dir / 'src-linked'
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        # Most Windows users can't create symlinks. Check a real NTFS directory
        # junction instead, without requiring elevation or Developer Mode.
        if os.name != 'nt':
            pytest.skip('OS does not allow symlink creation')
        try:
            from _winapi import CreateJunction
            CreateJunction(str(outside), str(link))
        except (ImportError, OSError) as exc:
            pytest.skip(f'Neither a directory symlink nor a junction is available: {exc}')
    try:
        assert link.resolve() == outside.resolve()
        for name in ('proxy.mp4', 'transcription.wav'):
            (outside / name).write_bytes(b'original')
            assert not ops.playback_storage._inside(link / name)
            assert not ops.playback_storage._inside(outside / name)
    finally:
        if link.is_symlink():
            link.unlink()
        else:
            link.rmdir()  # Remove just the temporary junction, not its target.
    assert (outside / 'transcription.wav').read_bytes() == b'original'

def test_limits_persist_and_reject_invalid_values(ops):
    assert ops.playback_storage.set_limit(80)['limit_gb']==80
    for value in [0,501,True,'40']:
        with pytest.raises(ValueError):ops.playback_storage.set_limit(value)


def test_source_opened_during_inventory_is_not_evicted(ops, monkeypatch):
    _, proxy = seed(ops)
    service = ops.playback_storage
    entries = service.entries()
    service.touch('src-cold')
    monkeypatch.setattr(service, 'entries', lambda: entries)
    monkeypatch.setattr(service, 'limit', lambda: 0)
    assert service.cleanup()['freed_bytes'] == 0
    assert proxy.exists()


def test_touch_validates_marker_before_writing(ops, monkeypatch):
    _, proxy = seed(ops)
    service = ops.playback_storage
    original_inside = service._inside
    monkeypatch.setattr(service, '_inside', lambda path: path.name != '.playback-use' and original_inside(path))
    service.touch('src-cold')
    assert not (proxy.parent / '.playback-use').exists()


def test_dolby_sound_proxy_is_kept_while_its_smooth_previews_are_cleaned(ops, monkeypatch):
    original, proxy = seed(ops)
    ops.db.execute("UPDATE sources SET audio_codec='eac3' WHERE id='src-cold'")
    previews = proxy.parent/'edit-previews'; previews.mkdir()
    preview = previews/('a'*64+'.mp4'); preview.write_bytes(b'clip preview')
    os.utime(preview, (time.time()-86400*5,)*2)
    service = ops.playback_storage
    monkeypatch.setattr(service, 'limit', lambda: 0)
    status = service.status()
    assert status['protected_bytes'] == len(b'disposable proxy')
    result = service.cleanup()
    assert result['freed_bytes'] == len(b'clip preview') and not preview.exists()
    assert proxy.read_bytes() == b'disposable proxy' and original.exists()
    assert ops.db.query_one("SELECT proxy_path FROM sources WHERE id='src-cold'")['proxy_path'] == str(proxy)


def test_browser_playable_sound_proxy_is_still_cleaned(ops, monkeypatch):
    _, proxy = seed(ops)
    ops.db.execute("UPDATE sources SET audio_codec='aac' WHERE id='src-cold'")
    monkeypatch.setattr(ops.playback_storage, 'limit', lambda: 0)
    assert ops.playback_storage.cleanup()['freed_bytes'] == len(b'disposable proxy')
    assert not proxy.exists()


def test_transcribed_source_wav_is_reclaimed_while_untranscribed_stays_protected(ops, monkeypatch):
    _, proxy = seed(ops)
    audio = proxy.parent / 'transcription.wav'
    audio.write_bytes(b'large uncompressed wav')
    os.utime(audio, (time.time() - 86400 * 5,) * 2)
    ops.db.execute(
        "INSERT INTO transcripts(id, source_id, engine, model, language, text) VALUES ('tr-cold', 'src-cold', 'whisper', 'turbo', 'en', 'hi')"
    )
    monkeypatch.setattr(ops.playback_storage, 'limit', lambda: 0)
    result = ops.playback_storage.cleanup()
    assert result['freed_bytes'] == len(b'disposable proxy') + len(b'large uncompressed wav')
    assert not audio.exists()
    assert not proxy.exists()
