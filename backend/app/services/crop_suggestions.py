from __future__ import annotations

import hashlib
import json
import math
import threading
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from ..db import Database
from .speaker_chunking import needs_speaker_chunks
from ..domain import stack_top

try:
    import av
except ImportError:  # Core UI can still open when an installation needs updating.
    av = None

try:  # The rest of Clipzzz remains usable if the optional local analyser is unavailable.
    import cv2  # type: ignore
except ImportError:  # pragma: no cover - exercised through the capability failure path.
    cv2 = None


ANALYZER_VERSION = "stanley-camera-director-v11"
SAMPLE_INTERVAL_SECONDS = 0.25
MAX_SAMPLES = 720
MAX_KEYFRAMES = 120
EXACT_SCENE_SCAN_WIDTH = 256
MIN_EXACT_SCENE_GAP_SECONDS = 0.35
MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
YUNET_MODEL = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
VIT_TRACK_MODEL = MODELS_DIR / "object_tracking_vittrack_2023sep.onnx"
SFACE_MODEL = MODELS_DIR / "face_recognition_sface_2021dec.onnx"
# OpenCV's published SFace cosine same-identity threshold is 0.363; a slightly
# stricter bound keeps two hosts from ever merging into one person.
SFACE_SAME_PERSON_COSINE = 0.40

MOVEMENT_SETTINGS = {
    # The virtual camera stays parked inside a generous framing window. Once a
    # subject crosses that boundary it performs one minimum-jerk "dolly" move
    # and parks again, instead of continually copying detector coordinates.
    "locked": {"trigger": 0.180, "settle": 0.060, "min_duration": 1.25, "max_duration": 3.50, "curve_step": 0.18},
    # Slow dolly moves read too slow on podcast footage; land them quicker.
    "smooth": {"trigger": 0.120, "settle": 0.045, "min_duration": 0.55, "max_duration": 1.80, "curve_step": 0.14},
    "responsive": {"trigger": 0.075, "settle": 0.025, "min_duration": 0.48, "max_duration": 1.50, "curve_step": 0.11},
}


class _PersonRegistry:
    """Cluster face embeddings into the persistent people of one video.

    Online clustering with running centroids: a face joins the closest person
    when its cosine similarity clears the SFace same-identity threshold and
    otherwise founds a new person. A wide two-shot, a close-up and a profile
    of the same host all land on one id, which is what lets a voice be bound
    to a person rather than to a screen position.
    """

    def __init__(self, max_people: int = 8) -> None:
        self.centroids: list[Any] = []
        self.counts: list[int] = []
        self.max_people = max_people

    @staticmethod
    def _normalise(vector: Any) -> Any:
        norm = float(sum(float(v) * float(v) for v in vector)) ** 0.5
        return [float(v) / norm for v in vector] if norm > 0 else [float(v) for v in vector]

    def assign(self, embedding: Any) -> Optional[int]:
        vector = self._normalise(list(embedding))
        best_index, best_similarity = None, -1.0
        for index, centroid in enumerate(self.centroids):
            similarity = sum(a * b for a, b in zip(vector, centroid))
            if similarity > best_similarity:
                best_index, best_similarity = index, similarity
        if best_index is not None and best_similarity >= SFACE_SAME_PERSON_COSINE:
            count = self.counts[best_index]
            merged = [(c * count + v) / (count + 1) for c, v in zip(self.centroids[best_index], vector)]
            self.centroids[best_index] = self._normalise(merged)
            self.counts[best_index] += 1
            return best_index
        if len(self.centroids) >= self.max_people:
            return None
        self.centroids.append(vector)
        self.counts.append(1)
        return len(self.centroids) - 1

    def summary(self) -> list[dict[str, Any]]:
        return [{"person": index, "sightings": count} for index, count in enumerate(self.counts)]


class CropSuggestionError(RuntimeError):
    pass


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


