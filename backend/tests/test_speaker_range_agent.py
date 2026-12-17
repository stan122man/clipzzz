import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.mcp_server import identify_speakers
from backend.app.services.codex_agent import DEVELOPER_INSTRUCTIONS
from backend.app.services.jobs import JobManager
from backend.tests.test_speakers import seeded_service


def test_range_api_caches_labels_without_changing_source_or_retrying_failure(tmp_path, monkeypatch):
    db, service = seeded_service(tmp_path)
    submitted = []
    monkeypatch.setattr(JobManager, '_submit', lambda self, job_id: submitted.append(job_id))
    with TestClient(create_app(service.config)) as client:
        route = '/api/sources/source-speakers/speakers/identify'
        body = dict(start_s=1, end_s=3)
        result = client.post(route, json=body)
        assert result.status_code == 202
        job = result.json()
        assert job['scope'] == 'clip' and job['clip_start'] == 1
        assert client.post(route, json=body).json()['id'] == job['id']
        assert len(submitted) == 1
        analysis = dict(scope='clip', words=[dict(start=1, end=2, speaker='CLIP_SPEAKER_00')])
        db.execute("UPDATE processing_jobs SET status='completed', result_json=? WHERE id=?", (json.dumps(analysis), job['id']))
        completed = client.post(route, json=body).json()
        assert completed['analysis'] == analysis
        assert 'not human identities' in completed['identity_warning']
        assert not db.query_all('SELECT * FROM speakers')
        # A failed same-range call is inspectable, not an automatic retry loop.
        db.execute("UPDATE processing_jobs SET status='failed',error='unreliable voices' WHERE id=?", (job['id'],))
        assert client.post(route, json=body).json()['status'] == 'failed'
        assert len(submitted) == 1
        # New transcript means new evidence, not stale cached labels.
        db.execute("UPDATE transcripts SET updated_at='2099-01-01 00:00:00'")
        assert client.post(route, json=body).json()['id'] != job['id']
        assert len(submitted) == 2
        for bad in [dict(start_s=1), dict(end_s=2), dict(start_s=3,end_s=1),
                    dict(start_s=0,end_s=901),dict(start_s=0,end_s=9),
                    dict(start_s=1,end_s=3,expected_speakers=3)]:
            assert client.post(route,json=bad).status_code in (400,422)
        assert len(submitted) == 2


def test_mcp_range_confirmation_and_bounds(monkeypatch):
    calls = []
    monkeypatch.setattr('backend.app.mcp_server._request', lambda *args: calls.append(args) or {'status':'queued'})
    identify_speakers('a/b', user_confirmed=True, start_s=10, end_s=40)
    assert calls == [('POST','/sources/a%2Fb/speakers/identify',dict(expected_speakers=None,start_s=10,end_s=40))]
    with pytest.raises(RuntimeError):
        identify_speakers('s',start_s=1,end_s=2)
    for start,end in [(None,2),(1,None),(3,1),(0,901),(float('nan'),2)]:
        with pytest.raises(RuntimeError):
            identify_speakers('s',user_confirmed=True,start_s=start,end_s=end)
    assert len(calls) == 1


def test_instructions_shortlist_first_and_never_guess_named_identity():
    skill = Path('.agents/skills/stanley-clip-editor/SKILL.md').read_text(encoding='utf-8')
    for text in [DEVELOPER_INSTRUCTIONS,skill]:
        assert 'start_s' in text and 'end_s' in text
        assert 'whole-episode' in text and 'shortlist' in text
        assert 'ready episodes only' in ' '.join(text.split())
        assert 'SPEAKER_00' in text and 'unambiguous contextual attribution' in text
