from __future__ import annotations

import base64
import io
import json
import logging
import math
import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from ..domain import validate_timeline
from .exports import _relative_cuts, _sequence_segments
from .image_maker_runner import ImageMakerRunner
from .image_library import ImageLibrary
from .image_references import reference_samples, extract_references


def clip_image_context(timeline: dict, source_duration: float, title: str, aspect: str, source_words: list | None = None) -> dict:
    # Read-only context validation must not be blocked by an unrelated unfinished
    # music or overlay edit. No paths from the browser are given to the model.
    fields = {k: timeline[k] for k in ("clip_start", "clip_end", "cuts", "camera_scenes",
              "scene_order", "captions", "output", "layout", "crop", "crop_keyframes") if k in timeline}
    valid = validate_timeline(fields, source_duration)
    segments = _sequence_segments(valid, _relative_cuts(valid))
    base = valid["clip_start"]
    captions = valid["captions"]
    spoken = captions.get("scriptWords", list({w["id"]: w for w in [*(source_words or []), *captions["words"]]}.values()))
    edits = {w["id"]: w for w in captions["words"]}
    spoken = list({w["id"]: w for w in [*spoken, *edits.values()]}.values())
    lines = []
    for start, end, output_start, _ in segments:
        words = sorted((w for w in spoken if w["end"] > base + start and w["start"] < base + end), key=lambda w: w["start"])
        # Keep every spoken word, including hidden captions. Never bridge removed
        # footage or reorder dialogue by its original episode timestamp.
        for w in words:
            at = output_start + max(0, w["start"] - base - start)
            lines.append(f"[{at:.3f}s] {w['text']}")
    transcript = "\n".join(lines)
    if len(transcript) > 800_000:
        raise ValueError("This transcript is too long for one image request. Use a shorter clip; nothing has been sent.")
    return {"title": title, "aspect": aspect, "duration": segments[-1][3] if segments else 0,
            "transcript": transcript, "word_count": len(lines),
            "timing": {"clip_start": timeline["clip_start"], "clip_end": timeline["clip_end"],
                       "cuts": timeline.get("cuts", []), "scene_order": timeline.get("scene_order", []),
                       "scenes": [{"id": s["id"], "start": s["start"], "end": s["end"]} for s in timeline.get("camera_scenes", [])]}}


def save_generated_image(item: dict, directory: Path, turn_id: str, index: int) -> Path:
    encoded = item.get("result", "")
    if not isinstance(encoded, str) or len(encoded) > 48 * 1024 * 1024:
        raise ValueError("The generated image was missing or too large.")
    if encoded.startswith("data:"):
        encoded = encoded.split(",", 1)[-1]
    data = base64.b64decode(encoded, validate=True)
    with Image.open(io.BytesIO(data)) as image:
        if image.format not in {"PNG", "JPEG", "WEBP"} or image.width * image.height > 40_000_000:
            raise ValueError("The image tool returned an unsupported image.")
        suffix = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[image.format]
        image.verify()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"ai-image-{turn_id}-{index}{suffix}"
    temporary = target.with_suffix(suffix + ".partial")
    try:
        temporary.write_bytes(data)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


