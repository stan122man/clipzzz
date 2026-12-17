import type { ClipCut, EditTimeline } from "../types";
import { addCut } from "./timeline";

/** One visible chunk on the finished clip, in playback order (seconds). */
export interface ChunkSpan {
  id: string;
  start: number;
  end: number;
}

/** Where a dragged chunk lands: beside a chunk, or inside it (which splits it). */
export interface ChunkDropTarget {
  kind: "before" | "after" | "split";
  sceneId: string;
  /** Finished-clip time of the insertion point, for the drop marker. */
  clipTime: number;
}

/** A chunk narrower than this always takes drops at its nearer edge. */
const MIN_SPLIT_WIDTH_PX = 48;
/** Edges stay magnetic this far in, however wide the chunk is. */
const MAX_EDGE_ZONE_PX = 30;
/** A split needs this much footage on both sides to leave two usable chunks. */
const MIN_SPLIT_SECONDS = .15;
/** Just over the 50ms a saved cut must remove, clear of rounding. */
const SHORTEST_CUT_SECONDS = .052;

/**
 * Resolve a reorder drag to its landing place.
 *
 * Chunk edges are magnetic in screen pixels, so moving a whole chunk never
 * needs frame-perfect aim at any zoom. Only the clear middle of a wide chunk
 * drops inside it. Returns null while the pointer is over the dragged chunks
 * themselves (nothing would change).
 */
export function chunkDropTarget(
  spans: ChunkSpan[],
  movingIds: string[],
  pointerClipTime: number,
  secondsPerPixel: number,
): ChunkDropTarget | null {
  const moving = new Set(movingIds);
  if (spans.some((span) => moving.has(span.id) && pointerClipTime >= span.start && pointerClipTime < span.end)) return null;
  const staying = spans.filter((span) => !moving.has(span.id));
  if (!staying.length) return null;
  const first = staying[0];
  const last = staying[staying.length - 1];
  if (pointerClipTime < first.start) return { kind: "before", sceneId: first.id, clipTime: first.start };
  const receiving = staying.find((span) => pointerClipTime >= span.start && pointerClipTime < span.end);
  if (!receiving) {
    // Past the end, or in the gap a dragged chunk leaves behind.
    const previous = [...staying].reverse().find((span) => span.end <= pointerClipTime) ?? last;
    return { kind: "after", sceneId: previous.id, clipTime: previous.end };
  }
  const perPixel = Math.max(1e-6, secondsPerPixel);
  const fromStart = pointerClipTime - receiving.start;
  const toEnd = receiving.end - pointerClipTime;
  const widthPx = (receiving.end - receiving.start) / perPixel;
  const edgeZone = Math.min(MAX_EDGE_ZONE_PX, widthPx * .35) * perPixel;
  const canSplit = widthPx >= MIN_SPLIT_WIDTH_PX
    && fromStart > Math.max(edgeZone, MIN_SPLIT_SECONDS)
    && toEnd > Math.max(edgeZone, MIN_SPLIT_SECONDS);
  if (canSplit) return { kind: "split", sceneId: receiving.id, clipTime: pointerClipTime };
  return fromStart <= toEnd
    ? { kind: "before", sceneId: receiving.id, clipTime: receiving.start }
    : { kind: "after", sceneId: receiving.id, clipTime: receiving.end };
}

/** New playback order after moving `movingIds` beside `anchorId`. */
export function reorderChunks(order: string[], movingIds: string[], anchorId: string, placeAfter: boolean): string[] | null {
  const moving = new Set(movingIds);
  const moved = order.filter((id) => moving.has(id));
  const remaining = order.filter((id) => !moving.has(id));
  const anchorIndex = remaining.indexOf(anchorId);
  if (!moved.length || anchorIndex < 0) return null;
  const slot = anchorIndex + (placeAfter ? 1 : 0);
  const next = [...remaining.slice(0, slot), ...moved, ...remaining.slice(slot)];
  return next.every((id, index) => id === order[index]) ? null : next;
}

/**
 * Cuts that remove whole chunks. A chunk too short to cut on its own (under
 * 50ms) takes just enough neighbouring footage with it, instead of surviving
 * as a flash frame that Delete cannot remove.
 */
export function cutsRemovingScenes(
  timeline: Pick<EditTimeline, "cuts" | "clip_start" | "clip_end">,
  scenes: Array<{ start: number; end: number }>,
): ClipCut[] {
  let cuts = timeline.cuts;
  for (const scene of scenes) {
    const removed = addCut(cuts, scene.start, scene.end);
    if (removed !== cuts) { cuts = removed; continue; }
    const end = Math.min(timeline.clip_end, Math.max(scene.end, scene.start + SHORTEST_CUT_SECONDS));
    const start = Math.max(timeline.clip_start, Math.min(scene.start, end - SHORTEST_CUT_SECONDS));
    cuts = addCut(cuts, start, end);
  }
  return cuts;
}

/** The chunk the playhead should move to once `removedIds` are deleted. */
export function chunkAfterDelete(spans: ChunkSpan[], removedIds: Set<string>): ChunkSpan | undefined {
  const firstRemoved = spans.findIndex((span) => removedIds.has(span.id));
  if (firstRemoved < 0) return undefined;
  return spans.slice(firstRemoved).find((span) => !removedIds.has(span.id))
    ?? [...spans.slice(0, firstRemoved)].reverse().find((span) => !removedIds.has(span.id));
}
