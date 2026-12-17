import type { CameraScene, CameraTrackingResult, CaptionStyle, CaptionWord, ClipCut, CropKeyframe, EditTimeline, LayoutMode, TranscriptWord } from "../types";
import { CAPTION_MICRO_GAP_SECONDS, captionDisplayEnd } from "./captionMotion";


// Editor timelines are immutable snapshots. Reuse their derived geometry rather
// than rebuilding it for every word, thumbnail and displayed video frame. Weak
// keys let undo history and closed clips be collected normally. Top-level keys
// also invalidate when a caller replaces a field on an existing snapshot.
function timelineMemo<T>(build: (timeline: EditTimeline) => T): (timeline: EditTimeline) => T {
  const cache = new WeakMap<EditTimeline, { keys: unknown[]; value: T }>();
  return (timeline) => {
    const keys = [timeline.clip_start, timeline.clip_end, timeline.camera_scenes,
      timeline.scene_order, timeline.cuts, timeline.crop_keyframes, timeline.crop];
    const cached = cache.get(timeline);
    if (cached && keys.every((key, index) => key === cached.keys[index])) return cached.value;
    const value = build(timeline);
    cache.set(timeline, { keys, value });
    return value;
  };
}

const sortedFrameCache = new WeakMap<CropKeyframe[], CropKeyframe[]>();
function sortedCropFrames(frames: CropKeyframe[]): CropKeyframe[] {
  let sorted = sortedFrameCache.get(frames);
  if (!sorted) {
    sorted = [...frames].sort((a, b) => a.time - b.time);
    sortedFrameCache.set(frames, sorted);
  }
  return sorted;
}

export const DEFAULT_CAPTION_STYLE: CaptionStyle = {
  enabled: true,
  fontFamily: "Arial Black",
  fontSize: 54,
  fontWeight: 800,
  italic: false,
  underline: false,
  outlineWidth: 6,
  color: "#ffffff",
  highlightColor: "#b8ff3d",
  outlineColor: "#101319",
  shadowEnabled: true,
  shadowColor: "#000000",
  shadowX: 1,
  shadowY: 1,
  shadowBlur: 4,
  verticalPosition: 72,
  uppercase: false,
  maxWordsPerCard: 6,
  animation: "highlight",
  animationDurationMs: 120,
  animationIntensity: 1.1,
  speakerColors: false,
};

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/** Show sub-second trims without turning full episode clocks into decimals. */
export function formatRuntime(seconds: number, precise = false): string {
  const hundredths = Math.round(Math.max(0, Number.isFinite(seconds) ? seconds : 0) * (precise ? 100 : 1)) * (precise ? 1 : 100);
  const total = Math.floor(hundredths / 100);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const clock = hours ? `${hours}:${String(minutes).padStart(2, "0")}` : String(minutes);
  const fraction = hundredths % 100 ? `.${String(hundredths % 100).padStart(2, "0").replace(/0$/, "")}` : "";
  return `${clock}:${String(total % 60).padStart(2, "0")}${fraction}`;
}

export function formatTime(value: number, withFrames = false, fps = 30): string {
  const safe = Math.max(0, Number.isFinite(value) ? value : 0);
  const frameRate = Number.isFinite(fps) && fps > 0 ? fps : 30;
  const minutes = Math.floor(safe / 60);
  const seconds = Math.floor(safe % 60);
  const fraction = withFrames
    ? Math.min(Math.max(0, Math.ceil(frameRate) - 1), Math.floor((safe - Math.floor(safe)) * frameRate + 1e-7))
        .toString()
        .padStart(Math.max(2, String(Math.max(0, Math.ceil(frameRate) - 1)).length), "0")
    : Math.floor((safe - Math.floor(safe)) * 10).toString();
  return `${minutes}:${seconds.toString().padStart(2, "0")}.${fraction}`;
}

export function wordsToCaptions(words: TranscriptWord[]): CaptionWord[] {
  return words.map((word) => ({
    ...word,
    originalText: word.text,
    lineBreakAfter: false,
  }));
}

export function createDefaultTimeline(start: number, end: number, words: TranscriptWord[]): EditTimeline {
  return {
    clip_start: Math.max(0, start),
    clip_end: Math.max(start + 0.1, end),
    layout: "center",
    crop: { x: 0.5, y: 0.5, zoom: 1 },
    crop_keyframes: [],
    volume: 1,
    speech_enhance: false,
    cuts: [],
    output: { format: "portrait_9_16", width: 1080, height: 1920, fps: 30 },
    export: { quality: 19, folderTemplate: "{profile}/{source}", filenameTemplate: "{candidate}.mp4" },
    captions: { words: wordsToCaptions(words), style: { ...DEFAULT_CAPTION_STYLE } },
    keep_pauses: true,
    transition: { enabled: false, style: "none", duration: .3 },
    text_style: { fontFamily: "Montserrat", fontSize: 64, fontWeight: 900, italic: false, underline: false, color: "#ffffff", backgroundColor: "#000000", backgroundEnabled: false, borderRadius: 0, width: 75, align: "center" },
  };
}

/** Extend a clip and create caption copies for only the newly exposed words.
 * Existing caption edits and intentionally hidden words inside the old bounds
 * remain untouched.
 */
export function extendClipBounds(
  timeline: EditTimeline,
  words: TranscriptWord[],
  start: number,
  end: number,
): EditTimeline {
  const existingIds = new Set(timeline.captions.words.map((word) => word.id));
  const newlyExposed = words.filter((word) => (
    word.end >= start - 0.05
    && word.start <= end + 0.05
    && (word.end < timeline.clip_start - 0.05 || word.start > timeline.clip_end + 0.05)
    && !existingIds.has(word.id)
  ));
  return completeCaptionScript({
    ...timeline,
    clip_start: start,
    clip_end: end,
    captions: {
      ...timeline.captions,
      words: [
        ...timeline.captions.words,
        ...wordsToCaptions(newlyExposed),
      ].sort((left, right) => left.start - right.start),
    },
  });
}

/**
 * Once a clip's subtitles have been edited it carries its own script
 * (`scriptWords`), and the transcript panel shows that script instead of the
 * episode transcript. Footage added to the clip afterwards got subtitles but
 * was never added to the script, so it played with captions and showed no
 * transcript. Every subtitle inside the clip belongs in the script; this adds
 * the ones it lacks and returns the same timeline when nothing is missing.
 */
