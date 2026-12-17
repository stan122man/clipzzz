import type { RefObject } from "react";
export interface PlaybackSegment { frameStart?: number; sourceStart: number; sourceEnd: number; mediaStart: number; mediaEnd: number }
export interface PreparedPlayback { dynamicCuts?: boolean; key: string; media_url: string; duration: number; segments: PlaybackSegment[]; status: "ready" | "queued" | "preparing" | "failed" | "cancelled"; progress: number; error?: string }
const mappings = new WeakMap<HTMLVideoElement, PreparedPlayback>();
export function setPlaybackMedia(video: HTMLVideoElement, playback?: PreparedPlayback) { if (playback) mappings.set(video, playback); else mappings.delete(video); }
export function hasPlaybackMedia(video: HTMLVideoElement) { return mappings.has(video); }
export function mediaTimeToSource(segments: PlaybackSegment[], time: number): number {
  const segment = segments.find((s, i) => time < s.mediaEnd - .000001 || i === segments.length - 1);
  if (!segment) return time;
  if (segment.frameStart !== undefined) return segment.frameStart + Math.max(0, Math.min(segment.mediaEnd - segment.mediaStart, time - segment.mediaStart));
  const mediaSpan = segment.mediaEnd - segment.mediaStart;
  if (mediaSpan <= 0) return segment.sourceStart;
  const fraction = Math.max(0, Math.min(1, (time - segment.mediaStart) / mediaSpan));
  return segment.sourceStart + fraction * (segment.sourceEnd - segment.sourceStart);
}
export function sourceTimeToMedia(segments: PlaybackSegment[], time: number): number {
  const exact = segments.find(s => time >= s.sourceStart && time < s.sourceEnd - .000001);
  const segment = exact ?? segments.filter(s => s.sourceStart >= time).sort((a,b)=>a.sourceStart-b.sourceStart)[0] ?? segments.at(-1);
  if (!segment) return time;
  if (segment.frameStart !== undefined) return segment.mediaStart + Math.max(0, Math.min(segment.mediaEnd - segment.mediaStart, time - segment.frameStart));
  const sourceSpan = segment.sourceEnd - segment.sourceStart;
  if (sourceSpan <= 0) return segment.mediaStart;
  const fraction = Math.max(0, Math.min(1, (time - segment.sourceStart) / sourceSpan));
  return segment.mediaStart + fraction * (segment.mediaEnd - segment.mediaStart);
}
export function videoSourceTime(video: HTMLVideoElement, mediaTime = video.currentTime): number {
  const playback = mappings.get(video);
  return playback ? mediaTimeToSource(playback.segments, mediaTime) : mediaTime;
}
export function videoMediaTime(video: HTMLVideoElement, sourceTime: number): number {
  const playback = mappings.get(video);
  return playback ? sourceTimeToMedia(playback.segments, sourceTime) : sourceTime;
}
export function refSourceTime(ref: RefObject<HTMLVideoElement | null>, fallback: number): number { return ref.current ? videoSourceTime(ref.current) : fallback; }

/** A loaded preview can immediately play any edit made only from its existing footage. */
export function playbackCovers(playback: PreparedPlayback, ranges: {sourceStart:number;sourceEnd:number}[]): boolean {
  const available = [...playback.segments].sort((a,b)=>a.sourceStart-b.sourceStart);
  return ranges.length > 0 && ranges.every(range => {
    let cursor=range.sourceStart;
    for (const segment of available) {
      if (segment.sourceEnd <= cursor) continue;
      if (segment.sourceStart > cursor + .000001) return false;
      cursor=Math.max(cursor,segment.sourceEnd);
      if (cursor >= range.sourceEnd - .000001) return true;
    }
    return false;
  });
}
export function hasContinuousPlayback(video: HTMLVideoElement): boolean {
  const playback=mappings.get(video);
  return Boolean(playback && !playback.dynamicCuts);
}
