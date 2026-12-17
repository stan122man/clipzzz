import { describe, expect, it } from "vitest";
import type { TranscriptWord } from "../types";
import { createDefaultTimeline } from "./timeline";
import { EMPTY_HISTORY, historyReducer, LIVE_GESTURE_MS, UNDO_LIMIT, type TimelineHistory } from "./timelineHistory";

const words: TranscriptWord[] = [{ id: "w1", text: "A", start: 10, end: 10.3 }, { id: "w2", text: "moment", start: 10.5, end: 11 }];
const base = createDefaultTimeline(10, 13, words);
const volume = (value: number) => ({ ...base, volume: value });
const open = (): TimelineHistory => historyReducer(EMPTY_HISTORY, { type: "reset", timeline: base });

describe("editor undo history", () => {
  it("makes one undo step out of a whole slider drag", () => {
    let state = open();
    // A slider reports every position it passes through, a few ms apart.
    [0.9, 0.8, 0.7, 0.6, 0.5].forEach((value, index) => {
      state = historyReducer(state, { type: "commit", timeline: volume(value), at: 1000 + index * 40 });
    });
    expect(state.present?.volume).toBe(0.5);
    expect(state.past).toHaveLength(1);
    // One Undo returns to how the clip was before the drag, and Redo to its end.
    state = historyReducer(state, { type: "undo" });
    expect(state.present).toBe(base);
    state = historyReducer(state, { type: "redo" });
    expect(state.present?.volume).toBe(0.5);
  });

  it("starts a new step after a pause, another control's finished drag, or an undo", () => {
    let state = open();
    state = historyReducer(state, { type: "commit", timeline: volume(0.9), at: 1000 });
    state = historyReducer(state, { type: "commit", timeline: volume(0.8), at: 1000 + LIVE_GESTURE_MS + 1 });
    expect(state.past).toHaveLength(2);                       // a pause separates two gestures

    const dragged = { ...volume(0.8), clip_start: 10.4 };
    state = historyReducer(state, { type: "commit", timeline: dragged, base: state.present! });
    expect(state.past).toHaveLength(3);
    state = historyReducer(state, { type: "commit", timeline: { ...dragged, volume: 0.3 }, at: 1000 + LIVE_GESTURE_MS + 50 });
    expect(state.past).toHaveLength(4);                       // not merged into the drag before it

    state = historyReducer(state, { type: "undo" });
    state = historyReducer(state, { type: "commit", timeline: { ...dragged, volume: 0.2 }, at: 1000 + LIVE_GESTURE_MS + 60 });
    expect(state.past).toHaveLength(4);                       // a fresh step after Undo, and Redo is cleared
    expect(state.future).toHaveLength(0);
    expect(state.past.at(-1)).toBe(dragged);
  });

  it("keeps a timeline drag's preview out of the history until it is committed", () => {
    let state = open();
    state = historyReducer(state, { type: "preview", timeline: { ...base, clip_start: 10.2 } });
    state = historyReducer(state, { type: "preview", timeline: { ...base, clip_start: 10.4 } });
    expect(state.previewing).toBe(true);
    expect(state.past).toHaveLength(0);
    state = historyReducer(state, { type: "commit", timeline: { ...base, clip_start: 10.4 }, base });
    expect(state.previewing).toBeFalsy();
    expect(state.past).toEqual([base]);
    // A drag that ends where it began leaves no step behind.
    let untouched = historyReducer(open(), { type: "preview", timeline: { ...base, clip_start: 10.2 } });
    untouched = historyReducer(untouched, { type: "commit", timeline: { ...base }, base });
    expect(untouched.past).toHaveLength(0);
    expect(untouched.previewing).toBeFalsy();
  });

  it("ignores a change that changes nothing and caps the history", () => {
    let state = open();
    state = historyReducer(state, { type: "commit", timeline: { ...base }, at: 1000 });
    expect(state.past).toHaveLength(0);
    for (let index = 0; index < UNDO_LIMIT + 20; index += 1) {
      state = historyReducer(state, { type: "commit", timeline: volume(index / 1000), base: state.present! });
    }
    expect(state.past).toHaveLength(UNDO_LIMIT);
    expect(historyReducer(EMPTY_HISTORY, { type: "undo" })).toBe(EMPTY_HISTORY);
  });
});
