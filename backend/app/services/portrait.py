"""Visual editing lab: bounded framing operations, revision-aware evidence and one worker."""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import logging
import secrets
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image, ImageDraw, ImageOps

from ..domain import seconds_to_ms
from .exports import build_ass_document, build_video_filter, _crop_from_frames
from .media import run_cancellable, CancelledError
from .timelines import TimelineError, RevisionConflict
from .agent_errors import public_agent_error

FRAMING_FIELDS = {"crop", "secondary_crop", "fit_crop", "layout", "keyframes", "motion_enabled"}
VISUAL_TOOLS = ["portrait_inspect", "portrait_view_scene", "portrait_set_framing", "portrait_review_scene", "portrait_track_subject", "portrait_focus_subject"]
DEFAULT_FRAMING_MODEL = "gpt-astra"
FRAMING_BATCH_SIZE = 8
FRAMING_BATCH_THRESHOLD = 10


def _dedupe_scene_keyframes(scenes: list[dict[str, Any]]) -> None:
    """Prevent adjacent scenes from colliding on a shared seam keyframe timestamp."""
    seen_times: set[int] = set()
    for scene in scenes:
        kfs = scene.get("keyframes")
        if not isinstance(kfs, list) or not kfs:
            continue
        start = float(scene["start"])
        end = float(scene["end"])
        valid_kfs = [kf for kf in kfs if isinstance(kf, dict) and "time" in kf]
        cleaned: list[dict[str, Any]] = []
        for kf in sorted(valid_kfs, key=lambda item: float(item["time"])):
            t = max(start, min(end, float(kf["time"])))
            bucket = seconds_to_ms(t)
            if bucket in seen_times:
                # Nudge inward by 2ms away from the shared seam so uniqueness holds without shifting framing.
                nudged = min(end, t + 0.002) if abs(t - start) <= abs(t - end) else max(start, t - 0.002)
                nudged_bucket = seconds_to_ms(nudged)
                if nudged_bucket in seen_times:
                    continue
                t = round(nudged, 4)
                bucket = nudged_bucket
            seen_times.add(bucket)
            cleaned.append({**kf, "time": t})
        scene["keyframes"] = cleaned


def framing_model(requested: str | None) -> str:
    """A chat's pass runs on the model selected there when visual framing supports it.

    Portrait framing currently runs on Claude Code or ChatGPT/Codex (the two
    MCP vision runners), so Gemini, Grok, and Local IDs safely fall back to
    DEFAULT_FRAMING_MODEL instead of being forwarded verbatim to Codex.
    """
    from . import model_catalog
    raw = str(requested or "").strip()
    if not raw or raw.startswith(("gemini:", "grok:", "local:")):
        return DEFAULT_FRAMING_MODEL
    catalog = model_catalog.catalog()
    if not catalog.is_supported(raw):
        return DEFAULT_FRAMING_MODEL
    upgraded = catalog.upgrade(raw)
    if upgraded.startswith(("gemini:", "grok:", "local:")):
        return DEFAULT_FRAMING_MODEL
    return upgraded


def signature(timeline: dict, scene: dict) -> str:
    value = {"scene": scene, "layout": timeline.get("layout"), "crop": timeline.get("crop"),
             "captions": timeline.get("captions"), "output": timeline.get("output"),
             "cuts": timeline.get("cuts"), "scene_order": timeline.get("scene_order")}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def materialized(timeline: dict) -> list[dict]:
    return copy.deepcopy(timeline.get("camera_scenes") or [{
        "id": "portrait-whole-clip", "start": timeline["clip_start"], "end": timeline["clip_end"],
        "crop": timeline["crop"], "source": "agent", "keyframes": timeline.get("crop_keyframes", []),
    }])


def proof_times(timeline: dict, scene: dict) -> list[float]:
    """Sample the visible portions only; deleted footage must not drive framing."""
    ranges = [(float(scene["start"]), float(scene["end"]))]
    for cut in timeline.get("cuts", []):
        remaining = []
        for start, end in ranges:
            if cut["end"] <= start or cut["start"] >= end:
                remaining.append((start, end))
            else:
                if cut["start"] > start: remaining.append((start, float(cut["start"])))
                if cut["end"] < end: remaining.append((float(cut["end"]), end))
        ranges = remaining
    total = sum(end - start for start, end in ranges)
    if total < .001: return []
    result = []
    for fraction in (.06, .5, .94):
        offset = total * fraction
        for start, end in ranges:
            if offset < end - start:
                result.append(start + offset); break
            offset -= end - start
    return result


