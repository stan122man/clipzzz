import base64
import io
import json
import threading
import time
from types import SimpleNamespace
from pathlib import Path

import pytest
from PIL import Image
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.image_maker import ImageMakerService, clip_image_context, save_generated_image
from backend.app.services.image_maker_runner import ImageMakerRunner, restricted_config
from backend.app.services.image_library import ImageLibrary


def fixture_ops(tmp_path):
    config = AppConfig(data_dir=tmp_path,database_path=tmp_path/'test.db',cache_dir=tmp_path/'cache',
                       output_dir=tmp_path/'output',frontend_dist=tmp_path/'dist')
    config.ensure_directories()
    db=Database(config.database_path);db.migrate()
    seed_candidate(db)
    return SimpleNamespace(db=db,config=config)


def seed_candidate(db):
    db.execute("INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) VALUES ('s','C:/not-opened.mp4','test.mp4','.mp4',1,'image-qa',30000,1920,1080)")
    db.execute("""INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,
     title,transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
     VALUES ('c','s','profile-comedy',10000,20000,10000,20000,'Image QA','Test',80,80,80,80,80,80,'Test')""")


def timeline():
    return {'clip_start':10,'clip_end':20,'crop':{'x':.5,'y':.5,'zoom':1},
      'cuts':[{'id':'cut','start':12,'end':14}],
      'camera_scenes':[{'id':'a','start':10,'end':15,'crop':{'x':.5,'y':.5,'zoom':1}},
                       {'id':'b','start':15,'end':20,'crop':{'x':.5,'y':.5,'zoom':1}}],
      'scene_order':['b','a'],'captions':{'words':[
         {'id':'a','text':'edited','start':10,'end':11},
         {'id':'removed','text':'CUT THIS','start':12,'end':13},
         {'id':'b','text':'last','start':16,'end':17}]}}


def image_item():
    data=io.BytesIO();Image.new('RGB',(20,30),'red').save(data,format='PNG')
    return {'result':base64.b64encode(data.getvalue()).decode(),'savedPath':'C:/never-read-secret.txt'}


def wait_finished(service):
    for _ in range(100):
        rows=service.history('c')
        if rows and rows[-1]['status'] not in {'queued','running'}:return rows[-1]
        time.sleep(.02)
    pytest.fail('Image worker did not finish')


def test_context_full_script_applies_cuts_reorder_and_unsaved_corrections():
    t=timeline();t['captions']['scriptWords']=[{'id':'a','text':'old','start':10,'end':11},
      {'id':'removed','text':'CUT THIS','start':12,'end':13},{'id':'hidden','text':'spoken but hidden','start':14,'end':14.5},
      {'id':'b','text':'last','start':16,'end':17}]
    t['music']={'start':10,'end':10.01,'asset':'unrelated incomplete edit'}
    context=clip_image_context(t,30,'Test','9:16')
    assert context['duration']==8
    assert context['transcript']=='[1.000s] last\n[5.000s] edited\n[7.000s] spoken but hidden'
    assert context['word_count']==3
    assert 'asset' not in json.dumps(context)


def test_context_falls_back_to_source_when_subtitles_are_hidden():
    t=timeline();t['captions']['words']=[]
    context=clip_image_context(t,30,'Test','9:16',[{'id':'x','text':'Hidden dialogue','start':16,'end':17}])
    assert 'Hidden dialogue' in context['transcript']


def test_native_image_bytes_only_and_reject_invalid_files(tmp_path):
    path=save_generated_image(image_item(),tmp_path,'f'*32,0)
    assert path.suffix=='.png' and Image.open(path).size==(20,30)
    with pytest.raises(Exception):save_generated_image({'result':'not an image'},tmp_path,'e'*32,0)
    assert len(list(tmp_path.iterdir()))==1


