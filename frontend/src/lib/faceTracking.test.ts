import { describe, expect, it } from "vitest";
import { createDefaultTimeline } from "./timeline";
import {
  applyTrackingToScenes,
  clearTrackingForScenes,
  previewPointToSourcePoint,
} from "./faceTracking";

describe("faceTracking helpers", () => {
  it("maps a portrait Fill preview click back to full-frame source coordinates", () => {
    const sourceRatio = 16 / 9;
    const panelRatio = 9 / 16;
    const visibleWidth = panelRatio / sourceRatio;

    // Centre of crop stays exact regardless of zoom
    const centre = previewPointToSourcePoint(0.5, 0.4, { x: 0.5, y: 0.4, zoom: 1.8 }, sourceRatio, panelRatio);
    expect(centre.x).toBeCloseTo(0.5);
    expect(centre.y).toBeCloseTo(0.4);

    // Left edge of unzoomed centred 9:16 frame inside 16:9 source
    const leftEdge = previewPointToSourcePoint(0, 0.5, { x: 0.5, y: 0.5, zoom: 1 }, sourceRatio, panelRatio);
    expect(leftEdge.x).toBeCloseTo(0.5 * (1 - visibleWidth));
    expect(leftEdge.y).toBeCloseTo(0.5);

    // Fit layout passes normalized coordinates straight through
    const fitPoint = previewPointToSourcePoint(0.2, 0.8, { x: 0.5, y: 0.5, zoom: 1.5 }, sourceRatio, panelRatio, true);
    expect(fitPoint).toEqual({ x: 0.2, y: 0.8 });
  });

  it("applies tracking to only targeted scenes while preserving anchor framing and sibling scenes", () => {
    const base = {
      ...createDefaultTimeline(10, 20, []),
      camera_scenes: [
        { id: "s1", start: 10, end: 15, crop: { x: 0.3, y: 0.5, zoom: 1 }, keyframes: [] },
        { id: "s2", start: 15, end: 20, crop: { x: 0.7, y: 0.5, zoom: 1.4 }, keyframes: [] },
      ],
    };
    const tracked = applyTrackingToScenes(
      base,
      new Set(["s2"]),
      {
        s2: [
          { id: "k1", time: 15, x: 0.8, y: 0.5, zoom: 1 },
          { id: "k2", time: 20, x: 0.75, y: 0.5, zoom: 1 },
        ],
      },
      { anchorTime: 16 },
    );

    expect(tracked.camera_scenes?.[0]).toBe(base.camera_scenes[0]);
    expect(tracked.camera_scenes?.[1].motion_enabled).toBe(true);
    expect(tracked.camera_scenes?.[1].keyframes?.[0].x).toBeCloseTo(0.71);
    expect(tracked.camera_scenes?.[1].keyframes?.[0].zoom).toBe(1.4);
  });

  it("clears tracking on one scene or whole clip without losing crop", () => {
    const base = {
      ...createDefaultTimeline(10, 20, []),
      camera_scenes: [
        {
          id: "s1",
          start: 10,
          end: 20,
          crop: { x: 0.72, y: 0.42, zoom: 1.6 },
          keyframes: [{ id: "k1", time: 10, x: 0.7, y: 0.42, zoom: 1.6 }],
        },
      ],
    };
    const cleared = clearTrackingForScenes(base, "all");
    expect(cleared.camera_scenes?.[0]).toMatchObject({
      crop: { x: 0.72, y: 0.42, zoom: 1.6 },
      keyframes: [],
      source: "manual",
    });
    expect(cleared.crop_keyframes).toEqual([]);
  });
});
