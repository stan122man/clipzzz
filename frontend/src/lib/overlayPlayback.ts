import { videoSourceTime } from "./playbackMedia";
import { cancelVideoSeek, hasPendingVideoSeek, seekVideo } from "./videoSeek";

/** A separate movie decoder follows the real master clock, never React's
 * deliberately sparse scene/caption presentation timestamp. */
export function connectOverlayPlayback(
  video: HTMLVideoElement,
  master: HTMLVideoElement,
  options: { start: number; assetStart: number; playing: boolean; pausedTime: () => number },
) {
  let disposed = false;
  let stalled = false;
  let align = true;
  let playPending = false;
  let frame: number | undefined;
  let lastSource: number | undefined;
  let lastMedia: number | undefined;

  const pause = () => { if (!video.paused) video.pause(); };
  const sync = () => {
    if (disposed) return;
    const source = options.playing ? videoSourceTime(master) : options.pausedTime();
    const media = master.currentTime;
    // A prepared preview can cross a removed/reordered source section without
    // firing seeking. Its source-clock discontinuity must move the movie too.
    if (lastSource !== undefined && lastMedia !== undefined
      && Math.abs((source - lastSource) - (media - lastMedia)) > .08) align = true;
    lastSource = source;
    lastMedia = media;
    const running = options.playing && !master.paused && !master.ended && !master.seeking && !stalled;
    if (!running) pause();
    if (master.seeking || hasPendingVideoSeek(master)) { align = true; return; }
    if (video.readyState === 0 || !Number.isFinite(source)) return;
    const wanted = Math.max(0, options.assetStart + source - options.start);
    const drift = wanted - video.currentTime;
    if (!video.seeking && !hasPendingVideoSeek(video)) {
      if (align || (!running && Math.abs(drift) > .015) || Math.abs(drift) > .5) {
        align = false;
        if (Math.abs(drift) > .015) seekVideo(video, wanted);
      }
      // Small decoder/clock differences are corrected gently, not by throwing
      // away decoded frames and repeatedly seeking backwards.
      const correction = running && Math.abs(drift) > .08 ? (drift > 0 ? 1.03 : .97) : 1;
      const rate = Math.max(.0625, Math.min(16, master.playbackRate * correction));
      if (video.playbackRate !== rate) video.playbackRate = rate;
    }
    if (running && video.paused && !video.ended && !playPending) {
      playPending = true;
      void video.play().catch(() => undefined).finally(() => {
        playPending = false;
        if (disposed || !options.playing || master.paused || master.seeking || stalled) pause();
      });
    }
  };
  const wait = () => { stalled = true; pause(); };
  const resume = () => { stalled = false; sync(); };
  const seeking = () => { align = true; pause(); };
  const seeked = () => { align = true; stalled = false; sync(); };
  const loaded = () => { align = true; sync(); };
  const masterEvents = { waiting: wait, playing: resume, canplay: resume, seeking, seeked, pause: sync, ratechange: sync };
  for (const [name, listener] of Object.entries(masterEvents)) master.addEventListener(name, listener);
  video.addEventListener("loadedmetadata", loaded);
  video.addEventListener("canplay", sync);
  const tick = () => { sync(); if (!disposed) frame = requestAnimationFrame(tick); };
  sync();
  if (options.playing) frame = requestAnimationFrame(tick);
  return {
    sync,
    dispose() {
      disposed = true;
      if (frame !== undefined) cancelAnimationFrame(frame);
      for (const [name, listener] of Object.entries(masterEvents)) master.removeEventListener(name, listener);
      video.removeEventListener("loadedmetadata", loaded);
      video.removeEventListener("canplay", sync);
      cancelVideoSeek(video);
      pause();
    },
  };
}
