import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.services.codex_agent import CodexAgent
from backend.app.services.agent_errors import public_agent_error
from backend.tests.test_codex_agent import _config


BUSY = 'JSON-RPC error -32600: thread old-thread already has an active writer'


def decode(events):
    return [json.loads(event.removeprefix('data: ').strip()) for event in events]


@pytest.mark.parametrize('failure', ['writer', 'network', 'fork', 'turn', 'model'])
def test_reconnect_only_a_rejected_resume_never_replays_edit(tmp_path, monkeypatch, failure):
    import openai_codex
    from backend.app.services.model_catalog import catalog
    calls = []

    class Thread:
        id = 'fresh-thread'

        async def turn(self, *_args, **_kwargs):
            calls.append('turn')
            if failure == 'model':
                async def stream():
                    error = SimpleNamespace(message='{"error":{"code":"model_not_found"}}')
                    yield SimpleNamespace(method='turn/completed', payload=SimpleNamespace(turn=SimpleNamespace(error=error)))
                return SimpleNamespace(stream=stream)
            raise RuntimeError(BUSY)

    class SDK:
        def __init__(self, *_args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): calls.append('closed')

        async def thread_resume(self, thread_id, **_kwargs):
            calls.append(('resume', thread_id))
            if failure in ('turn', 'model'): return Thread()
            raise RuntimeError('request timed out' if failure == 'network' else BUSY)

        async def thread_fork(self, thread_id, **kwargs):
            calls.append(('fork', thread_id))
            assert kwargs['ephemeral'] is False
            assert kwargs['sandbox'] == openai_codex.Sandbox.read_only
            assert kwargs['approval_mode'] == openai_codex.ApprovalMode.deny_all
            assert kwargs['model'] == 'gpt-6-astra'
            assert kwargs['config']['mcp_servers']['stanley']['enabled_tools']
            if failure == 'fork': raise RuntimeError('Could not copy history')
            return Thread()

    monkeypatch.setattr(openai_codex, 'AsyncCodex', SDK)
    with TestClient(create_app(_config(tmp_path))) as client:
        if failure == 'model':
            offers = iter([[{'id': 'gpt-6-astra'}], [{'id': 'gpt-6.2-astra'}]])
            catalog().codex_lister = lambda: next(offers)
        agent = CodexAgent(client.app.state.config, client.app.state.operations)
        sid = agent._ensure_session(None, 'profile-stories', 'template-stories-gold-fade', 'gpt-6-astra', 'Original conversation')
        agent.db.execute('UPDATE agent_chat_sessions SET sdk_session_id=? WHERE id=?', ('old-thread', sid))
        agent._store_message(sid, 'assistant', [{'type':'text', 'text':'Earlier saved edit'}])

        async def run():
            return [event async for event in agent.chat_stream('profile-stories', 'template-stories-gold-fade', 'Reorder only', 'http://localhost/api', sid, 'gpt-6-astra')]
        events = decode(asyncio.run(run()))
        error = next(e for e in events if e['type'] == 'error')
        assert error['retryable'] is (failure == 'writer')
        assert ('fork', 'old-thread') in calls if failure in ('writer', 'fork') else ('fork', 'old-thread') not in calls
        assert calls.count('turn') == int(failure in ('turn', 'model'))
        assert calls[-1] == 'closed'
        assert events[-1]['type'] == 'done' and events[-1]['session_id'] == sid
        saved = agent.get_session(sid)
        expected = 'fresh-thread' if failure in ('writer', 'turn', 'model') else 'old-thread'
        assert saved['sdk_session_id'] == expected
        assert saved['messages'][0]['content'][0]['text'] == 'Earlier saved edit'
        assert len(agent.list_sessions()) == 1
        if failure == 'writer':
            assert 'No edit was run' in error['message']
        if failure == 'model':
            assert 'Codex declined gpt-6-astra' in error['message']
            assert catalog().resolve('gpt-astra') == 'gpt-6.2-astra'


def test_gate_spans_instances_rejects_duplicates_and_releases_on_close(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        agent = CodexAgent(client.app.state.config, client.app.state.operations)
        other = CodexAgent(client.app.state.config, client.app.state.operations)
        sid = agent._ensure_session(None, 'profile-stories', 'template-stories-gold-fade', 'gpt-6-astra', 'Original conversation')

        def stream(owner, session=sid):
            return owner.chat_stream('profile-stories', 'template-stories-gold-fade', 'An edit', 'http://localhost/api', session)

        async def run():
            first = stream(agent)
            assert decode([await anext(first)])[0]['type'] == 'session'
            duplicate = decode([e async for e in stream(other)])
            assert [e['type'] for e in duplicate] == ['error','done']
            assert 'still working' in duplicate[0]['message']
            assert len(agent.get_session(sid)['messages']) == 1
            independent = stream(other, None)
            new_id = decode([await anext(independent)])[0]['session_id']
            assert new_id != sid
            assert decode([e async for e in stream(other, new_id)])[0]['type'] == 'error'
            await independent.aclose()
            await first.aclose()
            again = stream(other)
            assert decode([await anext(again)])[0]['type'] == 'session'
            await again.aclose()
        asyncio.run(run())


def test_gate_releases_on_validation_exception(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        agent = CodexAgent(client.app.state.config, client.app.state.operations)
        async def run():
            for _ in range(2):
                with pytest.raises(RuntimeError, match='message cannot be blank'):
                    _ = [e async for e in agent.chat_stream('profile-stories', None, '', 'http://localhost/api', 'same-id')]
        asyncio.run(run())


def test_native_codex_is_preferred_over_windows_wrapper(monkeypatch):
    monkeypatch.delenv("STANLEY_DESKTOP_CODEX", raising=False)
    monkeypatch.setattr('shutil.which', lambda name: {'codex.exe':'C:/native/codex.exe', 'codex.cmd':'C:/npm/codex.cmd'}.get(name))
    assert CodexAgent._codex_binary() == 'C:/native/codex.exe'


def test_desktop_runtime_available_outside_path(tmp_path, monkeypatch):
    desktop = tmp_path / "codex.exe"
    desktop.touch()
    monkeypatch.setenv("STANLEY_DESKTOP_CODEX", str(desktop))
    monkeypatch.setattr("shutil.which", lambda name: "npm/codex.cmd" if name == "codex.cmd" else None)
    assert CodexAgent._codex_binary() == str(desktop)
    desktop.unlink()
    assert CodexAgent._codex_binary() == "npm/codex.cmd"


def test_writer_error_is_readable_without_claiming_recovery():
    text = public_agent_error(BUSY)
    assert 'another connection' in text
    assert 'fresh connection' not in text
    assert 'JSON-RPC' not in text
