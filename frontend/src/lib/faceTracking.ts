import type {
  CameraMovement,
  CameraScene,
  CropKeyframe,
  EditTimeline,
  SubjectTrackingResult,
} from "../types";
import { clamp, cropAtTime, effectiveCameraScenes } from "./timeline";
import { stackTopPixels } from "./slowZoom";

/**
 * Map a click on the rendered preview panel (u, v in 0..1) back to normalized
 * full-frame source coordinates (x, y in 0..1), accounting for object-fit: cover
 * and CSS zoom around the active crop point.
 */
export function previewPointToSourcePoint(
  u: number,
  v: number,
  crop: { x: number; y: number; zoom: number },
  sourceRatio: number,
  panelRatio: number,
  isFitLayout = false,
): { x: number; y: number } {
  const safeU = clamp(u, 0, 1);
  const safeV = clamp(v, 0, 1);
  if (isFitLayout) {
    return { x: safeU, y: safeV };
  }
  const zoom = Math.max(1, crop.zoom || 1);
  const cx = clamp(crop.x, 0, 1);
  const cy = clamp(crop.y, 0, 1);
  const unzoomedU = clamp(cx + (safeU - cx) / zoom, 0, 1);
  const unzoomedV = clamp(cy + (safeV - cy) / zoom, 0, 1);

  const safeSourceRatio = sourceRatio > 0 ? sourceRatio : 16 / 9;
  const safePanelRatio = panelRatio > 0 ? panelRatio : 9 / 16;

  if (safeSourceRatio >= safePanelRatio) {
    const visibleWidth = safePanelRatio / safeSourceRatio;
    return {
      x: clamp(cx * (1 - visibleWidth) + unzoomedU * visibleWidth, 0, 1),
      y: unzoomedV,
    };
  }
  const visibleHeight = safeSourceRatio / safePanelRatio;
  return {
    x: unzoomedU,
    y: clamp(cy * (1 - visibleHeight) + unzoomedV * visibleHeight, 0, 1),
  };
}

export function frameAtTime(keyframes: CropKeyframe[], time: number, id: string): CropKeyframe | null {
  if (!keyframes.length) return null;
  const frames = [...keyframes].sort((left, right) => left.time - right.time);
  const rightIndex = frames.findIndex((frame) => frame.time >= time - 0.001);
  if (rightIndex < 0) return { ...frames[frames.length - 1], id, time };
  if (rightIndex === 0) return { ...frames[0], id, time };
  const left = frames[rightIndex - 1];
  const right = frames[rightIndex];
  const amount = clamp((time - left.time) / Math.max(0.001, right.time - left.time), 0, 1);
  return {
    id,
    time,
    x: left.x + (right.x - left.x) * amount,
    y: left.y + (right.y - left.y) * amount,
    zoom: left.zoom + (right.zoom - left.zoom) * amount,
  };
}

export function keyframesForScene(
  keyframes: CropKeyframe[],
  sceneId: string,
  start: number,
  end: number,
): CropKeyframe[] {
  const middle = keyframes.filter((frame) => frame.time > start + 0.002 && frame.time < end - 0.002);
  const first = frameAtTime(keyframes, start, `manual-${sceneId}-start`);
  const last = frameAtTime(keyframes, end, `manual-${sceneId}-end`);
  return [first, ...middle, last].filter((frame): frame is CropKeyframe => Boolean(frame));
}

/** Build the single-scene probe timeline used for per-scene auto face analysis. */
export function sceneAnalysisTimeline(timeline: EditTimeline, scene: CameraScene): EditTimeline {
  const layout = scene.layout ?? timeline.layout;
  const output = { ...timeline.output, format: "source" as const };
  if (layout === "split_50_50") output.height /= 2;
  if (layout === "show_stack") output.height -= stackTopPixels(timeline, output.height);
  if (layout === "three") output.height = Math.floor(output.height / 3);
  if (layout === "four") {
    output.width /= 2;
    output.height /= 2;
  }
  output.width = Math.max(2, Math.floor(output.width / 2) * 2);
  output.height = Math.max(2, Math.floor(output.height / 2) * 2);
  return {
    ...timeline,
    clip_start: scene.start,
    clip_end: scene.end,
    crop: scene.crop,
    layout: "center" as const,
    output,
    crop_keyframes: [],
    camera_scenes: [],
    scene_order: [],
    cuts: [],
    captions: {
      ...timeline.captions,
      words: timeline.captions.words.filter((word) => word.start >= scene.start && word.end <= scene.end),
    },
  };
}

/**
 * Apply tracked keyframes to one or more scenes while preserving every scene's
 * current anchor framing, layout, zoom, captions, and untouched sibling chunks.
 */
export function applyTrackingToScenes(
  timeline: EditTimeline,
  targetSceneIds: Set<string>,
  framesByScene: Record<string, CropKeyframe[]>,
  options: {
    anchorTime?: number;
    trackingTarget?: SubjectTrackingResult["trackingTarget"];
    fallbackFrames?: CropKeyframe[];
  } = {},
): EditTimeline {
  const camera_scenes = effectiveCameraScenes(timeline).map((scene) => {
    if (!targetSceneIds.has(scene.id)) return scene;
    const rawFrames = framesByScene[scene.id] ?? options.fallbackFrames ?? [];
    const keys = keyframesForScene(rawFrames, scene.id, scene.start, scene.end);
    const anchorTime = clamp(
      options.anchorTime ?? scene.start,
      scene.start,
      Math.max(scene.start, scene.end - 0.001),
    );
    const trackedAnchor = frameAtTime(keys, anchorTime, "anchor");
    if (!trackedAnchor) return scene;
    const existingAnchor = cropAtTime(timeline, anchorTime);
    return {
      ...scene,
      keyframes: keys.map((frame) => ({
        ...frame,
        x: clamp(existingAnchor.x + frame.x - trackedAnchor.x, 0, 1),
        y: clamp(existingAnchor.y + frame.y - trackedAnchor.y, 0, 1),
        zoom: scene.crop.zoom,
      })),
      motion_enabled: true,
      ...(options.trackingTarget ? { tracking_target: options.trackingTarget } : { tracking_target: undefined }),
      source: "manual" as const,
    };
  });
  return { ...timeline, camera_scenes };
}

/** Remove tracking motion from specific scenes while keeping their current framing. */
export function clearTrackingForScenes(
  timeline: EditTimeline,
  targetSceneIds: Set<string> | "all",
): EditTimeline {
  const scenes = effectiveCameraScenes(timeline).map((scene) => {
    if (targetSceneIds !== "all" && !targetSceneIds.has(scene.id)) return scene;
    return {
      ...scene,
      crop: { ...scene.crop },
      keyframes: [],
      motion_enabled: undefined,
      tracking_target: undefined,
      source: "manual" as const,
    };
  });
  return {
    ...timeline,
    camera_scenes: scenes,
    ...(targetSceneIds === "all" ? { crop_keyframes: [] } : {}),
  };
}

export const MOVEMENT_OPTIONS: Array<{ value: CameraMovement; label: string; hint: string }> = [
  { value: "locked", label: "Steady", hint: "Holds still unless the face moves far" },
  { value: "smooth", label: "Smooth", hint: "Natural, gentle pan following the face" },
  { value: "responsive", label: "Quick", hint: "Follows fast head and body movement" },
];
