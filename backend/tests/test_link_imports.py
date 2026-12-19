"""Offline link import tests. Use only generated media and an isolated test database."""
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.agent_errors import public_agent_error
from backend.app.services.codex_agent import CodexAgent
from backend.app.services.link_imports import _assemble, _probe, _publish, _title
from backend.app.services.link_worker import LinkError, _friendly_error, normalize_link, public_address
from backend.app.services.media import sha256_file


VIDEO = "A-bc_123Zxy"
WATCH = "https://www.youtube.com/watch?v=" + VIDEO
DIRECT = "https://example.org/movie.mp4?signature=not-for-logs"


@pytest.mark.parametrize("value", [
    " youtube.com/watch?list=skip&v=A-bc_123Zxy&t=130 ",
    "https://youtu.be/A-bc_123Zxy?si=test", "https://www.youtube.com/shorts/A-bc_123Zxy",
    "https://m.youtube.com/live/A-bc_123Zxy?feature=share",
    "https://www.youtube-nocookie.com/embed/A-bc_123Zxy?start=89",
])
def test_public_youtube_share_urls_select_only_the_requested_video(value):
    assert normalize_link(value) == (WATCH, VIDEO)


@pytest.mark.parametrize("value", [
    "", "file:///C:/video.mov", "ftp://example.org/video", r"C:\video.mp4", "https://sign:in@example.org/a",
    "https://youtube.com/playlist?list=series", "https://www.youtube.com/@channel", "https://youtu.be/invalid",
    "http://127.1", "http://[::1]/foo", "http://[::ffff:127.0.0.1]", "http://192.168.0.1",
    "http://169.254.169.254", "https://localhost.", "https://camera.local/video", "https://0x7f000001",
    "https://2130706433", "http://server/video", "https://example.org:1234567/a",
    "https://example.org/\nhttps://example.org", "https://example.org/" + ("a" * 8192),
])
def test_bad_urls_are_rejected_before_a_worker_can_be_started(value):
    with pytest.raises(LinkError):
        normalize_link(value)


def test_signed_link_is_not_echoed_in_errors_and_only_public_addresses_are_allowed():
    assert normalize_link(DIRECT + "#frag") == (DIRECT, None)
    for reason in ["Sign in", "Unsupported URL", "DRM", "429", "Error"]:
        assert "not-for-logs" not in _friendly_error(RuntimeError(reason + " " + DIRECT))
    for address in ["::1", "::ffff:127.0.0.1", "10.1.2.3", "172.18.1.2", "127.0.0.1", "0.0.0.0",
                    "169.254.1.2", "fe80::1", "224.0.0.1", "localhost"]:
        assert not public_address(address)
    assert public_address("8.8.8.8")


def test_title_cannot_choose_a_path_or_overwrite_an_existing_video(tmp_path):
    title = _title('../../A:B? / [abcdefghijk] https://example.org/secret \u202e')
    assert title == "A B"
    original = tmp_path / (title + " [" + VIDEO + "].mp4")
    original.write_bytes(b"unchanged")
    new = tmp_path / "new.mp4"
    new.write_bytes(b"second")
    final = _publish(new, tmp_path, title, VIDEO)
    assert final.parent == tmp_path and final.stem.endswith("[" + VIDEO + "]")
    assert final != original and final.read_bytes() == b"second"
    assert original.read_bytes() == b"unchanged"


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg required for media fixtures")
    path = tmp_path_factory.mktemp("generated") / "short.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=256x144:rate=24", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", "1", "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(path)],
                   check=True)
    return path


@pytest.fixture
def studio(tmp_path, monkeypatch):
    cfg = AppConfig(data_dir=tmp_path, database_path=tmp_path / "test.db", cache_dir=tmp_path / "cache",
                    output_dir=tmp_path / "out", frontend_dist=tmp_path / "dist",
                    generated_images_dir=tmp_path / "images", automatic_library_backup_hours=0,
                    episode_library_dir=tmp_path / "video-drive" / "full ep")
    with TestClient(create_app(cfg)) as client:
        ops = client.app.state.operations
        # Keep real source registration, template snapshots and job creation.
        # Never send a test to a model or start an actual export.
        monkeypatch.setattr(ops.jobs, "_submit", lambda job_id: None)
        links = client.app.state.link_imports
        ids = ops.db.query_one(
            "SELECT id AS template_id,profile_id FROM clip_templates WHERE archived_at IS NULL LIMIT 1")
        assert links.directory == tmp_path / "video-drive" / "Clipzzz Imports"
        yield client, links, ops, dict(**ids, mode="auto", url=DIRECT)


