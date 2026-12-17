import type { EditTimeline } from "../types";
import { timelineEquals } from "./timeline";

/** The editor's undo history for the open clip. */
export interface TimelineHistory {
  past: EditTimeline[];
  present: EditTimeline | null;
  future: EditTimeline[];
  /** A drag is showing an unfinished edit; it is not saved until it is committed. */
  previewing?: boolean;
  /** The committed timeline before an active live drag preview began. */
  previewBase?: EditTimeline;
  /** When the last change from a live control (slider, colour picker, typing) arrived. */
  liveAt?: number;
}

export type HistoryAction =
  | { type: "reset"; timeline: EditTimeline }
  | { type: "preview"; timeline: EditTimeline }
  /** `base` is the state before a finished gesture (a drag). Without it the
   * change came from a live control and `at` (ms) says when. */
  | { type: "commit"; timeline: EditTimeline; base?: EditTimeline; at?: number }
  | { type: "undo" }
  | { type: "redo" };

export const UNDO_LIMIT = 80;
/** Changes from a live control closer together than this are one gesture. */
export const LIVE_GESTURE_MS = 600;

export const EMPTY_HISTORY: TimelineHistory = { past: [], present: null, future: [] };

export function historyReducer(state: TimelineHistory, action: HistoryAction): TimelineHistory {
  if (action.type === "reset") return { past: [], present: action.timeline, future: [] };
  if (action.type === "preview") {
    return {
      past: state.past,
      present: action.timeline,
      future: state.future,
      previewing: true,
      previewBase: state.previewBase ?? state.present ?? undefined,
    };
  }
  if (action.type === "commit") {
    const live = action.base === undefined && action.at !== undefined;
    // A slider, colour picker or text box reports every step of one gesture.
    // Each step used to be its own undo entry: one drag across a slider pushed
    // dozens of them and pushed real edits off the end of the history. While
    // the steps keep coming, they replace the current state; the entry made
    // by the gesture's first step already holds what Undo should return to.
    if (live && state.liveAt !== undefined && state.past.length && state.present
        && action.at! - state.liveAt >= 0 && action.at! - state.liveAt <= LIVE_GESTURE_MS) {
      const gestureOrigin = state.past.at(-1);
      if (gestureOrigin && timelineEquals(gestureOrigin, action.timeline)) {
        return { past: state.past.slice(0, -1), present: action.timeline, future: [], liveAt: action.at };
      }
      return { past: state.past, present: action.timeline, future: [], liveAt: action.at };
    }
    const base = action.base ?? state.previewBase ?? state.present;
    if (!base || timelineEquals(base, action.timeline)) {
      return { past: state.past, present: action.timeline, future: state.future };
    }
    return {
      past: [...state.past, base].slice(-UNDO_LIMIT), present: action.timeline, future: [],
      ...(live ? { liveAt: action.at } : {}),
    };
  }
  if (action.type === "undo") {
    if (state.previewing && state.previewBase) {
      return { past: state.past, present: state.previewBase, future: state.future };
    }
    const previous = state.past.at(-1);
    if (!previous || !state.present) return state;
    return { past: state.past.slice(0, -1), present: previous, future: [state.present, ...state.future] };
  }
  const next = state.future[0];
  if (!next || !state.present) return state;
  return { past: [...state.past, state.present], present: next, future: state.future.slice(1) };
}