class PortraitService:
    def __init__(self, ops):
        self.ops, self.db, self.config = ops, ops.db, ops.config
        self.root = self.config.cache_dir / "portrait-lab"
        self.root.mkdir(parents=True, exist_ok=True)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="portrait")
        self.closed = threading.Event()
        self.lock = threading.RLock()
        self.render_lock = threading.Lock()
        self.paused = False
        self._active_batch_scenes: dict[str, list[str]] = {}
        self._attention_cache: dict[str, tuple[int, dict[str, str], bool]] = {}
        self.db.execute("UPDATE portrait_jobs SET status='failed',error='Interrupted by restart. Saved edits are preserved; start a new pass.',stage='Interrupted' WHERE status IN ('running','queued')")

    def shutdown(self):
        self.closed.set()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def context(self, candidate_id: str):
        candidate, source = self.ops.timeline_service._candidate_context(candidate_id)
        timeline, revision = self.ops.timeline_service.get_or_create(candidate_id)
        if timeline.get("output", {}).get("format") != "portrait_9_16":
            raise TimelineError("Visual framing currently reviews 9:16 clips only; choose 9:16 in the full editor first.")
        return candidate, source, timeline, revision

    def allowed_layouts(self, candidate: dict, timeline: dict) -> list[str] | None:
        template_id = timeline.get("template_id") or candidate.get("template_id")
        if not template_id and candidate.get("profile_id"):
            prof = self.db.query_one("SELECT default_template_id FROM page_profiles WHERE id=?", (candidate["profile_id"],))
            template_id = prof["default_template_id"] if prof else None
        if not template_id:
            return None
        row = self.db.query_one("SELECT config_json FROM clip_templates WHERE id=?", (template_id,))
        if not row:
            return None
        try:
            layout_cfg = (json.loads(row["config_json"] or "{}") or {}).get("layout") or {}
        except (ValueError, TypeError):
            return None
        allowed = layout_cfg.get("allowed_modes")
        if not isinstance(allowed, list) or not allowed:
            return None
        result = [str(item) for item in allowed if isinstance(item, str)]
        default_mode = str(layout_cfg.get("mode") or "")
        if default_mode and default_mode not in result:
            result.insert(0, default_mode)
        return result or None

    @staticmethod
    def _reviewed_scenes(timeline: dict, signatures: dict[str, str]):
        """Only flag visible scenes still matching the reviewed picture."""
        if not signatures:
            return
        for scene in materialized(timeline):
            expected = signatures.get(scene["id"])
            if not expected or expected != signature(timeline, scene):
                continue
            times = proof_times(timeline, scene)
            if times:
                yield scene["id"], times[0]

    def review_points(self, candidate_id: str, timeline: dict) -> list[dict]:
        notes = {r["scene_id"]: r for r in self.db.query_all(
            "SELECT scene_id,signature,note FROM portrait_reviews WHERE candidate_id=? AND status='attention'",
            (candidate_id,),
        )}
        signatures = {key: item["signature"] for key, item in notes.items()}
        return [{"time": time, "note": notes[key]["note"]} for key, time in self._reviewed_scenes(timeline, signatures)]

    def flagged_candidates(self, rows: list[dict]) -> set[str]:
        """Show flags before opening a clip. Don't rescan timelines on each poll.

        A new review can change the flags without changing the edit revision.
        An edit can also invalidate a review without changing the review row.
        """
        flagged: set[str] = set()
        signatures: dict[str, dict[str, str]] = {}
        for row in rows:
            if not row["_attention"]:
                continue
            cid = row["id"]
            notes = json.loads(row["_attention"])
            with self.lock:
                cached = self._attention_cache.get(cid)
            if not cached or cached[:2] != (row["_timeline_revision"], notes):
                signatures[cid] = notes
            elif cached[2]:
                flagged.add(cid)
        missing = list(signatures)
        for offset in range(0, len(missing), 200):
            ids = missing[offset:offset + 200]
            for row in self.db.query_all(
                f"SELECT candidate_id,current_revision,data_json FROM edit_timelines WHERE candidate_id IN ({','.join('?' for _ in ids)})",
                tuple(ids),
            ):
                cid = row["candidate_id"]
                try:
                    current = any(self._reviewed_scenes(json.loads(row["data_json"]), signatures[cid]))
                except (ValueError, KeyError, TypeError, AttributeError):
                    # One unreadable edit must not prevent opening the library.
                    current = False
                with self.lock:
                    if len(self._attention_cache) >= 2000:
                        self._attention_cache.clear()
                    self._attention_cache[cid] = (row["current_revision"], signatures[cid], current)
                if current:
                    flagged.add(cid)
        return flagged

    def inspect(self, candidate_id: str) -> dict:
        candidate, source, timeline, revision = self.context(candidate_id)
        reviews = {r["scene_id"]: r for r in self.db.query_all("SELECT * FROM portrait_reviews WHERE candidate_id=?", (candidate_id,))}
        scenes = []
        for scene in materialized(timeline):
            samples = proof_times(timeline, scene)
            if not samples: continue
            review = reviews.get(scene["id"])
            current = bool(review and review["signature"] == signature(timeline, scene))
            excerpt = " ".join(w["text"] for w in timeline.get("captions", {}).get("words", [])
                               if scene["start"] <= float(w["start"]) < scene["end"])
            scenes.append({**scene, "proof_times": samples, "signature": signature(timeline, scene), "excerpt": excerpt[:1800],
                           "review": review["status"] if current else "unreviewed",
                           "note": review["note"] if current else "Not visually checked for this framing."})
        profile = self.db.query_one("SELECT name,config_json FROM page_profiles WHERE id=?", (candidate["profile_id"],)) or {}
        rubric = json.loads(profile.get("config_json") or "{}").get("style_rubric", "")
        pref = self.db.query_one("SELECT instructions FROM portrait_preferences WHERE profile_id=?", (candidate["profile_id"],))
        allowed = self.allowed_layouts(candidate, timeline)
        return {"candidate_id": candidate_id, "title": candidate["title"], "source_id": source["id"],
                "source_width": source["width"], "source_height": source["height"],
                "source_name": source["filename"], "profile_name": profile.get("name", "Saved show"), "profile_id": candidate["profile_id"], "revision": revision,
                "clip_start": timeline["clip_start"], "clip_end": timeline["clip_end"], "scenes": scenes,
                "layout": timeline["layout"], "allowed_layouts": allowed, "style_rubric": str(rubric)[:6000], "preferences": pref["instructions"] if pref else "",
                "media_url": f"/api/sources/{source['id']}/media?proxy=true"}

    def _scene(self, timeline: dict, scene_id: str) -> dict:
        scene = next((s for s in materialized(timeline) if s["id"] == scene_id), None)
        if scene is None:
            raise TimelineError("Scene is no longer in this clip. Reload the review.")
        return scene

    def set_framing(self, candidate_id: str, scene_ids: list[str], framing: dict, revision: int, actor="human_ui"):
        if not scene_ids or len(scene_ids) > 100 or len(set(scene_ids)) != len(scene_ids):
            raise TimelineError("Choose 1–100 distinct scenes.")
        if not framing or set(framing) - FRAMING_FIELDS:
            raise TimelineError("Framing-only edits cannot change timing, words, audio or other timeline fields.")
        if framing.get("layout") not in (None, "center", "background", "split_50_50", "show_stack"):
            raise TimelineError("Choose Fill, Fit, Split or the saved show stack.")
        if len(framing.get("keyframes", [])) > 400:
            raise TimelineError("Too many tracking points.")
        with self.lock:
            candidate, _, timeline, current = self.context(candidate_id)
            if current != revision:
                raise RevisionConflict("The clip changed. Reload before applying framing.")
            if actor == "agent" and framing.get("layout"):
                allowed = self.allowed_layouts(candidate, timeline)
                if allowed and framing["layout"] not in allowed:
                    raise TimelineError(f"Layout '{framing['layout']}' is not allowed on this brand template. Allowed layouts: {', '.join(allowed)}.")
            scenes = materialized(timeline)
            if set(scene_ids) - {s["id"] for s in scenes}:
                raise TimelineError("A selected scene is no longer available.")
            for scene in scenes:
                if scene["id"] in scene_ids:
                    scene.update(copy.deepcopy(framing))
                    if "crop" in framing and "keyframes" not in framing:
                        scene["keyframes"] = []  # a deliberate new static composition replaces old movement
                    if "keyframes" in framing:
                        if not isinstance(framing["keyframes"], list) or any(
                            not isinstance(k, dict) or "time" not in k for k in framing["keyframes"]
                        ):
                            raise TimelineError("Tracking points must be objects with a numeric time.")
                        try:
                            out_of_bounds = any(not scene["start"] <= float(k["time"]) <= scene["end"] for k in framing["keyframes"])
                        except (TypeError, ValueError) as exc:
                            raise TimelineError("Tracking point times must be numbers.") from exc
                        if out_of_bounds:
                            raise TimelineError("Tracking points must remain inside the chosen shot.")
                    scene["source"] = "agent" if actor == "agent" else "manual"
            _dedupe_scene_keyframes(scenes)
            _, updated = self.ops.timeline_service.save(candidate_id, {**timeline, "camera_scenes": scenes, "crop_keyframes": []},
                actor=actor, expected_revision=revision, reason="Visual framing: framing only", crop_keyframe_source="agent" if actor == "agent" else "manual")
        return {"revision": updated, "changed_scene_ids": scene_ids}

    def review(self, candidate_id: str, scene_id: str, status: str, note: str, revision: int, actor="human_ui", job_id=None):
        if status not in {"checked", "attention"} or not note.strip():
            raise TimelineError("A visual review needs a status and a short reason.")
        with self.lock:
            _, _, timeline, current = self.context(candidate_id)
            if revision != current:
                raise RevisionConflict("The framing changed. Look at the latest version before reviewing.")
            scene = self._scene(timeline, scene_id)
            sig = signature(timeline, scene)
            if job_id:
                seen = self.db.query_one("SELECT signature FROM portrait_seen WHERE job_id=? AND scene_id=?", (job_id, scene_id))
                if not seen or seen["signature"] != sig:
                    raise TimelineError("View the latest portrait result before marking this scene checked.")
            self.db.execute("INSERT INTO portrait_reviews(candidate_id,scene_id,signature,status,note,actor) VALUES (?,?,?,?,?,?) ON CONFLICT(candidate_id,scene_id) DO UPDATE SET signature=excluded.signature,status=excluded.status,note=excluded.note,actor=excluded.actor,updated_at=CURRENT_TIMESTAMP",
                            (candidate_id, scene_id, sig, status, note[:1200], actor))
        return {"scene_id": scene_id, "status": status}

    def frame(self, candidate_id: str, scene_id: str, timestamp: float, kind: str, revision: int) -> Path:
        _, source, timeline, current = self.context(candidate_id)
        if revision != current:
            raise RevisionConflict("The clip changed. Reload its visual proof.")
        scene = self._scene(timeline, scene_id)
        if kind not in {"source", "portrait"} or not scene["start"] <= timestamp < scene["end"]:
            raise TimelineError("Choose a frame inside the selected scene.")
        media = Path(source.get("proxy_path") or source["original_path"])
        if not media.is_file(): media = Path(source['original_path'])
        if not media.is_file():
            raise TimelineError("This episode's preview is missing.")
        stamp = media.stat()
        key = hashlib.sha256(f"portrait-proof-v2:{candidate_id}:{revision}:{timestamp:.4f}:{kind}:{stamp.st_size}:{stamp.st_mtime_ns}".encode()).hexdigest()
        output = self.root / f"{key}.jpg"
        with self.render_lock:
            if output.is_file():
                return output
            cmd = [self.config.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y", "-threads", "2", "-ss", str(timestamp), "-i", str(media)]
            ass: Path | None = None
            script: Path | None = None
            if kind == "portrait":
                sample = copy.deepcopy(timeline)
                for field in ("crop", "secondary_crop", "fit_crop", "layout"):
                    if field in scene: sample[field] = scene[field]
                sample["crop"] = _crop_from_frames([] if scene.get("motion_enabled") is False else scene.get("keyframes") or [], timestamp, scene["crop"])
                if "caption_position" in scene:
                    sample["captions"]["style"]["verticalPosition"] = scene["caption_position"]
                sample.update(clip_start=timestamp, clip_end=timestamp + .12, cuts=[], camera_scenes=[], crop_keyframes=[], scene_order=[], overlays=[], brand_logo=None)
                ass = self.root / f"{key}.ass"
                ass.write_text(build_ass_document(sample, self.config.data_dir / "custom-fonts"), encoding="utf-8-sig")
                graph = build_video_filter(sample, ass, self.config.data_dir / "custom-fonts")
                graph += ";[vout]scale=270:480[proof]"
                script = self.root / f"{key}.filter"
                script.write_text(graph, encoding="utf-8")
                cmd += ["-filter_complex_threads", "2", "-filter_complex_script", str(script), "-map", "[proof]"]
            else:
                cmd += ["-vf", "scale=640:-2"]
            cmd += ["-frames:v", "1", "-an", "-q:v", "3", str(output)]
            try:
                result = run_cancellable(cmd, self.closed.is_set, timeout=45)
                if result.returncode or not output.is_file():
                    output.unlink(missing_ok=True)
                    raise TimelineError("Could not render visual proof: " + result.stderr[-600:])
            except BaseException:
                output.unlink(missing_ok=True)
                if ass is not None:
                    ass.unlink(missing_ok=True)
                if script is not None:
                    script.unlink(missing_ok=True)
                raise
            # Proofs are disposable and revision-keyed. Keep disk use bounded.
            files = sorted(self.root.glob("*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in files[600:]:
                old.unlink(missing_ok=True)
                old.with_suffix(".ass").unlink(missing_ok=True)
                old.with_suffix(".filter").unlink(missing_ok=True)
        return output

    def sheet(self, candidate_id: str, scene_id: str, revision: int) -> str:
        _, _, timeline, current = self.context(candidate_id)
        if revision != current: raise RevisionConflict("Reload the changed clip.")
        scene = self._scene(timeline, scene_id)
        times = proof_times(timeline, scene)
        if not times: raise TimelineError("This scene is entirely removed from playback.")
        # Compact 640x840 proof (~51% fewer Claude vision tokens, 4 vs 6 OpenAI tiles)
        # while keeping faces, hands, objects, and captions crisp.
        canvas = Image.new("RGB", (640, 840), "#111820")
        draw = ImageDraw.Draw(canvas)
        for i, timestamp in enumerate(times):
            draw.text((10, i * 280 + 6), f"SOURCE | PORTRAIT — {timestamp:.3f}s — {scene_id}", fill="white")
            for kind, x, size in [("source", 10, (436, 245)), ("portrait", 464, (138, 245))]:
                with Image.open(self.frame(candidate_id, scene_id, timestamp, kind, revision)) as im:
                    canvas.paste(ImageOps.contain(im.convert("RGB"), size), (x, i * 280 + 24))
        data = io.BytesIO(); canvas.save(data, format="JPEG", quality=72, optimize=True)
        return base64.b64encode(data.getvalue()).decode()

    def job(self, job_id: str) -> dict:
        row = self.db.query_one("SELECT * FROM portrait_jobs WHERE id=?", (job_id,))
        if not row: raise TimelineError("Portrait task not found.")
        return row

    def similar(self, candidate_id: str, scene_id: str, revision: int):
        """Conservative visual hints only. The human must choose and apply targets."""
        import numpy as np
        detail = self.inspect(candidate_id)
        if detail["revision"] != revision: raise RevisionConflict("Reload the changed clip.")
        source_scene = next((s for s in detail["scenes"] if s["id"] == scene_id), None)
        if not source_scene: raise TimelineError("Scene not found.")
        def descriptor(scene):
            path = self.frame(candidate_id, scene["id"], scene["proof_times"][1], "source", revision)
            with Image.open(path) as image:
                values = np.asarray(image.convert("RGB").resize((24, 16)), dtype=float).flatten() / 255
            return values
        base = descriptor(source_scene)
        matches = []
        for scene in detail["scenes"][:60]:
            if scene["id"] == scene_id: continue
            score = max(0.0, 1.0 - float(np.mean(np.abs(base - descriptor(scene)))))
            if score >= .84: matches.append({"scene_id": scene["id"], "score": round(score, 3)})
        return {"matches": sorted(matches, key=lambda m: m["score"], reverse=True), "note": "Rough visual resemblance, not a verified subject match. Check the pictures before applying."}

    def jobs(self) -> dict:
        rows = self.db.query_all("SELECT id,candidate_id,kind,status,stage,error,result_json,created_at FROM portrait_jobs ORDER BY created_at DESC,rowid DESC LIMIT 100")
        return {"paused": self.paused, "jobs": [{k: v for k, v in {**r, "error": public_agent_error(r["error"]) if r["error"] else None, "result": json.loads(r["result_json"])}.items() if k != "result_json"} for r in rows]}

    def queue(self, candidate_id: str, kind: str, scene_ids: list[str], api_root: str, model: str | None = None):
        with self.lock:
            return self._queue(candidate_id, kind, scene_ids, api_root, model)

    def _queue(self, candidate_id: str, kind: str, scene_ids: list[str], api_root: str, model: str | None = None):
        if kind not in {"direct", "preview", "proxy"}: raise TimelineError("Unknown portrait task.")
        _, _, timeline, revision = self.context(candidate_id)
        if timeline.get("layout") == "lotr_story" and kind == "direct":
            raise TimelineError("The story layout uses fitted footage. Ask the editor to find and review matching shots instead of using portrait tracking.")
        available = {s["id"] for s in self.inspect(candidate_id)["scenes"]}
        ids = scene_ids or list(available)
        if not ids: raise TimelineError("This clip has no visible scenes to review.")
        if set(ids) - available: raise TimelineError("A selected scene is missing.")
        active = self.db.query_one("SELECT id FROM portrait_jobs WHERE candidate_id=? AND status IN ('queued','running')", (candidate_id,))
        if active: raise TimelineError("This clip already has a portrait task. Wait or cancel it first.")
        job_id = "portrait-" + uuid4().hex
        payload = {"timeline": timeline, "revision": revision, "scene_ids": ids, "token": secrets.token_urlsafe(32), "api_root": api_root, "model": framing_model(model)}
        self.db.execute("INSERT INTO portrait_jobs(id,candidate_id,kind,payload_json) VALUES (?,?,?,?)", (job_id, candidate_id, kind, json.dumps(payload)))
        self.pool.submit(self._run, job_id)
        return {"id": job_id, "status": "queued"}

    def _cancelled(self, job_id):
        return self.closed.is_set() or bool(self.job(job_id)["cancel_requested"])

    def _run(self, job_id):
        try:
            while self.paused and not self._cancelled(job_id): self.closed.wait(.25)
            if self._cancelled(job_id): raise CancelledError("Cancelled")
            job = self.job(job_id); payload = json.loads(job["payload_json"])
            cid = job["candidate_id"]
            _, source, timeline, revision = self.context(cid)
            if revision != payload["revision"]: raise RevisionConflict("The clip was edited while queued. Start a fresh pass.")
            from .codex_agent import editor_name
            self.db.execute("UPDATE portrait_jobs SET status='running',stage=? WHERE id=?", ({"direct":f"{editor_name(payload.get('model'))} is inspecting scenes", "preview":"Rendering preview", "proxy":"Preparing seek-friendly episode preview"}[job["kind"]], job_id))
            if job["kind"] == "direct":
                # Legacy clips may have no editable shot map. Detect source shots
                # before the visual pass; do not let an artificial whole-clip scene
                # force one compromise composition across several real cuts.
                if not timeline.get("camera_scenes") or all(s["id"] == "portrait-whole-clip" for s in timeline["camera_scenes"]):
                    self.db.execute("UPDATE portrait_jobs SET stage='Detecting existing source shots' WHERE id=?", (job_id,))
                    suggestion = self.ops.crop_suggestions.suggest(cid, {**timeline, "crop_keyframes": []})
                    scenes = self.ops._camera_scenes_from_suggestion(suggestion) if suggestion.get("usable") else []
                    if len(scenes) > 1:
                        # Keep the existing look as a baseline, rather than applying
                        # detector taste before the editor model has seen the original picture.
                        base_scene = materialized(timeline)[0]
                        for scene in scenes:
                            for field in ("crop", "layout", "secondary_crop", "fit_crop"):
                                if field in base_scene: scene[field] = copy.deepcopy(base_scene[field])
                            scene["keyframes"] = []
                        mapped = {**timeline, "camera_scenes": scenes, "crop_keyframes": []}
                        if timeline.get("scene_order"):
                            mapped["scene_order"] = [s["id"] for s in scenes]
                        _, mapped_revision = self.ops.timeline_service.save(cid, mapped, actor="system", expected_revision=revision, reason="Visual framing: detected editable source shots; timing/content retained")
                        payload["scene_ids"] = [s["id"] for s in scenes if proof_times(timeline, s)]
                        self.db.execute("UPDATE portrait_jobs SET payload_json=?,result_json=? WHERE id=?", (json.dumps(payload), json.dumps({"revision":mapped_revision}), job_id))
                asyncio.run(self._direct(job_id, payload))
                detail = self.inspect(cid)
                reviewed = [s for s in detail["scenes"] if s["id"] in payload["scene_ids"]]
                result = {"revision": detail["revision"], "checked": sum(s["review"] == "checked" for s in reviewed), "attention": sum(s["review"] != "checked" for s in reviewed)}
            elif job["kind"] == "preview":
                from .exports import _output_settings
                width, height, _ = _output_settings(timeline)
                output = self.root / (job_id + ".mp4")
                self.ops.export_service.render_timeline(source, Path(source["original_path"]), timeline, output, quality=26, expected_width=width, expected_height=height, work_key=job_id, cancelled=lambda: self._cancelled(job_id))
                result = {"revision": revision, "preview_url": f"/api/portrait/jobs/{job_id}/preview"}
            else:
                self.ops.media.create_proxy(source["id"], force=True, cancelled=lambda: self._cancelled(job_id))
                result = {"revision": revision, "message": "Episode preview rebuilt. Reload the player."}
            if self._cancelled(job_id): raise CancelledError("Cancelled; any saved framing is retained")
            self.db.execute("UPDATE portrait_jobs SET status='completed',stage=?,result_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", ("Needs attention" if result.get("attention") else "Ready for review", json.dumps({**json.loads(self.job(job_id)["result_json"]), **result}), job_id))
        except Exception as exc:
            logging.getLogger(__name__).exception("Portrait task failed: job=%s", job_id)
            status = "cancelled" if isinstance(exc, CancelledError) or self.closed.is_set() else "failed"
            # A lost model connection must not hide already saved scene work.
            result = json.loads(self.job(job_id)["result_json"])
            try:
                detail = self.inspect(cid)
                selected = [s for s in detail["scenes"] if s["id"] in payload["scene_ids"]]
                result.update(revision=detail["revision"], checked=sum(s["review"] == "checked" for s in selected),
                              attention=sum(s["review"] == "attention" for s in selected),
                              unreviewed=sum(s["review"] == "unreviewed" for s in selected))
            except Exception:
                logging.getLogger(__name__).warning("Could not summarize saved portrait progress: %s", job_id)
            self.db.execute("UPDATE portrait_jobs SET status=?,stage=?,error=?,result_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, status.title(), public_agent_error(exc), json.dumps(result), job_id))

    async def _direct(self, job_id: str, payload: dict):
        from .codex_agent import editor_name
        job = self.job(job_id)
        model = framing_model(payload.get("model"))
        instructions = """You are Clipzzz's visual portrait director. Use ONLY the enabled portrait tools. No desktop, shell, filesystem, ordinary clip tools or final exports.
Timing, words, source cuts, music and templates are locked by the service. First inspect. For EVERY requested scene view its source/portrait three-frame proof, decide what the story needs, and fix only poor framing. Keep hands, animals, machinery, objects and reactions when they matter; do not always chase a face. Follow the saved show layout and style; strictly obey allowed_layouts returned by portrait_inspect and NEVER switch a scene to Split, Fit, or any layout not in allowed_layouts. Fit is better than hiding important action when allowed, but do not blanket-fit every scene. Use portrait_focus_subject to aim Fill at a visible person/object without guessing crop-travel coordinates. Use Split only when allowed and for two genuinely useful complementary views, never duplicate crops. Respect saved show instructions. Crop x/y are fractions of available crop travel, not source face coordinates. Use portrait_track_subject with a normalized subject box if a subject moves; otherwise prefer a stable composition. Never invent camera cuts or timed punch-ins. Always view the NEW proof after a change before reviewing. Mark uncertain or unsatisfactory results attention with an honest reason. Do not claim temporal smoothness from stills. External overlays are omitted from framing proofs; request human review if they affect the composition. Return a short factual summary. Complete only the requested scenes."""
        from . import model_catalog
        # The family picks the runner; the newest model of that family does the work.
        run = self._direct_claude if model_catalog.is_claude(model) else self._direct_codex
        resolved_model = model_catalog.catalog().resolve(model)
        label = editor_name(model)
        all_scenes = list(payload["scene_ids"])
        if len(all_scenes) > FRAMING_BATCH_THRESHOLD:
            batches = [all_scenes[i:i + FRAMING_BATCH_SIZE] for i in range(0, len(all_scenes), FRAMING_BATCH_SIZE)]
        else:
            batches = [all_scenes]

        carryover_note = ""
        batch_summaries: list[str] = []
        try:
            for batch_idx, batch_ids in enumerate(batches, start=1):
                if self._cancelled(job_id):
                    raise CancelledError("Cancelled; saved scene revisions are retained")
                with self.lock:
                    self._active_batch_scenes[job_id] = list(batch_ids)
                batch_prefix = (
                    f"Batch {batch_idx}/{len(batches)} ({len(batch_ids)} of {len(all_scenes)} scenes). "
                    if len(batches) > 1
                    else ""
                )
                carryover = f" Prior batch style note: {carryover_note}" if carryover_note else ""
                request = (
                    f"{batch_prefix}Fix framing only for candidate {job['candidate_id']}. "
                    f"Selected scene IDs: {json.dumps(batch_ids)}.{carryover} "
                    "Inspect, view, edit where needed, re-view and review every selected scene."
                )
                batch_tag = f"-b{batch_idx}" if len(batches) > 1 else ""
                batch_summary = await run(job_id, payload, resolved_model, label, instructions, request, batch_tag=batch_tag)
                if batch_summary:
                    compact_line = " ".join(str(batch_summary).split()).strip()
                    if compact_line:
                        batch_summaries.append(f"Batch {batch_idx}: {compact_line}" if len(batches) > 1 else compact_line)
                        carryover_note = compact_line[:240]
            if len(batches) > 1 and batch_summaries:
                prev_result = json.loads(self.job(job_id).get("result_json") or "{}")
                prev_activity = prev_result.get("activity") if isinstance(prev_result.get("activity"), list) else []
                self.db.execute(
                    "UPDATE portrait_jobs SET result_json=? WHERE id=?",
                    (json.dumps({"summary": "\n".join(batch_summaries)[-12000:], "activity": prev_activity}), job_id),
                )
        finally:
            with self.lock:
                self._active_batch_scenes.pop(job_id, None)

    async def _monitored(self, job_id: str, consume):
        task = asyncio.create_task(consume())
        try:
            while not task.done():
                if self._cancelled(job_id): raise CancelledError("Cancelled; saved scene revisions are retained")
                await asyncio.wait({task}, timeout=.5)
            await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def _direct_claude(
        self,
        job_id: str,
        payload: dict,
        model: str,
        name: str,
        instructions: str,
        request: str,
        *,
        batch_tag: str = "",
    ) -> str:
        import os
        from contextlib import aclosing
        from . import claude_runner, frontier_accounts, model_catalog
        from .codex_agent import CodexAgent, CLAUDE_BASE_INSTRUCTIONS
        servers = {"stanley": {"command": os.getenv("CLIPZZZ_PYTHON_EXE") or sys.executable, "args": ["-m", "backend.app.mcp_server"], "env": {
            "STANLEY_API_URL": payload["api_root"].rstrip("/"), "PYTHONPATH": str(CodexAgent(self.config, self.ops).repo_root),
            "STANLEY_PORTRAIT_JOB": job_id, "STANLEY_PORTRAIT_TOKEN": payload["token"], "STANLEY_MCP_TOOLSET": "portrait"}}}
        account_opts = frontier_accounts.claude_runner_account_options(self.db, self.config)
        extra_claude_opts: dict[str, Any] = {}
        if account_opts.get("config_dir"):
            extra_claude_opts["config_dir"] = account_opts["config_dir"]
        if account_opts.get("use_env_token") is False:
            extra_claude_opts["use_env_token"] = False
        summary = ""
        activity = []
        started = time.monotonic()
        claude_usage: dict[str, Any] = {}
        run_status = "completed"
        async def consume():
            nonlocal summary, claude_usage
            last_text_flush = 0.0
            # Closing the stream stops the Claude process even when this loop raises.
            async with aclosing(claude_runner.stream_turn(
                model=model, fallback_model=model_catalog.catalog().claude_alias(model), prompt=request, instructions_markdown=CLAUDE_BASE_INSTRUCTIONS + "\n\n## Developer instructions\n\n" + instructions,
                mcp_servers=servers, session_dir=self.config.cache_dir / "claude-agent" / f"{job_id}{batch_tag}", resume_id=None, allowed_tools=VISUAL_TOOLS,
                **extra_claude_opts,
            )) as stream:
                async for event in stream:
                    kind = event.get("kind")
                    if kind == "text":
                        summary = (summary + str(event.get("delta") or ""))[-12000:]
                        now = time.monotonic()
                        if now - last_text_flush >= 0.75:
                            last_text_flush = now
                            self.db.execute("UPDATE portrait_jobs SET result_json=? WHERE id=?", (json.dumps({"summary": summary, "activity": activity}), job_id))
                    elif kind in {"tool", "tool_done"}:
                        activity.append({"tool": str(event.get("name") or ""), "event": "item/started" if kind == "tool" else "item/completed", "error": str(event.get("error") or "")[:600]})
                        activity[:] = activity[-100:]
                        last_text_flush = time.monotonic()
                        self.db.execute("UPDATE portrait_jobs SET stage=?,result_json=? WHERE id=?", (f"{name}: " + str(event.get("name") or "visual check"), json.dumps({"summary": summary, "activity": activity}), job_id))
                    elif kind == "usage":
                        claude_usage = {k: v for k, v in event.items() if k != "kind"}
                    elif kind == "error":
                        raise TimelineError(str(event.get("message") or f"{name} could not finish the framing pass."))
            if summary:
                self.db.execute("UPDATE portrait_jobs SET result_json=? WHERE id=?", (json.dumps({"summary": summary, "activity": activity}), job_id))
        try:
            await asyncio.wait_for(self._monitored(job_id, consume), timeout=1800)
        except Exception:
            run_status = "error"
            raise
        finally:
            if claude_usage:
                try:
                    from . import usage_analytics
                    job_row = self.db.query_one("SELECT candidate_id FROM portrait_jobs WHERE id=?", (job_id,))
                    cid = str(job_row["candidate_id"]) if job_row else None
                    cand_row = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (cid,)) if cid else None
                    acc = frontier_accounts.active_claude_account(self.db, self.config, probe_cli=False)
                    usage_kwargs = {k: v for k, v in claude_usage.items() if k != "context_tokens"}
                    ctx_tokens = int(
                        claude_usage.get("context_tokens")
                        or (
                            int(claude_usage.get("input_tokens") or 0)
                            + int(claude_usage.get("cache_read_tokens") or 0)
                            + int(claude_usage.get("cache_write_tokens") or 0)
                        )
                    )
                    usage_analytics.record_usage(
                        self.db,
                        provider="claude",
                        billing_mode="subscription",
                        account_label=str(acc.get("email") or acc.get("label") or "Default Claude"),
                        model=model,
                        task_kind="visual_framing",
                        profile_id=str(cand_row["profile_id"]) if cand_row else None,
                        candidate_id=cid,
                        context_tokens=ctx_tokens,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        status=run_status,
                        **usage_kwargs,
                    )
                except Exception:
                    pass
        return summary

    async def _direct_codex(
        self,
        job_id: str,
        payload: dict,
        model: str,
        name: str,
        instructions: str,
        request: str,
        *,
        batch_tag: str = "",
    ) -> str:
        del batch_tag
        from openai_codex import AsyncCodex, ApprovalMode, Sandbox, TextInput
        from . import frontier_accounts, usage_analytics
        from .codex_agent import CodexAgent, BASE_INSTRUCTIONS
        agent = CodexAgent(self.config, self.ops)
        config = agent._mcp_config(payload["api_root"])
        server = config["mcp_servers"]["stanley"]
        server["enabled_tools"] = VISUAL_TOOLS
        server["env"].update(
            STANLEY_PORTRAIT_JOB=job_id,
            STANLEY_PORTRAIT_TOKEN=payload["token"],
            STANLEY_MCP_TOOLSET="portrait",
        )
        summary = ""
        started = time.monotonic()
        codex_usage: dict[str, Any] = {}
        run_status = "completed"
        try:
            async with AsyncCodex(agent._codex_sdk_config()) as codex:
                thread = await codex.thread_start(model=model, ephemeral=True, cwd=str(self.config.data_dir), sandbox=Sandbox.read_only, approval_mode=ApprovalMode.deny_all, config=config, base_instructions=BASE_INSTRUCTIONS, developer_instructions=instructions)
                turn = await thread.turn(TextInput(text=request))
                activity = []
                async def consume():
                    nonlocal summary, codex_usage
                    last_text_flush = 0.0
                    async for event in turn.stream():
                        if event.method == "item/agentMessage/delta":
                            summary = (summary + str(getattr(event.payload, "delta", "")))[-12000:]
                            now = time.monotonic()
                            if now - last_text_flush >= 0.75:
                                last_text_flush = now
                                self.db.execute("UPDATE portrait_jobs SET result_json=? WHERE id=?", (json.dumps({"summary": summary, "activity": activity}), job_id))
                        if event.method in {"item/started", "item/completed"}:
                            root = getattr(getattr(event.payload, "item", None), "root", None)
                            if getattr(root, "type", None) == "mcpToolCall":
                                activity.append({"tool": getattr(root, "tool", ""), "event": event.method, "error": str(getattr(root, "error", "") or "")[:600]})
                                activity[:] = activity[-100:]
                                last_text_flush = time.monotonic()
                                self.db.execute("UPDATE portrait_jobs SET stage=?,result_json=? WHERE id=?", (f"{name}: " + str(getattr(root,"tool","visual check")), json.dumps({"summary": summary, "activity": activity}), job_id))
                        if event.method == "thread/tokenUsage/updated":
                            tu = getattr(event.payload, "token_usage", None)
                            last = getattr(tu, "last", None) if tu is not None else None
                            total = getattr(tu, "total", None) if tu is not None else None
                            total_sig = int(getattr(total, "total_tokens", 0) or 0) if total is not None else -1
                            if last is not None and (total_sig < 0 or total_sig != codex_usage.get("_last_total_sig")):
                                raw_in = int(getattr(last, "input_tokens", 0) or 0)
                                cached = int(getattr(last, "cached_input_tokens", 0) or 0)
                                codex_usage = {
                                    "input_tokens": int(codex_usage.get("input_tokens", 0)) + max(0, raw_in - cached),
                                    "cache_read_tokens": int(codex_usage.get("cache_read_tokens", 0)) + cached,
                                    "cache_write_tokens": int(codex_usage.get("cache_write_tokens", 0)) + int(getattr(last, "cache_write_input_tokens", 0) or 0),
                                    "output_tokens": int(codex_usage.get("output_tokens", 0)) + int(getattr(last, "output_tokens", 0) or 0),
                                    "thinking_tokens": int(codex_usage.get("thinking_tokens", 0)) + int(getattr(last, "reasoning_output_tokens", 0) or 0),
                                    "total_tokens": int(codex_usage.get("total_tokens", 0)) + int(getattr(last, "total_tokens", 0) or 0),
                                    "context_tokens": raw_in,
                                    "_last_total_sig": total_sig,
                                }
                        if event.method == "turn/completed" and getattr(getattr(event.payload, "turn", None), "error", None):
                            raise TimelineError(str(event.payload.turn.error))
                    if summary:
                        self.db.execute("UPDATE portrait_jobs SET result_json=? WHERE id=?", (json.dumps({"summary": summary, "activity": activity}), job_id))
                await asyncio.wait_for(self._monitored(job_id, consume), timeout=1800)
        except Exception:
            run_status = "error"
            raise
        finally:
            if codex_usage:
                job_row = self.db.query_one("SELECT candidate_id FROM portrait_jobs WHERE id=?", (job_id,))
                cid = str(job_row["candidate_id"]) if job_row else None
                cand_row = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (cid,)) if cid else None
                acc = frontier_accounts.active_codex_account(self.db, self.config)
                usage_payload = {k: v for k, v in codex_usage.items() if not k.startswith("_")}
                usage_analytics.record_usage(
                    self.db,
                    provider="codex",
                    billing_mode="subscription",
                    account_label=str(acc.get("email") or acc.get("label") or "Default Codex"),
                    model=model,
                    task_kind="visual_framing",
                    profile_id=str(cand_row["profile_id"]) if cand_row else None,
                    candidate_id=cid,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    status=run_status,
                    **usage_payload,
                )
        return summary

    def tool(self, job_id: str, token: str, operation: str, data: dict):
        job = self.job(job_id); payload = json.loads(job["payload_json"])
        if not secrets.compare_digest(payload["token"], token) or job["kind"] != "direct" or job["status"] != "running" or self._cancelled(job_id):
            raise TimelineError("This visual editing session is not active.")
        cid = job["candidate_id"]
        if operation == "inspect":
            result = self.inspect(cid)
            with self.lock:
                scoped_ids = set(self._active_batch_scenes.get(job_id) or payload["scene_ids"])
            compact_scenes = []
            for s in result["scenes"]:
                if s["id"] not in scoped_ids:
                    continue
                compact_scene = {
                    "id": s["id"],
                    "start": round(float(s["start"]), 3),
                    "end": round(float(s["end"]), 3),
                    "layout": s.get("layout", result["layout"]),
                    "crop": s.get("crop"),
                    "review": s.get("review"),
                    "excerpt": str(s.get("excerpt") or "")[:240],
                }
                if s.get("secondary_crop"):
                    compact_scene["secondary_crop"] = s["secondary_crop"]
                if s.get("fit_crop"):
                    compact_scene["fit_crop"] = s["fit_crop"]
                if s.get("keyframes"):
                    compact_scene["keyframe_count"] = len(s["keyframes"])
                compact_scenes.append(compact_scene)
            return {
                "candidate_id": result["candidate_id"],
                "title": result["title"],
                "source_width": result["source_width"],
                "source_height": result["source_height"],
                "profile_name": result["profile_name"],
                "revision": result["revision"],
                "layout": result["layout"],
                **({"allowed_layouts": result["allowed_layouts"]} if result.get("allowed_layouts") else {}),
                "style_rubric": str(result.get("style_rubric") or "")[:2500],
                "preferences": str(result.get("preferences") or "")[:1500],
                "scenes": compact_scenes,
            }
        sid = data.get("scene_id")
        if sid not in payload["scene_ids"]: raise TimelineError("This scene is outside the requested framing pass.")
        revision = int(data["revision"])
        if operation == "view":
            # Always render the latest saved revision so parallel/sequential scene edits
            # never trigger wasted HTTP 409 reloads of portrait_inspect.
            _, _, timeline, current = self.context(cid)
            proof = self.sheet(cid, sid, current)
            _, _, latest_timeline, after_rev = self.context(cid)
            if after_rev != current: raise RevisionConflict("The clip changed while rendering proof.")
            self.db.execute("INSERT INTO portrait_seen VALUES (?,?,?) ON CONFLICT(job_id,scene_id) DO UPDATE SET signature=excluded.signature", (job_id, sid, signature(latest_timeline, self._scene(latest_timeline, sid))))
            return {"image": proof, "revision": current, "scene_id": sid, "note": "Three sampled instants, source left / portrait right. External overlays omitted. Not a motion/sync check."}
        if operation == "set":
            return self.set_framing(cid, [sid], data["framing"], revision, "agent")
        if operation == "focus":
            import math
            _, source, timeline, current = self.context(cid)
            if current != revision: raise RevisionConflict("Reload the changed clip.")
            scene = self._scene(timeline, sid)
            x, y, zoom = float(data["x"]), float(data["y"]), float(data.get("zoom", 1))
            if not all(math.isfinite(v) for v in (x, y, zoom)) or not (0 <= x <= 1 and 0 <= y <= 1 and 1 <= zoom <= 3):
                raise TimelineError("Use normalized source coordinates and zoom 1–3.")
            lane = data.get("lane", "primary")
            if lane not in {"primary", "secondary"}: raise TimelineError("Choose primary or secondary lane.")
            layout = scene.get("layout", timeline["layout"])
            if layout not in {"center", "split_50_50"}: raise TimelineError("Use Fill or Split before focusing a subject.")
            source_ratio = float(source["width"]) / max(1, float(source["height"]))
            target_ratio = 9 / (8 if layout == "split_50_50" else 16)
            width = min(1.0, target_ratio / source_ratio) / zoom
            height = min(1.0, source_ratio / target_ratio) / zoom
            crop = {"x": max(0, min(1, (x - width / 2) / max(.0001, 1 - width))),
                    "y": max(0, min(1, (y - height * .38) / max(.0001, 1 - height))), "zoom": zoom}
            return self.set_framing(cid, [sid], {"secondary_crop" if lane == "secondary" else "crop": crop}, revision, "agent")
        if operation == "review":
            return self.review(cid, sid, data["status"], data["note"], revision, "agent", job_id)
        if operation == "track":
            _, _, timeline, current = self.context(cid)
            if current != revision: raise RevisionConflict("Reload the changed clip.")
            scene = self._scene(timeline, sid)
            result = self.ops.track_candidate_camera_subject(cid, timeline, scene_start=scene["start"], scene_end=scene["end"], seed=data["seed"], seed_time=scene["start"] + (scene["end"]-scene["start"])*.06)
            return {"usable": result.get("usable"), "keyframes": result.get("keyframes", []), "message": result.get("message"), "instruction": "Apply useful keyframes with set_framing, then re-view. Do not apply unusable tracking."}
        raise TimelineError("Unknown visual operation.")

    def undo(self, job_id: str, revision: int):
        job = self.job(job_id)
        if job["status"] in {"queued", "running"}: raise TimelineError("Cancel or finish the task before restoring its starting version.")
        if job["kind"] not in {"direct", "manual"}: raise TimelineError("Only framing tasks have a before-edit version.")
        payload = json.loads(job["payload_json"])
        with self.lock:
            _, _, _, current = self.context(job["candidate_id"])
            if current != revision: raise RevisionConflict("Reload before restoring.")
            _, updated = self.ops.timeline_service.save(job["candidate_id"], payload["timeline"], actor="human_ui", expected_revision=current, reason="Visual framing: explicitly restored before-pass version")
        return {"revision": updated}