def finish(client, payload):
    response = client.post("/api/link-imports", json=payload)
    assert response.status_code == 202, response.text
    task = response.json()
    assert "not-for-logs" not in response.text
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        task = client.get("/api/link-imports/" + task["id"]).json()
        if task["state"] not in ("working", "adding", "cancelling"):
            return task
        time.sleep(.03)
    pytest.fail(f"Transfer timed out at {task['stage']}")


def fake_media(monkeypatch, links, video):
    def fake_download(url, folder):
        assert url in (DIRECT, WATCH)
        links._report(title="Episode", received=video.stat().st_size, total=video.stat().st_size)
        shutil.copyfile(video, folder / "track0.bin")
    monkeypatch.setattr(links, "_download", fake_download)


@pytest.mark.parametrize("mode,target", [
    ("auto", "codex_auto_clip"), ("studio", "transcript"),
    ("auto_reframe", "auto_reframe"), ("caption", "caption_clip"),
])
def test_all_four_handoffs_share_real_library_and_job_paths(studio, video, monkeypatch, mode, target):
    client, links, ops, payload = studio
    fake_media(monkeypatch, links, video)
    payload["mode"] = mode
    if mode == "studio":
        payload.pop("template_id")
    task = finish(client, payload)
    assert task["state"] == "completed", task
    assert "not-for-logs" not in json.dumps(task)
    source = ops.media.read_source(task["sourceId"])
    path = Path(source["original_path"])
    assert path == links.directory / "Episode.mp4"
    assert path.read_bytes() == video.read_bytes()
    assert source["sha256"] == sha256_file(video)
    assert "not-for-logs" not in source["metadata_json"]
    job = ops.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (task["jobId"],))
    assert job["source_id"] == source["id"] and job["status"] == "queued"
    details = json.loads(job["payload_json"])
    assert details["target_stage"] == target
    assert details["profile_id"] == payload["profile_id"]
    if mode != "studio":
        assert details["template_snapshot"]["id"] == payload["template_id"]
    else:
        assert "template_snapshot" not in details
    assert list(links.directory.iterdir()) == [path]
    assert not ops.db.query_all("SELECT id FROM processing_jobs WHERE kind='export'")


def test_existing_youtube_source_reuses_verified_file_without_another_download_or_job(studio, video, monkeypatch):
    client, links, ops, payload = studio
    fake_media(monkeypatch, links, video)
    original = finish(client, {**payload, "url": "https://youtu.be/" + VIDEO + "?si=ignored"})
    path = Path(ops.media.read_source(original["sourceId"])["original_path"])
    assert path.stem.endswith("[" + VIDEO + "]")
    monkeypatch.setattr(links, "_download", lambda *_: pytest.fail("unnecessary download"))
    duplicate = finish(client, {**payload, "url": WATCH})
    assert duplicate["state"] == "duplicate" and duplicate["sourceId"] == original["sourceId"]
    assert len(ops.db.query_all("SELECT id FROM processing_jobs")) == 1
    assert list(links.directory.iterdir()) == [path]


def test_same_link_for_another_task_explains_busy_video_and_keeps_the_original_job(studio, video, monkeypatch):
    client, links, ops, payload = studio
    fake_media(monkeypatch, links, video)
    original = finish(client, {**payload, "url": WATCH})
    monkeypatch.setattr(links, "_download", lambda *_: pytest.fail("unnecessary download"))
    other = finish(client, {**payload, "url": WATCH, "mode": "studio"})
    assert other["state"] == "failed"
    assert "active Auto Clip job" in other["error"] and "Activity" in other["error"]
    assert "codex_auto_clip" not in other["error"] and payload["profile_id"] not in other["error"]
    assert ops.db.query_all("SELECT id, status FROM processing_jobs") == [{"id": original["jobId"], "status": "queued"}]
    assert len(list(links.directory.iterdir())) == 1
    ops.db.execute("UPDATE processing_jobs SET status='completed' WHERE id=?", (original["jobId"],))
    retry = finish(client, {**payload, "url": WATCH, "mode": "studio"})
    assert retry["state"] == "completed" and retry["sourceId"] == original["sourceId"]
    assert retry["jobId"] != original["jobId"]


