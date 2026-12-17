import json
from types import SimpleNamespace
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from backend.app.config import AppConfig
from backend.app.domain import validate_timeline
from backend.app.main import create_app
from backend.app.services import editor_media_metadata as metadata


def test_duration_uses_video_track_and_caches_until_file_changes(tmp_path,monkeypatch):
    path=tmp_path/'cow.mp4';path.write_bytes(b'video')
    calls=[]
    def run(command,**kwargs):
        calls.append(command)
        assert kwargs['timeout']==15
        return SimpleNamespace(returncode=0,stdout=json.dumps({'streams':[{'duration':'4.25'}],'format':{'duration':'9'}}))
    monkeypatch.setattr(metadata.subprocess,'run',run)
    assert metadata.video_duration(path,'probe')==4.25
    assert metadata.video_duration(path,'probe')==4.25
    assert len(calls)==1
    path.write_bytes(b'changed video')
    assert metadata.video_duration(path,'probe')==4.25
    assert len(calls)==2


@pytest.mark.parametrize('value',['NaN','inf','0','-5'])
def test_invalid_duration_rejected(tmp_path,monkeypatch,value):
    path=tmp_path/'invalid.mp4';path.write_bytes(b'x')
    monkeypatch.setattr(metadata.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stdout=json.dumps({'streams':[{'duration':value}]})))
    with pytest.raises(ValueError):metadata.video_duration(path,'probe')


def test_metadata_endpoint_only_reads_managed_videos(tmp_path,monkeypatch):
    config=AppConfig(data_dir=tmp_path,database_path=tmp_path/'db',cache_dir=tmp_path/'cache',output_dir=tmp_path/'out',frontend_dist=tmp_path/'dist')
    root=config.cache_dir/'broll';root.mkdir(parents=True)
    (root/'cow.mp4').write_bytes(b'video');(root/'cow.png').write_bytes(b'png')
    monkeypatch.setattr(metadata,'video_duration',lambda path,probe:4.25)
    with TestClient(create_app(config)) as client:
        assert client.get('/api/editor-media/cow.mp4/metadata').json()=={'duration_seconds':4.25}
        assert client.get('/api/editor-media/missing.mp4/metadata').status_code==404
        assert client.get('/api/editor-media/cow.png/metadata').status_code==400
        assert client.get('/api/editor-media/..%5Csecret.mp4/metadata').status_code==404


def test_video_duration_metadata_survives_timeline_validation():
    value={'clip_start':0,'clip_end':10,'crop':{'x':.5,'y':.5,'zoom':1},'overlays':[{'id':'v','asset':'cow.mp4','start':1,'end':5,'asset_start':2,'asset_duration':6}]}
    result=validate_timeline(value,20)
    assert result['overlays'][0]['asset_duration']==6
    value['overlays'][0]['asset_duration']=-1
    with pytest.raises(ValueError):validate_timeline(value,20)
