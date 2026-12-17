import { describe, expect, it } from "vitest";
import type { EditTimeline } from "../types";
import { addCut, clipTimeToSourceTime, normalizeCameraScenes } from "./timeline";

const timeline = {
  volume: 1,
  keep_pauses: true,
  output: { format: "portrait_9_16", width: 1080, height: 1920, fps: 30 },
  export: { quality: 19, folderTemplate: "{profile}/{source}", filenameTemplate: "{candidate}.mp4" },
  captions: { words: [], style: {} },
  // Synthetic camera changes: the first scene is shorter than the trim.
  clip_start: 20, clip_end: 74.5, layout: "center",
  crop: { x: 0.5, y: 0.5, zoom: 1 }, crop_keyframes: [], cuts: [],
  camera_scenes: Array.from({ length: 19 }, (_, i) => {
    const start = i === 0 ? 20 : 20.5 + (i - 1) * 3;
    const crop = { x: i % 2 ? 0.4 : 0.6, y: 0.5, zoom: 1 };
    return {
      id: "synthetic-" + i, start, end: 20.5 + i * 3, source: "manual", crop,
      keyframes: [{ id: "key-" + i, time: start, ...crop }],
    };
  }),
} as unknown as EditTimeline;

describe("chunk collapse on a short opening shot", () => {
  it("keeps all 19 chunks when a small leading pause is cut", () => {
    const next = { ...timeline, cuts: addCut(timeline.cuts, 20.1, 21.1) };
    const scenes = normalizeCameraScenes(next, next.clip_start, next.clip_end, 1 / 30);
    expect(scenes?.length).toBe(19);
  });

  it("keeps chunks when the clip start is trimmed forward one second", () => {
    const next = { ...timeline, clip_start: timeline.clip_start + 1 };
    const scenes = normalizeCameraScenes(next, next.clip_start, next.clip_end, 1 / 30);
    expect((scenes?.length ?? 0)).toBeGreaterThanOrEqual(18);
  });

  it("maps output time near zero back to a source time inside the clip", () => {
    const source = clipTimeToSourceTime(timeline, 0.04);
    expect(source).toBeGreaterThanOrEqual(timeline.clip_start);
    expect(source).toBeLessThan(timeline.clip_start + 2);
  });
});
