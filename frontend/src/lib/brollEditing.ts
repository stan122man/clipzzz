import type { EditTimeline, TimelineOverlay } from "../types";
import { visibleSourceSegments } from "./timeline";

export const isVideoBroll = (item: TimelineOverlay) => /\.(mp4|mov|webm)$/i.test(item.asset);
export function brollDuration(item: TimelineOverlay, known: Record<string,number> = {}): number | undefined {
  const duration = item.asset_duration ?? known[item.asset];
  return isVideoBroll(item) && Number.isFinite(duration) && duration! > 0 ? duration : undefined;
}

/** Trim in source time: the preview movie follows that same clock across cuts. */
export function trimBroll(item: TimelineOverlay, edge: "start" | "end", time: number, clipStart: number, clipEnd: number, known: Record<string,number> = {}): TimelineOverlay {
  if (!Number.isFinite(time)) return item;
  const duration = brollDuration(item,known), video = isVideoBroll(item);
  const offset = item.asset_start ?? 0;
  const minimum = .200001;
  if (video && duration === undefined) return item;
  const earliest = Math.max(clipStart, video ? item.start-offset : clipStart);
  const latest = Math.min(clipEnd, video ? item.start+Math.max(0,duration!-offset) : clipEnd);
  if (edge === "start") {
    const end = Math.min(item.end,latest);
    if (end-minimum < earliest) return item;
    const start = Math.max(earliest,Math.min(end-minimum,time));
    return {...item,start,end,asset_start:video ? Math.max(0,offset+start-item.start) : offset,...(duration ? {asset_duration:duration} : {})};
  }
  if (latest-item.start < minimum) return item;
  return {...item,end:Math.max(item.start+minimum,Math.min(latest,time)),...(duration ? {asset_duration:duration} : {})};
}

export function canSplitBroll(timeline: EditTimeline, id: string | null | undefined, time: number): boolean {
  const item = timeline.overlays?.find(o => o.id === id);
  // Leave valid pieces for the backend's 0.2-second minimum (including float rounding).
  return Boolean(item && Number.isFinite(time) && time - item.start >= .2000001 && item.end - time >= .2000001
    && visibleSourceSegments(timeline).some(s => time >= s.sourceStart && time < s.sourceEnd));
}

export function splitBroll(timeline: EditTimeline, id: string, time: number): EditTimeline {
  if (!canSplitBroll(timeline, id, time)) return timeline;
  return { ...timeline, overlays: timeline.overlays!.flatMap(item => item.id !== id ? [item] : [
    { ...item, end: time },
    { ...item, id: `broll-${crypto.randomUUID()}`, start: time,
      // Match the overlay player's source clock, including movie start trims.
      asset_start: (item.asset_start ?? 0) + time - item.start },
  ]) };
}