export function completeCaptionScript(timeline: EditTimeline): EditTimeline {
  const script = timeline.captions.scriptWords;
  if (!script) return timeline;
  const known = new Set(script.map((word) => word.id));
  const missing = timeline.captions.words.filter((word) => (
    !known.has(word.id)
    && word.end >= timeline.clip_start - 0.05
    && word.start <= timeline.clip_end + 0.05
    // A script word can own a different id for the same spoken word; timing is
    // the identity then, as it is everywhere else captions meet the script.
    && !script.some((entry) => Math.abs(entry.start - word.start) + Math.abs(entry.end - word.end) <= .12)
  ));
  if (!missing.length) return timeline;
  return {
    ...timeline,
    captions: {
      ...timeline.captions,
      scriptWords: [...script, ...missing.map((word) => ({ ...word }))].sort((left, right) => left.start - right.start),
    },
  };
}

/** Convert the frame-by-frame analyser result into saved, independently
 * editable camera scenes. */
export function cameraScenesFromTracking(result: CameraTrackingResult): CameraScene[] {
  return result.scenes.map((scene, index) => ({
    id: scene.id,
    start: scene.start,
    end: scene.end,
    crop: { ...scene.crop },
    keyframes: result.keyframes.filter((frame) => frame.time >= scene.start - .001 && (
      index === result.scenes.length - 1 ? frame.time <= scene.end + .001 : frame.time < scene.end - .001
    )),
    source: "detected",
  }));
}

/** Keep every existing camera scene inside the old clip, while using the new
 * frame scan for transcript footage added before or after it. This prevents an
 * extension from stretching one old scene across all the newly added video or
 * destroying framing that a user has already adjusted by hand. */
export function mergeExtendedCameraScenes(
  original: EditTimeline,
  extended: EditTimeline,
  detected: CameraScene[],
): CameraScene[] {
  if (!original.camera_scenes?.length) return detected;
  const existing = normalizeCameraScenes(original, original.clip_start, original.clip_end) ?? [];
  const extensionScenes = (start: number, end: number, side: "before" | "after"): CameraScene[] => {
    if (end - start < .05) return [];
    const clipped = detected
      .filter((scene) => scene.end > start + .001 && scene.start < end - .001)
      .map((scene) => ({
        ...scene,
        id: `${scene.id}-${side}`,
        start: Math.max(start, scene.start),
        end: Math.min(end, scene.end),
        keyframes: (scene.keyframes ?? []).filter((frame) => (
          frame.time >= start - .001
          && frame.time <= end + .001
          && (side === "before" ? frame.time < end - .001 : frame.time > start + .001)
        )),
      }))
      .filter((scene) => scene.end - scene.start >= .05)
      .sort((left, right) => left.start - right.start);
    if (!clipped.length) {
      const nearest = detected.find((scene) => scene.end > start && scene.start < end) ?? detected[0];
      return [{
        id: `scene-extension-${side}-${Math.round(start * 1000)}`,
        start,
        end,
        crop: { ...(nearest?.crop ?? extended.crop) },
        keyframes: [],
        source: "detected",
      }];
    }
    return clipped.map((scene, index) => ({
      ...scene,
      start: index === 0 ? start : clipped[index - 1].end,
      end: index === clipped.length - 1 ? end : scene.end,
    }));
  };
  const before = extensionScenes(extended.clip_start, original.clip_start, "before");
  const after = extensionScenes(original.clip_end, extended.clip_end, "after");
  return [...before, ...existing, ...after];
}

export function findPauses(words: TranscriptWord[], minDuration = 0.45): Array<{ start: number; end: number }> {
  const pauses: Array<{ start: number; end: number }> = [];
  for (let index = 1; index < words.length; index += 1) {
    const start = words[index - 1].end;
    const end = words[index].start;
    if (end - start >= minDuration) pauses.push({ start, end });
  }
  return pauses;
}

export function cropAtTime(timeline: EditTimeline, time: number): { x: number; y: number; zoom: number } {
  const scene = cameraSceneAtTime(timeline, time);
  if (scene && timeline.camera_scenes?.length) {
    return cropFromFrames(scene.motion_enabled === false ? [] : scene.keyframes ?? [], time, scene.crop);
  }
  return cropFromFrames(timeline.crop_keyframes, time, timeline.crop);
}

function cropFromFrames(
  frames: CropKeyframe[],
  time: number,
  fallback: EditTimeline["crop"],
): EditTimeline["crop"] {
  const sorted = sortedCropFrames(frames);
  if (!sorted.length) return fallback;
  if (time <= sorted[0].time) return { x: sorted[0].x, y: sorted[0].y, zoom: fallback.zoom };
  if (time >= sorted[sorted.length - 1].time) {
    const last = sorted[sorted.length - 1];
    return { x: last.x, y: last.y, zoom: fallback.zoom };
  }
  const afterIndex = sorted.findIndex((frame) => frame.time >= time);
  const before = sorted[afterIndex - 1];
  const after = sorted[afterIndex];
  const range = after.time - before.time || 1;
  const amount = (time - before.time) / range;
  return {
    x: before.x + (after.x - before.x) * amount,
    y: before.y + (after.y - before.y) * amount,
    // Export currently keyframes position only; zoom remains one explicit,
    // clip-wide value so preview and final render cannot diverge.
    zoom: fallback.zoom,
  };
}

export const effectiveCameraScenes = timelineMemo(buildEffectiveCameraScenes);

