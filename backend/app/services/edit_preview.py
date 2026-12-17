"""Disposable, revision-keyed playback media. Never changes a timeline or export."""
from __future__ import annotations
import hashlib
import json
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import av
from pathlib import Path
from typing import Any
from uuid import uuid4
from .exports import _frame_at_or_after
from .media import MediaError, CancelledError, audio_stream_index, run_cancellable, probe_media

VERSION = 3


@lru_cache(maxsize=128)
def _proxy_clock(path: str, size: int, mtime_ns: int) -> tuple[float, float]:
    """The proxy owns its frame grid; a DB source rate alone loses its phase."""
    try:
        with av.open(path) as container:
            stream = container.streams.video[0]
            fps = float(stream.average_rate or stream.base_rate or 30)
            origin = float((stream.start_time or 0) * stream.time_base)
            return fps, origin
    except (OSError, ValueError, IndexError) as exc:
        raise MediaError("Could not read the preview video clock") from exc


def compile_ranges(ranges, source_duration: float, fps: float, frame_origin: float = 0.0):
    if not ranges or len(ranges) > 256:
        raise MediaError("A smooth preview needs between 1 and 256 kept sections")
    result = []; cursor = 0.0
    effective_origin = frame_origin if 0.0 <= frame_origin < source_duration else 0.0
    for item in ranges:
        start, end = float(item["sourceStart"]), float(item["sourceEnd"])
        if not all(map(math.isfinite, (start, end))) or start < 0 or end <= start or end > source_duration + .05:
            raise MediaError("Preview section is outside the source video")
        first_frame = max(0, _frame_at_or_after(start - effective_origin, fps))
        end_frame = min(_frame_at_or_after(end - effective_origin, fps), max(1, round((source_duration - effective_origin) * fps)))
        frames = max(1, end_frame - first_frame)
        duration = frames / fps
        result.append(dict(sourceStart=start, sourceEnd=end, frameStart=effective_origin+first_frame/fps,
                           mediaStart=cursor, mediaEnd=cursor+duration, frames=frames))
        cursor += duration
    if cursor > 1800:
        raise MediaError("Smooth previews are limited to 30 minutes per clip")
    return result