def test_five_images_survive_partial_failure_and_no_timeline_writes(tmp_path,monkeypatch):
    ops=fixture_ops(tmp_path)
    before=ops.db.query_all('SELECT * FROM clip_candidates')
    def run(self,context,message,history,references,emit):
        assert 'edited' in context['transcript']
        emit('plan',{'reply':'Making five images.','images':[{}]*5})
        for n in range(5):
            emit('image',{'spec':{'title':f'Image {n}','clip_time':n,'duration':3},'item':image_item()})
        emit('image_error','One optional refinement failed; completed images remain.')
    monkeypatch.setattr(ImageMakerRunner,'run',run)
    service=ImageMakerService(ops)
    try:
        service.submit('c','Make 5 images',timeline(),'9:16','a'*32)
        row=wait_finished(service)
        assert row['status']=='error' and len(row['images'])==5
        assert all(Path(i['asset']).is_file() for i in row['images'])
        assert all(Path(i['saved_path']).read_bytes() == Path(i['asset']).read_bytes() for i in row['images'])
        assert len({Path(i['saved_path']).parent for i in row['images']}) == 1
        assert service.submit('c','Make 5 images',timeline(),'9:16','a'*32)['id']==row['id']
        assert len(service.history('c'))==1
        assert ops.db.query_all('SELECT * FROM clip_candidates')==before
        assert ops.db.query_all('SELECT * FROM timeline_revisions')==[]
    finally:service.shutdown()


def test_active_guard_cancel_and_recovery(tmp_path,monkeypatch):
    ops=fixture_ops(tmp_path);started=threading.Event()
    def run(self,*args):
        started.set();self.cancelled.wait(3)
    monkeypatch.setattr(ImageMakerRunner,'run',run)
    service=ImageMakerService(ops)
    try:
        service.submit('c','Make image',timeline(),'9:16','b'*32);assert started.wait(2)
        assert service.active_count()==1
        with pytest.raises(ValueError,match='already has'):service.submit('c','More',timeline(),'9:16','c'*32)
        service.cancel('other-clip','b'*32)
        assert service.active_count()==1
        service.cancel('c','b'*32)
        assert wait_finished(service)['status']=='cancelled'
    finally:service.shutdown()
    ops.db.execute("UPDATE image_maker_turns SET status='running' WHERE id=?",('b'*32,))
    restarted=ImageMakerService(ops)
    try:assert restarted.history('c')[0]['status']=='error'
    finally:restarted.shutdown()


def test_api_is_candidate_bound_and_restart_checks_images(tmp_path,monkeypatch):
    ops=fixture_ops(tmp_path)
    monkeypatch.setattr(ImageMakerService,'_run',lambda *_:None)
    with TestClient(create_app(ops.config)) as client:
        response=client.post('/api/candidates/c/image-maker',json={'request_id':'d'*32,'message':'Make five images','timeline':timeline(),'aspect':'16:9'})
        assert response.status_code==200, response.text
        assert client.get('/api/desktop/restart-readiness').json()['images']==1
        assert client.get('/api/desktop/restart-readiness').json()['safe'] is False
        assert len(client.get('/api/candidates/c/image-maker').json())==1
        assert client.get('/api/candidates/different/image-maker').json()==[]
        assert client.post('/api/candidates/c/image-maker',json={'request_id':'e'*32,'message':'more','timeline':timeline(),'aspect':'bad'}).status_code==422
        client.post('/api/candidates/c/image-maker/'+ 'd'*32+'/stop')
        assert client.get('/api/desktop/restart-readiness').json()['images']==0


def test_no_general_tools_or_inherited_mcp_access(tmp_path):
    config=restricted_config({'mcp_servers':{'arbitrary':{},'stanley':{}}},tmp_path/'instructions.md',True)
    assert config['mcp_servers']=={'arbitrary':{'enabled':False},'stanley':{'enabled':False}}
    assert config['features']['shell_tool'] is False and config['features']['multi_agent'] is False
    assert config['features']['image_generation'] is True


def test_image_folders_are_safe_distinct_and_stable_after_rename(tmp_path):
    ops=fixture_ops(tmp_path)
    library=ImageLibrary(ops.config,ops.db)
    first=library.folder('c','Skinwalker Ranch cow clip')
    assert first.parent == tmp_path/'images'
    assert first.name.startswith('Skinwalker Ranch cow clip')
    assert library.folder('c','A changed title') == first
    assert library.folder('another-clip','Skinwalker Ranch cow clip') != first
    for id,title in [('unsafe','../../ cow: "test" ? < > | *'),('reserved','CON'),('blank',' . '),('long','x'*500)]:
        folder=library.folder(id,title)
        assert folder.is_dir() and folder.parent == library.root
        assert len(folder.name)<110
        assert not any(c in folder.name for c in '<>:"/\\|?*')
    assert library.folder('reserved','CON').name.startswith('Clip CON')