function buildEffectiveCameraScenes(timeline: EditTimeline): CameraScene[] {
  if (timeline.camera_scenes?.length) return timeline.camera_scenes;
  const orderedFrames = [...timeline.crop_keyframes].sort((left, right) => left.time - right.time);
  const boundaries = [timeline.clip_start];
  for (let index = 1; index < orderedFrames.length; index += 1) {
    const frame = orderedFrames[index];
    const parkedGap = frame.time - orderedFrames[index - 1].time;
    const directChange = Math.hypot(frame.x - orderedFrames[index - 1].x, frame.y - orderedFrames[index - 1].y);
    const insideClip = frame.time > timeline.clip_start + .55 && frame.time < timeline.clip_end - .55;
    // Older Clipzzz revisions saved sparse speaker-change anchors. Those were
    // visually interpolated as long pans; treat each large anchor jump as the
    // hard camera change it represented.
    if (parkedGap >= .45 && directChange >= .1 && insideClip) boundaries.push(frame.time);
    if (index === orderedFrames.length - 1) continue;
    const nextGap = orderedFrames[index + 1].time - frame.time;
    if (parkedGap < .45 || nextGap > .36) continue;
    let moveDistance = 0;
    for (const future of orderedFrames.slice(index + 1)) {
      if (future.time - frame.time > 1.35) break;
      moveDistance = Math.max(moveDistance, Math.hypot(future.x - frame.x, future.y - frame.y));
    }
    if (moveDistance >= .1 && insideClip) {
      boundaries.push(frame.time);
    }
  }
  boundaries.push(timeline.clip_end);
  const cleanBoundaries = [...new Set(boundaries.map((value) => Number(value.toFixed(3))))]
    .sort((left, right) => left - right)
    .filter((value, index, values) => index === 0 || index === values.length - 1 || value - values[index - 1] >= .55);
  if (cleanBoundaries.length > 2) {
    return cleanBoundaries.slice(0, -1).map((start, index) => {
      const end = cleanBoundaries[index + 1];
      const keyframes = orderedFrames.filter((frame) => (
        frame.time >= start - .001
        && (index === cleanBoundaries.length - 2 ? frame.time <= end + .001 : frame.time < end - .001)
      ));
      return {
        id: `scene-imported-${Math.round(start * 1000)}`,
        start,
        end,
        crop: cropFromFrames(orderedFrames, start, timeline.crop),
        keyframes,
        source: "imported",
      };
    });
  }
  return [{
    id: "scene-whole-clip",
    start: timeline.clip_start,
    end: timeline.clip_end,
    crop: { ...timeline.crop },
    keyframes: timeline.crop_keyframes,
    source: "imported",
  }];
}

/** Camera scenes in finished-video order. Scene ranges remain tied to the
 * original source so reframing, captions and reversible edits stay lossless. */
export const orderedCameraScenes = timelineMemo(buildOrderedCameraScenes);

function buildOrderedCameraScenes(timeline: EditTimeline): CameraScene[] {
  const scenes = effectiveCameraScenes(timeline);
  if (!timeline.scene_order?.length || scenes.length <= 1) return scenes;
  const byId = new Map(scenes.map((scene) => [scene.id, scene]));
  const ordered = timeline.scene_order.map((id) => byId.get(id)).filter((scene): scene is CameraScene => Boolean(scene));
  const included = new Set(ordered.map((scene) => scene.id));
  return [...ordered, ...scenes.filter((scene) => !included.has(scene.id))];
}

/** True only when the saved order genuinely changes source chronology.
 * A source-order list can be left behind after undoing a drag; treating that
 * as an edit would split otherwise continuous playback at every camera cut.
 */
export function hasReorderedCameraScenes(timeline: EditTimeline): boolean {
  if (!timeline.scene_order?.length) return false;
  const sourceIds = effectiveCameraScenes(timeline).map((scene) => scene.id);
  if (sourceIds.length <= 1) return false;
  const orderedIds = orderedCameraScenes(timeline).map((scene) => scene.id);
  return sourceIds.some((id, index) => orderedIds[index] !== id);
}

export function cameraSceneAtTime(timeline: EditTimeline, time: number): CameraScene | undefined {
  const scenes = effectiveCameraScenes(timeline);
  return scenes.find((scene, index) => (
    time >= scene.start - 0.001
    && (time < scene.end - 0.001 || (index === scenes.length - 1 && time <= scene.end + 0.001))
  )) ?? scenes.at(-1);
}

/** The visible layout can change at a hard camera cut without affecting its neighbours. */
export function layoutAtTime(timeline: EditTimeline, time: number): LayoutMode {
  return cameraSceneAtTime(timeline, time)?.layout ?? timeline.layout;
}

/** Subtitle height follows the current camera chunk, falling back to the
 * saved clip-wide style for older edits. */
export function captionPositionAtTime(timeline: EditTimeline, time: number): number {
  return cameraSceneAtTime(timeline, time)?.caption_position ?? timeline.captions.style.verticalPosition;
}

/** Move subtitles only in the current chunk, or in every explicitly selected
 * chunk. A clip without real scene cuts keeps its existing clip-wide value. */
export function setCaptionPositionForScenes(
  timeline: EditTimeline,
  sceneIds: string[],
  time: number,
  position: number,
): EditTimeline {
  const verticalPosition = clamp(position, 0, 100);
  const scenes = timeline.camera_scenes?.length ? timeline.camera_scenes : effectiveCameraScenes(timeline);
  const selected = new Set(sceneIds);
  const active = cameraSceneAtTime({ ...timeline, camera_scenes: scenes }, time);
  const targetIds = active && selected.has(active.id)
    ? selected
    : new Set(active ? [active.id] : []);
  if (!timeline.camera_scenes?.length && scenes.length <= 1) {
    return {
      ...timeline,
      captions: { ...timeline.captions, style: { ...timeline.captions.style, verticalPosition } },
    };
  }
  return {
    ...timeline,
    camera_scenes: scenes.map((scene) => targetIds.has(scene.id)
      ? { ...scene, caption_position: verticalPosition, source: "manual" }
      : scene),
    crop_keyframes: [],
  };
}

/** Apply a layout to only the camera scene under the playhead. */
export function setLayoutAtTime(timeline: EditTimeline, time: number, layout: LayoutMode): EditTimeline {
  const scenes = timeline.camera_scenes?.length ? timeline.camera_scenes : effectiveCameraScenes(timeline);
  const active = cameraSceneAtTime({ ...timeline, camera_scenes: scenes }, time);
  if (!active) return timeline;
  return {
    ...timeline,
    camera_scenes: scenes.map((scene) => scene.id === active.id
      ? { ...scene, layout, source: "manual" }
      : scene),
    crop_keyframes: [],
  };
}

/** Apply one layout to every explicitly selected camera scene. With no valid
 * selection this keeps the normal single-scene behaviour at the playhead. */
export function setLayoutForScenes(
  timeline: EditTimeline,
  sceneIds: string[],
  time: number,
  layout: LayoutMode,
): EditTimeline {
  const scenes = timeline.camera_scenes?.length ? timeline.camera_scenes : effectiveCameraScenes(timeline);
  const selected = new Set(sceneIds);
  if (!scenes.some((scene) => selected.has(scene.id))) return setLayoutAtTime(timeline, time, layout);
  return {
    ...timeline,
    camera_scenes: scenes.map((scene) => selected.has(scene.id)
      ? { ...scene, layout, source: "manual" }
      : scene),
    crop_keyframes: [],
  };
}