class ImageMakerService:
    def __init__(self, ops):
        self.ops, self.db, self.config = ops, ops.db, ops.config
        self.library = ImageLibrary(self.config, self.db)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stanley-images")
        self.runners: dict[str, ImageMakerRunner] = {}
        self.lock = threading.Lock()
        self.db.execute("UPDATE image_maker_turns SET status='error', error='The server stopped. Completed images are kept; send a new request to continue.', progress='Interrupted' WHERE status IN ('queued','running')")
        self.archive_existing_images()

    def archive_existing_images(self):
        """Backfill completed images without touching clip revisions or assets."""
        rows = self.db.query_all("""SELECT t.id,t.candidate_id,t.images_json,c.title
            FROM image_maker_turns t JOIN clip_candidates c ON c.id=t.candidate_id
            WHERE t.status NOT IN ('queued','running') AND t.images_json!='[]'""")
        for row in rows:
            images = json.loads(row["images_json"])
            changed = False
            for image in images:
                try:
                    path = self.library.archive(row["candidate_id"], row["title"], Path(image["asset"]))
                    if image.get("saved_path") != str(path):
                        image["saved_path"] = str(path)
                        changed = True
                except (OSError, ValueError):
                    logging.getLogger(__name__).warning("Could not organise generated image %s; editor media is unchanged.", image.get("id"), exc_info=True)
            if changed:
                self.db.execute("UPDATE image_maker_turns SET images_json=? WHERE id=?", (json.dumps(images), row["id"]))

    def active_count(self):
        return self.db.query_one("SELECT COUNT(*) AS n FROM image_maker_turns WHERE status IN ('queued','running')")["n"]

    def history(self, candidate_id: str):
        rows = self.db.query_all("SELECT * FROM image_maker_turns WHERE candidate_id=? ORDER BY created_at,rowid", (candidate_id,))
        return [self.public(row) for row in rows]

    @staticmethod
    def public(row):
        context = json.loads(row["context_json"])
        return {k: row[k] for k in ("id", "candidate_id", "message", "status", "progress", "response", "error", "created_at")} | {
            "images": json.loads(row["images_json"]), "timing": context["timing"], "word_count": context["word_count"],
            "video_reference_count": len(context.get("video_samples", []))}

    def submit(self, candidate_id: str, message: str, timeline: dict, aspect: str, request_id: str,
               include_video: bool = False, source_time: float | None = None):
        existing = self.db.query_one("SELECT * FROM image_maker_turns WHERE id=?", (request_id,))
        if existing:
            if existing["candidate_id"] != candidate_id or existing["message"] != message:
                raise ValueError("That image request ID is already in use.")
            return self.public(existing)
        source = self.db.query_one("SELECT c.title,c.source_id,s.duration_ms FROM clip_candidates c JOIN sources s ON s.id=c.source_id WHERE c.id=?", (candidate_id,))
        if not source:
            raise ValueError("Clip not found.")
        source_words = []
        if "scriptWords" not in timeline.get("captions", {}):
            source_words = self.db.query_all("""SELECT w.id,w.text,w.start_ms/1000.0 AS start,w.end_ms/1000.0 AS end
                FROM transcript_words w JOIN transcripts t ON t.id=w.transcript_id
                WHERE t.source_id=? AND w.end_ms>? AND w.start_ms<? ORDER BY w.ordinal""",
                (source["source_id"], float(timeline.get("clip_start", 0))*1000, float(timeline.get("clip_end", 0))*1000))
        context = clip_image_context(timeline, source["duration_ms"] / 1000, source["title"], aspect, source_words)
        if include_video:
            context["video_samples"] = reference_samples(context["timing"] | {"camera_scenes": context["timing"]["scenes"]}, source_time)
        if self.active_count() >= 10:
            raise ValueError("The image queue is full. Wait for a request to finish.")
        try:
            self.db.insert("image_maker_turns", {"id": request_id, "candidate_id": candidate_id, "message": message,
                                               "context_json": json.dumps(context, ensure_ascii=False)})
        except sqlite3.IntegrityError:
            raise ValueError("This clip already has an image request running. Wait or stop it first.") from None
        self.pool.submit(self._run, request_id)
        return self.public(self.db.query_one("SELECT * FROM image_maker_turns WHERE id=?", (request_id,)))

    def cancel(self, candidate_id: str, turn_id: str):
        changed = self.db.execute("UPDATE image_maker_turns SET cancel_requested=1,status='cancelled',progress='Stopped' WHERE id=? AND candidate_id=? AND status IN ('queued','running')", (turn_id, candidate_id))
        if not changed:
            return
        with self.lock:
            runner = self.runners.get(turn_id)
        if runner:
            runner.cancel()

    def shutdown(self):
        with self.lock:
            runners = list(self.runners.values())
        for runner in runners:
            runner.cancel()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def _run(self, turn_id: str):
        row = self.db.query_one("SELECT * FROM image_maker_turns WHERE id=?", (turn_id,))
        if not row or row["cancel_requested"]:
            return
        context = json.loads(row["context_json"])
        prior = self.history(row["candidate_id"])
        history = [{"user": t["message"], "assistant": t["response"],
                    "images": [{"title": i["title"], "clip_time": i.get("clip_time")} for i in t["images"]]}
                   for t in prior if t["id"] != turn_id][-20:]
        refs = [Path(i["asset"]) for t in prior if t["id"] != turn_id for i in t["images"]][-5:]
        refs = [p for p in refs if p.is_file() and p.resolve().parent == (self.config.cache_dir / "broll").resolve()]
        from . import frontier_accounts, usage_analytics
        codex_env = frontier_accounts.codex_env_for_active_account(self.db, self.config)
        runner = ImageMakerRunner(self.config.cache_dir / "image-maker" / turn_id, env=codex_env)
        with self.lock:
            self.runners[turn_id] = runner
        images, errors = [], []
        planned = 0
        started = time.monotonic()
        token_usage: dict[str, int] = {}
        run_status = "completed"
        def emit(kind, value):
            nonlocal planned
            if kind == "progress":
                self.db.execute("UPDATE image_maker_turns SET progress=? WHERE id=? AND cancel_requested=0", (value, turn_id))
            elif kind == "plan":
                planned = len(value.get("images", []))
                self.db.execute("UPDATE image_maker_turns SET response=? WHERE id=? AND cancel_requested=0", (str(value.get("reply", ""))[:8000], turn_id))
            elif kind == "usage":
                for k, v in (value or {}).items():
                    if k == "context_tokens":
                        token_usage[k] = int(v or 0)
                    else:
                        token_usage[k] = int(token_usage.get(k, 0)) + int(v or 0)
            elif kind == "image_error":
                errors.append(value)
            elif kind == "image":
                if len(images) >= 5:
                    return
                spec = value["spec"]
                path = save_generated_image(value["item"], self.config.cache_dir / "broll", turn_id, len(images))
                at, duration = float(spec.get("clip_time", 0)), float(spec.get("duration", 3))
                if not math.isfinite(at) or not math.isfinite(duration):
                    at, duration = 0, 3
                images.append({"id": path.name, "asset": str(path), "url": f"/api/broll/{path.name}",
                               "title": str(spec.get("title", "Generated image"))[:160],
                               "clip_time": max(0, min(context["duration"] - .2, at)),
                               "duration": max(.2, min(10, duration))})
                try:
                    images[-1]["saved_path"] = str(self.library.archive(row["candidate_id"], context["title"], path))
                except (OSError, ValueError):
                    errors.append("The image is available in the editor, but its copy could not be saved in your images folder. Check free space and folder access; Clipzzz will retry on restart.")
                self.db.execute("UPDATE image_maker_turns SET images_json=? WHERE id=? AND cancel_requested=0", (json.dumps(images), turn_id))
        try:
            latest = self.db.query_one("SELECT cancel_requested FROM image_maker_turns WHERE id=?", (turn_id,))
            if not latest or latest["cancel_requested"]:
                run_status = "cancelled"
                return
            self.db.execute("UPDATE image_maker_turns SET status='running' WHERE id=? AND status='queued'", (turn_id,))
            context["reference_images"] = [{"index": i, "kind": "previous_generated_image"} for i in range(len(refs))]
            if context.get("video_samples"):
                emit("progress", "Capturing people and scenes from the clip…")
                source = self.db.query_one("SELECT s.* FROM sources s JOIN clip_candidates c ON c.source_id=s.id WHERE c.id=?", (row["candidate_id"],))
                frames = extract_references(source, context["video_samples"], runner.work_dir, self.config.ffmpeg_path, runner.cancelled.is_set)
                context["reference_images"] += [{"index": len(refs) + i, "kind": "video_screenshot", **sample}
                                                for i, sample in enumerate(context["video_samples"])]
                refs += frames
            runner.run(context, row["message"], history, refs, emit)
            if planned:
                self.db.execute("UPDATE image_maker_turns SET response=response || ? WHERE id=? AND cancel_requested=0", (f"\n\nCreated {len(images)} of {planned} images. Nothing has been added to your timeline.", turn_id))
            self.db.execute("UPDATE image_maker_turns SET status=?,progress='Finished',error=? WHERE id=? AND cancel_requested=0",
                            ("error" if errors else "complete", "\n".join(errors) or None, turn_id))
            if errors:
                run_status = "error"
        except Exception as exc:
            run_status = "cancelled" if runner.cancelled.is_set() else "error"
            from .agent_errors import public_agent_error
            self.db.execute("UPDATE image_maker_turns SET status='error',progress='Stopped',error=? WHERE id=? AND cancel_requested=0",
                            (public_agent_error(exc)[:1000], turn_id))
        finally:
            if token_usage:
                cand_row = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (row["candidate_id"],))
                acc = frontier_accounts.active_codex_account(self.db, self.config)
                usage_analytics.record_usage(
                    self.db,
                    provider="codex",
                    billing_mode="subscription",
                    account_label=str(acc.get("email") or acc.get("label") or "Default Codex"),
                    model="gpt-astra",
                    task_kind="image_maker",
                    profile_id=str(cand_row["profile_id"]) if cand_row else None,
                    candidate_id=row["candidate_id"],
                    duration_ms=int((time.monotonic() - started) * 1000),
                    status=run_status,
                    **token_usage,
                )
            # Clean up disposable per-turn work directory (screenshots & instructions).
            shutil.rmtree(runner.work_dir, ignore_errors=True)
            with self.lock:
                self.runners.pop(turn_id, None)
