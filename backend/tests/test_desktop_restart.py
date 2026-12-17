from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import codex_agent


@pytest.mark.parametrize("status,paused,safe", [
    ("queued", 0, False), ("queued", 1, True), ("running", 0, False),
    ("running", 1, False), ("completed", 0, True), ("failed", 0, True),
])
def test_restart_readiness_includes_exports_and_waits_for_pausing_workers(tmp_path, status, paused, safe):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "test.db", cache_dir=tmp_path / "cache", output_dir=tmp_path / "output", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute("INSERT INTO processing_jobs(id,kind,status,pause_requested) VALUES ('e','export',?,?)", (status, paused))
        assert client.get("/api/desktop/restart-readiness").json()["safe"] is safe
        # Clean up fixture work so shutdown never tries to run a fictitious export.
        db.execute("DELETE FROM processing_jobs WHERE id='e'")


def test_restart_waits_for_this_librarys_active_ai_chat(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "test.db", cache_dir=tmp_path / "cache", output_dir=tmp_path / "output", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        key = (str(config.database_path.resolve()), "active")
        with codex_agent._CHAT_GATE:
            codex_agent._ACTIVE_CHATS.add(key)
        try:
            result = client.get("/api/desktop/restart-readiness").json()
            assert result["safe"] is False
            assert result["chats"] == 1
            assert codex_agent.active_chat_count(Path("other-library.db")) == 0
        finally:
            with codex_agent._CHAT_GATE:
                codex_agent._ACTIVE_CHATS.discard(key)


def test_launcher_recovers_own_server_without_touching_legacy_runtime(tmp_path):
    """Execute the real PS launcher; fake only OS discovery and a health endpoint."""
    import os, json, subprocess, sys, threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    root=Path(__file__).resolve().parents[2]
    if not (root/'.venv/Scripts/python.exe').is_file() or not (root/'frontend/dist/index.html').is_file():
        # Without both, start.ps1 runs the full first-run setup (fresh clones, CI).
        pytest.skip("needs a set-up checkout: .venv and a frontend build (run setup.ps1)")
    db=tmp_path/'library.db'; runtime=tmp_path/'desktop';runtime.mkdir()
    (runtime/'runtime.json').write_text(json.dumps({'root':'C:/old-app','port':1,'pid':999}))
    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers()
            self.wfile.write(json.dumps({'status':'ok','version':'test','database':str(db)}).encode())
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Health)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    port=server.server_address[1]
    venv_py=root/'.venv/Scripts/python.exe'
    exe=str(venv_py if venv_py.is_file() else Path(sys.executable))
    script=f'''
$ErrorActionPreference='Stop'
function Get-CimInstance {{
 param($ClassName,$Filter)
 [pscustomobject]@{{ExecutablePath='{exe}';CommandLine='"{exe}" -m uvicorn backend.app.main:app --host 127.0.0.1 --port {port}';ProcessId=12345;CreationDate=(Get-Date)}}
}}
function Start-Process {{throw 'Must reconnect without starting another server'}}
& '{root / 'start.ps1'}' -AutoPort -Background -NoBrowser
'''
    env={**os.environ,'STANLEY_RUNTIME_DIR':str(runtime),'STANLEY_DATABASE':str(db)}
    try:
        result=subprocess.run(['powershell.exe','-NoProfile','-Command',script],env=env,capture_output=True,text=True,timeout=90)
        assert result.returncode==0, result.stdout+result.stderr
        recovered=json.loads((runtime/'runtime.json').read_text(encoding='utf-8-sig'))
        assert recovered['port']==port and recovered['pid']==12345
        assert Path(recovered['root'])==root
        assert 'Opening Clipzzz' in result.stdout
    finally:server.shutdown();server.server_close()


def test_launcher_defines_window_check_before_use_and_checks_database_identity():
    root=Path(__file__).resolve().parents[2]
    text=(root/'start.ps1').read_text()
    assert text.index('function Test-NativeWindowRunning') < text.index('-not (Test-NativeWindowRunning)')
    assert 'GetFullPath($Health.database) -eq $ExpectedDatabase' in text
    assert 'Clipzzz\\source-desktop' in text
    assert '"--runtime-path"' in text

def test_restart_deferred_during_help_recording(tmp_path, monkeypatch):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "test.db", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "output", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        monkeypatch.setattr(client.app.state.support, "recording_active", lambda: True)
        result = client.get("/api/desktop/restart-readiness").json()
        assert result["safe"] is False and result["recording"] is True
