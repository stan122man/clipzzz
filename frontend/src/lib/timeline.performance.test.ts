import { describe, expect, it } from "vitest";
import { activeCaptionWindow, cameraSceneClipSpan, canSplitCameraScene, createDefaultTimeline, cropAtTime, orderedCameraScenes, splitCameraScene, visibleSourceSegments } from "./timeline";
import type { CaptionWord } from "../types";

function referenceCaptionWindow(words: CaptionWord[], time: number, size: number): CaptionWord[] {
  const cards: CaptionWord[][] = [];
  let card: CaptionWord[] = [];
  for (const word of words) {
    if (card.length && (word.start < card.at(-1)!.start || word.start - card.at(-1)!.end > .250001)) { cards.push(card); card = []; }
    card.push(word);
    if (card.length >= size) { cards.push(card); card = []; }
  }
  if (card.length) cards.push(card);
  const active = cards.find((item, index) => {
    const revealed = item.filter((word) => word.start <= time);
    if (!revealed.length) return false;
    const last = revealed.at(-1)!;
    const next = item[revealed.length]?.start ?? cards[index + 1]?.[0].start ?? Infinity;
    const bridge = next >= last.end && next - last.end <= .250001;
    const end = Math.min(bridge ? Math.max(last.end + .15, next) : last.end + .15, cards[index + 1]?.[0].start ?? Infinity);
    return time >= item[0].start && time < end;
  });
  return active?.filter((word) => word.start <= time) ?? [];
}

describe("cached playback geometry", () => {
  it("reuses unchanged projections and invalidates cuts, bounds and reordered scenes", () => {
    const timeline = createDefaultTimeline(0, 10, []);
    timeline.camera_scenes = [
      { id: "a", start: 0, end: 5, crop: timeline.crop },
      { id: "b", start: 5, end: 10, crop: timeline.crop },
    ];
    const segments = visibleSourceSegments(timeline);
    expect(visibleSourceSegments(timeline)).toBe(segments);
    const span = cameraSceneClipSpan(timeline, "a");
    expect(cameraSceneClipSpan(timeline, "a")).toBe(span);
    timeline.scene_order = ["b", "a"];
    expect(orderedCameraScenes(timeline).map((scene) => scene.id)).toEqual(["b", "a"]);
    expect(cameraSceneClipSpan(timeline, "a")).toEqual({ start: 5, end: 10 });
    const cut = { ...timeline, cuts: [{ id: "cut", start: 1, end: 3 }] };
    expect(cameraSceneClipSpan(cut, "a")).toEqual({ start: 5, end: 8 });
    expect(cameraSceneClipSpan(timeline, "a")).toEqual({ start: 5, end: 10 });
    const trimmed = { ...createDefaultTimeline(2, 8, []), cuts: [] };
    expect(visibleSourceSegments(trimmed)[0]).toEqual({ sourceStart: 2, sourceEnd: 8, clipStart: 0, clipEnd: 6 });
  });

  it("matches the uncached speech-timed caption renderer at speech boundaries, pauses and reordered input", () => {
    const source = Array.from({ length: 90 }, (_, index) => ({
      id: `w-${index}`, text: `word${index}`, originalText: `word${index}`, lineBreakAfter: false,
      start: index * .25 + Math.floor(index / 13) * 2.5,
      end: index * .25 + Math.floor(index / 13) * 2.5 + .23,
    }));
    for (const words of [source, [...source].reverse(), source.map((word) => ({ ...word, start: Math.floor(word.start) }))]) {
      for (const size of [1, 3, 6]) {
        for (const word of words) for (const time of [word.start - .001, word.start, word.start + .001, word.end, word.end + .15]) {
          expect(activeCaptionWindow(words, time, size)).toEqual(referenceCaptionWindow(words, time, size));
        }
      }
    }
    const changed = source.map((word, index) => index === 0 ? { ...word, text: "Edited" } : word);
    expect(activeCaptionWindow(changed, 0, 3)[0].text).toBe("Edited");
  });

  it("keeps keyframe edits independent of cached earlier snapshots", () => {
    const timeline = createDefaultTimeline(0, 10, []);
    timeline.crop_keyframes = [{ id: "first", time: 0, x: .2, y: .5, zoom: 1 }, { id: "last", time: 10, x: .8, y: .5, zoom: 1 }];
    expect(cropAtTime(timeline, 5).x).toBeCloseTo(.5);
    const edited = { ...timeline, crop_keyframes: timeline.crop_keyframes.map((frame) => ({ ...frame, x: .9 })) };
    expect(cropAtTime(edited, 5).x).toBe(.9);
    expect(cropAtTime(timeline, 5).x).toBeCloseTo(.5);
  });

  it("cheap split eligibility exactly matches real edits including near-boundary slivers", () => {
    const timeline = createDefaultTimeline(0, 4, []);
    timeline.camera_scenes = [0, 1, 2, 3].map((start) => ({ id: `s${start}`, start, end: start + 1, crop: timeline.crop }));
    for (const minimum of [1 / 25, 1 / 30, .15]) {
      for (let i = -10; i <= 4010; i += 7) {
        expect(canSplitCameraScene(timeline, i / 1000, minimum)).toBe(splitCameraScene(timeline, i / 1000, minimum) !== timeline);
      }
    }
  });
});