def test_background_prompt_is_not_exposed_by_a_provider_error():
    echoed = "Invalid request: Auto Clip — Episode.mp4. Work only on source ID src-private. Private brand rules"
    message = public_agent_error(RuntimeError(echoed), provider="Claude")
    assert "Claude" in message and "Work only" not in message and "src-private" not in message
    assert public_agent_error("Please sign in again.") == "Please sign in again."


def test_youtube_auto_clip_keeps_the_actual_prompt_out_of_studio(studio, video, monkeypatch):
    client, links, ops, payload = studio
    fake_media(monkeypatch, links, video)
    task = finish(client, {**payload, "url": WATCH, "model": "claude-opus"})
    agent = CodexAgent(ops.config, ops)
    prompts = []
    route = "/api/agent/codex/sessions"

    async def fake_turn(session, model, text, *args, **kwargs):
        prompts.append(text)
        # Studio can load a conversation before the model has even replied.
        running = client.get(f"{route}/{session}")
        assert "Work only on" not in running.text and running.json()["activity_pending"] is True
        assert "Work only on" not in client.get(route).text
        agent._store_message(session, "assistant", [{"type": "text", "text": "Here are the clips."}])
        yield 'data: {"type":"done"}\n\n'

    monkeypatch.setattr(agent, "_claude_turn", fake_turn)
    result = agent.run_auto_clip(source_id=task["sourceId"], profile_id=payload["profile_id"],
                                 template_id=payload["template_id"], model="claude-opus", run_id=task["jobId"])
    sid = result["codex_session_id"]
    assert task["sourceId"] in prompts[0] and "get_moment_index" in prompts[0]
    saved = ops.db.query_one("SELECT title FROM agent_chat_sessions WHERE id=?", (sid,))
    row = ops.db.query_one("SELECT content_json FROM agent_chat_messages WHERE session_id=? AND role='user'", (sid,))
    assert saved["title"] == "Auto Clip · Episode"
    assert task["sourceId"] not in row["content_json"] and "get_moment_index" not in row["content_json"]
    chat = client.get(f"{route}/{sid}").json()
    assert chat["title"] == saved["title"]
    assert not chat.get("activity_pending")
    assert chat["messages"][0]["content"] == [{"type": "text", "activity": "auto_clip", "text": saved["title"]}]
    assert chat["messages"][1]["content"][0]["text"] == "Here are the clips."


def test_youtube_import_reuses_replay_data_but_never_caches_download_links(studio, video, monkeypatch):
    client, links, ops, payload = studio
    monkeypatch.setattr(links.youtube, "current", lambda: ("test", Path("downloader.exe")))
    monkeypatch.setattr(links.youtube, "ensure", lambda _report: None)
    monkeypatch.setattr(links.youtube, "refresh", lambda **_: False)
    monkeypatch.setattr(links.youtube, "js_runtime", lambda _report: ("node", "node.exe"))

    def run(cmd, folder, *, stdin="", on_line=None):
        if "-J" in cmd:
            return 0, json.dumps({
                "id": VIDEO, "title": "Episode", "format_id": "18", "protocol": "https", "duration": 200,
                "url": DIRECT, "http_headers": {"Authorization": "not-for-logs"},
                "chapters": [{"start_time": 0, "end_time": 120, "title": "Opening", "url": DIRECT}],
                "heatmap": [{"start_time": 80, "end_time": 82, "value": .9, "url": DIRECT}],
            }), ""
        shutil.copyfile(video, folder / "track0.bin")
        return 0, "", ""

    monkeypatch.setattr(links, "_run_ytdlp", run)
    task = finish(client, {**payload, "url": WATCH})
    assert task["state"] == "completed", task
    signals = ops.episode_signals
    monkeypatch.setattr(signals, "_youtube", lambda *_: pytest.fail("redundant network call"))
    report = signals.highlights(task["sourceId"], cached_only=True)["youtube"]
    assert report["video_id"] == VIDEO
    assert report["replay_peaks"][0]["chapter"] == "Opening"
    assert "not-for-logs" not in json.dumps(signals._load(task["sourceId"]))
    assert "not-for-logs" not in json.dumps(task)


