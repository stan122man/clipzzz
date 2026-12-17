import asyncio,json
import pytest
from backend.tests.test_save_conflict_recovery import setup
from backend.app.services.codex_agent import CodexAgent,_event,active_chat_count

def job(ops,cid,id='job-visual',status='running'):
    ops.db.execute("INSERT INTO portrait_jobs(id,candidate_id,kind,status,stage,payload_json) VALUES (?,?,'direct',?,'Framing',?)",(id,cid,status,json.dumps({'token':'PRIVATE'})))

def test_status_is_authoritative_and_never_exposes_private_job_payload(setup):
    client,ops,cid,*_=setup
    job(ops,cid)
    result=client.get(f'/api/portrait/clips/{cid}/editing-status').json()
    assert result['active'] and result['job']['id']=='job-visual'
    assert 'PRIVATE' not in json.dumps(result) and 'payload_json' not in result['job']
    ops.db.execute("UPDATE portrait_jobs SET status='completed' WHERE id='job-visual'")
    assert client.get(f'/api/portrait/clips/{cid}/editing-status').json()['active'] is False

def test_human_save_cannot_race_a_visual_worker(setup):
    client,ops,cid,base,current,old=setup
    job(ops,cid)
    result=client.put(f'/api/candidates/{cid}/timeline?expected_revision={old+1}',json={**current,'volume':.9})
    assert result.status_code==400 and 'still framing' in result.text
    assert ops.timeline_service.get_or_create(cid)[1]==old+1
    from backend.app.services.operations import OperationError
    with pytest.raises(OperationError,match="still framing"):
        ops.save_timeline(cid,{**current,'volume':.8},'agent',old+1,'Chat must wait')
    # Token-scoped visual tools write directly through the validated timeline
    # service as the worker, not through the general chat operation.
    ops.timeline_service.save(cid,{**current,'volume':.8},'agent',old+1,'Framing continues')

@pytest.mark.parametrize('terminal,attention',[('completed',0),('completed',8),('failed',0),('cancelled',0)])
def test_chat_done_waits_for_queued_visual_job_and_reports_failures(setup,monkeypatch,terminal,attention):
    client,ops,cid,*_=setup
    agent=CodexAgent(ops.config,ops)
    async def fake(*args,**kwargs):
        yield _event({'type':'session','session_id':'completion-test'})
        yield _event({'type':'tool','name':'queue_visual_framing','input':{'candidate_id':cid}})
        job(ops,cid)
        yield _event({'type':'text','delta':'Selected the clip.'})
        yield _event({'type':'done','session_id':'completion-test'})
    monkeypatch.setattr(agent,'_chat_stream',fake)
    async def run():
        result=[]
        async for raw in agent.chat_stream('profile-stories',None,'Make a clip','http://testserver/api'):
            event=json.loads(raw.removeprefix('data: '));result.append(event)
            if event['type']=='status' and 'still framing' in event['message']:
                assert not any(e['type']=='done' for e in result)
                assert active_chat_count(ops.config.database_path)>0
                ops.db.execute("UPDATE portrait_jobs SET status=?,result_json=? WHERE id='job-visual'",(terminal,json.dumps({'attention':attention})))
        return result
    result=asyncio.run(run())
    assert result[-1]['type']=='done'
    assert any(e['type']=='error' for e in result)==(terminal!='completed')
    warnings=[e for e in result if e.get('level')=='warning']
    assert bool(warnings)==bool(attention)
    if attention:
        assert '8 scenes' in warnings[0]['message'] and 'complete and saved' in warnings[0]['message']
    assert active_chat_count(ops.config.database_path)==0


@pytest.mark.parametrize('failed',[False,True])
def test_already_completed_attention_is_warning_but_real_failure_wins(setup,failed):
    client,ops,cid,*_=setup
    job(ops,cid,status='completed')
    ops.db.execute("UPDATE portrait_jobs SET result_json=? WHERE id='job-visual'",(json.dumps({'attention':1}),))
    if failed: job(ops,cid,id='job-failed',status='failed')
    agent=CodexAgent(ops.config,ops)
    async def run(): return [json.loads(raw.removeprefix('data: ')) async for raw in agent._wait_for_framing({cid},set())]
    result=asyncio.run(run())
    assert len(result)==1
    assert result[0]['type']==('error' if failed else 'status')
    if not failed:
        assert result[0]['level']=='warning' and '1 scene needs review' in result[0]['message']

def test_old_completed_jobs_do_not_block_or_poison_new_chat(setup):
    client,ops,cid,*_=setup
    job(ops,cid,status='failed')
    agent=CodexAgent(ops.config,ops)
    async def run(): return [event async for event in agent._wait_for_framing({cid},{'job-visual'})]
    assert asyncio.run(run())==[]


def test_exports_wait_for_visual_workers_but_not_preview_jobs(setup):
    client,ops,cid,*_=setup
    from backend.app.services.exports import ExportError
    job(ops,cid)
    for draft in (False,True):
        with pytest.raises(ExportError,match="still framing"):
            ops.queue_export(cid,draft=draft)
    assert not ops.db.query_all("SELECT * FROM exports")


def test_progress_names_the_model_doing_the_framing_not_always_astra(setup):
    client,ops,cid,*_=setup
    ops.db.execute("INSERT INTO portrait_jobs(id,candidate_id,kind,status,stage,payload_json) VALUES ('job-opus',?,'direct','completed','Needs attention',?)",(cid,json.dumps({'token':'PRIVATE','model':'claude-opus-5-5'})))
    ops.db.execute("UPDATE portrait_jobs SET result_json=? WHERE id='job-opus'",(json.dumps({'attention':2}),))
    agent=CodexAgent(ops.config,ops)
    async def run(): return [json.loads(raw.removeprefix('data: ')) async for raw in agent._wait_for_framing({cid},set())]
    message=asyncio.run(run())[0]['message']
    assert message.startswith('Claude Opus 5.5 editing is complete and saved') and 'Astra' not in message
    status=client.get(f'/api/portrait/clips/{cid}/editing-status').json()
    assert status['job']['editor']=='Claude Opus 5.5'
    assert 'PRIVATE' not in json.dumps(status) and 'payload_json' not in status['job']


def test_a_pass_with_no_recorded_model_is_still_reported_as_astra(setup):
    client,ops,cid,*_=setup
    job(ops,cid)
    assert client.get(f'/api/portrait/clips/{cid}/editing-status').json()['job']['editor']=='Astra'