export function setMotionForScenes(
  timeline: EditTimeline,
  sceneIds: string[],
  time: number,
  enabled: boolean,
): EditTimeline {
  const scenes = timeline.camera_scenes?.length ? timeline.camera_scenes : effectiveCameraScenes(timeline);
  const selected = new Set(sceneIds);
  const targets = scenes.some((scene) => selected.has(scene.id))
    ? selected
    : new Set([cameraSceneAtTime(timeline, time)?.id ?? ""]);
  return {
    ...timeline,
    camera_scenes: scenes.map((scene) => targets.has(scene.id)
      ? { ...scene, motion_enabled: enabled }
      : scene),
    crop_keyframes: [],
  };
}

export function secondaryCropAtTime(timeline: EditTimeline, time: number): EditTimeline["crop"] {
  const scene = cameraSceneAtTime(timeline, time);
  const primary = cropAtTime(timeline, time);
  if (!scene?.secondary_crop) return { x: 1 - primary.x, y: primary.y, zoom: primary.zoom };
  return scene.secondary_crop;
}

export function extraCropAtTime(timeline: EditTimeline, time: number, index: number): EditTimeline["crop"] {
  const scene = cameraSceneAtTime(timeline, time);
  const primary = cropAtTime(timeline, time);
  const defaults = [
    { x: .5, y: primary.y, zoom: primary.zoom },
    { x: .85, y: primary.y, zoom: primary.zoom },
  ];
  return scene?.extra_crops?.[index] ?? defaults[index] ?? { ...primary };
}

/** Fit owns a foreground-layer transform separate from the source crop. Old
 * timelines have no fit_crop, so they remain centred at their original size. */
export function fitCropAtTime(timeline: EditTimeline, time: number): EditTimeline["crop"] {
  return cameraSceneAtTime(timeline, time)?.fit_crop ?? timeline.fit_crop ?? { x: .5, y: .5, zoom: 1 };
}

export function setFitCropForScenes(
  timeline: EditTimeline,
  sceneIds: string[],
  time: number,
  next: Partial<EditTimeline["crop"]>,
): EditTimeline {
  const scenes = timeline.camera_scenes?.length ? timeline.camera_scenes : effectiveCameraScenes(timeline);
  const selected = new Set(sceneIds);
  const active = cameraSceneAtTime({ ...timeline, camera_scenes: scenes }, time);
  const targetIds = scenes.some((scene) => selected.has(scene.id))
    ? selected
    : new Set(active ? [active.id] : []);
  if (!timeline.camera_scenes?.length && scenes.length <= 1) {
    return { ...timeline, fit_crop: { ...fitCropAtTime(timeline, time), ...next } };
  }
  return {
    ...timeline,
    camera_scenes: scenes.map((scene) => targetIds.has(scene.id)
      ? { ...scene, fit_crop: { ...(scene.fit_crop ?? timeline.fit_crop ?? { x: .5, y: .5, zoom: 1 }), ...next }, source: "manual" }
      : scene),
  };
}

/** Scene ids are derived from rounded times, so two edits can mint the same
 * id. A duplicate breaks React keys (garbled chunk strip) and is rejected by
 * the server ("camera scene ids must be unique"), blocking saves and exports.
 * Every generator reserves its id here instead. */
function uniqueSceneId(base: string, taken: Set<string>): string {
  let id = base;
  for (let suffix = 2; taken.has(id); suffix += 1) id = `${base}-${suffix}`;
  taken.add(id);
  return id;
}

export function normalizeCameraScenes(
  timeline: EditTimeline,
  start = timeline.clip_start,
  end = timeline.clip_end,
  minimumSceneDuration = 1 / 30,
): CameraScene[] | undefined {
  if (!timeline.camera_scenes?.length) return undefined;
  const minimumDuration = Math.max(.001, minimumSceneDuration);
  const frameRoundingTolerance = Math.min(.001, minimumDuration / 10);
  const scenes = timeline.camera_scenes
    .map((scene) => ({
      ...scene,
      start: Math.max(start, scene.start),
      end: Math.min(end, scene.end),
      keyframes: (scene.keyframes ?? []).filter((frame) => frame.time >= start && frame.time <= end),
    }))
    .filter((scene) => scene.end - scene.start >= minimumDuration - frameRoundingTolerance)
    .sort((left, right) => left.start - right.start);
  if (!scenes.length) {
    return [{ id: `scene-${Math.round(start * 1000)}`, start, end, crop: { ...timeline.crop }, source: "manual" }];
  }
  const seenIds = new Set<string>();
  const normalized: CameraScene[] = [];
  let cursor = start;
  for (let index = 0; index < scenes.length; index += 1) {
    const scene = scenes[index];
    const sceneStart = normalized.length === 0 ? start : cursor;
    const isLast = index === scenes.length - 1;
    const sceneEnd = isLast ? end : Math.min(end, scene.end);
    if (sceneEnd - sceneStart < minimumDuration - frameRoundingTolerance) {
      if (isLast && normalized.length > 0) {
        normalized[normalized.length - 1] = { ...normalized[normalized.length - 1], end };
      }
      continue;
    }
    normalized.push({
      ...scene,
      // Runs on every commit, so any duplicate that slipped in is healed
      // before the next save instead of poisoning the clip.
      id: uniqueSceneId(scene.id, seenIds),
      start: sceneStart,
      end: sceneEnd,
      keyframes: (scene.keyframes ?? []).filter((frame) => frame.time >= sceneStart && frame.time <= sceneEnd),
    });
    cursor = sceneEnd;
  }
  if (!normalized.length) {
    return [{ id: `scene-${Math.round(start * 1000)}`, start, end, crop: { ...timeline.crop }, source: "manual" }];
  }
  if (normalized[normalized.length - 1].end !== end) {
    normalized[normalized.length - 1] = { ...normalized[normalized.length - 1], end };
  }
  return normalized;
}

/** Cheap toolbar eligibility check: do not clone the entire edit on every clock tick. */
export function canSplitCameraScene(timeline: EditTimeline, time: number, minimumSceneDuration = 1 / 30): boolean {
  const scenes = effectiveCameraScenes(timeline);
  const minimum = Math.max(.001, minimumSceneDuration);
  const tolerance = Math.min(.001, minimum / 10);
  const index = scenes.findIndex((scene) => time > scene.start + .001 && time < scene.end - .001);
  if (index < 0) return false;
  const scene = scenes[index];
  return (time - scene.start <= minimum + tolerance && index > 0)
    || (scene.end - time <= minimum + tolerance && index < scenes.length - 1)
    || (time >= scene.start + minimum - tolerance && time <= scene.end - minimum + tolerance);
}

