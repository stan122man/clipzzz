import { videoMediaTime, videoSourceTime } from "./playbackMedia";
/** One decoder seek at a time. Pointer input is latest-wins, not a backlog. */
const pending = new WeakMap<HTMLVideoElement, { target: number; issued: number | null; dispose: () => void }>();

export function requestedVideoTime(video: HTMLVideoElement): number {
  return videoSourceTime(video, pending.get(video)?.target ?? video.currentTime);
}

export function cancelVideoSeek(video: HTMLVideoElement) {
  pending.get(video)?.dispose();
}

export function hasPendingVideoSeek(video: HTMLVideoElement): boolean {
  return pending.has(video);
}

/** True when no further queued seek remains behind the current seeked event. */
export function isFinalVideoSeek(video: HTMLVideoElement): boolean {
  const state = pending.get(video);
  return !state || state.issued === state.target;
}

export function seekVideo(video: HTMLVideoElement, time: number) {
  if (!Number.isFinite(time)) return;
  const mediaTime = videoMediaTime(video, time);
  const clampTarget = (raw: number) => Math.max(0, Number.isFinite(video.duration) && video.duration > 0 ? Math.min(raw, video.duration) : raw);
  const target = clampTarget(mediaTime);
  const previous = pending.get(video);
  if (previous) { previous.target = target; return; }
  const state = { target, issued: null as number | null, dispose: () => {} };
  const dispose = () => {
    video.removeEventListener("seeked", advance);
    video.removeEventListener("loadedmetadata", advance);
    video.removeEventListener("canplay", advance);
    video.removeEventListener("emptied", dispose);
    video.removeEventListener("error", dispose);
    pending.delete(video);
  };
  const advance = () => {
    if (video.seeking || video.readyState === 0) return;
    state.target = clampTarget(state.target);
    // A seeked event completes the issued request. The playing clock can
    // already be ahead (or rounded to a frame); demanding exact equality
    // here creates an endless seek-back loop. Only seek again for NEW input.
    if (state.issued === state.target || Math.abs(video.currentTime - state.target) < .001) { dispose(); return; }
    state.issued = state.target;
    try {
      video.currentTime = state.target;
    } catch {
      dispose();
    }
  };
  state.dispose = dispose;
  pending.set(video, state);
  video.addEventListener("seeked", advance);
  video.addEventListener("loadedmetadata", advance);
  video.addEventListener("canplay", advance);
  video.addEventListener("emptied", dispose);
  video.addEventListener("error", dispose);
  advance();
}