def test_image_archive_preserves_cache_and_existing_user_copy(tmp_path):
    ops=fixture_ops(tmp_path);library=ImageLibrary(ops.config,ops.db)
    source=save_generated_image(image_item(),ops.config.cache_dir/'broll','f'*32,0)
    content=source.read_bytes()
    target=library.archive('c','Image QA',source)
    assert target.read_bytes()==content and source.read_bytes()==content
    target.write_bytes(b'user edited copy')
    assert library.archive('c','Image QA',source)==target
    assert target.read_bytes()==b'user edited copy' and source.read_bytes()==content
    target.unlink()
    assert library.archive('c','Image QA',source).read_bytes()==content
    with pytest.raises(ValueError,match='Only generated'):
        library.archive('c','Image QA',tmp_path/'private.png')
    ops.db.execute("UPDATE app_preferences SET value='../escape' WHERE key='image_maker_folder:c'")
    with pytest.raises(ValueError,match='invalid'):library.folder('c','Image QA')


def test_archive_failure_keeps_editor_image_and_retries_on_restart(tmp_path,monkeypatch):
    ops=fixture_ops(tmp_path)
    def run(self,context,message,history,references,emit):
        emit('plan',{'images':[{}]})
        emit('image',{'spec':{'title':'Cow','clip_time':1},'item':image_item()})
    monkeypatch.setattr(ImageMakerRunner,'run',run)
    service=ImageMakerService(ops)
    def fail(*_):raise OSError('disk full')
    monkeypatch.setattr(service.library,'archive',fail)
    try:
        service.submit('c','Cow image',timeline(),'9:16','e'*32)
        row=wait_finished(service)
        assert row['status']=='error' and 'copy could not be saved' in row['error']
        assert len(row['images'])==1 and Path(row['images'][0]['asset']).is_file()
        original_asset=row['images'][0]['asset']
    finally:service.shutdown()
    before=ops.db.query_all('SELECT * FROM clip_candidates')
    restarted=ImageMakerService(ops)
    try:
        image=restarted.history('c')[0]['images'][0]
        assert Path(image['saved_path']).read_bytes()==Path(original_asset).read_bytes()
        assert image['asset']==original_asset
        assert ops.db.query_all('SELECT * FROM clip_candidates')==before
        assert ops.db.query_all('SELECT * FROM timeline_revisions')==[]
        restarted.archive_existing_images()
        assert len(list(Path(image['saved_path']).parent.iterdir()))==1
    finally:restarted.shutdown()


def test_interrupted_archive_copy_does_not_leave_partial_image(tmp_path,monkeypatch):
    import shutil
    ops=fixture_ops(tmp_path);library=ImageLibrary(ops.config,ops.db)
    source=save_generated_image(image_item(),ops.config.cache_dir/'broll','f'*32,0)
    def fail(source,destination):
        Path(destination).write_bytes(b'partial')
        raise OSError('full disk')
    monkeypatch.setattr(shutil,'copyfile',fail)
    with pytest.raises(OSError):library.archive('c','Image QA',source)
    assert list(library.folder('c','Image QA').iterdir())==[]
    assert source.is_file()


def test_images_root_defaults_to_user_pictures_and_can_be_configured(tmp_path,monkeypatch):
    # Keep this independent of the machine's Pictures location (e.g. OneDrive).
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr('backend.app.config._windows_known_folder', lambda guid: None)
    monkeypatch.delenv('STANLEY_IMAGES_DIR',raising=False)
    assert AppConfig.from_env().generated_images_dir == tmp_path/'Pictures'/'Clipzzz Images'
    redirected = tmp_path/'redirected-pictures'
    monkeypatch.setattr('backend.app.config._windows_known_folder',
                        lambda guid: redirected if guid == '{33E28130-4E1E-4676-835A-98395C3BC3BB}' else None)
    assert AppConfig.from_env().generated_images_dir == redirected/'Clipzzz Images'
    monkeypatch.setenv('STANLEY_IMAGES_DIR',str(tmp_path/'custom-images'))
    assert AppConfig.from_env().generated_images_dir==tmp_path/'custom-images'


def test_reference_sampling_follows_visible_reordered_scenes_and_playhead():
    from backend.app.services.image_references import reference_samples
    samples = reference_samples(timeline(), 16)
    assert samples[0]['source_time'] == 16 and samples[0]['clip_time'] == 1
    assert all(not 12 <= s['source_time'] < 14 for s in samples)
    assert all(10 <= s['source_time'] < 20 for s in samples)
    assert not any('playhead' in s['label'] for s in reference_samples(timeline(), 13))
    t=timeline();t['camera_scenes']=[{'id':str(i),'start':10+i,'end':11+i,'crop':t['crop']} for i in range(10)];t['scene_order']=[]
    assert len(reference_samples(t, 10.1))==5