export function splitCameraScene(timeline: EditTimeline, time: number, minimumSceneDuration = 1 / 30): EditTimeline {
  const scenes = effectiveCameraScenes(timeline).map((scene) => ({ ...scene, crop: { ...scene.crop } }));
  const minimumDuration = Math.max(.001, minimumSceneDuration);
  const frameRoundingTolerance = Math.min(.001, minimumDuration / 10);
  const boundaryTolerance = .001;
  const index = scenes.findIndex((scene) => (
    time > scene.start + boundaryTolerance
    && time < scene.end - boundaryTolerance
  ));
  if (index < 0) return timeline;
  const scene = scenes[index];

  // Auto framing can put a boundary a fraction of a frame before or after the
  // real shot change. In that case, placing another cut would create an
  // unusable sliver (and used to be rejected). Move the nearby existing cut
  // to the playhead instead, preserving both scenes' independent framing.
  if (time - scene.start <= minimumDuration + frameRoundingTolerance && index > 0) {
    const previous = scenes[index - 1];
    scenes[index - 1] = {
      ...previous,
      end: time,
      keyframes: (previous.keyframes ?? []).filter((frame) => frame.time <= time),
      source: "manual",
    };
    scenes[index] = {
      ...scene,
      start: time,
      keyframes: (scene.keyframes ?? []).filter((frame) => frame.time >= time),
      source: "manual",
    };
    return { ...timeline, camera_scenes: scenes, crop_keyframes: [] };
  }
  if (scene.end - time <= minimumDuration + frameRoundingTolerance && index < scenes.length - 1) {
    const next = scenes[index + 1];
    scenes[index] = {
      ...scene,
      end: time,
      keyframes: (scene.keyframes ?? []).filter((frame) => frame.time <= time),
      source: "manual",
    };
    scenes[index + 1] = {
      ...next,
      start: time,
      keyframes: (next.keyframes ?? []).filter((frame) => frame.time >= time),
      source: "manual",
    };
    return { ...timeline, camera_scenes: scenes, crop_keyframes: [] };
  }
  if (
    time < scene.start + minimumDuration - frameRoundingTolerance
    || time > scene.end - minimumDuration + frameRoundingTolerance
  ) return timeline;

  const left: CameraScene = {
    ...scene,
    end: time,
    keyframes: (scene.keyframes ?? []).filter((frame) => frame.time <= time),
  };
  const right: CameraScene = {
    ...scene,
    id: uniqueSceneId(`scene-${Math.round(time * 1000)}`, new Set(scenes.map((item) => item.id))),
    start: time,
    keyframes: (scene.keyframes ?? []).filter((frame) => frame.time >= time),
    source: "manual",
  };
  const currentOrder = orderedCameraScenes({ ...timeline, camera_scenes: scenes }).map((item) => item.id);
  const orderIndex = currentOrder.indexOf(scene.id);
  const sceneOrder = timeline.scene_order?.length && orderIndex >= 0
    ? [...currentOrder.slice(0, orderIndex + 1), right.id, ...currentOrder.slice(orderIndex + 1)]
    : undefined;
  return { ...timeline, camera_scenes: [...scenes.slice(0, index), left, right, ...scenes.slice(index + 1)], ...(sceneOrder ? { scene_order: sceneOrder } : {}), crop_keyframes: [] };
}

export function mergeCameraScene(timeline: EditTimeline, time: number): EditTimeline {
  const scenes = effectiveCameraScenes(timeline).map((scene) => ({ ...scene, crop: { ...scene.crop } }));
  if (scenes.length <= 1) return timeline;
  let index = scenes.findIndex((scene, sceneIndex) => (
    time >= scene.start - 0.001 && (time < scene.end - 0.001 || sceneIndex === scenes.length - 1)
  ));
  if (index < 0) index = scenes.length - 1;
  const otherIndex = index < scenes.length - 1 ? index + 1 : index - 1;
  const first = Math.min(index, otherIndex);
  const second = Math.max(index, otherIndex);
  const active = scenes[index];
  const removedIds = new Set([scenes[first].id, scenes[second].id]);
  const merged: CameraScene = {
    ...active,
    id: uniqueSceneId(
      `scene-${Math.round(scenes[first].start * 1000)}`,
      new Set(scenes.filter((item) => !removedIds.has(item.id)).map((item) => item.id)),
    ),
    start: scenes[first].start,
    end: scenes[second].end,
    keyframes: [],
    source: "manual",
  };
  const currentOrder = orderedCameraScenes({ ...timeline, camera_scenes: scenes }).map((item) => item.id);
  const firstOrderIndex = currentOrder.findIndex((id) => removedIds.has(id));
  const withoutMerged = currentOrder.filter((id) => !removedIds.has(id));
  const sceneOrder = timeline.scene_order?.length
    ? [...withoutMerged.slice(0, Math.max(0, firstOrderIndex)), merged.id, ...withoutMerged.slice(Math.max(0, firstOrderIndex))]
    : undefined;
  return { ...timeline, camera_scenes: [...scenes.slice(0, first), merged, ...scenes.slice(second + 1)], ...(sceneOrder ? { scene_order: sceneOrder } : {}), crop_keyframes: [] };
}

/**
 * Join every run of highlighted chunks that sit next to each other in the
 * footage. A chunk is one unbroken stretch of the episode, so highlighted
 * chunks with other footage between them are joined run by run and a chunk
 * with no highlighted neighbour is left alone. Each joined chunk keeps the
 * framing of the chunk under the playhead when that is part of the run,
 * otherwise of the run's first chunk.
 */
