import { describe, expect, it } from "vitest";
import { chunkAfterDelete, chunkDropTarget, cutsRemovingScenes, reorderChunks } from "./chunkEditing";
import { addCut } from "./timeline";

// Three chunks on a 180 second clip drawn 1,260px wide: 7px per second.
const spans = [
  { id: "a", start: 0, end: 20 },
  { id: "b", start: 20, end: 24 },
  { id: "c", start: 24, end: 60 },
];
const perPixel = 1 / 7;

describe("dropping a dragged chunk", () => {
  it("snaps to the nearer edge anywhere on a narrow chunk", () => {
    // Chunk b is 28px wide: too small to aim inside.
    expect(chunkDropTarget(spans, ["a"], 21, perPixel)).toEqual({ kind: "before", sceneId: "b", clipTime: 20 });
    expect(chunkDropTarget(spans, ["a"], 23, perPixel)).toEqual({ kind: "after", sceneId: "b", clipTime: 24 });
  });

  it("keeps wide chunk edges magnetic in pixels, not fractions of a second", () => {
    // 4 seconds (28px) into chunk c is still its edge at this zoom.
    expect(chunkDropTarget(spans, ["a"], 28, perPixel)).toEqual({ kind: "before", sceneId: "c", clipTime: 24 });
    expect(chunkDropTarget(spans, ["a"], 57, perPixel)).toEqual({ kind: "after", sceneId: "c", clipTime: 60 });
  });

  it("drops inside only in the clear middle of a wide chunk", () => {
    expect(chunkDropTarget(spans, ["a"], 40, perPixel)).toEqual({ kind: "split", sceneId: "c", clipTime: 40 });
    // Zoomed in 8x the same chunk is far wider, but its edge zone is still 30px.
    expect(chunkDropTarget(spans, ["a"], 24.4, perPixel / 8)).toEqual({ kind: "before", sceneId: "c", clipTime: 24 });
    expect(chunkDropTarget(spans, ["a"], 25, perPixel / 8)).toEqual({ kind: "split", sceneId: "c", clipTime: 25 });
  });

  it("changes nothing over the dragged chunks and clamps beyond either end", () => {
    expect(chunkDropTarget(spans, ["b"], 22, perPixel)).toBeNull();
    expect(chunkDropTarget(spans, ["b"], 75, perPixel)).toEqual({ kind: "after", sceneId: "c", clipTime: 60 });
    expect(chunkDropTarget(spans.slice(1), ["b"], 5, perPixel)).toEqual({ kind: "before", sceneId: "c", clipTime: 24 });
    expect(chunkDropTarget(spans, ["a", "b", "c"], 30, perPixel)).toBeNull();
  });
});

describe("reordering", () => {
  it("moves chunks beside the anchor and keeps a group together in its own order", () => {
    expect(reorderChunks(["a", "b", "c", "d"], ["a"], "c", true)).toEqual(["b", "c", "a", "d"]);
    expect(reorderChunks(["a", "b", "c", "d"], ["d", "b"], "a", false)).toEqual(["b", "d", "a", "c"]);
  });

  it("reports no change for a drop back where the chunk already is", () => {
    expect(reorderChunks(["a", "b", "c"], ["b"], "a", true)).toBeNull();
    expect(reorderChunks(["a", "b", "c"], ["b"], "c", false)).toBeNull();
    expect(reorderChunks(["a", "b", "c"], ["b"], "missing", false)).toBeNull();
  });
});

describe("deleting chunks", () => {
  const timeline = { clip_start: 0, clip_end: 248.117, cuts: [{ id: "cut-end", start: 196.708, end: 248.117 }] };

  it("removes a sliver beside an existing cut by growing that cut", () => {
    // The real case: a 48ms chunk left just before the trimmed-off ending.
    const cuts = cutsRemovingScenes(timeline, [{ start: 196.660353, end: 196.708 }]);
    expect(cuts).toHaveLength(1);
    expect(cuts[0]).toMatchObject({ start: 196.660353, end: 248.117 });
  });

  it("removes a stand-alone sliver with just enough of the next footage to be a real cut", () => {
    const cuts = cutsRemovingScenes(timeline, [{ start: 50, end: 50.02 }]);
    expect(cuts[0].start).toBe(50);
    expect(cuts[0].end).toBeCloseTo(50.052);
    expect(cuts).toHaveLength(2);
  });

  it("removes ordinary chunks exactly and reports nothing to do for none", () => {
    expect(cutsRemovingScenes(timeline, [{ start: 10, end: 12 }])[0]).toMatchObject({ start: 10, end: 12 });
    expect(cutsRemovingScenes(timeline, [])).toBe(timeline.cuts);
  });

  it("still ignores a stand-alone range too short to be an edit", () => {
    expect(addCut(timeline.cuts, 50, 50.02)).toBe(timeline.cuts);
  });

  it("lands on the chunk that follows, or the one before when the last is removed", () => {
    expect(chunkAfterDelete(spans, new Set(["a"]))?.id).toBe("b");
    expect(chunkAfterDelete(spans, new Set(["b", "c"]))?.id).toBe("a");
    expect(chunkAfterDelete(spans, new Set(["a", "b", "c"]))).toBeUndefined();
    expect(chunkAfterDelete(spans, new Set(["gone"]))).toBeUndefined();
  });
});