class CropSuggestionService:
    """Read-only local face/scene analysis that proposes validated crop keyframes."""

    _tls = threading.local()

    @classmethod
    def _cached_cascade(cls, filename: str) -> Any:
        cache = getattr(cls._tls, "cascades", None)
        if cache is None:
            cache = {}
            cls._tls.cascades = cache
        cached = cache.get(filename)
        if cached is not None and not cached.empty():
            return cached
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + filename)
        if not cascade.empty():
            cache[filename] = cascade
        return cascade

    def __init__(self, database: Database) -> None:
        self.database = database

    def _context(self, candidate_id: str) -> dict[str, Any]:
        row = self.database.query_one(
            """SELECT c.id,c.title,c.profile_id,c.source_id,c.status,
                      s.filename,s.original_path,s.proxy_path,s.sha256,s.duration_ms,s.width,s.height
               FROM clip_candidates c JOIN sources s ON s.id=c.source_id WHERE c.id=?""",
            (candidate_id,),
        )
        if not row:
            raise CropSuggestionError("candidate not found")
        return row

    @staticmethod
    def _select_media(row: Mapping[str, Any]) -> tuple[Path, str]:
        proxy = Path(str(row.get("proxy_path") or "")) if row.get("proxy_path") else None
        if proxy and proxy.is_file():
            return proxy.resolve(), "proxy"
        original = Path(str(row.get("original_path") or ""))
        if original.is_file():
            return original.resolve(), "original"
        raise CropSuggestionError("candidate media is unavailable; reconnect the original or rebuild its proxy")

    @staticmethod
    def _media_fingerprint(path: Path, kind: str, row: Mapping[str, Any]) -> dict[str, Any]:
        stat = path.stat()
        path_token = hashlib.sha256(str(path).casefold().encode("utf-8")).hexdigest()
        return {
            "kind": kind,
            "path_token": path_token,
            "size_bytes": int(stat.st_size),
            "mtime_ns": int(stat.st_mtime_ns),
            "source_sha256": str(row.get("sha256") or ""),
        }

    def verify_media_fingerprint(self, candidate_id: str, expected: Mapping[str, Any]) -> None:
        row = self._context(candidate_id)
        path, kind = self._select_media(row)
        current = self._media_fingerprint(path, kind, row)
        if current != dict(expected):
            raise CropSuggestionError("candidate media changed after analysis; create a new crop preview")

    @staticmethod
    def _mapped_crop(
        center_x: float,
        center_y: float,
        source_width: int,
        source_height: int,
        output_width: int,
        output_height: int,
        zoom: float,
    ) -> tuple[float, float]:
        requested_width = max(output_width, int(round(output_width * zoom / 2.0)) * 2)
        requested_height = max(output_height, int(round(output_height * zoom / 2.0)) * 2)
        factor = max(requested_width / source_width, requested_height / source_height)
        scaled_width = source_width * factor
        scaled_height = source_height * factor

        def coordinate(center: float, scaled: float, output: int) -> float:
            overflow = scaled - output
            if overflow <= 1.0:
                return 0.5
            return _clamp((center * scaled - output / 2.0) / overflow)

        return coordinate(center_x, scaled_width, output_width), coordinate(center_y, scaled_height, output_height)

    @staticmethod
    def _choose_subject(
        subjects: list[dict[str, Any]],
        frame_width: int,
        frame_height: int,
        previous: Optional[tuple[float, float]],
        scene_cut: bool,
        speaker_x: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        if not subjects:
            return None
        frame_area = max(1.0, float(frame_width * frame_height))
        max_activity = max((float(subject.get("activity") or 0.0) for subject in subjects), default=0.0)
        candidates: list[tuple[float, dict[str, Any]]] = []
        for subject in subjects:
            x, y, width, height = subject["box"]
            center_x = _clamp((x + width / 2.0) / frame_width)
            anchor = 0.43 if subject.get("kind") == "face" else 0.40
            center_y = _clamp((y + height * anchor) / frame_height)
            area = width * height / frame_area
            distance = 0.0 if previous is None or scene_cut else math.hypot(center_x - previous[0], center_y - previous[1])
            raw_activity = max(0.0, float(subject.get("activity") or 0.0))
            # Relative mouth/body motion is a more reliable local clue for the
            # current speaker than a fixed motion threshold across every video.
            activity = _clamp(raw_activity / max(0.012, max_activity)) if max_activity > 0 else 0.0
            confidence = _clamp(float(subject.get("confidence") or 0.6))
            prominence = min(1.0, math.sqrt(max(0.0, area)) * 3.2)
            centre_preference = 1.0 - min(1.0, abs(center_x - 0.5) * 1.5)
            face_bonus = 0.08 if subject.get("kind") == "face" else 0.0
            # When diarization has taught us where the current speaker sits,
            # the face at that position outranks prominence and centre bias so
            # the camera follows the conversation, not the biggest head.
            speaker_alignment = 0.0
            if speaker_x is not None and subject.get("kind") == "face":
                speaker_alignment = max(0.0, 1.0 - abs(center_x - speaker_x) * 3.0)
            score = (
                prominence * 0.40
                + activity * 0.34
                + confidence * 0.14
                + centre_preference * 0.12
                + face_bonus
                + speaker_alignment * 0.42
                - distance * (0.52 if previous is not None and not scene_cut else 0.0)
            )
            candidates.append((score, {
                **subject,
                "center_x": center_x,
                "center_y": center_y,
                "director_score": round(score, 4),
            }))
        return max(candidates, key=lambda item: item[0])[1]

    @staticmethod
    def _active_speaker_at(intervals: Sequence[tuple[float, float, str]], time: float) -> Optional[str]:
        for start, end, speaker in intervals:
            if start - 0.15 <= time <= end + 0.15:
                return speaker
            if start > time + 0.15:
                break
        return None

    @classmethod
    def _build_speaker_face_map(
        cls,
        samples: Sequence[Mapping[str, Any]],
        intervals: Sequence[tuple[float, float, str]],
    ) -> dict[str, dict[str, Any]]:
        """Learn where each diarized voice sits on screen from mouth motion.

        For every sample where at least two faces are visible while exactly one
        labelled speaker is talking, the face with the most mouth movement votes
        for that speaker's horizontal position. Podcast seating is stable, so a
        few dozen votes identify each chair; the map is withheld for a speaker
        whose votes do not clearly favour one position.
        """

        if not intervals:
            return {}
        bins = 5
        votes: dict[str, list[list[float]]] = {}
        for sample in samples:
            speaker = cls._active_speaker_at(intervals, float(sample["time"]))
            if not speaker:
                continue
            faces = [
                subject for subject in sample.get("subjects") or []
                if subject.get("kind") == "face"
            ]
            if len(faces) < 2:
                continue
            frame_width = max(1, int(sample.get("frame_width") or 1))
            activities = [max(0.0, float(face.get("activity") or 0.0)) for face in faces]
            total = sum(activities)
            if total <= 0.0005:
                continue
            best_index = max(range(len(faces)), key=lambda i: activities[i])
            # A vote only counts when one mouth clearly moves more than the rest.
            if activities[best_index] < 0.55 * total:
                continue
            x, _y, width, _height = faces[best_index]["box"]
            center_x = _clamp((x + width / 2.0) / frame_width)
            bucket = min(bins - 1, int(center_x * bins))
            speaker_votes = votes.setdefault(speaker, [[0.0, 0.0, 0.0] for _ in range(bins)])
            speaker_votes[bucket][0] += 1.0
            speaker_votes[bucket][1] += activities[best_index] / total
            speaker_votes[bucket][2] += center_x
        result: dict[str, dict[str, Any]] = {}
        for speaker, buckets in votes.items():
            ranked = sorted(range(bins), key=lambda i: buckets[i][1], reverse=True)
            best, runner_up = buckets[ranked[0]], buckets[ranked[1]]
            if best[0] < 3 or best[1] < 1.35 * max(0.001, runner_up[1]):
                continue
            result[speaker] = {
                "x": round(best[2] / best[0], 4),
                "votes": int(best[0]),
                "strength": round(best[1] / max(0.001, best[1] + runner_up[1]), 3),
            }
        # Two-hander inference: on a fixed two-seat show, once one voice owns a
        # seat, the other frequent voice almost certainly owns the other one —
        # even if its own mouth votes were too noisy to qualify directly.
        if len(result) == 1:
            two_face_samples = [s for s in samples if sum(1 for f in (s.get("subjects") or []) if f.get("kind") == "face") >= 2]
            if len(two_face_samples) >= 6:
                mapped_speaker, mapped = next(iter(result.items()))
                speech_totals: dict[str, float] = {}
                for start, end, speaker in intervals:
                    speech_totals[speaker] = speech_totals.get(speaker, 0.0) + (end - start)
                others = sorted(
                    ((total, speaker) for speaker, total in speech_totals.items() if speaker != mapped_speaker),
                    reverse=True,
                )
                if others and others[0][0] >= 8.0:
                    other_positions: list[float] = []
                    for sample in two_face_samples:
                        frame_width = max(1, int(sample.get("frame_width") or 1))
                        faces_x = sorted(
                            _clamp((f["box"][0] + f["box"][2] / 2.0) / frame_width)
                            for f in sample.get("subjects") or [] if f.get("kind") == "face"
                        )
                        farthest = max(faces_x, key=lambda x: abs(x - float(mapped["x"])))
                        if abs(farthest - float(mapped["x"])) >= 0.18:
                            other_positions.append(farthest)
                    if len(other_positions) >= 6:
                        result[others[0][1]] = {
                            "x": round(sum(other_positions) / len(other_positions), 4),
                            "votes": len(other_positions),
                            "strength": 0.5,
                            "inferred": True,
                        }
        return result

    @staticmethod
    def _face_detector() -> Any | None:
        if cv2 is None or not YUNET_MODEL.is_file() or not hasattr(cv2, "FaceDetectorYN"):
            return None
        try:
            return cv2.FaceDetectorYN.create(str(YUNET_MODEL), "", (320, 320), 0.62, 0.3, 5000)
        except Exception:
            return None

    @classmethod
    def _face_recognizer(cls) -> Any | None:
        if cv2 is None or not SFACE_MODEL.is_file() or not hasattr(cv2, "FaceRecognizerSF"):
            return None
        cached = getattr(cls._tls, "sface", None)
        if cached is not None:
            return cached
        try:
            cached = cv2.FaceRecognizerSF.create(str(SFACE_MODEL), "")
            cls._tls.sface = cached
            return cached
        except Exception:
            return None

    @classmethod
    def _bind_speakers_to_persons(
        cls,
        samples: Sequence[Mapping[str, Any]],
        intervals: Sequence[tuple[float, float, str]],
    ) -> dict[str, dict[str, Any]]:
        """Decide which recognised person each diarized voice belongs to.

        Two vote sources, strongest first: (1) solo-shot anchoring — edited
        footage cuts to the person speaking, so one person alone on screen
        during a sustained stretch of one voice is that voice, mics and caps
        notwithstanding; (2) mouth motion — when several people share the
        frame, the clearly moving mouth votes for the active voice.
        """

        if not intervals:
            return {}
        interval_lengths: dict[tuple[float, float, str], float] = {
            interval: interval[1] - interval[0] for interval in intervals
        }
        votes: dict[str, dict[int, float]] = {}
        for sample in samples:
            time = float(sample["time"])
            active = None
            for interval in intervals:
                if interval[0] - 0.15 <= time <= interval[1] + 0.15:
                    active = interval
                    break
                if interval[0] > time + 0.15:
                    break
            if active is None:
                continue
            speaker = active[2]
            faces = [
                subject for subject in sample.get("subjects") or []
                if subject.get("kind") == "face" and subject.get("person") is not None
            ]
            if not faces:
                continue
            speaker_votes = votes.setdefault(speaker, {})
            if len(faces) == 1 and interval_lengths.get(active, 0.0) >= 2.5:
                speaker_votes[int(faces[0]["person"])] = speaker_votes.get(int(faces[0]["person"]), 0.0) + 2.0
                continue
            if len(faces) >= 2:
                activities = [max(0.0, float(face.get("activity") or 0.0)) for face in faces]
                total = sum(activities)
                if total <= 0.0005:
                    continue
                best = max(range(len(faces)), key=lambda i: activities[i])
                if activities[best] >= 0.55 * total:
                    person = int(faces[best]["person"])
                    speaker_votes[person] = speaker_votes.get(person, 0.0) + 1.0
        binding: dict[str, dict[str, Any]] = {}
        taken: set[int] = set()
        speech_totals: dict[str, float] = {}
        for start, end, speaker in intervals:
            speech_totals[speaker] = speech_totals.get(speaker, 0.0) + (end - start)
        for speaker in sorted(votes, key=lambda s: speech_totals.get(s, 0.0), reverse=True):
            ranked = sorted(votes[speaker].items(), key=lambda item: item[1], reverse=True)
            ranked = [(person, score) for person, score in ranked if person not in taken]
            if not ranked:
                continue
            person, score = ranked[0]
            runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
            if score < 3.0 or score < 1.4 * max(0.5, runner_up):
                continue
            binding[speaker] = {"person": person, "votes": round(score, 1)}
            taken.add(person)
        return binding

    @staticmethod
    def _activity(gray: Any, previous_gray: Any, box: tuple[int, int, int, int], *, mouth: bool = False) -> float:
        if previous_gray is None or previous_gray.shape != gray.shape:
            return 0.0
        x, y, width, height = box
        if mouth:
            y += int(height * 0.48)
            height = max(1, int(height * 0.44))
            x += int(width * 0.12)
            width = max(1, int(width * 0.76))
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(gray.shape[1], x + width), min(gray.shape[0], y + height)
        if x2 <= x1 or y2 <= y1:
            return 0.0
        difference = cv2.absdiff(gray[y1:y2, x1:x2], previous_gray[y1:y2, x1:x2])
        return float(difference.mean() / 255.0)

    @staticmethod
    def _is_scene_cut(histogram_distance: float, frame_difference: float) -> bool:
        """Separate a real edit from ordinary movement inside one shot.

        A large colour-distribution jump is sufficient on its own. Same-room
        reverse angles are subtler, so they must also have a strong whole-frame
        pixel change. This catches edits between visually similar speakers
        without treating a hand gesture or camera movement as a new scene.
        """
        return histogram_distance >= 0.40 or (
            histogram_distance >= 0.18 and frame_difference >= 0.11
        )

    @classmethod
    def _detect_exact_scene_cuts(
        cls,
        path: Path,
        clip_start: float,
        clip_end: float,
    ) -> list[dict[str, float]]:
        """Find source edits on the first frame of the new shot.

        Subject tracking is deliberately sampled because face detection is
        expensive. Scene detection is much cheaper, so it receives its own
        sequential frame pass. This avoids rounding a real cut up to the next
        250 ms tracking sample (or further on long clips).
        """
        if cv2 is None:
            raise CropSuggestionError("local scene detection is unavailable")
        if av is None:
            raise CropSuggestionError("exact scene detection needs PyAV; rerun project setup")
        try:
            container = av.open(str(path))
        except (OSError, ValueError) as exc:
            raise CropSuggestionError("candidate media could not be opened for exact scene detection") from exc
        try:
            stream = container.streams.video[0]
            stream.codec_context.thread_count = 2
            fps = float(stream.average_rate or stream.base_rate or 30)
            frame_duration = 1.0 / fps if fps > 0.0 else 1.0 / 30.0
            container.seek(int(max(0.0, clip_start - frame_duration) / stream.time_base), stream=stream)
            previous_histogram: Any = None
            previous_gray: Any = None
            candidates: list[dict[str, float]] = []
            for decoded in container.decode(stream):
                if decoded.pts is None:
                    raise CropSuggestionError("video frame is missing its presentation timestamp")
                # OpenCV's POS_MSEC can subtract the stream start offset. In some
                # videos this labelled every new shot one frame early. Keep the
                # actual PTS used by FFmpeg and the browser, including offsets.
                time = float(decoded.pts * decoded.time_base)
                if time < clip_start - frame_duration - 0.001:
                    continue
                if time > clip_end + frame_duration + 0.001:
                    break
                width = min(EXACT_SCENE_SCAN_WIDTH, decoded.width)
                height = max(1, round(decoded.height * width / decoded.width))
                small = decoded.reformat(width=width, height=height, format="bgr24").to_ndarray()
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
                histogram = cv2.calcHist([hsv], [0, 1], None, [24, 16], [0, 180, 0, 256])
                cv2.normalize(histogram, histogram)
                if previous_histogram is not None and previous_gray is not None:
                    histogram_distance = float(cv2.compareHist(
                        previous_histogram, histogram, cv2.HISTCMP_BHATTACHARYYA,
                    ))
                    frame_difference = float(cv2.absdiff(previous_gray, gray).mean() / 255.0)
                    if (
                        clip_start + 0.05 < time < clip_end - 0.05
                        and cls._is_scene_cut(histogram_distance, frame_difference)
                    ):
                        candidates.append({
                            "time": round(time, 3),
                            "scene_distance": round(histogram_distance, 4),
                            "frame_difference": round(frame_difference, 4),
                            "score": histogram_distance + frame_difference * 1.5,
                        })
                previous_histogram = histogram
                previous_gray = gray

            # A flash or very short dissolve can trigger several adjacent
            # frames. Keep the strongest frame in that tiny cluster, while
            # preserving normal rapid editorial cuts.
            clusters: list[list[dict[str, float]]] = []
            for candidate in candidates:
                if (
                    clusters
                    and candidate["time"] - clusters[-1][-1]["time"] <= MIN_EXACT_SCENE_GAP_SECONDS
                ):
                    clusters[-1].append(candidate)
                else:
                    clusters.append([candidate])
            result: list[dict[str, float]] = []
            for cluster in clusters:
                strongest = max(cluster, key=lambda item: item["score"])
                result.append({key: value for key, value in strongest.items() if key != "score"})
            return result
        finally:
            container.close()

    @classmethod
    def _detect_subjects(
        cls,
        small: Any,
        gray: Any,
        previous_gray: Any,
        focus: str,
        face_detector: Any | None,
        frontal_cascade: Any,
        profile_cascade: Any,
        upper_body_cascade: Any,
    ) -> tuple[list[dict[str, Any]], int, int]:
        height, width = gray.shape[:2]
        faces: list[dict[str, Any]] = []
        if face_detector is not None:
            try:
                face_detector.setInputSize((width, height))
                _unused, detected = face_detector.detect(small)
                if detected is not None:
                    for row in detected:
                        x, y, box_width, box_height = (int(round(float(value))) for value in row[:4])
                        if box_width < 12 or box_height < 12:
                            continue
                        box = (x, y, box_width, box_height)
                        faces.append({
                            "kind": "face",
                            "box": box,
                            "confidence": float(row[-1]),
                            "activity": cls._activity(gray, previous_gray, box, mouth=True),
                            # The full YuNet row carries the five landmarks that
                            # SFace alignment needs for identity embeddings.
                            "detection_row": row,
                        })
            except Exception:
                faces = []
        # Only fall back to legacy Haar cascades when YuNet is unavailable; running
        # 3 slow Haar detectors on every non-face frame (B-roll, landscapes) wastes
        # ~10x CPU and mostly creates false positives.
        if not faces and face_detector is None:
            minimum = max(24, min(gray.shape[:2]) // 22)
            raw_faces = frontal_cascade.detectMultiScale(
                gray, scaleFactor=1.08, minNeighbors=5, minSize=(minimum, minimum),
            )
            raw_profiles = profile_cascade.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=5, minSize=(minimum, minimum),
            )
            for raw in list(raw_faces) + list(raw_profiles):
                box = tuple(int(value) for value in raw)
                faces.append({
                    "kind": "face",
                    "box": box,
                    "confidence": 0.58,
                    "activity": cls._activity(gray, previous_gray, box, mouth=True),
                })

        bodies: list[dict[str, Any]] = []
        if focus == "body":
            for face in faces:
                x, y, box_width, box_height = face["box"]
                body_width = int(box_width * 2.45)
                body_height = int(box_height * 4.0)
                body_x = max(0, x - (body_width - box_width) // 2)
                body_y = max(0, y - int(box_height * 0.32))
                body_width = min(width - body_x, body_width)
                body_height = min(height - body_y, body_height)
                body_box = (body_x, body_y, body_width, body_height)
                bodies.append({
                    "kind": "body",
                    "box": body_box,
                    "confidence": face["confidence"],
                    "activity": cls._activity(gray, previous_gray, body_box),
                })
        if (focus == "body" and not bodies) or (focus == "auto" and not faces):
            minimum_width = max(36, width // 20)
            minimum_height = max(48, height // 10)
            raw_bodies = upper_body_cascade.detectMultiScale(
                gray, scaleFactor=1.06, minNeighbors=3, minSize=(minimum_width, minimum_height),
            )
            for raw in raw_bodies:
                box = tuple(int(value) for value in raw)
                bodies.append({
                    "kind": "body",
                    "box": box,
                    "confidence": 0.52,
                    "activity": cls._activity(gray, previous_gray, box),
                })
        selected_subjects = bodies if focus == "body" else faces or bodies
        return selected_subjects, len(faces), len(bodies)

    @staticmethod
    def _add_frame(frames: list[dict[str, Any]], time: float, x: float, y: float, zoom: float, *, hard: bool = False) -> None:
        rounded_time = round(time, 3)
        item = {
            "time": rounded_time,
            "x": round(_clamp(x), 4),
            "y": round(_clamp(y), 4),
            "zoom": round(zoom, 4),
            "_hard": hard,
        }
        if frames and int(round(frames[-1]["time"] * 1000)) == int(round(rounded_time * 1000)):
            item["_hard"] = bool(frames[-1].get("_hard")) or hard
            frames[-1] = item
        else:
            frames.append(item)

    @classmethod
    def _build_keyframes(
        cls,
        observations: list[dict[str, Any]],
        clip_start: float,
        clip_end: float,
        base_crop: Mapping[str, Any],
        movement_speed: str = "smooth",
    ) -> list[dict[str, Any]]:
        movement = MOVEMENT_SETTINGS.get(movement_speed, MOVEMENT_SETTINGS["smooth"])
        zoom = float(base_crop.get("zoom", 1.0))
        base_x = float(base_crop.get("x", 0.5))
        base_y = float(base_crop.get("y", 0.5))
        frames: list[dict[str, Any]] = []
        reliable = [
            observation for observation in observations
            if observation.get("detected") or observation.get("held")
        ]
        first = reliable[0] if reliable else None
        state_x = float(first.get("crop_x", base_x)) if first else base_x
        state_y = float(first.get("crop_y", base_y)) if first else base_y
        cls._add_frame(frames, clip_start, state_x, state_y, zoom, hard=True)

        index = 0
        while index < len(observations):
            observation = observations[index]
            time = float(observation["time"])
            target_x = float(observation.get("crop_x", base_x))
            target_y = float(observation.get("crop_y", base_y))
            scene_cut = bool(observation.get("scene_cut")) and time > clip_start + 0.05
            if scene_cut:
                before_time = max(clip_start, min(time - 0.04, clip_end))
                if before_time > frames[-1]["time"] + 0.001:
                    cls._add_frame(frames, before_time, state_x, state_y, zoom, hard=True)
                state_x, state_y = target_x, target_y
                cls._add_frame(frames, min(time, clip_end), state_x, state_y, zoom, hard=True)
                index += 1
                continue

            # Missing detections do not pull the camera back to centre. It stays
            # parked until the same/new subject is reliable again.
            if not observation.get("detected") and not observation.get("held"):
                index += 1
                continue

            distance = math.hypot(target_x - state_x, target_y - state_y)
            trigger = float(movement["trigger"])
            if distance <= trigger:
                index += 1
                continue

            duration = _clamp(
                float(movement["min_duration"]) + distance * 2.2,
                float(movement["min_duration"]),
                float(movement["max_duration"]),
            )
            move_end = min(clip_end, time + duration)
            maximum_move_end = min(clip_end, time + float(movement["max_duration"]))

            # If the subject is still travelling in broadly the same direction,
            # keep this as one continuous camera move instead of stopping and
            # starting a series of short corrections.
            direction_x = target_x - state_x
            direction_y = target_y - state_y
            direction_length = max(0.0001, math.hypot(direction_x, direction_y))
            previous_target_x, previous_target_y = target_x, target_y
            travelling_until = time
            for future in observations[index + 1:]:
                future_time = float(future["time"])
                if future_time > maximum_move_end + 0.001 or future.get("scene_cut"):
                    break
                if not future.get("detected") and not future.get("held"):
                    continue
                future_x = float(future.get("crop_x", previous_target_x))
                future_y = float(future.get("crop_y", previous_target_y))
                step_x = future_x - previous_target_x
                step_y = future_y - previous_target_y
                step_length = math.hypot(step_x, step_y)
                if step_length >= 0.008:
                    alignment = (
                        step_x * direction_x + step_y * direction_y
                    ) / (step_length * direction_length)
                    if alignment < -0.2:
                        break
                    travelling_until = future_time
                previous_target_x, previous_target_y = future_x, future_y
            if travelling_until > time:
                move_end = max(
                    move_end,
                    min(maximum_move_end, travelling_until + 0.25),
                )

            # Do not interpolate across an edit. A cut is a new composition and
            # receives an immediate reset below.
            for future in observations[index + 1:]:
                future_time = float(future["time"])
                if future.get("scene_cut") and future_time < move_end:
                    move_end = max(time, future_time - 0.04)
                    break

            # Aim where the subject is expected to be at the end of the glide,
            # rather than completing a move toward an already stale position.
            aim = observation
            future_index = index
            while future_index + 1 < len(observations):
                future = observations[future_index + 1]
                future_time = float(future["time"])
                if future_time > move_end + 0.001 or future.get("scene_cut"):
                    break
                future_index += 1
                if future.get("detected") or future.get("held"):
                    aim = future
            aim_x = float(aim.get("crop_x", target_x))
            aim_y = float(aim.get("crop_y", target_y))
            aim_distance = math.hypot(aim_x - state_x, aim_y - state_y)
            settle = float(movement["settle"])
            if aim_distance > settle:
                retained = settle / aim_distance
                destination_x = aim_x + (state_x - aim_x) * retained
                destination_y = aim_y + (state_y - aim_y) * retained
            else:
                destination_x, destination_y = aim_x, aim_y

            start_x, start_y = state_x, state_y
            span = max(0.001, move_end - time)
            steps = max(3, int(math.ceil(span / float(movement["curve_step"]))))
            cls._add_frame(frames, time, start_x, start_y, zoom)
            for step in range(1, steps + 1):
                amount = step / steps
                # Quintic minimum-jerk curve: zero velocity and acceleration at
                # both ends, which feels like a camera carriage on wheels.
                eased = amount ** 3 * (10 - 15 * amount + 6 * amount ** 2)
                frame_time = time + span * amount
                cls._add_frame(
                    frames,
                    frame_time,
                    start_x + (destination_x - start_x) * eased,
                    start_y + (destination_y - start_y) * eased,
                    zoom,
                )
            state_x, state_y = destination_x, destination_y
            index = max(index + 1, future_index + 1)

        cls._add_frame(frames, clip_end, state_x, state_y, zoom, hard=True)
        if len(frames) > MAX_KEYFRAMES:
            hard_indexes = {index for index, frame in enumerate(frames) if frame.get("_hard")}
            ordinary = [index for index in range(len(frames)) if index not in hard_indexes]
            if len(hard_indexes) >= MAX_KEYFRAMES:
                hard = sorted(hard_indexes)
                step = len(hard) / MAX_KEYFRAMES
                selected = {hard[min(len(hard) - 1, int(index * step))] for index in range(MAX_KEYFRAMES)}
                selected.update({0, len(frames) - 1})
                while len(selected) > MAX_KEYFRAMES:
                    selected.remove(sorted(selected - {0, len(frames) - 1})[-1])
            else:
                available = MAX_KEYFRAMES - len(hard_indexes)
                selected = set(hard_indexes)
                if available and ordinary:
                    step = len(ordinary) / available
                    selected.update(ordinary[min(len(ordinary) - 1, int(index * step))] for index in range(available))
            frames = [frame for index, frame in enumerate(frames) if index in selected]

        result: list[dict[str, Any]] = []
        for index, frame in enumerate(frames):
            clean = {key: value for key, value in frame.items() if not key.startswith("_")}
            clean["id"] = f"crop-auto-{index + 1}-{int(round(clean['time'] * 1000))}"
            result.append(clean)
        return result

    def _analyse_media(
        self,
        path: Path,
        clip_start: float,
        clip_end: float,
        output_width: int,
        output_height: int,
        zoom: float,
        base_crop: Mapping[str, Any],
        focus: str = "auto",
        speaker_intervals: Sequence[tuple[float, float, str]] = (),
    ) -> dict[str, Any]:
        if cv2 is None:
            raise CropSuggestionError("local face analysis is unavailable; rerun Clipzzz's project setup")
        capture = cv2.VideoCapture(str(path))
        if not capture.isOpened():
            raise CropSuggestionError("candidate media could not be opened for local crop analysis")
        try:
            source_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            source_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            if source_width <= 0 or source_height <= 0:
                raise CropSuggestionError("candidate media dimensions are invalid")
            frontal_cascade = self._cached_cascade("haarcascade_frontalface_alt2.xml")
            profile_cascade = self._cached_cascade("haarcascade_profileface.xml")
            upper_body_cascade = self._cached_cascade("haarcascade_upperbody.xml")
            if frontal_cascade.empty() or profile_cascade.empty() or upper_body_cascade.empty():
                raise CropSuggestionError("Clipzzz's local subject detectors could not be loaded")
            face_detector = self._face_detector()
            face_recognizer = self._face_recognizer()
            person_registry = _PersonRegistry()

            duration = max(0.001, clip_end - clip_start)
            interval = max(SAMPLE_INTERVAL_SECONDS, duration / MAX_SAMPLES)
            try:
                exact_scene_cuts = self._detect_exact_scene_cuts(path, clip_start, clip_end)
                exact_scene_scan = True
            except CropSuggestionError:
                # Face tracking can still proceed if the dedicated second
                # decoder is unavailable. The sampled classifier below remains
                # a safe fallback rather than failing the whole edit.
                exact_scene_cuts = []
                exact_scene_scan = False
            observations: list[dict[str, Any]] = []
            samples: list[dict[str, Any]] = []
            previous_histogram: Any = None
            previous_scene_gray: Any = None
            previous_subject: Optional[tuple[float, float]] = None
            previous_gray: Any = None
            missing_samples = 0
            last_scene_time = clip_start - 2.0
            face_samples = 0
            multiple_face_samples = 0
            body_samples = 0
            subject_samples = 0
            scene_changes = 0
            exact_cut_index = 0
            previous_sample_time = clip_start - 0.001
            fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
            can_linear = (
                1.0 <= fps <= 240.0
                and interval <= 2.5
                and hasattr(capture, "grab")
                and hasattr(capture, "retrieve")
            )
            linear_ready = False
            linear_frame_index = 0
            if can_linear:
                capture.set(cv2.CAP_PROP_POS_MSEC, clip_start * 1000.0)
            time = clip_start
            while time <= clip_end + 0.001:
                if can_linear:
                    target_frame_index = max(0, int(round((time - clip_start) * fps)))
                    if not linear_ready:
                        ok, frame = capture.read()
                        linear_ready = True
                        linear_frame_index = 1
                    else:
                        skip = target_frame_index - linear_frame_index
                        if skip < 0 or skip > int(fps * 3):
                            capture.set(cv2.CAP_PROP_POS_MSEC, time * 1000.0)
                            ok, frame = capture.read()
                            linear_frame_index = target_frame_index + 1
                        else:
                            ok = True
                            for _ in range(skip):
                                if not capture.grab():
                                    ok = False
                                    break
                                linear_frame_index += 1
                            if ok:
                                ok, frame = capture.read()
                                linear_frame_index += 1
                            else:
                                frame = None
                else:
                    capture.set(cv2.CAP_PROP_POS_MSEC, time * 1000.0)
                    ok, frame = capture.read()
                if not ok:
                    break
                # 960px keeps the small faces of a wide two-shot detectable;
                # at 640px a couch-width podcast frame loses both hosts.
                scale = min(1.0, 960.0 / max(1, frame.shape[1]))
                small = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1.0 else frame
                scene_gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                distance = 0.0
                frame_difference = 0.0
                exact_cut: Mapping[str, Any] | None = None
                if exact_scene_scan:
                    while (
                        exact_cut_index < len(exact_scene_cuts)
                        and float(exact_scene_cuts[exact_cut_index]["time"]) <= time + 0.001
                    ):
                        candidate_cut = exact_scene_cuts[exact_cut_index]
                        exact_cut_index += 1
                        if float(candidate_cut["time"]) > previous_sample_time + 0.001:
                            exact_cut = candidate_cut
                    scene_cut = exact_cut is not None
                else:
                    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
                    histogram = cv2.calcHist([hsv], [0, 1], None, [24, 16], [0, 180, 0, 256])
                    cv2.normalize(histogram, histogram)
                    distance = (
                        float(cv2.compareHist(previous_histogram, histogram, cv2.HISTCMP_BHATTACHARYYA))
                        if previous_histogram is not None else 0.0
                    )
                    frame_difference = (
                        float(cv2.absdiff(previous_scene_gray, scene_gray).mean() / 255.0)
                        if previous_scene_gray is not None else 0.0
                    )
                    sampled_scene_cut = (
                        previous_histogram is not None
                        and self._is_scene_cut(distance, frame_difference)
                        and time - last_scene_time >= 0.75
                    )
                    scene_cut = sampled_scene_cut
                    previous_histogram = histogram
                    previous_scene_gray = scene_gray
                if scene_cut:
                    scene_changes += 1
                    last_scene_time = float(exact_cut["time"]) if exact_cut is not None else time
                    # Never diff mouth motion across a shot cut against the previous shot.
                    previous_gray = None

                gray = cv2.equalizeHist(scene_gray)
                subjects, face_count, body_count = self._detect_subjects(
                    small,
                    gray,
                    previous_gray,
                    focus,
                    face_detector,
                    frontal_cascade,
                    profile_cascade,
                    upper_body_cascade,
                )
                # Identity: every clear face becomes an embedding and joins a
                # person cluster, so "who is on screen" survives shot changes.
                if face_recognizer is not None:
                    for subject in subjects:
                        row = subject.get("detection_row")
                        if subject.get("kind") != "face" or row is None:
                            continue
                        try:
                            aligned = face_recognizer.alignCrop(small, row)
                            embedding = face_recognizer.feature(aligned).flatten()
                            subject["person"] = person_registry.assign(embedding)
                        except Exception:
                            subject["person"] = None
                        subject.pop("detection_row", None)
                        x, y, width, height = subject["box"]
                        subject["norm_x"] = _clamp((x + width / 2.0) / max(1, small.shape[1]))
                        subject["norm_y"] = _clamp((y + height * 0.43) / max(1, small.shape[0]))

                # Selection is deferred: first every sample's candidates are
                # collected, then diarized speech teaches which screen position
                # each voice belongs to, and only then are subjects chosen with
                # that map in hand. One decode pass, two logical passes.
                samples.append({
                    "time": time,
                    "observation_time": float(exact_cut["time"]) if exact_cut is not None else time,
                    "scene_cut": scene_cut,
                    "frame_width": small.shape[1],
                    "frame_height": small.shape[0],
                    "subjects": subjects,
                    "face_count": face_count,
                    "body_count": body_count,
                    "scene_distance": round(float(exact_cut.get("scene_distance", distance)) if exact_cut is not None else distance, 4),
                    "frame_difference": round(float(exact_cut.get("frame_difference", frame_difference)) if exact_cut is not None else frame_difference, 4),
                })
                previous_gray = gray
                previous_sample_time = time
                time += interval
            if not samples:
                raise CropSuggestionError("no frames could be sampled from this clip")

            speaker_face_map = self._build_speaker_face_map(samples, speaker_intervals)
            speaker_person_map = self._bind_speakers_to_persons(samples, speaker_intervals)
            previous_subject = None
            missing_samples = 0
            for sample in samples:
                active_speaker = self._active_speaker_at(speaker_intervals, float(sample["time"]))
                mapped = speaker_face_map.get(active_speaker or "")
                speaker_x = float(mapped["x"]) if mapped else None
                scene_cut = bool(sample["scene_cut"])
                if scene_cut:
                    previous_subject = None
                    missing_samples = 0
                selected = self._choose_subject(
                    sample["subjects"], sample["frame_width"], sample["frame_height"],
                    previous_subject, scene_cut, speaker_x=speaker_x,
                )
                detected = selected is not None
                face_count = int(sample["face_count"])
                if detected:
                    subject_samples += 1
                    if selected.get("kind") == "face":
                        face_samples += 1
                    else:
                        body_samples += 1
                    if face_count > 1:
                        multiple_face_samples += 1
                    previous_subject = (float(selected["center_x"]), float(selected["center_y"]))
                    missing_samples = 0
                else:
                    missing_samples += 1
                target = previous_subject if missing_samples <= 6 else None
                if target is None:
                    crop_x = float(base_crop.get("x", 0.5))
                    crop_y = float(base_crop.get("y", 0.5))
                else:
                    target_x = float(selected["center_x"]) if selected is not None else float(target[0])
                    target_y = float(selected["center_y"]) if selected is not None else float(target[1])
                    crop_x, crop_y = self._mapped_crop(
                        target_x, target_y, source_width, source_height,
                        output_width, output_height, zoom,
                    )
                observations.append({
                    "time": round(min(float(sample["observation_time"]), clip_end), 3),
                    "crop_x": crop_x,
                    "crop_y": crop_y,
                    "detected": detected,
                    "held": not detected and target is not None,
                    "face_count": face_count,
                    "body_count": int(sample["body_count"]),
                    "subject_count": len(sample["subjects"]),
                    "subject_type": selected.get("kind") if selected is not None else None,
                    "director_score": selected.get("director_score") if selected is not None else None,
                    "followed_speaker": active_speaker if speaker_x is not None and detected else None,
                    "scene_cut": scene_cut,
                    "scene_distance": sample["scene_distance"],
                    "frame_difference": sample["frame_difference"],
                })
            return {
                "observations": observations,
                "speaker_face_map": speaker_face_map,
                "speaker_person_map": speaker_person_map,
                "persons": person_registry.summary(),
                "samples": samples,
                # Keep the dedicated frame-by-frame scan separate from the
                # slower subject samples. On long clips several real edits can
                # occur between two tracking samples; none may be discarded.
                "scene_cuts": exact_scene_cuts if exact_scene_scan else [
                    {
                        "time": float(observation["time"]),
                        "scene_distance": float(observation.get("scene_distance") or 0.0),
                        "frame_difference": float(observation.get("frame_difference") or 0.0),
                    }
                    for observation in observations if observation.get("scene_cut")
                ],
                "sample_count": len(observations),
                "face_samples": face_samples,
                "multiple_face_samples": multiple_face_samples,
                "body_samples": body_samples,
                "subject_samples": subject_samples,
                "scene_changes": scene_changes,
                "source_width": source_width,
                "source_height": source_height,
                "sample_interval_seconds": round(interval, 3),
            }
        finally:
            capture.release()

    def _speaker_intervals(self, source_id: str, clip_start: float, clip_end: float) -> list[tuple[float, float, str]]:
        """Merge diarized words into per-speaker speech intervals for the clip."""

        rows = self.database.query_all(
            """SELECT w.start_ms, w.end_ms, s.label FROM transcript_words w
            JOIN transcripts t ON t.id = w.transcript_id
            JOIN speakers s ON s.id = w.speaker_id
            WHERE t.source_id = ? AND w.end_ms >= ? AND w.start_ms <= ?
            ORDER BY w.start_ms""",
            (source_id, int(clip_start * 1000), int(clip_end * 1000)),
        )
        intervals: list[tuple[float, float, str]] = []
        for row in rows:
            start = row["start_ms"] / 1000.0
            end = row["end_ms"] / 1000.0
            label = str(row["label"])
            if intervals and intervals[-1][2] == label and start - intervals[-1][1] <= 0.6:
                intervals[-1] = (intervals[-1][0], end, label)
            else:
                intervals.append((start, end, label))
        return intervals

    def _caption_words_for_scenes(
        self,
        source_id: str,
        timeline: Mapping[str, Any],
        clip_start: float,
        clip_end: float,
    ) -> list[Mapping[str, Any]]:
        """Use current diarization even when an old saved timeline predates it."""
        cached = self.database.query_one(
            """SELECT j.result_json FROM processing_jobs j JOIN transcripts t ON t.source_id=j.source_id
               WHERE j.source_id=? AND j.kind='identify_speakers' AND j.status='completed'
                 AND json_extract(j.payload_json,'$.scope')='clip'
                 AND json_extract(j.result_json,'$.transcript_id')=t.id
                 AND json_extract(j.result_json,'$.transcript_updated_at')=t.updated_at
                 AND json_extract(j.result_json,'$.clip_start')<=?
                 AND json_extract(j.result_json,'$.clip_end')>=?
               ORDER BY j.created_at DESC LIMIT 1""", (source_id, clip_start, clip_end),
        )
        if cached:
            words = json.loads(cached['result_json']).get('words') or []
            if words:
                return words
        rows = self.database.query_all(
            """SELECT w.start_ms,w.end_ms,s.label AS speaker
               FROM transcript_words w
               JOIN transcripts t ON t.id=w.transcript_id
               LEFT JOIN speakers s ON s.id=w.speaker_id
               WHERE t.source_id=? AND w.end_ms>=? AND w.start_ms<=? AND s.label IS NOT NULL
               ORDER BY w.ordinal""",
            (source_id, int(round(clip_start * 1000)), int(round(clip_end * 1000))),
        )
        if rows:
            return [
                {
                    "start": float(row["start_ms"]) / 1000,
                    "end": float(row["end_ms"]) / 1000,
                    "speaker": row["speaker"],
                }
                for row in rows
            ]
        captions = timeline.get("captions", {})
        if not isinstance(captions, Mapping):
            return []
        words = captions.get("words", [])
        return [word for word in words if isinstance(word, Mapping)] if isinstance(words, list) else []

    @staticmethod
    def _speaker_turn_boundaries(
        caption_words: list[Mapping[str, Any]] | None,
        clip_start: float,
        clip_end: float,
    ) -> list[float]:
        """Return stable speaker-change cuts for fixed-camera conversations.

        Opus-style podcast editing treats a change of speaker as a new virtual
        camera scene even when the source is one uninterrupted wide shot. Very
        short diarization flickers are ignored so a noisy word label cannot
        produce a distracting one-frame edit.
        """
        words: list[tuple[float, float, str]] = []
        for word in caption_words or []:
            speaker = str(word.get("speaker") or "").strip()
            if not speaker:
                continue
            try:
                start = max(clip_start, float(word.get("start", 0)))
                end = min(clip_end, float(word.get("end", 0)))
            except (TypeError, ValueError):
                continue
            if end > start and end >= clip_start and start <= clip_end:
                words.append((start, end, speaker))
        words.sort(key=lambda item: (item[0], item[1]))
        if not words:
            return []

        turns: list[dict[str, Any]] = []
        for start, end, speaker in words:
            if turns and turns[-1]["speaker"] == speaker and start - float(turns[-1]["end"]) <= .8:
                turns[-1]["end"] = max(float(turns[-1]["end"]), end)
                turns[-1]["word_count"] += 1
                turns[-1]["speech_duration"] += end - start
            else:
                turns.append({"speaker": speaker, "start": start, "end": end,
                              "word_count": 1, "speech_duration": end - start})

        boundaries: list[float] = []
        active_speaker = turns[0]["speaker"]
        for current in turns[1:]:
            # A brief acknowledgement does not take the floor. In particular,
            # A -> brief B -> sustained C must still create the cut to C.
            if current["speaker"] == active_speaker:
                continue
            sustained = current["word_count"] >= 3 or current["speech_duration"] >= .8 - 1e-6
            boundary = float(current["start"])
            if (
                sustained
                and clip_start + .55 < boundary < clip_end - .55
            ):
                boundaries.append(boundary)
                active_speaker = current["speaker"]
        return boundaries

    @staticmethod
    def _scene_summaries(
        observations: list[dict[str, Any]],
        clip_start: float,
        clip_end: float,
        keyframes: list[dict[str, Any]],
        base_crop: Mapping[str, Any],
        caption_words: list[Mapping[str, Any]] | None = None,
        source_cuts: list[Mapping[str, Any]] | None = None,
        *, speaker_chunks: bool = False,
    ) -> list[dict[str, Any]]:
        boundaries = [clip_start]
        source_boundaries = [
            float(cut["time"])
            for cut in (
                source_cuts if source_cuts is not None else
                [observation for observation in observations if observation.get("scene_cut")]
            )
            if clip_start + 0.05 < float(cut["time"]) < clip_end - 0.05
        ]
        boundaries.extend(source_boundaries)
        # On already-edited television/video, the source cuts are the truth.
        # Speaker timestamps can fall half a second away from a picture
        # edit. Even with speaker splits on, never double up a real cut.
        average_source_shot = (
            (clip_end - clip_start) / (len(source_boundaries) + 1)
            if source_boundaries else clip_end - clip_start
        )
        source_cut_driven = len(source_boundaries) >= 2 and average_source_shot <= 30.0
        speaker_boundaries = [] if not speaker_chunks else [
            boundary
            for boundary in CropSuggestionService._speaker_turn_boundaries(caption_words, clip_start, clip_end)
            if not any(abs(boundary - source_boundary) <= .55 for source_boundary in source_boundaries)
        ]
        boundaries.extend(speaker_boundaries)
        # A podcast can keep one source camera running while the virtual crop
        # deliberately cuts between speakers. Treat the start of each large,
        # newly-triggered camera move as a scene too. `_build_keyframes` leaves
        # a parked gap before such a move, followed by a short eased sequence;
        # that is stable evidence and avoids splitting every tiny tracking nudge.
        ordered_frames = sorted(keyframes, key=lambda frame: float(frame["time"]))
        for frame_index in range(1, len(ordered_frames) - 1):
            if source_cut_driven:
                break
            frame = ordered_frames[frame_index]
            frame_time = float(frame["time"])
            parked_gap = frame_time - float(ordered_frames[frame_index - 1]["time"])
            next_gap = float(ordered_frames[frame_index + 1]["time"]) - frame_time
            if parked_gap < .45 or next_gap > .36:
                continue
            # Do not create a tiny virtual-camera scene immediately beside a
            # real source edit. The source cut is the cleaner editorial split.
            if any(abs(frame_time - boundary) <= 1.25 for boundary in [*source_boundaries, *speaker_boundaries]):
                continue
            x = float(frame["x"])
            y = float(frame["y"])
            move_distance = 0.0
            for future in ordered_frames[frame_index + 1:]:
                if float(future["time"]) - frame_time > 1.35:
                    break
                move_distance = max(move_distance, math.hypot(float(future["x"]) - x, float(future["y"]) - y))
            if move_distance >= .10 and clip_start + .55 < frame_time < clip_end - .55:
                boundaries.append(frame_time)
        boundaries.append(clip_end)
        candidates = sorted({round(value, 3) for value in boundaries})
        exact_boundary_times = {round(value, 3) for value in source_boundaries}
        boundaries = [candidates[0]]
        for value in candidates[1:-1]:
            # Never round away a genuine short source shot. The timeline can
            # represent scenes down to 50 ms, while only inferred transcript
            # and virtual-camera boundaries need the 550 ms anti-flicker gap.
            minimum_gap = .05 if value in exact_boundary_times else .55
            if value - boundaries[-1] >= minimum_gap:
                boundaries.append(value)
        boundaries.append(candidates[-1])
        scenes: list[dict[str, Any]] = []
        for index, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
            samples = [
                observation for observation in observations
                if start - 0.001 <= float(observation["time"]) < end + (0.001 if end == clip_end else 0.0)
            ]
            detected = [sample for sample in samples if sample.get("detected")]
            kinds = [str(sample.get("subject_type")) for sample in detected if sample.get("subject_type")]
            focus = max(set(kinds), key=kinds.count) if kinds else "centre"
            coverage = len(detected) / max(1, len(samples))
            confidence = "high" if coverage >= 0.72 else "medium" if coverage >= 0.4 else "low"
            scene_keyframes = [
                frame for frame in keyframes
                if float(frame["time"]) >= start - .001
                and (float(frame["time"]) <= end + .001 if end == clip_end else float(frame["time"]) < end - .001)
            ]
            face_group_samples = sum(1 for sample in samples if int(sample.get("face_count") or 0) >= 2)
            group_ratio = face_group_samples / max(1, len(samples))
            max_subjects = max((int(sample.get("subject_count") or 0) for sample in samples), default=0)
            recommended_layout = "background" if (
                max_subjects >= 3 or (max_subjects >= 2 and group_ratio >= 0.35)
            ) else "center"
            speakers = [
                str(word.get("speaker") or "").strip()
                for word in (caption_words or [])
                if str(word.get("speaker") or "").strip()
                and start <= (float(word.get("start", 0)) + float(word.get("end", 0))) / 2 < end
            ]
            dominant_speaker = max(set(speakers), key=speakers.count) if speakers else None
            distinct_speakers = len(set(speakers))
            layout_reason = (
                "Keep the group and reactions visible instead of tightly following one face."
                if recommended_layout == "background"
                else f"Follow {dominant_speaker}; the scene has one clear editorial focus."
                if dominant_speaker
                else "A tracked crop keeps the clearest subject prominent."
            )
            preview_time = round(min(end - 0.01, start + min(0.18, max(0.01, (end - start) * 0.15))), 3)
            crop_frame = min(
                scene_keyframes,
                key=lambda frame: abs(float(frame["time"]) - preview_time),
            ) if scene_keyframes else base_crop
            scenes.append({
                "id": f"scene-{index + 1}-{int(round(start * 1000))}",
                "index": index,
                "start": start,
                "end": end,
                "preview_time": preview_time,
                "focus": focus,
                "confidence": confidence,
                "coverage": round(coverage, 4),
                "subject_count": max_subjects,
                "keyframe_count": len(scene_keyframes),
                "group_ratio": round(group_ratio, 4),
                "speaker": dominant_speaker,
                "speaker_count": distinct_speakers,
                "recommended_layout": recommended_layout,
                "layout_reason": layout_reason,
                "crop": {
                    "x": round(float(crop_frame.get("x", base_crop.get("x", .5))), 4),
                    "y": round(float(crop_frame.get("y", base_crop.get("y", .5))), 4),
                    "zoom": round(float(base_crop.get("zoom", 1.0)), 4),
                },
            })
        return scenes

    @staticmethod
    def _align_observations_to_source_cuts(
        observations: list[dict[str, Any]],
        source_cuts: list[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Guarantee a hard crop reset at every frame-accurate source cut.

        Subject detection is intentionally sparse for speed, while source-cut
        detection checks every frame. When a long clip contains two edits
        between tracking samples, clone the first following crop observation
        onto each exact boundary rather than losing those edits or rounding
        them to the next sample.
        """
        aligned = [dict(observation) for observation in observations]
        for cut in source_cuts:
            cut_time = float(cut["time"])
            match = next(
                (observation for observation in aligned if abs(float(observation["time"]) - cut_time) <= .002),
                None,
            )
            if match is None and aligned:
                following = [
                    observation for observation in aligned
                    if float(observation["time"]) >= cut_time
                ]
                source = min(
                    following or aligned,
                    key=lambda observation: abs(float(observation["time"]) - cut_time),
                )
                match = dict(source)
                match["time"] = round(cut_time, 3)
                aligned.append(match)
            if match is not None:
                match["scene_cut"] = True
                match["scene_distance"] = float(cut.get("scene_distance") or 0.0)
                match["frame_difference"] = float(cut.get("frame_difference") or 0.0)
        return sorted(aligned, key=lambda observation: float(observation["time"]))

    @staticmethod
    def _validated_tracking_settings(focus: str, movement_speed: str) -> tuple[str, str]:
        normalized_focus = str(focus or "auto").strip().lower()
        normalized_speed = str(movement_speed or "smooth").strip().lower()
        if normalized_focus not in {"auto", "face", "body"}:
            raise CropSuggestionError("camera focus must be auto, face or body")
        if normalized_speed not in MOVEMENT_SETTINGS:
            raise CropSuggestionError("camera movement must be locked, smooth or responsive")
        return normalized_focus, normalized_speed

    def _profile_tracking_settings(self, candidate_id: str, focus: str | None, movement_speed: str | None) -> tuple[str, str, bool]:
        row = self.database.query_one(
            "SELECT p.config_json FROM clip_candidates c JOIN page_profiles p ON p.id=c.profile_id WHERE c.id=?",
            (candidate_id,),
        )
        try:
            config = json.loads(row["config_json"]) if row else {}
            defaults = config.get("tracking", {}) if isinstance(config, dict) else {}
            if not isinstance(defaults, dict):
                defaults = {}
        except (ValueError, TypeError):
            defaults = {}
        default_focus = defaults.get("focus", "auto")
        default_speed = defaults.get("movement_speed", "smooth")
        # A malformed saved default must not break another show's analyser.
        if not isinstance(default_focus, str) or default_focus not in {"auto", "face", "body"}: default_focus = "auto"
        if not isinstance(default_speed, str) or default_speed not in MOVEMENT_SETTINGS: default_speed = "smooth"
        resolved = self._validated_tracking_settings(
            default_focus if focus is None else focus,
            default_speed if movement_speed is None else movement_speed,
        )
        return *resolved, defaults.get("single_subject") is True

    def suggest(
        self,
        candidate_id: str,
        timeline: Mapping[str, Any],
        *,
        focus: str | None = None,
        movement_speed: str | None = None,
        use_speaker_evidence: bool = True,
    ) -> dict[str, Any]:
        focus, movement_speed, single_subject = self._profile_tracking_settings(candidate_id, focus, movement_speed)
        row = self._context(candidate_id)
        # Every crop-driven layout uses the same source-face crop the analysis
        # produces; only the blurred-background Fit layout has no crop to move.
        # Refusing show-stack/split layouts silently forced editors to abandon
        # the saved template before tracking, which lost the show's design.
        crop_driven_layouts = {"center", "show_stack", "split_50_50", "three", "four"}
        layout = str(timeline.get("layout") or "center")
        if layout not in crop_driven_layouts:
            return {
                "candidate_id": candidate_id,
                "candidate_title": row["title"],
                "profile_id": row["profile_id"],
                "analyzer_version": ANALYZER_VERSION,
                "usable": False,
                "read_only": True,
                "message": "Automatic camera tracking needs a crop-driven layout (Fill, show stack, split or grid); no timeline changed.",
                "warnings": ["Switch layout deliberately before requesting a moving crop suggestion."],
            }
        clip_start = float(timeline["clip_start"])
        clip_end = float(timeline["clip_end"])
        output = timeline.get("output", {}) if isinstance(timeline.get("output"), Mapping) else {}
        output_width = int(output.get("width", 1080))
        output_height = int(output.get("height", 1920))
        # Panel-aware target dimensions for split / multi-panel layouts so crop-travel
        # math matches the actual panel aspect ratio rendered by exports.py.
        panel_width = output_width // 2 if layout == "four" else output_width
        panel_height = (
            output_height // 2 if layout in {"split_50_50", "four"}
            else output_height // 3 if layout == "three"
            else output_height - int(round(output_height * stack_top(timeline) / 2)) * 2 if layout == "show_stack"
            else output_height
        )
        base_crop = timeline.get("crop", {}) if isinstance(timeline.get("crop"), Mapping) else {}
        zoom = float(base_crop.get("zoom", 1.0))
        path, media_kind = self._select_media(row)
        fingerprint = self._media_fingerprint(path, media_kind, row)
        scene_words = self._caption_words_for_scenes(str(row['source_id']), timeline, clip_start, clip_end) if use_speaker_evidence else []
        speaker_chunks = use_speaker_evidence and not single_subject and needs_speaker_chunks(str(row["profile_id"]), self.database)
        if speaker_chunks:
            speaker_intervals = []
            for word in sorted(scene_words, key=lambda item: float(item.get('start', 0))):
                speaker = str(word.get('speaker') or '')
                if not speaker:
                    continue
                start, end = max(clip_start, float(word['start'])), min(clip_end, float(word['end']))
                if end <= start:
                    continue
                if speaker_intervals and speaker_intervals[-1][2] == speaker and start <= speaker_intervals[-1][1] + .6:
                    previous = speaker_intervals[-1]
                    speaker_intervals[-1] = (previous[0], max(previous[1], end), speaker)
                else:
                    speaker_intervals.append((start, end, speaker))
        else:
            speaker_intervals = [] if single_subject or not use_speaker_evidence else self._speaker_intervals(str(row["source_id"]), clip_start, clip_end)
        analysed = self._analyse_media(
            path, clip_start, clip_end, panel_width, panel_height, zoom, base_crop, focus,
            speaker_intervals=speaker_intervals,
        )
        sample_count = int(analysed["sample_count"])
        face_samples = int(analysed["face_samples"])
        subject_samples = int(analysed.get("subject_samples", face_samples))
        body_samples = int(analysed.get("body_samples", 0))
        coverage = subject_samples / sample_count if sample_count else 0.0
        minimum_subjects = min(3, sample_count)
        tracking_usable = subject_samples >= minimum_subjects and coverage >= 0.2
        confidence = "high" if coverage >= 0.7 else "medium" if coverage >= 0.4 else "low"
        raw_observations = list(analysed["observations"])
        source_cuts = list(analysed.get("scene_cuts") or [
            observation for observation in raw_observations if observation.get("scene_cut")
        ])
        observations = self._align_observations_to_source_cuts(raw_observations, source_cuts)
        keyframes = self._build_keyframes(
            observations, clip_start, clip_end, base_crop,
            movement_speed,
        ) if tracking_usable else []
        scene_markers = [
            {
                "time": round(float(cut["time"]), 3),
                "visual_distance": round(_clamp(float(cut.get("scene_distance") or 0.0)), 4),
            }
            for cut in source_cuts
        ]
        scenes = self._scene_summaries(
            observations, clip_start, clip_end, keyframes,
            base_crop,
            scene_words,
            source_cuts,
            speaker_chunks=speaker_chunks,
        )
        # Give every scene a ready-made close-up on whoever is talking. The
        # person binding is authoritative: it finds the bound person's actual
        # face inside this scene, wherever they are sitting or standing in this
        # shot. The global seat map remains only as a fallback.
        speaker_map = analysed.get("speaker_face_map") or {}
        person_binding = analysed.get("speaker_person_map") or {}
        raw_samples = analysed.get("samples") or []
        for scene in scenes:
            dominant, best_overlap = None, 0.0
            scene_start = float(scene.get("start", clip_start))
            scene_end = float(scene.get("end", scene_start))
            totals: dict[str, float] = {}
            for interval_start, interval_end, speaker in speaker_intervals:
                overlap = min(interval_end, scene_end) - max(interval_start, scene_start)
                if overlap > 0:
                    totals[speaker] = totals.get(speaker, 0.0) + overlap
            if totals:
                dominant = max(totals, key=lambda key: totals[key])
                best_overlap = totals[dominant]
            if not dominant or best_overlap < 0.6:
                continue
            bound = person_binding.get(dominant)
            if bound is not None:
                positions = [
                    (float(subject["norm_x"]), float(subject["norm_y"]))
                    for sample in raw_samples
                    if scene_start - 0.2 <= float(sample["time"]) <= scene_end + 0.2
                    for subject in sample.get("subjects") or []
                    if subject.get("person") == bound["person"] and subject.get("norm_x") is not None
                ]
                if positions:
                    raw_x = sum(p[0] for p in positions) / len(positions)
                    raw_y = sum(p[1] for p in positions) / len(positions)
                    mapped_x, mapped_y = self._mapped_crop(
                        raw_x, raw_y,
                        int(analysed.get("source_width") or 1920),
                        int(analysed.get("source_height") or 1080),
                        panel_width, panel_height, 1.55,
                    )
                    scene["speaker_crop"] = {
                        "x": round(mapped_x, 4),
                        "y": round(mapped_y, 4),
                        "zoom": 1.55,
                        "speaker": dominant,
                        "person": bound["person"],
                    }
                    continue
            seat = speaker_map.get(dominant)
            if seat:
                mapped_x, mapped_y = self._mapped_crop(
                    float(seat["x"]), 0.35,
                    int(analysed.get("source_width") or 1920),
                    int(analysed.get("source_height") or 1080),
                    panel_width, panel_height, 1.55,
                )
                scene["speaker_crop"] = {
                    "x": round(mapped_x, 4),
                    "y": round(mapped_y, 4),
                    "zoom": 1.55,
                    "speaker": dominant,
                    "inferred_seat": bool(seat.get("inferred")),
                }
        # Dead-band: when the same person keeps talking across a boundary and
        # the new framing barely differs, hold the previous framing exactly.
        # Re-centering on someone already centred reads as a camera twitch.
        previous_scene: Optional[dict[str, Any]] = None
        for scene in sorted(scenes, key=lambda item: float(item.get("start", 0.0))):
            current_speaker = (scene.get("speaker_crop") or {}).get("speaker")
            previous_speaker = ((previous_scene or {}).get("speaker_crop") or {}).get("speaker")
            if (
                previous_scene is not None
                and current_speaker is not None
                and current_speaker == previous_speaker
                and isinstance(scene.get("crop"), dict)
                and isinstance(previous_scene.get("crop"), dict)
                and int(scene.get("keyframe_count") or 0) <= 1
                and not scene.get("keyframes")
                and abs(float(scene["crop"].get("x", 0.5)) - float(previous_scene["crop"].get("x", 0.5))) < 0.05
                and abs(float(scene["crop"].get("y", 0.5)) - float(previous_scene["crop"].get("y", 0.5))) < 0.05
            ):
                scene["crop"] = dict(previous_scene["crop"])
                if previous_scene.get("speaker_crop"):
                    scene["speaker_crop"] = dict(previous_scene["speaker_crop"])
            previous_scene = scene
        # A source edit or stable speaker turn remains useful even when face
        # tracking is weak. Opus still exposes those cuts as independent scenes
        # so the user can correct each camera manually; only the moving crop is
        # withheld. Treat scene segmentation and subject tracking as separate
        # capabilities instead of throwing both away together.
        scene_editable = len(scenes) > 1
        usable = tracking_usable or scene_editable
        group_duration = sum(
            max(0.0, float(scene["end"]) - float(scene["start"]))
            for scene in scenes if scene["recommended_layout"] == "background"
        )
        group_share = group_duration / max(0.001, clip_end - clip_start)
        recommended_layout = "background" if group_share >= 0.28 else "center"
        layout_reason = (
            f"Fit + background is safer: group/reaction framing matters for about {round(group_share * 100)}% of this clip."
            if recommended_layout == "background"
            else "Tracked crop is suitable overall; group-heavy scenes are flagged below for review."
        )
        warnings = [
            "Automatic direction uses likely-speaker movement, prominence and continuity; transcript labels add editorial context but do not identify people biometrically.",
        ]
        if coverage < 0.6:
            warnings.append("Face coverage is intermittent; inspect the complete preview before applying this path.")
        if int(analysed["multiple_face_samples"]) > 0:
            warnings.append("Some frames contain multiple faces; continuity and face size choose the proposed subject.")
        if scene_markers:
            warnings.append("Detected scene changes reset smoothing so the crop does not drift across a camera cut.")
        if not tracking_usable and scene_editable:
            warnings.append("Subject tracking was unreliable, so detected camera scenes keep the current framing and remain independently editable.")
        elif not tracking_usable:
            warnings.append("Too few reliable face samples were found to offer an applyable crop path.")
        fingerprint_token = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode("utf-8")).hexdigest()
        return {
            "candidate_id": candidate_id,
            "candidate_title": row["title"],
            "profile_id": row["profile_id"],
            "analyzer_version": ANALYZER_VERSION,
            "media_kind": media_kind,
            "media_fingerprint": fingerprint,
            "media_fingerprint_token": fingerprint_token,
            "clip_start": clip_start,
            "clip_end": clip_end,
            "sample_count": sample_count,
            "face_samples": face_samples,
            "body_samples": body_samples,
            "subject_samples": subject_samples,
            "face_coverage": round(coverage, 4),
            "multiple_face_samples": int(analysed["multiple_face_samples"]),
            "scene_changes": len(scene_markers),
            "scene_markers": scene_markers,
            "scenes": scenes,
            "speaker_face_map": analysed.get("speaker_face_map") or {},
            "speaker_person_map": analysed.get("speaker_person_map") or {},
            "persons": analysed.get("persons") or [],
            "recommended_layout": recommended_layout,
            "layout_reason": layout_reason,
            "sample_interval_seconds": analysed["sample_interval_seconds"],
            "focus": focus,
            "movement_speed": movement_speed,
            "confidence": confidence,
            "keyframes": keyframes,
            "keyframe_count": len(keyframes),
            "tracking_usable": tracking_usable,
            "usable": usable,
            "read_only": True,
            "warnings": warnings,
            "message": (
                f"Directed {len(scenes)} scene{'s' if len(scenes) != 1 else ''} with {len(keyframes)} smooth camera keyframes from {subject_samples}/{sample_count} subject-positive samples."
                if tracking_usable else
                f"Detected {len(scenes)} editable camera scenes and kept the current framing because subject tracking was unreliable."
                if scene_editable else
                f"Found reliable subjects in only {subject_samples}/{sample_count} samples, so no crop path was offered."
            ),
        }

    @staticmethod
    def _same_tracking_box(previous, proposed, width, height) -> bool:
        """Reject implausible switches; hold the last reliable target, never hunt a new face."""
        if len(proposed) != 4 or not all(math.isfinite(float(v)) for v in proposed):
            return False
        x, y, w, h = map(float, proposed)
        px, py, pw, ph = previous
        if w <= 1 or h <= 1 or x + w <= 0 or y + h <= 0 or x >= width or y >= height:
            return False
        ratio = w * h / max(1, pw * ph)
        displacement = math.hypot((x+w/2)-(px+pw/2), (y+h/2)-(py+ph/2))
        return .4 <= ratio <= 2.5 and displacement <= max(12, math.hypot(pw, ph) * .6)

    def track_subject(
        self,
        candidate_id: str,
        timeline: Mapping[str, Any],
        *,
        scene_start: float,
        scene_end: float,
        seed: Mapping[str, Any],
        movement_speed: str | None = None,
        seed_time: float | None = None,
    ) -> dict[str, Any]:
        _focus, movement_speed, _single_subject = self._profile_tracking_settings(candidate_id, "auto", movement_speed)
        clip_start = float(timeline["clip_start"])
        clip_end = float(timeline["clip_end"])
        scene_start = max(clip_start, float(scene_start))
        scene_end = min(clip_end, float(scene_end))
        if not all(math.isfinite(v) for v in (scene_start, scene_end)) or scene_end - scene_start < .001 - 1e-9:
            raise CropSuggestionError("choose a scene containing at least one video frame")
        seed_time = _clamp(
            float(scene_start if seed_time is None else seed_time),
            scene_start,
            max(scene_start, scene_end - .001),
        )
        try:
            normalized_seed = {
                "x": _clamp(float(seed["x"])),
                "y": _clamp(float(seed["y"])),
                "width": _clamp(float(seed["width"]), 0.03, 0.9),
                "height": _clamp(float(seed["height"]), 0.03, 0.9),
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise CropSuggestionError("choose a valid subject box inside the source frame") from exc

        row = self._context(candidate_id)
        path, media_kind = self._select_media(row)
        fingerprint = self._media_fingerprint(path, media_kind, row)
        if cv2 is None:
            raise CropSuggestionError("local subject tracking is unavailable; rerun Clipzzz's project setup")
        capture = cv2.VideoCapture(str(path))
        if not capture.isOpened():
            raise CropSuggestionError("candidate media could not be opened for local subject tracking")
        try:
            # The box belongs to the exact frame the editor showed the user,
            # not necessarily the first frame of the requested range.
            fps = float(capture.get(cv2.CAP_PROP_FPS) or 25.0)
            fps = fps if 1.0 <= fps <= 240.0 else 25.0
            first_frame = math.ceil(scene_start * fps - 1e-7) / fps
            last_frame = (math.ceil(scene_end * fps - 1e-7) - 1) / fps
            if last_frame >= first_frame:
                seed_time = _clamp(math.floor(seed_time * fps + 1e-7) / fps, first_frame, last_frame)
            capture.set(cv2.CAP_PROP_POS_MSEC, seed_time * 1000.0)
            ok, seed_frame = capture.read()
            if not ok:
                raise CropSuggestionError("the selected tracking frame could not be read")
            source_height, source_width = seed_frame.shape[:2]
            x = int(round((normalized_seed["x"] - normalized_seed["width"] / 2) * source_width))
            y = int(round((normalized_seed["y"] - normalized_seed["height"] / 2) * source_height))
            width = max(16, int(round(normalized_seed["width"] * source_width)))
            height = max(16, int(round(normalized_seed["height"] * source_height)))
            x = max(0, min(source_width - 16, x))
            y = max(0, min(source_height - 16, y))
            width = min(source_width - x, width)
            height = min(source_height - y, height)
            box = (x, y, width, height)
            # Downscale frames to <=640px wide for tracker inference: ViTTrack
            # crops and resizes internally anyway, so working on a compact frame
            # cuts CPU work and reverse-buffer memory while keeping exact 0..1 coords.
            track_scale = (
                min(1.0, 640.0 / max(1, source_width))
                if hasattr(cv2, "resize") and source_width > 640
                else 1.0
            )

            def prep_frame(frame: Any) -> Any:
                if track_scale < 1.0:
                    return cv2.resize(frame, None, fx=track_scale, fy=track_scale, interpolation=cv2.INTER_AREA)
                return frame

            def scale_box_down(source_box: tuple[float, ...], frame_shape: tuple[int, ...] | None = None) -> tuple[int, int, int, int]:
                bx, by, bw, bh = source_box
                scaled_w = max(8, int(round(bw * track_scale)))
                scaled_h = max(8, int(round(bh * track_scale)))
                scaled_x = max(0, int(round(bx * track_scale)))
                scaled_y = max(0, int(round(by * track_scale)))
                if frame_shape is not None and len(frame_shape) >= 2:
                    fh, fw = int(frame_shape[0]), int(frame_shape[1])
                    if fw > 8 and fh > 8:
                        scaled_x = min(fw - 8, scaled_x)
                        scaled_y = min(fh - 8, scaled_y)
                        scaled_w = min(fw - scaled_x, scaled_w)
                        scaled_h = min(fh - scaled_y, scaled_h)
                return (scaled_x, scaled_y, scaled_w, scaled_h)

            def scale_box_up(tracked_box: tuple[float, ...]) -> tuple[float, float, float, float]:
                if track_scale >= 1.0:
                    return (float(tracked_box[0]), float(tracked_box[1]), float(tracked_box[2]), float(tracked_box[3]))
                inv = 1.0 / track_scale
                return (
                    float(tracked_box[0]) * inv,
                    float(tracked_box[1]) * inv,
                    float(tracked_box[2]) * inv,
                    float(tracked_box[3]) * inv,
                )

            small_seed_frame = prep_frame(seed_frame)
            small_box = scale_box_down(box, getattr(small_seed_frame, "shape", None))

            def make_tracker(frame: Any) -> tuple[Any, str]:
                name = "mil-fallback"
                if VIT_TRACK_MODEL.is_file() and hasattr(cv2, "TrackerVit_create"):
                    try:
                        params = cv2.TrackerVit_Params()
                        params.net = str(VIT_TRACK_MODEL)
                        tracker = cv2.TrackerVit_create(params)
                        name = "vittrack"
                    except Exception:
                        tracker = cv2.TrackerMIL_create()
                else:
                    tracker = cv2.TrackerMIL_create()
                tracker.init(frame, small_box)
                return tracker, name

            tracker, tracker_name = make_tracker(small_seed_frame)

            selected_scene = next((scene for scene in timeline.get("camera_scenes", [])
                                   if float(scene["start"]) <= seed_time < float(scene["end"])), {})
            output = timeline.get("output", {}) if isinstance(timeline.get("output"), Mapping) else {}
            base_crop = selected_scene.get("crop") or timeline.get("crop", {})
            output_width = int(output.get("width", 1080))
            output_height = int(output.get("height", 1920))
            layout = selected_scene.get("layout") or timeline.get("layout", "center")
            if layout == "split_50_50": output_height //= 2
            elif layout == "show_stack": output_height -= int(round(output_height * stack_top(timeline) / 2)) * 2
            elif layout == "three": output_height //= 3
            elif layout == "four": output_width, output_height = output_width // 2, output_height // 2
            zoom = float(base_crop.get("zoom", 1.0))
            fps = float(capture.get(cv2.CAP_PROP_FPS) or 25.0)
            fps = fps if 1.0 <= fps <= 240.0 else 25.0
            sample_every = max(1, int(round(fps * max(.1, (scene_end - scene_start) / 1100))))
            can_grab = hasattr(capture, "grab") and hasattr(capture, "retrieve")
            observations: list[dict[str, Any]] = []

            def observation(
                time: float,
                current_box: tuple[float, ...],
                lost_samples: int,
                score: float,
            ) -> dict[str, Any]:
                bx, by, bw, bh = current_box
                target_x = _clamp((bx + bw / 2.0) / source_width)
                target_y = _clamp((by + bh * 0.5) / source_height)
                crop_x, crop_y = self._mapped_crop(
                    target_x, target_y, source_width, source_height,
                    output_width, output_height, zoom,
                )
                return {
                    "time": round(_clamp(time, scene_start, scene_end), 3),
                    "subject_x": target_x, "subject_y": target_y,
                    "crop_x": crop_x,
                    "crop_y": crop_y,
                    "detected": lost_samples == 0,
                    "held": lost_samples > 0,
                    "scene_cut": False,
                    "tracking_score": round(score, 4),
                }

            current_box = tuple(float(value) for value in box)
            lost_samples = 0
            observations.append(observation(seed_time, current_box, 0, 1.0))
            frame_index = 0
            while True:
                time = seed_time + (frame_index + 1) / fps
                if time >= scene_end - .000001:
                    break
                is_sample = (frame_index % sample_every == 0) or (time >= scene_end - 1.0 / fps - 0.001)
                if not is_sample:
                    if can_grab:
                        if not capture.grab():
                            break
                    else:
                        ok, _ = capture.read()
                        if not ok:
                            break
                    frame_index += 1
                    continue
                ok, frame = capture.read()
                if not ok:
                    break
                tracked, updated_small_box = tracker.update(prep_frame(frame))
                updated_box = scale_box_up(updated_small_box)
                score = float(tracker.getTrackingScore()) if tracker_name == "vittrack" else (1.0 if tracked else 0.0)
                if tracked and score >= 0.12 and self._same_tracking_box(current_box, updated_box, source_width, source_height):
                    current_box = updated_box
                    lost_samples = 0
                else:
                    lost_samples += 1
                observations.append(observation(time, current_box, lost_samples, score))
                frame_index += 1

            # Keep the final in-scene position even for sub-sample or single-frame chunks.
            observations.append(observation(min(scene_end - .000001, seed_time + frame_index / fps), current_box, lost_samples, 1.0 if not lost_samples else 0.0))

            # Track backwards from the selected frame as well. Decode linearly
            # once from scene_start -> seed_time into compact resized frames so
            # we avoid dozens of expensive H.264 backwards seeks.
            if seed_time > scene_start + 0.001:
                reverse_capture = cv2.VideoCapture(str(path))
                if reverse_capture.isOpened():
                    try:
                        rev_can_grab = hasattr(reverse_capture, "grab") and hasattr(reverse_capture, "retrieve")
                        reverse_span = max(0.001, seed_time - scene_start)
                        rev_stride = max(sample_every, int(round(reverse_span * fps / 400.0)))
                        buffered_frames: list[tuple[float, Any]] = []
                        reverse_capture.set(cv2.CAP_PROP_POS_MSEC, scene_start * 1000.0)
                        rev_idx = 0
                        while True:
                            sample_time = scene_start + rev_idx / fps
                            if sample_time >= seed_time - 0.5 / fps:
                                break
                            keep = (rev_idx % rev_stride == 0)
                            if not keep:
                                if rev_can_grab:
                                    if not reverse_capture.grab():
                                        break
                                else:
                                    rev_ok, _ = reverse_capture.read()
                                    if not rev_ok:
                                        break
                                rev_idx += 1
                                continue
                            rev_ok, rev_frame = reverse_capture.read()
                            if not rev_ok:
                                break
                            buffered_frames.append((sample_time, prep_frame(rev_frame)))
                            rev_idx += 1

                        if buffered_frames:
                            reverse_tracker, reverse_name = make_tracker(small_seed_frame)
                            if tracker_name != "vittrack" and reverse_name == "vittrack":
                                tracker_name = reverse_name
                            reverse_box = tuple(float(value) for value in box)
                            reverse_lost = 0
                            for sample_time, small_rev_frame in reversed(buffered_frames):
                                tracked, updated_small_box = reverse_tracker.update(small_rev_frame)
                                updated_box = scale_box_up(updated_small_box)
                                score = float(reverse_tracker.getTrackingScore()) if reverse_name == "vittrack" else (1.0 if tracked else 0.0)
                                if tracked and score >= 0.12 and self._same_tracking_box(reverse_box, updated_box, source_width, source_height):
                                    reverse_box = updated_box
                                    reverse_lost = 0
                                else:
                                    reverse_lost += 1
                                observations.append(observation(sample_time, reverse_box, reverse_lost, score))
                    finally:
                        reverse_capture.release()

            observations = sorted(
                {float(item["time"]): item for item in observations}.values(),
                key=lambda item: float(item["time"]),
            )
            keyframes = self._build_keyframes(
                observations, scene_start, scene_end, base_crop, movement_speed,
            )
            detected_count = sum(1 for observation in observations if observation.get("detected"))
            coverage = detected_count / len(observations)
            return {
                "tracking_target": {"source_width": source_width, "source_height": source_height,
                                    "keyframes": [{"time": item["time"], "x": item["subject_x"], "y": item["subject_y"]} for item in observations]},
                "candidate_id": candidate_id,
                "analyzer_version": ANALYZER_VERSION,
                "tracker": tracker_name,
                "media_kind": media_kind,
                "media_fingerprint": fingerprint,
                "scene_start": scene_start,
                "scene_end": scene_end,
                "seed_time": seed_time,
                "movement_speed": movement_speed,
                "sample_count": len(observations),
                "tracked_samples": detected_count,
                "coverage": round(coverage, 4),
                "confidence": "high" if coverage >= 0.85 else "medium" if coverage >= 0.6 else "low",
                "keyframes": keyframes,
                "keyframe_count": len(keyframes),
                "usable": coverage >= 0.35 and len(keyframes) >= 2,
                "read_only": True,
                "warnings": (
                    [] if coverage >= 0.75 else
                    ["The selected subject became partly obscured; review this scene before keeping the override."]
                ),
                "message": ("Single-frame chunk: held the selected subject in frame." if len(observations) == 1 else f"Tracked the selected subject across the requested range with {round(coverage * 100)}% coverage."),
            }
        finally:
            capture.release()