export function joinCameraScenes(timeline: EditTimeline, sceneIds: string[], time: number): { timeline: EditTimeline; joinedIds: string[] } {
  const scenes = effectiveCameraScenes(timeline);
  const picked = new Set(sceneIds);
  const runs: number[][] = [];
  scenes.forEach((scene, index) => {
    if (!picked.has(scene.id)) return;
    const run = runs.at(-1);
    if (run && run.at(-1) === index - 1) run.push(index);
    else runs.push([index]);
  });
  const joinable = runs.filter((run) => run.length > 1);
  if (!joinable.length) return { timeline, joinedIds: [] };

  const removed = new Set(joinable.flat().map((index) => scenes[index].id));
  const taken = new Set(scenes.filter((scene) => !removed.has(scene.id)).map((scene) => scene.id));
  const joinedByFirstIndex = new Map<number, CameraScene>();
  const joinedByOldId = new Map<string, CameraScene>();
  for (const run of joinable) {
    const members = run.map((index) => scenes[index]);
    const keeper = members.find((scene) => time >= scene.start - .001 && time < scene.end - .001) ?? members[0];
    const joined: CameraScene = {
      ...keeper,
      crop: { ...keeper.crop },
      id: uniqueSceneId(`scene-${Math.round(members[0].start * 1000)}`, taken),
      start: members[0].start,
      end: members[members.length - 1].end,
      keyframes: [],
      source: "manual",
    };
    joinedByFirstIndex.set(run[0], joined);
    members.forEach((scene) => joinedByOldId.set(scene.id, joined));
  }
  const cameraScenes = scenes.flatMap((scene, index) => (
    joinedByFirstIndex.get(index) ?? (removed.has(scene.id) ? [] : { ...scene, crop: { ...scene.crop } })
  ));
  // In a re-ordered clip the joined chunk takes the place of its first piece.
  const placed = new Set<string>();
  const sceneOrder = timeline.scene_order?.length
    ? orderedCameraScenes(timeline).flatMap((scene) => {
        const joined = joinedByOldId.get(scene.id);
        if (!joined) return [scene.id];
        if (placed.has(joined.id)) return [];
        placed.add(joined.id);
        return [joined.id];
      })
    : undefined;
  return {
    timeline: { ...timeline, camera_scenes: cameraScenes, ...(sceneOrder ? { scene_order: sceneOrder } : {}), crop_keyframes: [] },
    joinedIds: [...joinedByFirstIndex.values()].map((scene) => scene.id),
  };
}

export function resetCameraScene(timeline: EditTimeline, time: number): EditTimeline {
  const scenes = effectiveCameraScenes(timeline);
  const active = cameraSceneAtTime(timeline, time);
  if (!active) return timeline;
  return {
    ...timeline,
    camera_scenes: scenes.map((scene) => scene.id === active.id ? {
      ...scene,
      crop: { ...timeline.crop },
      layout: undefined,
      secondary_crop: undefined,
      extra_crops: undefined,
      keyframes: [],
      source: "manual",
    } : scene),
    crop_keyframes: [],
  };
}

export function upsertCropKeyframe(frames: CropKeyframe[], time: number, crop: EditTimeline["crop"]): CropKeyframe[] {
  const existing = frames.findIndex((frame) => Math.abs(frame.time - time) < 0.05);
  const keyframe: CropKeyframe = {
    id: existing >= 0 ? frames[existing].id : `crop-${time.toFixed(3)}`,
    time,
    ...crop,
  };
  const next = existing >= 0 ? frames.map((frame, index) => (index === existing ? keyframe : frame)) : [...frames, keyframe];
  return next.sort((a, b) => a.time - b.time);
}

export function setCropAtTime(
  timeline: EditTimeline,
  time: number,
  next: Partial<EditTimeline["crop"]>,
  lane: "primary" | "secondary" | "tertiary" | "quaternary" = "primary",
): EditTimeline {
  if (lane !== "primary" && !timeline.camera_scenes?.length) {
    return setCropAtTime({ ...timeline, camera_scenes: effectiveCameraScenes(timeline), crop_keyframes: [] }, time, next, lane);
  }
  if (timeline.camera_scenes?.length) {
    const active = cameraSceneAtTime(timeline, time);
    if (!active) return timeline;
    return {
      ...timeline,
      camera_scenes: timeline.camera_scenes.map((scene) => {
        if (scene.id !== active.id) return scene;
        if (lane === "secondary") {
          const base = scene.secondary_crop ?? { x: 1 - cropAtTime(timeline, time).x, y: cropAtTime(timeline, time).y, zoom: cropAtTime(timeline, time).zoom };
          return { ...scene, secondary_crop: { ...base, ...next }, source: "manual" };
        }
        if (lane === "tertiary" || lane === "quaternary") {
          const extraIndex = lane === "tertiary" ? 0 : 1;
          const extras = [...(scene.extra_crops ?? [])];
          while (extras.length < extraIndex) {
            extras.push(extraCropAtTime(timeline, time, extras.length));
          }
          const base = extras[extraIndex] ?? extraCropAtTime(timeline, time, extraIndex);
          extras[extraIndex] = { ...base, ...next };
          return { ...scene, extra_crops: extras, source: "manual" };
        }
        return { ...scene, crop: { ...cropAtTime(timeline, time), ...next }, keyframes: [], source: "manual" };
      }),
      crop_keyframes: [],
    };
  }
  const importedScenes = effectiveCameraScenes(timeline);
  if (importedScenes.length > 1) {
    return setCropAtTime({ ...timeline, camera_scenes: importedScenes, crop_keyframes: [] }, time, next, lane);
  }
  if (!timeline.crop_keyframes.length) {
    return { ...timeline, crop: { ...timeline.crop, ...next } };
  }

  const staticZoom = next.zoom ?? timeline.crop.zoom;
  const current = cropAtTime(timeline, time);
  const hasPositionChange = next.x !== undefined || next.y !== undefined;
  const crop = { ...timeline.crop, ...(next.zoom === undefined ? {} : { zoom: staticZoom }) };
  const frames = hasPositionChange
    ? upsertCropKeyframe(timeline.crop_keyframes, time, { ...current, ...next, zoom: staticZoom })
    : timeline.crop_keyframes;
  return {
    ...timeline,
    crop,
    crop_keyframes: frames.map((frame) => ({ ...frame, zoom: staticZoom })),
  };
}

/** Give every selected camera scene the same visible crop. This is used by
 * multi-selection so one canvas drag, nudge or resize updates the group. */
