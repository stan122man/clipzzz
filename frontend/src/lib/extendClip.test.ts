import { describe, expect, it } from "vitest";
import { createDefaultTimeline, visibleSourceSegments } from "./timeline";
import { spliceTranscriptBits } from "./extendClip";
import type { CameraScene, TranscriptWord } from "../types";

const words: TranscriptWord[] = [
  { id: "e1", text: "Early", start: 20, end: 21 },
  { id: "e2", text: "reaction.", start: 21.1, end: 22 },
  { id: "m1", text: "Main", start: 100, end: 101 },
  { id: "m2", text: "story.", start: 101.2, end: 103 },
  { id: "g1", text: "Skipped", start: 150, end: 151 },
  { id: "g2", text: "filler.", start: 151.1, end: 152 },
  { id: "l1", text: "Huge", start: 240, end: 241 },
  { id: "l2", text: "hook!", start: 241.1, end: 242.5 },
];

describe("spliceTranscriptBits", () => {
  it("places a later episode bit before start using scene_order without copying skipped gap captions", () => {
    const base = createDefaultTimeline(100, 103, words.slice(2, 4));
    const result = spliceTranscriptBits(base, words, 300, [
      { id: "b1", start: 240, end: 242.5, placement: "before" },
    ]);

    const visible = visibleSourceSegments(result);
    expect(visible.map((seg) => [seg.sourceStart, seg.sourceEnd])).toEqual([
      [240, 242.5],
      [100, 103],
    ]);
    expect(result.scene_order?.length).toBe(result.camera_scenes?.length);
    expect(result.cuts).toEqual([
      expect.objectContaining({ start: 103, end: 240, source: "system" }),
    ]);
    // Must include the added hook words, NOT the skipped gap words ("Skipped", "filler.")
    expect(result.captions.words.map((w) => w.text)).toEqual(["Main", "story.", "Huge", "hook!"]);
  });

  it("places an earlier episode bit after end using scene_order", () => {
    const base = createDefaultTimeline(100, 103, words.slice(2, 4));
    const result = spliceTranscriptBits(base, words, 300, [
      { id: "a1", start: 20, end: 22, placement: "after" },
    ]);

    const visible = visibleSourceSegments(result);
    expect(visible.map((seg) => [seg.sourceStart, seg.sourceEnd])).toEqual([
      [100, 103],
      [20, 22],
    ]);
    expect(result.cuts).toEqual([
      expect.objectContaining({ start: 22, end: 100, source: "system" }),
    ]);
    expect(result.captions.words.map((w) => w.text)).toEqual(["Early", "reaction.", "Main", "story."]);
  });

  it("keeps chronological additions without unnecessary scene_order and preserves manual framing inside base", () => {
    const manualScene: CameraScene = {
      id: "manual-main",
      start: 100,
      end: 103,
      crop: { x: 0.25, y: 0.45, zoom: 1.4 },
      source: "manual",
    };
    const base = { ...createDefaultTimeline(100, 103, words.slice(2, 4)), camera_scenes: [manualScene] };
    const detected = new Map<string, CameraScene[]>([
      [
        "b1",
        [{ id: "det-1", start: 20, end: 22, crop: { x: 0.78, y: 0.5, zoom: 1.1 }, source: "detected" }],
      ],
    ]);

    const result = spliceTranscriptBits(
      base,
      words,
      300,
      [{ id: "b1", start: 20, end: 22, placement: "before" }],
      detected,
    );

    expect(result.scene_order).toBeUndefined();
    const visible = visibleSourceSegments(result);
    expect(visible.map((seg) => [seg.sourceStart, seg.sourceEnd])).toEqual([
      [20, 22],
      [100, 103],
    ]);
    const preserved = result.camera_scenes?.find((scene) => scene.id === "manual-main");
    expect(preserved?.crop).toEqual({ x: 0.25, y: 0.45, zoom: 1.4 });
    const framedNew = result.camera_scenes?.find((scene) => scene.start === 20 && scene.end === 22);
    expect(framedNew?.crop).toEqual({ x: 0.78, y: 0.5, zoom: 1.1 });
  });
});
