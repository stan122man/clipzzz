import { describe, expect, it } from "vitest";
import { createDefaultTimeline } from "./timeline";
import { restoreTranscriptRange } from "./restoreTranscript";

const words = [
  { id: "a", text: "Keep", start: 1, end: 2 },
  { id: "b", text: "this", start: 3, end: 4 },
  { id: "c", text: "cut", start: 5, end: 6 },
];

describe("restoreTranscriptRange", () => {
  it("splits a merged cut and keeps unrelated removed footage", () => {
    const timeline = createDefaultTimeline(0, 10, words);
    timeline.cuts = [{ id: "merged", start: 1, end: 6 }, { id: "other", start: 8, end: 9 }];
    const restored = restoreTranscriptRange(timeline, 2.98, 4.02, [words[1]]);
    expect(restored.cuts.map(c => [c.start, c.end])).toEqual([[1, 2.98], [4.02, 6], [8, 9]]);
    expect(new Set(restored.cuts.map(c => c.id)).size).toBe(3);
    expect(restored.captions).toEqual(timeline.captions);
    expect(timeline.cuts[0].end).toBe(6);
  });

  it("restores several selected cuts in one update and preserves all other fields", () => {
    const timeline = createDefaultTimeline(0, 10, words);
    timeline.cuts = [{ id: "first", start: 1, end: 2 }, { id: "second", start: 3, end: 4 }, { id: "other", start: 8, end: 9 }];
    const restored = restoreTranscriptRange(timeline, .98, 4.02, words.slice(0, 2));
    expect(restored.cuts).toEqual([timeline.cuts[2]]);
    const { cuts: _a, ...before } = timeline;
    const { cuts: _b, ...after } = restored;
    expect(after).toEqual(before);
  });

  it("brings hidden captions back with saved spelling and line breaks, without duplicates", () => {
    const timeline = createDefaultTimeline(0, 10, words);
    const saved = { ...timeline.captions.words[1], text: "THIS", lineBreakAfter: true };
    timeline.captions.scriptWords = [saved];
    timeline.captions.words = timeline.captions.words.filter(w => w.id !== saved.id);
    timeline.cuts = [{ id: "deleted", start: 3, end: 4 }];
    const restored = restoreTranscriptRange(timeline, 2.98, 4.02, [words[1]]);
    expect(restored.captions.words.find(w => w.id === saved.id)).toEqual(saved);
    expect(restoreTranscriptRange(restored, 2.98, 4.02, [words[1]])).toEqual(restored);
  });
});