export function setCropForScenes(
  timeline: EditTimeline,
  sceneIds: string[],
  time: number,
  next: Partial<EditTimeline["crop"]>,
  lane: "primary" | "secondary" | "tertiary" | "quaternary" = "primary",
): EditTimeline {
  const scenes = timeline.camera_scenes?.length ? timeline.camera_scenes : effectiveCameraScenes(timeline);
  const selected = new Set(sceneIds);
  if (!scenes.some((scene) => selected.has(scene.id))) return setCropAtTime(timeline, time, next, lane);

  const activeCrop = lane === "secondary"
    ? secondaryCropAtTime({ ...timeline, camera_scenes: scenes }, time)
    : lane === "tertiary"
      ? extraCropAtTime({ ...timeline, camera_scenes: scenes }, time, 0)
      : lane === "quaternary"
        ? extraCropAtTime({ ...timeline, camera_scenes: scenes }, time, 1)
        : cropAtTime({ ...timeline, camera_scenes: scenes }, time);
  const crop = { ...activeCrop, ...next };

  return {
    ...timeline,
    camera_scenes: scenes.map((scene) => {
      if (!selected.has(scene.id)) return scene;
      if (lane === "secondary") return { ...scene, secondary_crop: { ...crop }, source: "manual" };
      if (lane === "tertiary" || lane === "quaternary") {
        const extraIndex = lane === "tertiary" ? 0 : 1;
        const extras = [...(scene.extra_crops ?? [])];
        if (extraIndex === 1 && !extras[0]) extras[0] = { x: .5, y: scene.crop.y, zoom: scene.crop.zoom };
        extras[extraIndex] = { ...crop };
        return { ...scene, extra_crops: extras, source: "manual" };
      }
      return { ...scene, crop: { ...crop }, keyframes: [], source: "manual" };
    }),
    crop_keyframes: [],
  };
}

export function sourceTimeToClipTime(timeline: EditTimeline, time: number): number {
  const safeTime = clamp(time, timeline.clip_start, timeline.clip_end);
  const segments = visibleSourceSegments(timeline);
  const exactStart = segments.find((segment) => Math.abs(segment.sourceStart - safeTime) < .001);
  if (exactStart) return exactStart.clipStart;
  const containing = segments.find((segment) => safeTime >= segment.sourceStart && safeTime <= segment.sourceEnd);
  if (containing) return containing.clipStart + clamp(safeTime - containing.sourceStart, 0, containing.sourceEnd - containing.sourceStart);
  const after = segments.find((segment) => segment.sourceStart > safeTime);
  return after?.clipStart ?? segments.at(-1)?.clipEnd ?? 0;
}

/** Map a time on the finished, cut-free clip back to its source-video time.
 * At an edit seam the later frame wins, so paused scrubbing never lands
 * inside footage that has been removed.
 */
export function clipTimeToSourceTime(timeline: EditTimeline, clipTime: number): number {
  const safe = clamp(clipTime, 0, effectiveClipDuration(timeline));
  const segments = visibleSourceSegments(timeline);
  const segment = segments.find((item, index) => safe < item.clipEnd - .001 || index === segments.length - 1);
  if (!segment) return timeline.clip_start;
  return clamp(segment.sourceStart + Math.max(0, safe - segment.clipStart), segment.sourceStart, segment.sourceEnd);
}

/** Resume in kept footage, not at the beginning when a removed word was clicked. */
export function playbackResumeTime(timeline: EditTimeline, requestedTime: number): number {
  const segments = visibleSourceSegments(timeline);
  const first = segments[0]?.sourceStart ?? timeline.clip_start;
  const last = segments.at(-1);
  if (!Number.isFinite(requestedTime) || !last) return first;
  // Test containment before the final endpoint: reordered ranges may share
  // an endpoint with a different kept scene that the user explicitly chose.
  const containing = segments.find(segment => requestedTime >= segment.sourceStart && requestedTime < segment.sourceEnd - .001);
  if (containing) return requestedTime;
  if (Math.abs(requestedTime - last.sourceEnd) < .02) return first;
  // Pick the nearest next SOURCE range, even when scene order is different.
  // A click on removed transcript text refers to that source neighbourhood.
  const next = segments.filter(segment => segment.sourceStart >= requestedTime)
    .reduce<VisibleSourceSegment | undefined>((best, segment) => !best || segment.sourceStart < best.sourceStart ? segment : best, undefined);
  return next?.sourceStart ?? first;
}

export interface VisibleSourceSegment {
  sourceStart: number;
  sourceEnd: number;
  clipStart: number;
  clipEnd: number;
}

/** Source ranges that remain after cuts, paired with their finished-clip time. */
export const visibleSourceSegments = timelineMemo(buildVisibleSourceSegments);

function buildVisibleSourceSegments(timeline: EditTimeline): VisibleSourceSegment[] {
  const segments: VisibleSourceSegment[] = [];
  let clipCursor = 0;
  const cuts = normalizedTimelineCuts(timeline);
  const ranges = hasReorderedCameraScenes(timeline)
    ? orderedCameraScenes(timeline).map((scene) => ({ start: scene.start, end: scene.end }))
    : [{ start: timeline.clip_start, end: timeline.clip_end }];
  for (const range of ranges) {
    let sourceCursor = range.start;
    for (const cut of cuts) {
      if (cut.end <= range.start || cut.start >= range.end) continue;
      const cutStart = clamp(cut.start, range.start, range.end);
      const cutEnd = clamp(cut.end, range.start, range.end);
      if (cutStart > sourceCursor) {
        const duration = cutStart - sourceCursor;
        segments.push({ sourceStart: sourceCursor, sourceEnd: cutStart, clipStart: clipCursor, clipEnd: clipCursor + duration });
        clipCursor += duration;
      }
      sourceCursor = Math.max(sourceCursor, cutEnd);
    }
    if (sourceCursor < range.end) {
      const duration = range.end - sourceCursor;
      segments.push({ sourceStart: sourceCursor, sourceEnd: range.end, clipStart: clipCursor, clipEnd: clipCursor + duration });
      clipCursor += duration;
    }
  }
  return segments;
}

const sceneSpanCache = timelineMemo((timeline) => {
  const segments = visibleSourceSegments(timeline);
  const spans = new Map<string, { start: number; end: number }>();
  for (const scene of effectiveCameraScenes(timeline)) {
    let span: { start: number; end: number } | undefined;
    for (const segment of segments) {
      const start = Math.max(segment.sourceStart, scene.start);
      const end = Math.min(segment.sourceEnd, scene.end);
      if (end - start <= .001) continue;
      const clipEnd = segment.clipStart + end - segment.sourceStart;
      if (span) span.end = clipEnd;
      else span = { start: segment.clipStart + start - segment.sourceStart, end: clipEnd };
    }
    if (span) spans.set(scene.id, span);
  }
  return spans;
});

