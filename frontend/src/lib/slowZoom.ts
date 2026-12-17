import type { CameraScene, EditTimeline } from "../types";
import { cameraSceneAtTime, cropAtTime, clamp, effectiveCameraScenes, visibleSourceSegments } from "./timeline";

export const DEFAULT_SLOW_ZOOM = { enabled: false, amount: 1.2, x: .5, y: .5 };
/** Speed 1 spreads the zoom over the whole chunk. Faster reaches full zoom early and holds; slower is still zooming at the cut. */
export const SLOW_ZOOM_SPEEDS = [.25, .5, .75, 1, 1.5, 2, 3, 4];
export const slowZoomSpeed = (zoom?: { speed?: number }) => clamp(zoom?.speed ?? 1, .25, 4);
export function describeSlowZoomSpeed(speed: number): string {
  if (speed === 1) return "Normal: zooms across the whole chunk";
  return speed > 1 ? `Faster: full zoom ${Math.round(100 / speed)}% of the way through, then holds` : "Slower: still zooming gently when the chunk ends";
}

/** stacked layout: the top frame's share of the picture height. */
export const STACK_TOP_DEFAULT = .24, STACK_TOP_MIN = .12, STACK_TOP_MAX = .45;
export const stackTopOf = (timeline: Pick<EditTimeline, "stack_top">) => clamp(timeline.stack_top ?? STACK_TOP_DEFAULT, STACK_TOP_MIN, STACK_TOP_MAX);
/** The same even pixel height the export gives the top frame. */
export const stackTopPixels = (timeline: Pick<EditTimeline, "stack_top">, outputHeight: number) => Math.round(outputHeight * stackTopOf(timeline) / 2) * 2;
/** The size at which the top frame shows the whole picture, edge to edge, with nothing cropped. */
export const fullPictureStackTop = (sourceRatio: number, outputRatio: number) =>
  clamp(Math.floor(outputRatio / Math.max(.01, sourceRatio) * 1000) / 1000, STACK_TOP_MIN, STACK_TOP_MAX);
export function setStackTop(timeline: EditTimeline, value: number): EditTimeline {
  const next = clamp(Math.round(value * 1000) / 1000, STACK_TOP_MIN, STACK_TOP_MAX);
  const { stack_top: _previous, ...rest } = timeline;
  return next === STACK_TOP_DEFAULT ? rest : { ...rest, stack_top: next };
}
export const supportsSlowZoom = (layout: string) => !["lotr_story", "original_frame"].includes(layout);

export type SlowZoomTarget = NonNullable<NonNullable<CameraScene["slow_zoom"]>["target"]>;
export function slowZoomPanels(layout: string, stackTop = STACK_TOP_DEFAULT) {
  const panel = (target: SlowZoomTarget, label: string, left: number, top: number, width: number, height: number) => ({ target, label, left, top, width, height });
  const strip = stackTop * 100;
  if (layout === "show_stack") return [panel("secondary", "Top - wide view", 0, 0, 100, strip), panel("primary", "Bottom - speaker", 0, strip, 100, 100 - strip)];
  if (layout === "split_50_50") return [panel("primary", "Top panel", 0, 0, 100, 50), panel("secondary", "Bottom panel", 0, 50, 100, 50)];
  if (layout === "three") return [panel("primary", "Top panel", 0, 0, 100, 100/3), panel("secondary", "Middle panel", 0, 100/3, 100, 100/3), panel("tertiary", "Bottom panel", 0, 200/3, 100, 100/3)];
  if (layout === "four") return [panel("primary", "Top left", 0, 0, 50, 50), panel("secondary", "Top right", 50, 0, 50, 50), panel("tertiary", "Bottom left", 0, 50, 50, 50), panel("quaternary", "Bottom right", 50, 50, 50, 50)];
  return [];
}
export function slowZoomTarget(scene: CameraScene, layout: string): SlowZoomTarget {
  // Old saved effects retain their whole-picture behavior. New multi-panel effects
  // start on the main camera, never unexpectedly enlarging all the other panels.
  const panels = slowZoomPanels(layout);
  const fallback = panels.length ? "primary" : "all";
  const saved = scene.slow_zoom ? scene.slow_zoom.target ?? "all" : fallback;
  return saved === "all" || panels.some(p => p.target === saved) ? saved : fallback;
}