@pytest.mark.parametrize("prefix,activity,label", [
    ("Auto Clip", "auto_clip", "Auto Clip"), ("Moment index", "moment_index", "Find moments"),
])
def test_old_background_chats_are_safe_without_rewriting_history(studio, prefix, activity, label):
    client, _, ops, payload = studio
    agent = CodexAgent(ops.config, ops)
    prompt = f"{prefix} — Episode 2.1 [{VIDEO}].mp4. Work only on source ID src-private. Hidden brand rules"
    sid = agent._ensure_session(None, payload["profile_id"], payload["template_id"], "claude-opus", prompt)
    first = agent._store_message(sid, "user", [{"type": "text", "text": prompt}])
    agent._store_message(sid, "assistant", [{"type": "text", "text": "Finished."}])
    follow_up = "Auto Clip — can you give me another version?"
    agent._store_message(sid, "user", [{"type": "text", "text": follow_up}])
    route = "/api/agent/codex/sessions"
    for params in ({}, {"profile_id": payload["profile_id"]}):
        assert client.get(route, params=params).json()[0]["title"] == f"{label} · Episode 2.1"
    chat = client.get(f"{route}/{sid}").json()
    assert "src-private" not in json.dumps(chat) and "Hidden brand" not in json.dumps(chat)
    assert chat["title"] == f"{label} · Episode 2.1"
    assert chat["messages"][0]["content"][0]["activity"] == activity
    assert chat["messages"][1]["content"][0]["text"] == "Finished."
    assert chat["messages"][2]["content"][0]["text"] == follow_up
    assert "Hidden brand" in ops.db.query_one("SELECT content_json FROM agent_chat_messages WHERE id=?", (first,))["content_json"]


def test_studio_import_binds_the_ready_local_source_only_to_the_selected_page(studio, video, monkeypatch):
    client, links, ops, payload = studio
    fake_media(monkeypatch, links, video)
    result = finish(client, {**payload, "mode": "studio"})
    calls = []

    async def chat(self, **kwargs):
        calls.append(kwargs)
        yield 'data: {"type":"done"}\n\n'

    monkeypatch.setattr(CodexAgent, "chat_stream", chat)
    route = "/api/agent/codex/chat"
    query = {"message": "Find the intro", "profile_id": payload["profile_id"], "import_job_id": result["jobId"]}
    assert client.post(route, json=query).status_code == 409
    assert client.post(route, json={**query, "import_job_id": "missing"}).status_code == 404
    ops.db.execute("UPDATE processing_jobs SET status='completed' WHERE id=?", (result["jobId"],))
    assert client.post(route, json={**query, "profile_id": "another-page"}).status_code == 409
    assert not calls
    assert client.post(route, json=query).status_code == 200
    assert calls[0]["imported_source_id"] == result["sourceId"]
    assert calls[0]["message"] == query["message"] and "not-for-logs" not in str(calls)
    assert client.post(route, json={"message": "Ordinary chat", "profile_id": query["profile_id"]}).status_code == 200
    assert "imported_source_id" not in calls[1]


def test_failed_space_check_does_not_publish_partial_video(studio, monkeypatch):
    client, links, ops, payload = studio
    import backend.app.services.link_imports as module

    def no_space(folder, required=0):
        raise LinkError("Not enough disk space.")
    monkeypatch.setattr(module, "_check_space", no_space)
    task = finish(client, payload)
    assert task["state"] == "failed" and "disk space" in task["error"]
    assert not list(links.directory.iterdir())
    assert not ops.db.query_all("SELECT id FROM sources")