export function cameraSceneClipSpan(timeline: EditTimeline, sceneId: string): { start: number; end: number } | undefined {
  return sceneSpanCache(timeline).get(sceneId);
}

/** Brief reading tail, then leave speech gaps genuinely blank. */
export const CAPTION_SILENCE_TIMEOUT_SECONDS = 0.15;

/** Compatibility entry point: display exact saved/aligned speech timings.
 * A guessed post-gap delay cannot fix a bad transcript and makes accurate
 * timings late. Correct the word timings against audio instead. */
export function delayPostGapCaptionStarts(words: CaptionWord[], _cuts: ClipCut[], _clipStart: number): CaptionWord[] {
  return words;
}

const captionCardCache = new WeakMap<CaptionWord[], Map<number, { cards: CaptionWord[][]; ordered: boolean }>>();

function captionCards(words: CaptionWord[], windowSize: number) {
  let sizes = captionCardCache.get(words);
  if (!sizes) { sizes = new Map(); captionCardCache.set(words, sizes); }
  const cached = sizes.get(windowSize);
  if (cached) return cached;
  const cards: CaptionWord[][] = [];
  let card: CaptionWord[] = [];
  for (const word of words) {
    const previous = card.at(-1);
    if (previous && (word.start < previous.start || word.start - previous.end > CAPTION_MICRO_GAP_SECONDS + 1e-6)) {
      cards.push(card);
      card = [];
    }
    card.push(word);
    if (card.length >= windowSize) {
      cards.push(card);
      card = [];
    }
  }
  if (card.length) cards.push(card);
  const prepared = { cards, ordered: words.every((word, index) => index === 0 || word.start >= words[index - 1].start) };
  sizes.set(windowSize, prepared);
  return prepared;
}

export function activeCaptionWindow(words: CaptionWord[], time: number, windowSize = 6): CaptionWord[] {
  const { cards, ordered } = captionCards(words, windowSize);
  const visible = (item: CaptionWord[], index: number) => {
    const revealed = item.filter((word) => word.start <= time);
    if (!revealed.length || time < item[0].start) return [];
    const nextStart = item[revealed.length]?.start ?? cards[index + 1]?.[0].start;
    const naturalEnd = captionDisplayEnd(revealed.at(-1)!, nextStart);
    const end = Math.min(naturalEnd, cards[index + 1]?.[0].start ?? Infinity);
    return time < end ? revealed : [];
  };
  if (!ordered) {
    // Preserve legacy/imported out-of-order caption behavior.
    for (let index = 0; index < cards.length; index++) {
      const revealed = visible(cards[index], index);
      if (revealed.length) return revealed;
    }
    return [];
  }
  let low = 0, high = cards.length;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (cards[middle][0].start <= time) low = middle + 1;
    else high = middle;
  }
  return low ? visible(cards[low - 1], low - 1) : [];
}

/** Reserve the complete card's layout without revealing future words. This
 * prevents already-spoken words jumping sideways with every new syllable. */
export function captionLayoutWindow(words: CaptionWord[], time: number, windowSize = 6): CaptionWord[] {
  const revealed = activeCaptionWindow(words, time, windowSize);
  if (!revealed.length) return [];
  return captionCards(words, windowSize).cards.find(card => card[0].id === revealed[0].id) ?? revealed;
}

/** Trimming picture edges trims music too, without restarting the chosen song section. */
export function trimMusicToClip(timeline: EditTimeline): Pick<EditTimeline, "music" | "music_tracks"> {
  const trim = <T extends NonNullable<EditTimeline["music"]>>(track: T): T | undefined => {
    const start = Math.max(timeline.clip_start, track.start), end = Math.min(timeline.clip_end, track.end);
    if (end-start < .2-1e-9) return undefined;
    if (start === track.start && end === track.end) return track;
    const skippedCuts = (timeline.cuts ?? []).reduce((sum,cut) => sum+Math.max(0,Math.min(start,cut.end)-Math.max(track.start,cut.start)),0);
    return {...track,start,end,asset_start:track.asset_start+Math.max(0,start-track.start-skippedCuts)};
  };
  const music = timeline.music ? trim(timeline.music) : undefined;
  const tracks = timeline.music_tracks?.map(trim).filter((t): t is NonNullable<typeof t> => !!t);
  return {music, music_tracks: tracks};
}

export function timelineEquals(a: EditTimeline, b: EditTimeline): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function cutAt(cuts: ClipCut[], time: number): ClipCut | undefined {
  return cuts.find((cut) => time > cut.start && time < cut.end);
}

/** Merge a removed range into the cut list, joining any cuts it touches. */
export function addCut(cuts: ClipCut[], start: number, end: number): ClipCut[] {
  if (!(end > start)) return cuts;
  let mergedStart = start;
  let mergedEnd = end;
  const untouched: ClipCut[] = [];
  for (const cut of cuts) {
    if (cut.end >= mergedStart - 0.001 && cut.start <= mergedEnd + 0.001) {
      mergedStart = Math.min(mergedStart, cut.start);
      mergedEnd = Math.max(mergedEnd, cut.end);
    } else {
      untouched.push(cut);
    }
  }
  // A sliver beside an existing cut is removed by growing that cut. Only a
  // stand-alone range this short is too small to be a usable edit.
  if (mergedEnd - mergedStart < 0.05) return cuts;
  return [...untouched, { id: `cut-${mergedStart.toFixed(3)}`, start: mergedStart, end: mergedEnd }]
    .sort((a, b) => a.start - b.start);
}

export function effectiveClipDuration(timeline: EditTimeline): number {
  return visibleSourceSegments(timeline).reduce((total, segment) => total + segment.sourceEnd - segment.sourceStart, 0);
}

function normalizedTimelineCuts(timeline: EditTimeline): Array<{ start: number; end: number }> {
  const clipped = timeline.cuts
    .map((cut) => ({
      start: clamp(cut.start, timeline.clip_start, timeline.clip_end),
      end: clamp(cut.end, timeline.clip_start, timeline.clip_end),
    }))
    .filter((cut) => cut.end > cut.start)
    .sort((left, right) => left.start - right.start);
  const merged: Array<{ start: number; end: number }> = [];
  for (const cut of clipped) {
    const previous = merged.at(-1);
    if (previous && cut.start <= previous.end + 0.001) {
      previous.end = Math.max(previous.end, cut.end);
    } else {
      merged.push({ ...cut });
    }
  }
  return merged;
}
