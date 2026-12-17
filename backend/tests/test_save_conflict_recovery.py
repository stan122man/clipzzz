import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.tests.test_codex_agent import _config

@pytest.fixture
def setup(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        ops=client.app.state.operations
        ops.db.execute("INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) VALUES ('recovery-source','C:/test.mp4','test.mp4','.mp4',10,'recovery-sha',60000,1920,1080)")
        ops.db.execute("INSERT INTO transcripts(id,source_id,engine,model,language,text) VALUES ('recovery-tr','recovery-source','local','test','en','Test')")
        ops.db.execute("INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence) VALUES ('recovery-word','recovery-tr',0,10000,11000,'Test','test',.95)")
        candidate=ops.candidate_service.create_from_transcript_range('recovery-source','profile-stories',10000,20000)
        timeline,revision=ops.timeline_service.get_or_create(candidate['id'])
        changed={**timeline,'volume':.6}
        ops.save_timeline(candidate['id'],changed,'agent',revision,'AI changed volume')
        yield client,ops,candidate['id'],timeline,changed,revision

def test_identical_old_revision_is_safe_noop(setup):
    client,ops,id,base,current,old=setup
    response=client.put(f'/api/candidates/{id}/timeline?expected_revision={old}',json=current)
    assert response.status_code==200,response.text
    assert response.json()['revision']==old+1
    assert len(ops.list_timeline_revisions(id))==2

def test_conflict_backs_up_browser_snapshot_without_overwriting_either_version(setup):
    client,ops,id,base,current,old=setup
    local={**base,'volume':.9}
    for _ in range(2):
        response=client.put(f'/api/candidates/{id}/timeline?expected_revision={old}',json=local)
        assert response.status_code==409
        assert response.json()['code']=='timeline_revision_conflict'
        assert response.json()['current_revision']==old+1
        assert response.json()['recovery_saved'] is True
    files=list((ops.config.data_dir/'timeline-recovery').glob('*.json'))
    assert len(files)==1  # Repeated rejected autosaves do not fill the disk.
    backup=json.loads(files[0].read_text())
    assert backup['candidate_id']==id
    assert backup['timeline']['volume']==.9
    saved,rev=ops.timeline_service.get_or_create(id)
    assert rev==old+1 and saved['volume']==.6
    # The explicit human choice appends a version; an old open window's retry
    # can then resync without a reload or an extra revision.
    resolved=client.put(f'/api/candidates/{id}/timeline?expected_revision={rev}',json=backup['timeline'])
    assert resolved.status_code==200
    retry=client.put(f'/api/candidates/{id}/timeline?expected_revision={old}',json=local)
    assert retry.status_code==200 and retry.json()['revision']==rev+1
    assert len(ops.list_timeline_revisions(id))==3

def test_agent_conflict_is_not_silently_overwritten_or_backed_up_as_human(setup):
    client,ops,id,base,current,old=setup
    result=client.put(f'/api/agent/candidates/{id}/timeline',json={'timeline':base,'expected_revision':old})
    assert result.status_code==409
    assert result.json()['recovery_saved'] is False
    assert not (ops.config.data_dir/'timeline-recovery').exists()

def test_a_new_server_edit_still_requires_fresh_confirmation(setup):
    client,ops,id,base,current,old=setup
    known=old+1
    ops.save_timeline(id,{**current,'volume':.4},'agent',known,'Another AI edit')
    result=client.put(f'/api/candidates/{id}/timeline?expected_revision={known}',json={**base,'volume':.9})
    assert result.status_code==409
    assert ops.timeline_service.get_or_create(id)[0]['volume']==.4