export function setSceneSlowZoom(timeline: EditTimeline, id: string, change: Partial<NonNullable<CameraScene["slow_zoom"]>>): EditTimeline {
  return { ...timeline, camera_scenes: effectiveCameraScenes(timeline).map(scene => scene.id === id
    ? { ...scene, slow_zoom: { ...DEFAULT_SLOW_ZOOM, target: slowZoomTarget(scene, scene.layout ?? timeline.layout), ...scene.slow_zoom, ...change } } : scene) };
}

export function trackedZoomPoint(timeline: EditTimeline, scene: CameraScene, time: number) {
  const tracking = scene.tracking_target, layout = scene.layout ?? timeline.layout;
  const target = slowZoomTarget(scene, layout);
  if (!tracking?.keyframes.length || scene.slow_zoom?.follow_tracking === false || !["center", "split_50_50", "show_stack", "three", "four"].includes(layout) || !["all", "primary"].includes(target)) return null;
  const points = tracking.keyframes;
  const right = points.findIndex(p => p.time >= time);
  const a = right < 0 ? points[points.length-1] : points[Math.max(0, right-1)];
  const b = right < 0 ? a : points[right];
  const f = clamp((time-a.time)/Math.max(.001,b.time-a.time),0,1);
  const sx = a.x+(b.x-a.x)*f, sy = a.y+(b.y-a.y)*f;
  const panel = slowZoomPanels(layout, stackTopOf(timeline)).find(p => p.target === "primary");
  // The speaker box is whatever the export leaves under its even-pixel top frame.
  const w = timeline.output.width*(panel?.width ?? 100)/100;
  const h = layout === "show_stack" ? timeline.output.height - stackTopPixels(timeline, timeline.output.height) : timeline.output.height*(panel?.height ?? 100)/100;
  if (w <= 0 || h <= 0 || tracking.source_width <= 0 || tracking.source_height <= 0) return null;
  const crop = cropAtTime(timeline,time);
  const scale = Math.max(Math.max(w, Math.round(w*crop.zoom/2)*2)/tracking.source_width, Math.max(h,Math.round(h*crop.zoom/2)*2)/tracking.source_height);
  const sw = tracking.source_width*scale, sh = tracking.source_height*scale;
  let x = clamp((sx*sw-(sw-w)*crop.x)/w,0,1), y = clamp((sy*sh-(sh-h)*crop.y)/h,0,1);
  if (target === "all" && panel) { x = panel.left/100+x*panel.width/100; y = panel.top/100+y*panel.height/100; }
  return {x,y};
}

export function slowZoomAtTime(timeline: EditTimeline, time: number) {
  const scene = cameraSceneAtTime(timeline, time);
  const zoom = scene?.slow_zoom;
  if (!scene || !zoom?.enabled || time < scene.start || time >= scene.end || !supportsSlowZoom(scene.layout ?? timeline.layout)) return { scale: 1, x: .5, y: .5 };
  let elapsed = 0, duration = 0;
  for (const segment of visibleSourceSegments(timeline)) {
    const a = Math.max(scene.start, segment.sourceStart), b = Math.min(scene.end, segment.sourceEnd);
    if (b <= a) continue;
    duration += b - a;
    elapsed += clamp(time - a, 0, b - a);
  }
  const p = clamp(slowZoomSpeed(zoom) * elapsed / Math.max(.001, duration), 0, 1);
  const eased = p * p * (3 - 2 * p);
  return { scale: 1 + (zoom.amount - 1) * eased, ...(trackedZoomPoint(timeline, scene, time) ?? {x: zoom.x, y: zoom.y}) };
}