def test_identical_content_does_not_overwrite_or_replace_existing_user_media(studio, video, monkeypatch):
    client, links, ops, payload = studio
    fake_media(monkeypatch, links, video)
    path = ops.config.data_dir / "owned.mp4"
    shutil.copyfile(video, path)
    source, _ = ops.media.import_local_media(str(path))
    result = finish(client, payload)
    assert result["state"] == "duplicate" and result["sourceId"] == source["id"]
    assert not list(links.directory.iterdir())
    path.write_bytes(b"replaced by its owner")
    result = finish(client, payload)
    assert result["state"] == "failed" and "Relink" in result["error"]
    assert path.read_bytes() == b"replaced by its owner"
    assert not list(links.directory.iterdir())
    assert not ops.db.query_all("SELECT id FROM processing_jobs")


def test_separate_video_and_audio_tracks_are_joined_without_transcoding(video, tmp_path):
    for index, kind in enumerate(["v", "a"]):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-map", f"0:{kind}:0",
                        "-c", "copy", "-f", "mp4", str(tmp_path / f"track{index}.bin")], check=True)
    cfg = AppConfig(data_dir=tmp_path, database_path=tmp_path / "test.db", cache_dir=tmp_path / "cache",
                    output_dir=tmp_path / "out", frontend_dist=tmp_path / "dist")
    path = _assemble(tmp_path, cfg, lambda: False, lambda **updates: None)
    assert path.suffix == ".mp4"
    result = _probe(path, cfg, lambda: False)
    assert [s["codec_name"] for s in result["streams"]] == ["h264", "aac"]
    assert result["streams"][0]["width"] == 256


def test_inflight_transfer_blocks_restart_cancels_cleanly_and_never_runs_on_its_own(studio, monkeypatch):
    client, links, ops, payload = studio
    started = threading.Event()

    def download(_link, folder):
        (folder / "track0.bin.part").write_bytes(b"unfinished")
        links._report(received=10, total=100, speed=7)
        started.set()
        assert links._cancel.wait(10)
        links._report(received=30)

    monkeypatch.setattr(links, "_download", download)
    task = client.post("/api/link-imports", json=payload).json()
    assert started.wait(5)
    assert client.get("/api/desktop/restart-readiness").json()["safe"] is False
    assert client.get("/api/bootstrap").json()["activeLinkImportId"] == task["id"]
    url = "/api/link-imports/" + task["id"]
    assert client.get(url).json()["received"] == 10
    assert client.post("/api/link-imports", json=payload).status_code == 400
    assert client.post("/api/link-imports/not-a-task/cancel").status_code == 404
    assert client.post(url + "/cancel").json()["state"] == "cancelling"
    links._thread.join(4)
    assert client.get(url).json()["state"] == "cancelled"
    assert client.get("/api/desktop/restart-readiness").json()["safe"] is True
    assert not list(links.directory.iterdir())
    assert not ops.db.query_all("SELECT id FROM processing_jobs")
    assert not ops.db.query_all("SELECT id FROM sources")


def test_unsupported_link_invalid_destination_and_cross_site_requests_create_no_files(studio):
    client, links, ops, payload = studio
    for change in [{"url": "http://127.0.0.1/example"}, {"profile_id": "missing"}, {"template_id": "missing"}]:
        assert client.post("/api/link-imports", json={**payload, **change}).status_code == 400
    assert client.post("/api/link-imports", json={**payload, "mode": "export"}).status_code == 422
    assert client.post("/api/link-imports", json=payload, headers={"Origin": "https://example.org"}).status_code == 403
    assert not links.directory.exists()
    assert links.active_id() is None


def test_invalid_video_and_worker_errors_do_not_leave_files_or_leak_signed_urls(studio, monkeypatch):
    client, links, ops, payload = studio

    def failed(url, folder):
        (folder / "track0.bin").write_bytes(b"invalid video")
        raise RuntimeError("failed: " + url)
    monkeypatch.setattr(links, "_download", failed)
    task = finish(client, payload)
    assert task["state"] == "failed" and "not-for-logs" not in json.dumps(task)
    assert not list(links.directory.iterdir())
    monkeypatch.setattr(links, "_download", lambda url, folder: (folder / "track0.bin").write_bytes(b"<html>"))
    task = finish(client, payload)
    assert task["state"] == "failed" and "playable video" in task["error"]
    assert not list(links.directory.iterdir())
    assert not ops.db.query_all("SELECT id FROM sources")