def test_video_references_reach_runner_and_are_cleaned_without_timeline_changes(tmp_path,monkeypatch):
    import backend.app.services.image_maker as module
    ops=fixture_ops(tmp_path); before=ops.db.query_all('SELECT * FROM clip_candidates')
    captured=[]
    def extract(source,samples,directory,ffmpeg,cancelled):
        assert source['id']=='s' and not cancelled()
        directory.mkdir(parents=True,exist_ok=True)
        for i in range(len(samples)):
            path=directory/f'reference-{i}.jpg';Image.new('RGB',(32,32),'blue').save(path);captured.append(path)
        return captured
    def run(self,context,message,history,references,emit):
        assert references==captured and all(p.is_file() for p in references)
        assert context['reference_images'][0]['kind']=='video_screenshot'
        assert context['reference_images'][0]['source_time']==16
        assert context['reference_images'][0]['clip_time']==1
        emit('plan',{'reply':'References read','images':[]})
    monkeypatch.setattr(module,'extract_references',extract)
    monkeypatch.setattr(ImageMakerRunner,'run',run)
    service=ImageMakerService(ops)
    try:
        service.submit('c','Use this person',timeline(),'9:16','f'*32,include_video=True,source_time=16)
        row=wait_finished(service)
        assert row['status']=='complete' and row['video_reference_count']==len(captured)>0
    finally:service.shutdown()
    assert all(not p.exists() for p in captured)
    assert ops.db.query_all('SELECT * FROM clip_candidates')==before
    assert ops.db.query_all('SELECT * FROM timeline_revisions')==[]


def test_missing_video_fails_honestly_without_starting_generation(tmp_path,monkeypatch):
    ops=fixture_ops(tmp_path)
    monkeypatch.setattr(ImageMakerRunner,'run',lambda *_:pytest.fail('Must not generate without requested references'))
    service=ImageMakerService(ops)
    try:
        service.submit('c','Use this person',timeline(),'9:16','f'*32,include_video=True)
        row=wait_finished(service)
        assert row['status']=='error' and 'video is unavailable' in row['error']
    finally:service.shutdown()


def test_reference_extraction_reads_only_source_and_is_bounded(tmp_path,monkeypatch):
    import backend.app.services.image_references as module
    source=tmp_path/'source.mp4';source.touch();seen=[]
    def fake(argv,cancelled,timeout):
        seen.append(argv);assert timeout==30
        Image.new('RGB',(32,24),'red').save(argv[-1])
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module,'run_cancellable',fake)
    result=module.extract_references({'original_path':str(source)},[{'source_time':12.5}],tmp_path/'refs','ffmpeg',lambda:False)
    assert len(result)==1 and result[0].is_file()
    assert seen[0][seen[0].index('-i')+1]==str(source)
    assert seen[0][seen[0].index('-ss')+1]=='12.5'
    assert seen[0][seen[0].index('-frames:v')+1]=='1'


def test_runner_passes_selected_visual_pixels_to_generation(tmp_path,monkeypatch):
    import openai_codex.client as sdk
    class FakeClient:
        def __init__(self,*a,**k):pass
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def initialize(self):pass
        def close(self):pass
        def request(self,*a,**k):return SimpleNamespace(root={'config':{}})
    monkeypatch.setattr(sdk,'CodexClient',FakeClient)
    refs=[tmp_path/'old.png',tmp_path/'frame.jpg'];calls=[]
    def turn(self,client,config,prompt,references,schema=None,on_image=None):
        calls.append(references)
        if schema:
            assert 'reference_images' in prompt and 'screenshots' in prompt
            return json.dumps({'reply':'Use the person','images':[{'title':'Person','prompt':'A painted portrait','clip_time':1,'duration':3,'reference_indices':[1]}]})
        on_image(image_item());return ''
    monkeypatch.setattr(ImageMakerRunner,'_turn',turn)
    runner=ImageMakerRunner(tmp_path/'work')
    runner.run({'aspect':'9:16','reference_images':[{'index':1,'kind':'video_screenshot'}]},'Paint this person',[],refs,lambda *_:None)
    assert calls==[refs,[refs[1]]]
