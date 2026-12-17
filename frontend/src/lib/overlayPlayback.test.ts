import { afterEach, describe, expect, it, vi } from "vitest";
import { connectOverlayPlayback } from "./overlayPlayback";
import { setPlaybackMedia } from "./playbackMedia";

function media(time: number, paused = false) {
  const video = document.createElement("video");
  let clock = time;
  let stopped = paused;
  const seek = vi.fn((value: number) => { clock = value; });
  Object.defineProperties(video, {
    currentTime: { configurable: true, get: () => clock, set: seek },
    readyState: { configurable: true, get: () => 4 },
    paused: { configurable: true, get: () => stopped },
  });
  vi.spyOn(video, "play").mockImplementation(async () => { stopped = false; });
  vi.spyOn(video, "pause").mockImplementation(() => { stopped = true; });
  return { video, seek, clock: (value: number) => { clock = value; } };
}
afterEach(() => vi.restoreAllMocks());

describe("movie overlay playback", () => {
  it("plays continuously using the master, not a frozen React presentation time", () => {
    const master = media(10);
    const movie = media(0, true);
    const player = connectOverlayPlayback(movie.video, master.video, { start: 10, assetStart: 0, playing: true, pausedTime: () => 10 });
    for (let i = 1; i <= 240; i++) {
      master.clock(10 + i / 30); movie.clock(i / 30); player.sync();
    }
    expect(movie.seek).not.toHaveBeenCalled();
    expect(movie.video.play).toHaveBeenCalledTimes(1);
    player.dispose();
  });

  it("corrects modest drift with speed instead of repeated decoder seeks", () => {
    const master = media(10); const movie = media(0);
    const player = connectOverlayPlayback(movie.video, master.video, { start: 10, assetStart: 0, playing: true, pausedTime: () => 10 });
    master.clock(11); movie.clock(.82); player.sync();
    expect(movie.video.playbackRate).toBeCloseTo(1.03);
    master.clock(12); movie.clock(2.18); player.sync();
    expect(movie.video.playbackRate).toBeCloseTo(.97);
    movie.clock(2); player.sync();
    expect(movie.video.playbackRate).toBe(1);
    expect(movie.seek).not.toHaveBeenCalled(); player.dispose();
  });

  it("seeks once after a scrub and waits for an outstanding decoder seek", () => {
    const master = media(10); const movie = media(0);
    const player = connectOverlayPlayback(movie.video, master.video, { start: 10, assetStart: 0, playing: true, pausedTime: () => 10 });
    Object.defineProperty(master.video, "seeking", { configurable: true, value: true });
    master.video.dispatchEvent(new Event("seeking")); master.clock(18); player.sync();
    expect(movie.video.pause).toHaveBeenCalled(); expect(movie.seek).not.toHaveBeenCalled();
    Object.defineProperty(master.video, "seeking", { configurable: true, value: false });
    master.video.dispatchEvent(new Event("seeked"));
    expect(movie.seek).toHaveBeenCalledExactlyOnceWith(8);
    master.clock(19); player.sync();
    expect(movie.seek).toHaveBeenCalledTimes(1);
    movie.video.dispatchEvent(new Event("seeked")); player.dispose();
  });

  it("stops during main-video buffering and resumes when it is playing", async () => {
    const master = media(10); const movie = media(0);
    const player = connectOverlayPlayback(movie.video, master.video, { start: 10, assetStart: 0, playing: true, pausedTime: () => 10 });
    master.video.dispatchEvent(new Event("waiting")); player.sync();
    expect(movie.video.paused).toBe(true); expect(movie.video.play).not.toHaveBeenCalled();
    master.video.dispatchEvent(new Event("playing"));
    expect(movie.video.play).toHaveBeenCalledTimes(1);
    await Promise.resolve(); player.dispose();
  });

  it("uses the saved movie offset while paused and after metadata loads", () => {
    const master = media(0, true); const movie = media(0, true);
    Object.defineProperty(movie.video, "readyState", { configurable: true, value: 0 });
    let time = 15;
    const player = connectOverlayPlayback(movie.video, master.video, { start: 10, assetStart: 2, playing: false, pausedTime: () => time });
    expect(movie.seek).not.toHaveBeenCalled();
    Object.defineProperty(movie.video, "readyState", { configurable: true, value: 4 });
    movie.video.dispatchEvent(new Event("loadedmetadata"));
    expect(movie.seek).toHaveBeenLastCalledWith(7);
    movie.video.dispatchEvent(new Event("seeked")); time = 17; player.sync();
    expect(movie.seek).toHaveBeenLastCalledWith(9);
    expect(movie.video.play).not.toHaveBeenCalled(); player.dispose();
  });

  it("follows source-time jumps in a continuous prepared preview", () => {
    const master = media(.9); const movie = media(.9);
    setPlaybackMedia(master.video, { key: "cut", media_url: "/cut.mp4", duration: 2, status: "ready", progress: 100,
      segments: [{ sourceStart: 10, sourceEnd: 11, mediaStart: 0, mediaEnd: 1 }, { sourceStart: 15, sourceEnd: 16, mediaStart: 1, mediaEnd: 2 }] });
    const player = connectOverlayPlayback(movie.video, master.video, { start: 10, assetStart: 0, playing: true, pausedTime: () => 10 });
    master.clock(1.1); movie.clock(1.1); player.sync();
    expect(movie.seek).toHaveBeenCalledExactlyOnceWith(expect.closeTo(5.1)); player.dispose();
  });

  it("removes the clock and listeners when a shot ends", () => {
    const cancel = vi.spyOn(window, "cancelAnimationFrame");
    const master = media(10); const movie = media(0);
    const player = connectOverlayPlayback(movie.video, master.video, { start: 10, assetStart: 0, playing: true, pausedTime: () => 10 });
    player.dispose(); master.clock(18); master.video.dispatchEvent(new Event("seeked"));
    expect(cancel).toHaveBeenCalled(); expect(movie.seek).not.toHaveBeenCalled(); expect(movie.video.paused).toBe(true);
  });
});