class EditPreviewService:
    def __init__(self, operations):
        self.ops = operations
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="edit-preview")
        self.lock = threading.Lock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.closed = False

    def shutdown(self):
        with self.lock:
            self.closed = True
            for job in self.jobs.values(): job["cancel"].set()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def folder(self, source_id):
        return self.ops.media.source_cache_dir(source_id) / "edit-previews"

    def request(self, candidate_id, ranges, retry=False):
        candidate = self.ops.db.query_one("SELECT source_id FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate: raise MediaError("Clip not found")
        source = self.ops.media.read_source(candidate["source_id"])
        if hasattr(self.ops, 'playback_storage'):
            self.ops.playback_storage.touch(source['id'])
        proxy = Path(source["proxy_path"]) if source.get("proxy_path") else Path(source["original_path"])
        if not proxy.is_file(): proxy = Path(source['original_path'])
        if not proxy.is_file(): raise MediaError("Source preview is not available")
        stat = proxy.stat()
        fps, frame_origin = _proxy_clock(str(proxy), stat.st_size, stat.st_mtime_ns)
        if not math.isfinite(fps) or not 1 <= fps <= 120 or not math.isfinite(frame_origin):
            raise MediaError("Unsupported preview video clock")
        plan = compile_ranges(ranges, source["duration_ms"] / 1000, fps, frame_origin)
        identity = [VERSION, str(proxy), stat.st_size, stat.st_mtime_ns, fps, frame_origin]
        source_key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        key = hashlib.sha256(json.dumps([identity, plan], sort_keys=True).encode()).hexdigest()
        folder = self.folder(source["id"]); folder.mkdir(parents=True, exist_ok=True)
        output = folder / f"{key}.mp4"
        manifest = folder / f"{key}.json"
        base = dict(key=key, segments=plan, duration=plan[-1]["mediaEnd"], media_url=f"/api/sources/{source['id']}/edit-preview/{key}")
        if output.is_file() and manifest.is_file():
            return dict(base, status="ready", progress=1)
        with self.lock:
            if self.closed: raise MediaError("Preview preparation is shutting down")
            job = self.jobs.get(key)
            if job and (job["cancel"].is_set() or (retry and job["status"] == "failed")):
                job = None
            if not job:
                for old in self.jobs.values():
                    if old["candidate"] == candidate_id and old["status"] in ("queued", "preparing"):
                        old["cancel"].set(); old["future"].cancel()
                live = [j for j in self.jobs.values() if not j["cancel"].is_set() and j["status"] in ("queued", "preparing")]
                if len(live) >= 4: return dict(base, status="queued", progress=0)
                # Retain only live jobs and a bounded recent error history.
                for old_key in list(self.jobs):
                    if len(self.jobs) <= 16: break
                    if self.jobs[old_key]["status"] not in ("queued", "preparing") or self.jobs[old_key]["cancel"].is_set(): self.jobs.pop(old_key)
                job = dict(candidate=candidate_id, cancel=threading.Event(), status="queued", progress=0, error=None)
                self.jobs[key] = job
                job["future"] = self.pool.submit(self._prepare, source, proxy, source_key, fps, plan, output, manifest, job)
            return dict(base, status=job["status"], progress=job["progress"], error=job["error"])

    def file(self, source_id, key):
        self.ops.media.read_source(source_id)
        if hasattr(self.ops, 'playback_storage'):
            self.ops.playback_storage.touch(source_id)
        if not re.fullmatch(r"[a-f0-9]{64}", key): raise MediaError("Invalid preview key")
        path = self.folder(source_id) / f"{key}.mp4"
        if not path.is_file() or not path.with_suffix(".json").is_file(): raise MediaError("Smooth preview is not ready")
        return path

    def _run(self, command, job):
        result = run_cancellable(command, job["cancel"].is_set, timeout=600)
        if result.returncode: raise MediaError(result.stderr[-1800:] or "Preview preparation failed")

    def _prepare(self, source, proxy, source_key, fps, plan, output, manifest, job):
        temporary = []
        try:
            if job["cancel"].is_set(): raise CancelledError("Superseded preview")
            with self.lock:
                job["status"] = "preparing"
            segment_folder = output.parent / "segments"; segment_folder.mkdir(exist_ok=True)
            videos=[]; audios=[]
            using_original = proxy.resolve() == Path(source["original_path"]).resolve()
            track_idx = audio_stream_index(source) if using_original else 0
            preferred_encoder = "h264_nvenc" if getattr(self.ops.config, "export_encoder", "h264_nvenc") == "h264_nvenc" else "libx264"
            chosen_encoder = preferred_encoder
            for index, segment in enumerate(plan):
                if job["cancel"].is_set(): raise CancelledError("Superseded preview")
                digest=hashlib.sha256(json.dumps([source_key, chosen_encoder, track_idx, segment["frameStart"], segment["frames"]]).encode()).hexdigest()
                video=segment_folder/f"{digest}.mp4"; audio=segment_folder/f"{digest}.wav"
                if not video.is_file() or not audio.is_file() or video.stat().st_size <= 0 or audio.stat().st_size <= 0:
                    token=uuid4().hex; tv=segment_folder/f"{token}.partial.mp4"; ta=segment_folder/f"{token}.partial.wav"
                    temporary.extend([tv,ta]); duration=segment["frames"]/fps
                    # FFmpeg seeks at microsecond precision. Round down, not up
                    # past the exact rational PTS (which skips an entire frame).
                    seek_time = max(0, math.floor(segment['frameStart'] * 1_000_000) / 1_000_000)
                    common=[self.ops.config.ffmpeg_path,"-hide_banner","-loglevel","error","-y","-threads","2","-seek_timestamp","1","-ss",f"{seek_time:.6f}","-i",str(proxy)]
                    if not source.get("audio_codec"): common += ["-f","lavfi","-i","anullsrc=r=48000:cl=stereo"]
                    vf=f"fps={fps:.9f},scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,tpad=stop_mode=clone:stop_duration=1"
                    video_args=["-map","0:v:0","-an","-vf",vf,"-frames:v",str(segment["frames"]),"-pix_fmt","yuv420p","-g","12","-bf","0"]
                    audio_args=[str(tv),"-map",f"0:a:{track_idx}" if source.get("audio_codec") else "1:a:0","-vn","-af",f"aresample=48000,apad,atrim=duration={duration:.9f},asetpts=PTS-STARTPTS","-ac","2","-c:a","pcm_s16le",str(ta)]
                    encoded = False
                    if chosen_encoder == "h264_nvenc":
                        try:
                            self._run(common+video_args+["-c:v","h264_nvenc","-preset","p4","-rc","vbr","-b:v","0","-cq","29"]+audio_args,job)
                            encoded = True
                        except CancelledError: raise
                        except MediaError:
                            for partial_file in (tv, ta):
                                try:
                                    partial_file.unlink(missing_ok=True)
                                except OSError:
                                    pass
                            chosen_encoder = "libx264"
                            digest=hashlib.sha256(json.dumps([source_key, chosen_encoder, track_idx, segment["frameStart"], segment["frames"]]).encode()).hexdigest()
                            video=segment_folder/f"{digest}.mp4"; audio=segment_folder/f"{digest}.wav"
                            if not video.is_file() or not audio.is_file() or video.stat().st_size <= 0 or audio.stat().st_size <= 0:
                                self._run(common+video_args+["-c:v","libx264","-preset","veryfast","-crf","29","-threads","2"]+audio_args,job)
                                encoded = True
                    else:
                        self._run(common+video_args+["-c:v","libx264","-preset","veryfast","-crf","29","-threads","2"]+audio_args,job)
                        encoded = True
                    if job["cancel"].is_set(): raise CancelledError("Superseded preview")
                    if encoded:
                        if not tv.is_file() or tv.stat().st_size <= 0 or not ta.is_file() or ta.stat().st_size <= 0:
                            raise MediaError("Preview segment encoder produced an empty output file")
                        tv.replace(video)
                        ta.replace(audio)
                videos.append(video);audios.append(audio)
                with self.lock:
                    job["progress"] = .9 * (index+1)/len(plan)
            token=uuid4().hex
            vl=output.parent/f"{token}.video.txt"; al=output.parent/f"{token}.audio.txt"; result=output.parent/f"{token}.partial.mp4"
            manifest_tmp=output.parent/f"{token}.partial.json"
            temporary.extend([vl,al,result,manifest_tmp])
            # Only generated hexadecimal filenames are used in concat manifests.
            for file,paths in [(vl,videos),(al,audios)]: file.write_text("".join(f"file 'segments/{p.name}'\n" for p in paths),encoding="utf-8")
            self._run([self.ops.config.ffmpeg_path,"-hide_banner","-loglevel","error","-y","-f","concat","-safe","1","-i",str(vl),"-f","concat","-safe","1","-i",str(al),"-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-b:a","128k","-movflags","+faststart",str(result)],job)
            probe=probe_media(result,self.ops.config.ffprobe_path,job["cancel"].is_set)
            actual=float((probe.get("format") or {}).get("duration") or 0)
            if abs(actual-plan[-1]["mediaEnd"]) > max(.1,2/fps): raise MediaError("Preview duration did not match its source map")
            if job["cancel"].is_set(): raise CancelledError("Superseded preview")
            result.replace(output)
            manifest_tmp.write_text(json.dumps(dict(segments=plan,duration=actual)),encoding="utf-8")
            manifest_tmp.replace(manifest)
            with self.lock:
                job.update(status="ready",progress=1)
        except CancelledError:
            with self.lock:
                job.update(status="cancelled",error="A newer edit replaced this preview")
        except Exception as exc:
            with self.lock:
                job.update(status="failed",error=str(exc))
        finally:
            for path in temporary: path.unlink(missing_ok=True)
