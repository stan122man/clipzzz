"""Black-box vertical-slice verification for Clipzzz Clip Studio.

The harness talks only to the localhost UI API, then opens SQLite read-only in a
fresh connection to verify durable state and the human-approval audit boundary.
Endpoint paths are command-line parameters so the test remains useful while the
backend routes are being assembled.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Mapping


PROFILE_ID = "profile-comedy"
COMPLETED = {"completed", "complete", "done", "succeeded", "success", "exported", "ready"}
FAILED = {"failed", "cancelled", "canceled"}


class SmokeFailure(RuntimeError):
    pass


def log(message: str) -> None:
    print(f"[smoke] {message}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_source(path: Path) -> tuple[int, int, str]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, sha256_file(path)


def record(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def first(value: Mapping[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in value and value[name] is not None:
            return value[name]
    return default


def items(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        nested = first(value, "items", "results", "data", default=[])
        return nested if isinstance(nested, list) else []
    return []


def unwrap(payload: Any) -> dict[str, Any]:
    envelope = record(payload)
    data = envelope.get("data")
    return record(data) if isinstance(data, Mapping) else envelope


def status_of(value: Mapping[str, Any]) -> str:
    return str(first(value, "status", "state", default="")).strip().lower()


def as_float(value: Any, fallback: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def recursively_find(value: Any, keys: Iterable[str]) -> Any:
    wanted = set(keys)
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in wanted and child not in (None, ""):
                return child
        for child in value.values():
            found = recursively_find(child, wanted)
            if found not in (None, ""):
                return found
    elif isinstance(value, list):
        for child in value:
            found = recursively_find(child, wanted)
            if found not in (None, ""):
                return found
    return None


class ApiClient:
    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout

    def request(self, method: str, endpoint: str, body: Any = None) -> Any:
        url = urllib.parse.urljoin(self.base_url, endpoint.lstrip("/"))
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                content_type = response.headers.get("Content-Type", "")
                if not raw:
                    return {}
                if "json" in content_type.lower() or raw.lstrip().startswith((b"{", b"[")):
                    return json.loads(raw.decode("utf-8-sig"))
                return raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace")
            raise SmokeFailure(f"{method} {url} returned HTTP {exc.code}: {details[:2000]}") from exc
        except urllib.error.URLError as exc:
            raise SmokeFailure(f"Could not reach {url}: {exc.reason}") from exc


def endpoint(template: str, candidate_id: str) -> str:
    return template.format(candidate_id=urllib.parse.quote(candidate_id, safe=""))


def bootstrap_collections(payload: Any) -> tuple[dict[str, Any], list[Any], list[Any], list[Any], list[Any]]:
    root = unwrap(payload)
    sources = items(root.get("sources"))
    candidates = items(first(root, "candidates", "review_queue", default=[]))
    jobs = items(first(root, "jobs", "processing_jobs", default=[]))
    exports = items(first(root, "exports", "export_jobs", default=[]))
    return root, sources, candidates, jobs, exports


def source_matches(value: Any, source_id: str | None, source: Path) -> bool:
    entry = record(value)
    if source_id and str(first(entry, "id", "source_id", default="")) == source_id:
        return True
    path = str(first(entry, "path", "original_path", default=""))
    if path:
        try:
            return Path(path).resolve() == source
        except OSError:
            pass
    return str(first(entry, "filename", "name", default="")).lower() == source.name.lower()


def candidate_source_id(value: Any) -> str:
    entry = record(value)
    source = record(entry.get("source"))
    return str(first(entry, "source_id", "sourceId", default=first(source, "id", "source_id", default="")))


def candidate_id_of(value: Any) -> str:
    entry = record(value)
    return str(first(entry, "id", "candidate_id", default=""))


def default_database_path() -> Path:
    explicit = os.getenv("STANLEY_DATABASE")
    if explicit:
        return Path(explicit).expanduser().resolve()
    data_dir = os.getenv("STANLEY_DATA_DIR")
    if data_dir:
        return (Path(data_dir).expanduser().resolve() / "stanley.db")
    local_app_data = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return local_app_data / "Clipzzz" / "source-data" / "stanley.db"


def candidate_times(detail: Mapping[str, Any], timeline: Mapping[str, Any]) -> tuple[float, float]:
    start = first(timeline, "clip_start", "clipStart", "start")
    end = first(timeline, "clip_end", "clipEnd", "end")
    if start is None:
        start = first(detail, "start", "start_time", "clip_start")
    if end is None:
        end = first(detail, "end", "end_time", "clip_end")
    if start is None and detail.get("start_ms") is not None:
        start = as_float(detail["start_ms"]) / 1000
    if end is None and detail.get("end_ms") is not None:
        end = as_float(detail["end_ms"]) / 1000
    start_value, end_value = as_float(start), as_float(end)
    if end_value <= start_value:
        raise SmokeFailure("Candidate detail did not contain a valid timeline or start/end range")
    return start_value, end_value


def word_for_timeline(value: Any, index: int) -> dict[str, Any] | None:
    word = record(value)
    text = str(first(word, "text", "word", "value", default="")).strip()
    if not text:
        return None
    start = first(word, "start", "start_time")
    end = first(word, "end", "end_time")
    if start is None and word.get("start_ms") is not None:
        start = as_float(word["start_ms"]) / 1000
    if end is None and word.get("end_ms") is not None:
        end = as_float(word["end_ms"]) / 1000
    start_value = as_float(start)
    end_value = max(start_value, as_float(end, start_value))
    return {
        "id": str(first(word, "id", "word_id", default=f"smoke-word-{index}")),
        "text": text,
        "originalText": str(first(word, "originalText", "original_text", default=text)),
        "start": start_value,
        "end": end_value,
        "lineBreakAfter": bool(first(word, "lineBreakAfter", "line_break_after", default=False)),
        **({"confidence": as_float(word["confidence"])} if word.get("confidence") is not None else {}),
    }


def edited_timeline(detail_payload: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    envelope = unwrap(detail_payload)
    detail = record(first(envelope, "candidate", default=envelope))
    timeline = record(first(detail, "timeline", "edit_timeline", default={}))
    start, end = candidate_times(detail, timeline)
    duration = end - start
    trim_each_side = min(0.5, max(0.05, duration * 0.05))
    new_start = round(start + trim_each_side, 3)
    new_end = round(end - trim_each_side, 3)
    if new_end - new_start < 0.1:
        raise SmokeFailure("Candidate is too short to apply the required trim edit")

    transcript = record(detail.get("transcript"))
    raw_words = items(first(record(timeline.get("captions")), "words", default=[]))
    if not raw_words:
        raw_words = items(first(detail, "words", default=transcript.get("words", [])))
    words = [normalized for index, value in enumerate(raw_words) if (normalized := word_for_timeline(value, index))]
    if not words:
        raise SmokeFailure("Candidate detail has no word-timed captions to edit")

    correction_index = next((index for index, word in enumerate(words) if word["text"].lower().strip(".,!?:;") == "jamie"), 0)
    original_caption = words[correction_index]["text"]
    corrected_caption = original_caption.upper()
    if corrected_caption == original_caption:
        corrected_caption = f"{original_caption}!"
    words[correction_index]["text"] = corrected_caption
    words[correction_index]["lineBreakAfter"] = True

    captions = record(timeline.get("captions"))
    style = record(captions.get("style"))
    normalized_style = {
        "fontFamily": str(first(style, "fontFamily", "font_family", default="Arial Black")),
        "fontSize": as_float(first(style, "fontSize", "font_size", default=54)),
        "color": str(first(style, "color", default="#ffffff")),
        "highlightColor": str(first(style, "highlightColor", "highlight_color", default="#b8ff3d")),
        "outlineColor": str(first(style, "outlineColor", "outline_color", default="#101319")),
        "verticalPosition": as_float(first(style, "verticalPosition", "vertical_position", default=72)),
        "uppercase": bool(first(style, "uppercase", default=False)),
    }
    keyframe_time = round(new_start + min(0.25, (new_end - new_start) / 2), 3)
    edited = {
        "clip_start": new_start,
        "clip_end": new_end,
        "layout": "center",
        "crop": {"x": 0.62, "y": 0.44, "zoom": 1.25},
        "crop_keyframes": [
            {"id": "smoke-crop-keyframe", "time": keyframe_time, "x": 0.62, "y": 0.44, "zoom": 1.25}
        ],
        "volume": 0.95,
        "captions": {"words": words, "style": normalized_style},
        "keep_pauses": True,
    }
    expected = {
        "clip_start": new_start,
        "clip_end": new_end,
        "corrected_caption": corrected_caption,
        "corrected_word_id": words[correction_index]["id"],
        "crop": edited["crop"],
    }
    return edited, expected


def ffprobe_export(path: Path, executable: str) -> dict[str, Any]:
    result = subprocess.run(
        [executable, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        shell=False,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SmokeFailure(f"ffprobe failed for export: {result.stderr.strip()}")
    try:
        probe = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise SmokeFailure("ffprobe returned invalid JSON for export") from exc
    video = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "video"), None)
    audio = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "audio"), None)
    if not video or video.get("codec_name") != "h264":
        raise SmokeFailure(f"Export video codec is not H.264: {None if not video else video.get('codec_name')}")
    if int(video.get("width", 0)) != 1080 or int(video.get("height", 0)) != 1920:
        raise SmokeFailure(f"Export dimensions are not 1080x1920: {video.get('width')}x{video.get('height')}")
    if not audio or audio.get("codec_name") != "aac":
        raise SmokeFailure(f"Export audio codec is not AAC: {None if not audio else audio.get('codec_name')}")
    return {
        "video_codec": video["codec_name"],
        "audio_codec": audio["codec_name"],
        "width": int(video["width"]),
        "height": int(video["height"]),
        "duration": as_float(record(probe.get("format")).get("duration")),
    }


def table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def database_export_path(database: Path, candidate_id: str) -> Path | None:
    if not database.exists():
        return None
    with sqlite3.connect(str(database), timeout=10) as connection:
        connection.row_factory = sqlite3.Row
        if not table_exists(connection, "exports"):
            return None
        row = connection.execute(
            "SELECT output_path FROM exports WHERE candidate_id=? ORDER BY created_at DESC LIMIT 1", (candidate_id,)
        ).fetchone()
        return Path(row["output_path"]) if row and row["output_path"] else None


def assert_persistence(
    database: Path,
    source: Path,
    source_id: str,
    candidate_id: str,
    expected: Mapping[str, Any],
) -> dict[str, Any]:
    if not database.exists():
        raise SmokeFailure(f"SQLite database not found at {database}; pass --database or --skip-db-reopen")

    def inspect() -> dict[str, Any]:
        with sqlite3.connect(str(database), timeout=30) as connection:
            connection.row_factory = sqlite3.Row
            required = {"sources", "clip_candidates", "edit_timelines", "review_decisions", "exports"}
            missing = sorted(table for table in required if not table_exists(connection, table))
            if missing:
                raise SmokeFailure(f"Persistence database is missing tables: {', '.join(missing)}")
            source_row = connection.execute(
                "SELECT * FROM sources WHERE id=? OR original_path=? ORDER BY id=? DESC LIMIT 1",
                (source_id, str(source), source_id),
            ).fetchone()
            if not source_row:
                raise SmokeFailure("Imported source was not present after reopening SQLite")
            candidate_row = connection.execute("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,)).fetchone()
            if not candidate_row:
                raise SmokeFailure("Candidate was not present after reopening SQLite")
            timeline_row = connection.execute("SELECT * FROM edit_timelines WHERE candidate_id=?", (candidate_id,)).fetchone()
            if not timeline_row:
                raise SmokeFailure("Edited timeline was not present after reopening SQLite")
            timeline = json.loads(timeline_row["data_json"])
            if abs(as_float(timeline.get("clip_start")) - as_float(expected["clip_start"])) > 0.002:
                raise SmokeFailure("Persisted trim start does not match the smoke edit")
            if abs(as_float(timeline.get("clip_end")) - as_float(expected["clip_end"])) > 0.002:
                raise SmokeFailure("Persisted trim end does not match the smoke edit")
            crop = record(timeline.get("crop"))
            if abs(as_float(crop.get("zoom")) - as_float(record(expected["crop"]).get("zoom"))) > 0.001:
                raise SmokeFailure("Persisted crop/zoom does not match the smoke edit")
            persisted_words = items(record(timeline.get("captions")).get("words"))
            corrected = next(
                (record(word) for word in persisted_words if str(record(word).get("id")) == expected["corrected_word_id"]),
                None,
            )
            if not corrected or corrected.get("text") != expected["corrected_caption"] or not corrected.get("lineBreakAfter"):
                raise SmokeFailure("Persisted caption correction or line break does not match the smoke edit")
            approval = connection.execute(
                "SELECT * FROM review_decisions WHERE candidate_id=? AND decision='approved' ORDER BY created_at DESC LIMIT 1",
                (candidate_id,),
            ).fetchone()
            if not approval:
                raise SmokeFailure("No durable human approval decision was recorded")
            if approval["actor_type"] != "human_ui":
                raise SmokeFailure(f"Approval actor must be human_ui, got {approval['actor_type']!r}")
            export = connection.execute(
                "SELECT * FROM exports WHERE candidate_id=? ORDER BY created_at DESC LIMIT 1", (candidate_id,)
            ).fetchone()
            if not export or status_of(dict(export)) not in COMPLETED:
                raise SmokeFailure("Completed export row was not durable after reopening SQLite")
            return {
                "source_id": source_row["id"],
                "candidate_id": candidate_row["id"],
                "timeline_revision": timeline_row["current_revision"],
                "approval_actor": approval["actor_type"],
                "export_path": export["output_path"],
            }

    first_read = inspect()
    # inspect() closes its connection. A second independent open proves that the
    # project is not merely surviving in a service object or connection cache.
    second_read = inspect()
    if first_read != second_read:
        raise SmokeFailure("Persistence values changed between independent database opens")
    return second_read


def matching_export(exports: list[Any], candidate_id: str, export_id: str | None) -> dict[str, Any]:
    for value in reversed(exports):
        entry = record(value)
        if export_id and str(first(entry, "id", "export_id", "job_id", default="")) == export_id:
            return entry
        if str(first(entry, "candidate_id", "candidateId", default="")) == candidate_id:
            return entry
    return {}


def run(args: argparse.Namespace) -> dict[str, Any]:
    source = args.fixture.expanduser().resolve(strict=True)
    if source.suffix.lower() != ".mp4":
        raise SmokeFailure("The smoke fixture must be an MP4")
    sidecar = source.with_suffix(".transcript.json")
    if not sidecar.exists():
        log(f"No deterministic sidecar found at {sidecar}; the configured local transcription provider will be used")
    database = args.database.expanduser().resolve() if args.database else default_database_path()
    before = snapshot_source(source)
    log(f"Source baseline SHA-256 {before[2]} and mtime_ns {before[1]}")

    client = ApiClient(args.base_url, timeout=min(args.timeout, 60))
    ready_deadline = time.monotonic() + args.ready_timeout
    while True:
        try:
            initial_bootstrap = client.request("GET", args.bootstrap_endpoint)
            break
        except SmokeFailure:
            if time.monotonic() >= ready_deadline:
                raise
            time.sleep(args.poll_interval)

    root, initial_sources, initial_candidates, initial_jobs, _ = bootstrap_collections(initial_bootstrap)
    profiles = items(root.get("profiles"))
    known_profiles = {str(first(record(profile), "id", "profile_id", default="")) for profile in profiles}
    if profiles and args.profile_id not in known_profiles:
        raise SmokeFailure(f"Configured profile {args.profile_id!r} is not present in bootstrap")

    preexisting_source_ids = {
        str(first(record(value), "id", "source_id", default=""))
        for value in initial_sources
        if source_matches(value, None, source)
    }
    preexisting_candidate_ids = {
        candidate_id_of(value)
        for value in initial_candidates
        if candidate_source_id(value) in preexisting_source_ids
    }
    preexisting_job_ids = {
        str(first(record(value), "id", "job_id", default="")) for value in initial_jobs
    }
    preexisting_candidate_ids.discard("")
    preexisting_job_ids.discard("")

    log("Importing generated local MP4 through the application API")
    imported = client.request(
        "POST",
        args.import_endpoint,
        {"path": str(source), "profile_id": args.profile_id},
    )
    imported_root = unwrap(imported)
    duplicate_import = bool(first(imported_root, "duplicate", "already_exists", default=False))
    if duplicate_import and preexisting_source_ids and not args.allow_existing:
        raise SmokeFailure(
            "This exact fixture was already imported before the run. Refusing to use its old candidates; "
            "run scripts/run_smoke.ps1 for a content-unique fixture or use an isolated STANLEY_DATA_DIR."
        )
    imported_source = record(first(imported_root, "source", default=imported_root.get("data", {})))
    source_id = str(first(imported_source, "id", "source_id", default=""))
    if not source_id:
        source_id = str(recursively_find(imported, ("source_id",)))
        if source_id == "None":
            source_id = ""

    # Normal imports prepare the transcript only. Exercise deterministic candidate
    # generation explicitly instead of requesting Auto Clip from an AI account.
    import_job_id = record(imported_root.get("job")).get("id")
    generated = False
    log(f"Waiting for transcript processing and at least {args.min_candidates} fresh candidates")
    deadline = time.monotonic() + args.timeout
    candidates: list[Any] = []
    latest_bootstrap: Any = initial_bootstrap
    while time.monotonic() < deadline:
        latest_bootstrap = client.request("GET", args.bootstrap_endpoint)
        _, sources, all_candidates, jobs, _ = bootstrap_collections(latest_bootstrap)
        matching_source = next((record(item) for item in sources if source_matches(item, source_id or None, source)), None)
        if matching_source and not source_id:
            source_id = str(first(matching_source, "id", "source_id", default=""))
        relevant_jobs = [
            record(job)
            for job in jobs
            if str(first(record(job), "id", "job_id", default="")) not in preexisting_job_ids
            and (not source_id or str(first(record(job), "source_id", "sourceId", default="")) == source_id)
        ]
        failed_jobs = [job for job in relevant_jobs if status_of(job) in FAILED]
        if failed_jobs:
            details = "; ".join(str(first(job, "error", "message", "detail", default=status_of(job))) for job in failed_jobs)
            raise SmokeFailure(f"Processing job failed: {details}")
        if source_id and not generated and any(
            status_of(job) in COMPLETED and (not import_job_id or job.get("id") == import_job_id)
            for job in relevant_jobs
        ):
            log("Generating local candidates from the processed transcript")
            client.request("POST", f"/api/sources/{source_id}/candidates/generate", {"profile_id": args.profile_id})
            generated = True
            continue
        candidates = [
            candidate
            for candidate in all_candidates
            if (not source_id or candidate_source_id(candidate) == source_id)
            and (args.allow_existing or candidate_id_of(candidate) not in preexisting_candidate_ids)
        ]
        if len(candidates) >= args.min_candidates:
            break
        time.sleep(args.poll_interval)
    if len(candidates) < args.min_candidates:
        freshness = ""
        if preexisting_source_ids and not args.allow_existing:
            freshness = (
                " This fixture was already present before the run; old candidates were deliberately ignored. "
                "Use an isolated STANLEY_DATA_DIR or generate a unique fixture variant."
            )
        raise SmokeFailure(
            f"Timed out waiting for {args.min_candidates} fresh candidates (found {len(candidates)}). "
            "Ensure the backend pipeline is running and set STANLEY_ALLOW_SIDECAR_TRANSCRIPTS=1 "
            f"to use the generated deterministic transcript.{freshness}"
        )
    if len(candidates) < 3:
        log("Candidate generation passed the minimum of two, but three or more candidates is preferred")

    candidate = max(candidates, key=lambda value: as_float(first(record(value), "overall_score", "score", default=0)))
    candidate_id = candidate_id_of(candidate)
    if not candidate_id:
        raise SmokeFailure("Candidate list item has no id")
    log(f"Editing candidate {candidate_id}")
    detail = client.request("GET", endpoint(args.candidate_endpoint, candidate_id))
    timeline, expected = edited_timeline(detail)
    client.request("PUT", endpoint(args.timeline_endpoint, candidate_id), timeline)

    # This route is intentionally the UI/service human boundary. The payload has
    # no actor field: the server must stamp `human_ui` itself and must not reuse an
    # agent tool that can manufacture human approval.
    log("Recording approval through the UI-only candidate status route")
    client.request("POST", endpoint(args.status_endpoint, candidate_id), {"status": "approved"})

    log("Queueing background export")
    export_response = client.request("POST", endpoint(args.export_endpoint, candidate_id), None)
    export_id_value = recursively_find(export_response, ("export_id", "job_id", "id"))
    export_id = str(export_id_value) if export_id_value not in (None, "") else None
    output_value = recursively_find(export_response, ("output_path", "outputPath"))
    output_path = Path(str(output_value)) if output_value else None

    log("Waiting for a completed export")
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        latest_bootstrap = client.request("GET", args.bootstrap_endpoint)
        _, _, current_candidates, jobs, exports = bootstrap_collections(latest_bootstrap)
        export_entry = matching_export(exports, candidate_id, export_id)
        export_status = status_of(export_entry)
        if export_status in FAILED:
            raise SmokeFailure(str(first(export_entry, "error", "message", default="Export failed")))
        job_entry = next(
            (
                record(job)
                for job in jobs
                if export_id
                and str(first(record(job), "id", "job_id", default="")) == export_id
            ),
            {},
        )
        if status_of(job_entry) in FAILED:
            raise SmokeFailure(str(first(job_entry, "error", "message", default="Export job failed")))
        path_value = first(export_entry, "output_path", "outputPath", "path")
        if path_value:
            output_path = Path(str(path_value))
        if output_path is None:
            output_path = database_export_path(database, candidate_id)
        candidate_state = next((record(value) for value in current_candidates if candidate_id_of(value) == candidate_id), {})
        completed = export_status in COMPLETED or status_of(job_entry) in COMPLETED or status_of(candidate_state) == "exported"
        if output_path and output_path.exists() and completed:
            break
        time.sleep(args.poll_interval)
    if not output_path or not output_path.exists():
        raise SmokeFailure("Timed out waiting for the export output path/file")

    probe = ffprobe_export(output_path, args.ffprobe)
    after = snapshot_source(source)
    if after != before:
        raise SmokeFailure(
            "Imported source changed during processing: "
            f"before(size={before[0]},mtime={before[1]},sha={before[2]}), "
            f"after(size={after[0]},mtime={after[1]},sha={after[2]})"
        )

    persistence: dict[str, Any]
    if args.skip_db_reopen:
        persistence = {"skipped": True, "database": str(database)}
    else:
        log(f"Closing and independently reopening SQLite twice at {database}")
        persistence = assert_persistence(database, source, source_id, candidate_id, expected)

    return {
        "ok": True,
        "source": str(source),
        "source_sha256_unchanged": before[2],
        "source_mtime_ns_unchanged": before[1],
        "source_id": source_id,
        "candidate_id": candidate_id,
        "fresh_candidate_count": len(candidates),
        "timeline_edit": expected,
        "export": {"path": str(output_path), **probe},
        "persistence": persistence,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True, help="Generated rights-cleared MP4")
    parser.add_argument("--base-url", default=os.getenv("STANLEY_BASE_URL", "http://127.0.0.1:8765"))
    parser.add_argument("--database", type=Path, help="SQLite path; defaults to STANLEY_DATABASE/STANLEY_DATA_DIR/AppData")
    parser.add_argument("--profile-id", default=PROFILE_ID)
    parser.add_argument("--ffprobe", default=os.getenv("STANLEY_FFPROBE", "ffprobe"))
    parser.add_argument("--timeout", type=float, default=900, help="Processing/export timeout in seconds")
    parser.add_argument("--ready-timeout", type=float, default=30, help="API startup wait in seconds")
    parser.add_argument("--poll-interval", type=float, default=1)
    parser.add_argument("--min-candidates", type=int, default=2, help="Fresh candidates required; must be at least 2")
    parser.add_argument(
        "--allow-existing",
        action="store_true",
        help="Allow candidates that existed before import (off by default so stale data cannot mask a failed pipeline)",
    )
    parser.add_argument("--skip-db-reopen", action="store_true", help="Skip direct durable-state verification")
    parser.add_argument("--bootstrap-endpoint", default="/api/bootstrap")
    parser.add_argument("--import-endpoint", default="/api/sources/import")
    parser.add_argument("--candidate-endpoint", default="/api/candidates/{candidate_id}")
    parser.add_argument("--timeline-endpoint", default="/api/candidates/{candidate_id}/timeline")
    parser.add_argument("--status-endpoint", default="/api/candidates/{candidate_id}/status")
    parser.add_argument("--export-endpoint", default="/api/candidates/{candidate_id}/export")
    args = parser.parse_args(argv)
    if args.timeout <= 0 or args.ready_timeout <= 0 or args.poll_interval <= 0:
        parser.error("timeouts and poll interval must be positive")
    if args.min_candidates < 2:
        parser.error("--min-candidates must be at least 2")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        result = run(args)
    except (SmokeFailure, OSError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(f"SMOKE TEST FAILED: {exc}", file=sys.stderr, flush=True)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
